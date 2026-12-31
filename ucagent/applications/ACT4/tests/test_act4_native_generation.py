"""Exercise both native plan styles, contribution boundaries and execution receipts offline."""

import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from ucagent_act4.generation_assets import contribution_path_allowed, plan_records, validate_native_assets
from ucagent_act4.checkers import act4_native_validation_checker as validation
from ucagent_act4.checkers.act4_review_checker import digest, tree_state
from ucagent_act4.checkers.act4_generation_run_checker import ACT4GenerationRunChecker
from ucagent_act4.generation_run import git_source_files
from ucagent_act4.run_config import resolve_run_config
from ucagent.util.functions import chmode_ro_by_pattern, chmode_rw
from ucagent_act4.checkers.act4_native_assets_checker import ACT4NativeAssetsChecker
from ucagent_act4.checkers.act4_asset_consistency import parse_canonical_sheet, run_asset_checks
from ucagent_act4.coverage_closure import coverage_closure
from ucagent_act4.xiangshan_bundle import execute as execute_command


def unmeasured_closure():
    """Build an explicit limited review for the Spike-only native fixtures."""
    return coverage_closure({'coverpoints': []}, {'coverpoints': [], 'targets': ['rv64'], 'coverage_delta': []}, {}, {}, [])


def write(root, name, content):
    """Create an explicit text fixture under its configured root."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def commit(root):
    """Commit a fixture using a local-only identity without developer configuration."""
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.org",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], check=True)


@pytest.fixture(params=["privileged", "unprivileged"])
def assets(tmp_path, request):
    """Provide complete native assets with a real Git tracking policy and unchanged native config."""
    kind = request.param
    root = tmp_path / "riscv-arch-test"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    write(root, ".gitignore", "work*/\ntests/priv/**/*.S\n!tests/priv/PMP*/**/*.S\n")
    write(root, "Makefile", "tests:\n\t@true\nelfs:\n\t@true\n")
    write(root, "framework/src/act/data/Gemfile", "")
    write(root, "config/spike/rv64/test_config.yaml", "name: rv64\n")
    write(root, "config/spike/rv64/run_cmd.txt", "spike --isa=RV64IM {elf}\n")
    write(root, "generators/ctp/generate_norm_table.py", '"""Include _parameters.adoc."""\n')
    write(root, "docs/ctp/src/ctp.adoc", "include::example.adoc[]\n")
    write(root, "generators/coverage/src/covergroupgen/templates/cp_rd.sv", "cp_rd: coverpoint ins.rd;\n")
    write(root, "generators/coverage/src/covergroupgen/templates/sample_R.sv", "ins.add_rd(0);\n")
    for filename in ("RISCV_coverage_base_init.svh", "RISCV_coverage_base_sample.svh", "RISCV_instruction_sample.svh"):
        write(root, "coverpoints/coverage/" + filename, "native aggregate fixture\n")
    commit(root)
    inputs = tmp_path / "out/inputs"
    native_path = "testplans/priv/Example.yaml" if kind == "privileged" else "testplans/Example.csv"
    write(inputs, "receipt.json", json.dumps({"schema_version": 2, "native_plans": [native_path],
                                             "source_plans": {}, "companion_plans": {}}))
    write(inputs, "norm-rules.json", json.dumps({"normative_rules": [{"name": "test_rule", "text": "A normative requirement."}]}))
    write(inputs, "published-norm-rules.json", (inputs / "norm-rules.json").read_text())
    write(inputs, "testplan.schema.json", json.dumps({"type": "object"}))
    if kind == "privileged":
        plan = {"suite": "Example", "coverpoints": [{"name": "cp_rd", "goal": "Access", "description": "Exercise register",
                                                    "expectation": "The expected value", "check": "Compare signature", "rules": ["test_rule"]}]}
        write(root, "testplans/priv/Example.yaml", yaml.safe_dump(plan))
        write(root, "generators/testgen/src/testgen/priv/extensions/Example.py", '"""Suite generator fixture."""\n')
        coverage = "priv"
    else:
        write(root, "testplans/Example.csv", "Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,x,x\n")
        for xlen in (32, 64):
            write(root, f"tests/rv{xlen}i/Example/Example-add-00.S",
                  f"##### START_TEST_CONFIG #####\n# REQUIRED_EXTENSIONS: [I]\n# MARCH: rv{xlen}i\n"
                  f"# params:\n#   MXLEN: {xlen}\n##### END_TEST_CONFIG #####\n.text\nadd x3,x1,x2\n")
        coverage = "unpriv"
    write(root, f"coverpoints/{coverage}/Example_coverage.svh", "covergroup Example_cg;\ncp_rd: coverpoint ins.rd;\nendgroup\n")
    write(root, f"coverpoints/{coverage}/Example_coverage_init.svh", "Example_cg = new;\n")
    write(root, "coverpoints/norm/Example.yaml", "normative_rule_definitions:\n- name: test_rule\n  coverpoint: [cp_rd]\n")
    plan_include = Path(native_path).with_suffix('.adoc').relative_to('testplans')
    write(root, "docs/ctp/src/example.adoc", f"include::{{testplansdir}}/{plan_include}[]\ninclude::norm/Example_norm_rules.adoc[]\n")
    contract = {"schema_version": 1, "suite": "Example", "kind": kind,
                "parameters": {"status": "not_applicable", "names": [], "rationale": "No variable parameter in selected rules"},
                "ctp_sources": ["docs/ctp/src/example.adoc"], "extension_sources":
                ["generators/testgen/src/testgen/priv/extensions/Example.py"] if kind == "privileged" else [],
                "validation_configs": ["config/spike/rv64/test_config.yaml"]}
    contract_path = write(tmp_path, "out/asset_contract.yaml", yaml.safe_dump(contract))
    return SimpleNamespace(workspace=tmp_path, root=root, inputs=inputs, kind=kind, contract=contract, path=contract_path)


def check_assets(assets, phase="assets"):
    """Check the live native fixture using the public shared validator."""
    return validate_native_assets(assets.root, assets.inputs, "Example", assets.kind, assets.path, phase)


def test_standalone_privileged_rows_are_compared_with_the_exact_import(assets):
    """Only untouched legacy rows can omit authoring fields, never a new copy or a renamed scenario."""
    if assets.kind != 'privileged':
        return
    path = 'testplans/priv/Example.yaml'
    plan = yaml.safe_load((assets.root / path).read_bytes())
    row = plan['coverpoints'][0]
    old = {'name': 'Old scenario', 'goal': 'Read register'}
    plan['coverpoints'] = [old, {'name': 'cp_old', 'description': 'No check yet'}]
    write(assets.root, path, yaml.safe_dump(plan))
    write(assets.inputs, 'original.yaml', yaml.safe_dump(plan))
    receipt = json.loads((assets.inputs / 'receipt.json').read_bytes())
    receipt['source_plans'] = {path: 'original.yaml'}
    write(assets.inputs, 'receipt.json', json.dumps(receipt))
    assets.contract['source_request_map'] = {f'{path}#Old scenario': [f'{path}#cp_rd']}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    baseline = shutil.copytree(assets.root, assets.workspace / 'original')

    def check(rows):
        write(assets.root, path, yaml.safe_dump({'suite': 'Example', 'coverpoints': rows}))
        return validate_native_assets(assets.root, assets.inputs, 'Example', assets.kind, assets.path, 'assets', baseline=baseline)

    legacy = plan['coverpoints'][1]
    assert check([old, legacy])['requests'] == 2
    with pytest.raises(ValueError, match='real coverage identifiers'):
        check_assets(assets)
    assert check([row, legacy])['requests'] == 2
    with pytest.raises(ValueError, match='never discard a request'):
        check([legacy])
    with pytest.raises(ValueError, match='explanatory goal'):
        check([row, legacy, dict(legacy)])
    with pytest.raises(ValueError, match='explanatory check'):
        check([row, {**row, 'name': 'cp_old', 'check': ''}])
    with pytest.raises(ValueError, match='captured normative rules'):
        check([{**row, 'rules': []}, legacy])
    with pytest.raises(ValueError, match='missing coverage definition for cp_new'):
        check([row, legacy, {**row, 'name': 'cp_new'}])


def test_standalone_preserves_mapping_and_parameter_dependencies(assets):
    """Reject changed placeholders and broken links even when their consumers are untouched."""
    if assets.kind != 'privileged':
        return
    mapping = 'coverpoints/norm/Example.yaml'
    parameter = 'coverpoints/param/Example.yaml'
    assets.contract['parameters'] = {'status': 'required', 'names': ['FLAG'], 'rationale': 'Controls register access'}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    rules = [{'name': name, 'text': name} for name in ('test_rule', 'legacy')]
    write(assets.inputs, 'norm-rules.json', json.dumps({'normative_rules': rules}))
    primary = {'name': 'test_rule', 'coverpoint': ['cp_rd']}
    placeholder = {'name': 'legacy', 'coverpoint': ['']}
    write(assets.root, mapping, yaml.safe_dump({'normative_rule_definitions': [primary, placeholder]}))
    entry = {'name': 'FLAG', 'coverpoint': ['Untested'], 'effect': ['Value selection']}
    write(assets.root, parameter, yaml.safe_dump({'parameter_definitions': [entry]}))
    baseline = shutil.copytree(assets.root, assets.workspace / 'original')

    def check(definitions, flag=entry):
        write(assets.root, mapping, yaml.safe_dump({'normative_rule_definitions': definitions}))
        write(assets.root, parameter, yaml.safe_dump({'parameter_definitions': [flag]}))
        return validate_native_assets(assets.root, assets.inputs, 'Example', assets.kind, assets.path, 'assets', baseline=baseline)

    assert check([primary, placeholder])['requests'] == 1
    with pytest.raises(ValueError, match='coverage targets'):
        check_assets(assets)
    with pytest.raises(ValueError, match='absent from mapping'):
        check([placeholder])
    with pytest.raises(ValueError, match='coverage targets'):
        check([primary, {**placeholder, 'coverpoint': [' ']}])
    with pytest.raises(ValueError, match='parameter target absent'):
        check([primary, placeholder], {**entry, 'effect': ['Changed']})
    with pytest.raises(ValueError, match='missing mapped coverage target'):
        check([primary, {**placeholder, 'coverpoint': ['Example_cg/cp_other']}])
    write(assets.root, 'coverpoints/priv/Example_coverage.svh', 'covergroup Example_cg;\nendgroup\n')
    with pytest.raises(ValueError, match='missing mapped coverage target'):
        check([primary, placeholder])


def test_ctpgen_maps_rules_from_the_selected_group_not_the_plan_row(assets):
    """A schema without rules must derive them from native paths, not similarly named sibling points."""
    if assets.kind != 'privileged':
        return
    write(assets.root, 'generators/ctp/src/ctpgen/cli.py', '')
    path = 'testplans/priv/Example.yaml'
    plan = yaml.safe_load((assets.root / path).read_bytes())
    del plan['coverpoints'][0]['rules']
    write(assets.root, path, yaml.safe_dump(plan))
    mapping = 'coverpoints/norm/Example.yaml'
    write(assets.root, mapping, 'normative_rule_definitions: [{name: test_rule, coverpoint: [Example_cg/cp_rd]}]\n')
    assert check_assets(assets, 'plan')['requests'] == 1
    assert check_assets(assets)['requests'] == 1
    child = 'testplans/priv/Example_S.yaml'
    write(assets.root, child, yaml.safe_dump({**plan, 'suite': 'Example_S'}))
    receipt = json.loads((assets.inputs / 'receipt.json').read_bytes())
    receipt['native_plans'].append(child)
    write(assets.inputs, 'receipt.json', json.dumps(receipt))
    with pytest.raises(ValueError, match='Example_S.yaml: cp_rd must reference'):
        check_assets(assets, 'plan')
    write(assets.root, mapping, 'normative_rule_definitions: [{name: test_rule, coverpoint: [Example_cg/cp_rd, Example_S_cg/cp_rd]}]\n')
    assert check_assets(assets, 'plan')['requests'] == 2


def test_table_assets_require_valid_native_selection_header(assets):
    """Reject nonempty assembly that cannot satisfy the native test metadata contract."""
    if assets.kind != "unprivileged":
        return
    path = assets.root / "tests/rv64i/Example/Example-add-00.S"
    path.write_text(path.read_text().replace("# MARCH: rv64i\n", ""))
    with pytest.raises(ValueError, match="test_config_march"):
        check_assets(assets)


def test_native_asset_completeness_and_derived_views(assets):
    """Both formats produce required source sets; only privileged rows derive the internal CSV."""
    result = validate_native_assets(assets.root, assets.inputs, "Example", assets.kind, assets.path, "assets",
                                    assets.workspace / "out/plan.csv", assets.workspace / "out/plan.md")
    assert result["requests"] == 1
    assert "docs/ctp/src/example.adoc" in result["required_sources"]
    assert (assets.workspace / "out/plan.md").read_text().startswith("\n# Example Native Test Plan\n")
    assert (assets.workspace / "out/plan.csv").exists() == (assets.kind == "privileged")
    if assets.kind == "privileged":
        findings = []
        derived = parse_canonical_sheet(assets.workspace / "out/plan.csv", findings)
        assert not findings
        assert derived["rules"] == {"test_rule"}


@pytest.mark.parametrize("mutation", ["missing_norm", "unknown_rule", "missing_ctp", "missing_coverage", "bad_kind", "dropped_source"])
def test_native_incomplete_assets_are_rejected(assets, mutation):
    """Missing or inconsistent asset classes must not be accepted as contribution-complete."""
    result = check_assets(assets)
    if mutation == "missing_norm":
        (assets.root / "coverpoints/norm/Example.yaml").unlink()
    elif mutation == "unknown_rule":
        write(assets.root, "coverpoints/norm/Example.yaml", "normative_rule_definitions: [{name: invented, coverpoint: [cp_rd]}]\n")
    elif mutation == "missing_ctp":
        write(assets.root, "docs/ctp/src/example.adoc", "include::{testplansdir}/Example.adoc[]\n")
    elif mutation == "missing_coverage":
        suffix = "priv" if assets.kind == "privileged" else "unpriv"
        (assets.root / f"coverpoints/{suffix}/Example_coverage.svh").unlink()
    elif mutation == "bad_kind":
        assets.contract["kind"] = "invalid"
        assets.path.write_text(yaml.safe_dump(assets.contract))
    else:
        native_path = result["native_plans"][0]
        original = (assets.root / native_path).read_text()
        receipt = json.loads((assets.inputs / "receipt.json").read_text())
        snapshot = "plans/" + native_path
        receipt["source_plans"][native_path] = snapshot
        write(assets.inputs, "receipt.json", json.dumps(receipt))
        if assets.kind == "privileged":
            write(assets.inputs, snapshot, original.replace("cp_rd", "cp_deleted"))
        else:
            write(assets.inputs, snapshot, original.replace("add,", "sub,"))
    with pytest.raises((ValueError, OSError)):
        check_assets(assets)


@pytest.mark.parametrize("malformed", [False, True])
def test_parameter_mapping_is_conditional_and_native(assets, malformed):
    """No-parameter suites pass without a file; required parameters need native names and effects."""
    assets.contract["parameters"] = {"status": "required", "names": ["MXLEN"], "rationale": "Select supported XLEN"}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    entries = {"parameter_definitions": [{"name": "MXLEN", "coverpoint": ["all tests"], "effect": ["Select matching XLEN tests"]}]}
    if malformed:
        entries["parameter_definitions"][0]["name"] = ["invalid"]
    write(assets.root, "coverpoints/param/Example.yaml", yaml.safe_dump(entries))
    if malformed:
        with pytest.raises(ValueError):
            check_assets(assets)
    else:
        assert "coverpoints/param/Example.yaml" in check_assets(assets)["required_sources"]


@pytest.mark.parametrize("content", ["Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,,x\n",
                                    "Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,x,variant\n"])
def test_instruction_plan_cannot_drop_original_dimensions(tmp_path, content):
    """Preserve each source instruction's XLEN and selected coverpoint variant, not just its name."""
    inputs = tmp_path / "inputs"
    write(inputs, "receipt.json", json.dumps({"native_plans": ["testplans/Example.csv"],
                                             "source_plans": {"testplans/Example.csv": "plans/testplans/Example.csv"}}))
    write(inputs, "plans/testplans/Example.csv", "Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,x,x\n")
    write(tmp_path, "testplans/Example.csv", content)
    with pytest.raises(ValueError, match="preserve"):
        validate_native_assets(tmp_path, inputs, "Example", "unprivileged", tmp_path / "contract.yaml", "plan")


@pytest.mark.parametrize("content", ["Instruction,Type,RV32,RV64,cp_rd\nadd,R,,,x\n",
                                    "Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,x,\n",
                                    "Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,x,x,extra\n"])
def test_malformed_instruction_matrices_fail(tmp_path, content):
    """Native CSV parsing rejects zero-XLEN, zero-coverpoint, and over-wide rows."""
    path = write(tmp_path, "Example.csv", content)
    with pytest.raises(ValueError):
        plan_records(path, "unprivileged", "Example")


def test_contribution_policy_obeys_upstream_git_rules(assets):
    """Tracked and unignored assembly is allowed, ignored privileged intermediates are not."""
    for name in ("tests/rv64/Example/test.S", "tests/priv/Example/test.S", "tests/priv/PMP/test.S"):
        write(assets.root, name, ".text\n")
    assert contribution_path_allowed(assets.root, "tests/rv64/Example/test.S")
    assert contribution_path_allowed(assets.root, "tests/priv/PMP/test.S")
    assert not contribution_path_allowed(assets.root, "tests/priv/Example/test.S")
    write(assets.root, "work/test.elf", "not a contribution")
    assert not contribution_path_allowed(assets.root, "work/test.elf")


def test_frozen_tracked_source_can_be_validated_as_a_deletion(assets):
    """A deleted path remains eligible only when its frozen baseline exists."""
    name = "tests/rv64/Example/deleted.S"
    path = write(assets.root, name, ".text\n")
    subprocess.run(["git", "-C", str(assets.root), "add", name], check=True)
    path.unlink()
    assert not contribution_path_allowed(assets.root, name)
    assert contribution_path_allowed(assets.root, name, allow_missing=True)


@pytest.fixture
def runner(assets, monkeypatch):
    """Run real local clone/apply isolation with controlled native command outcomes."""
    result = check_assets(assets)
    head = subprocess.check_output(["git", "-C", str(assets.root), "rev-parse", "HEAD"], text=True).strip()
    manifest = {"baseline": {"git_head": head}, "contribution_set": ["riscv-arch-test/" + name for name in result["required_sources"]]}
    manifest_path = write(assets.workspace, "out/manifest.yaml", yaml.safe_dump(manifest))
    write(assets.workspace, "out/environment/receipt.json", '{"tools": {}}\n')
    captured = {"suite": "Example", "kind": assets.kind, "act4": {"path": str(assets.root), "head": head},
                "limitations": ["Published rule text and pinned manual are separate snapshots; compare semantics before implementation."]}
    monkeypatch.setattr(validation, "read_generation_inputs", lambda directory, get_value: captured)
    monkeypatch.setattr(validation, "prepared_environment", lambda directory, get_value: dict(os.environ))
    state = {}
    manager = SimpleNamespace(get_data=state.get, set_data=state.__setitem__)
    checker = validation.ACT4NativeValidationChecker("Example", assets.kind, "out/inputs", "out/asset_contract.yaml",
                                                     "out/manifest.yaml", "out/native", "out/environment")
    checker.set_workspace(str(assets.workspace)).set_stage_manager(manager)
    controls = {"failure": "", "unavailable": "", "zero_elf": False, "mutate": "", "calls": []}

    def execute(argv, cwd, log, timeout, track, env):
        """Record actual orchestration while simulating external compiler/model results."""
        controls["calls"].append((argv, cwd))
        assert cwd != assets.root
        assert cwd.is_relative_to(env["MISE_TRUSTED_CONFIG_PATHS"])
        assert env["MISE_TRUSTED_CONFIG_PATHS"] != str(assets.root)
        name = log.stem
        log.write_text("[]\n" if name == "udb_parameters" else "native consumer output\n")
        if name == "ctp_testplans":
            for plan in result["native_plans"]:
                table = Path(plan).with_suffix(".adoc").as_posix()
                write(cwd, f"docs/ctp/build/generated/{table}", "Plan table\n")
        if name == "ctp_suite_tables":
            norm = "Rule table\n"
            if assets.contract["parameters"]["status"] == "required":
                norm += "include::../param/Example_parameters.adoc[]\n"
            write(cwd, "docs/ctp/build/generated/norm/Example_norm_rules.adoc", norm)
        if name == "ctp_suite_parameters":
            write(cwd, "docs/ctp/build/generated/param/Example_parameters.adoc", "Parameter table\n")
        if name == "ctp_suite_render":
            write(cwd, "docs/ctp/build/act4-suite-tables.html", "<!DOCTYPE html>rendered")
            write(cwd, "docs/ctp/build/act4-suite-tables.pdf", "%PDF-1.7 rendered")
        if name == "build_0" and not controls["zero_elf"]:
            write(cwd, "work_native/rv64/elfs/test.elf", "ELF fixture")
        if controls["mutate"] and name == "source_hooks":
            write(cwd, controls["mutate"], "hook-modified fixture\n")
        status = "failed" if name == controls["failure"] else "unavailable" if name == controls["unavailable"] else "passed"
        return {"status": status, "argv": argv}

    monkeypatch.setattr(validation, "execute", execute)
    return SimpleNamespace(assets=assets, checker=checker, controls=controls, state=state, manifest=manifest,
                           manifest_path=manifest_path, receipt=assets.workspace / "out/native/receipt.json")


def test_native_execution_receipt_and_final_report(runner):
    """Completion requires tool-created current evidence and the final summary must agree with it."""
    assert not runner.checker.do_check()[0]
    passed, report = runner.checker.do_check(action="validate")
    assert passed, report
    assert report["validation_complete"]
    assert runner.checker.do_check(is_complete=True)[0]
    receipt = json.loads(runner.receipt.read_text())
    summary = {"asset_completeness": "complete", "validation_complete": True, "limitations": [],
               "source_limitations": receipt["source_limitations"],
               "submission_requirements": receipt["submission_requirements"]}
    final = write(runner.assets.workspace, "out/final.md", "\n# Result\n\n```yaml\n" + yaml.safe_dump({"generation_result": summary}) + "```\n")
    runner.checker.final_report = "out/final.md"
    assert runner.checker.do_check()[0]
    final.write_text(final.read_text().replace("validation_complete: true", "validation_complete: false"))
    assert not runner.checker.do_check()[0]


@pytest.mark.parametrize('invalid', ['', 'mixed', 'duplicate', 'missing_table'])
def test_isolated_ctpgen_and_python_udb_consumers(runner, monkeypatch, invalid):
    """Use the checked-out CTP CLI and parameter list, including all selected tables and coverage includes."""
    assets = runner.assets
    write(assets.root, 'generators/ctp/src/ctpgen/cli.py', '')
    write(assets.root, 'generators/ctp/src/ctpgen/norm.py', 'table = "_parameters.adoc"\n')
    if assets.kind == 'privileged':
        write(assets.root, 'coverpoints/general/shared.svh', 'common: coverpoint ins.rd;\n')
        write(assets.root, 'coverpoints/priv/Example_coverage.svh', 'covergroup Example_cg;\n`include "general/shared.svh"\ncp_rd: coverpoint ins.rd;\nendgroup\n')
    commit(assets.root)
    head = validation.git_text(assets.root, 'rev-parse', 'HEAD')
    validation.read_generation_inputs(None, None)['act4']['head'] = head
    runner.manifest['baseline']['git_head'] = head
    assets.contract['parameters'] = {'status': 'required', 'names': ['MXLEN'], 'rationale': 'Select XLEN'}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    mapping = 'coverpoints/param/Example.yaml'
    write(assets.root, mapping, "parameter_definitions: [{name: MXLEN, coverpoint: ['all tests'], effect: ['Width']}]")
    runner.manifest['contribution_set'].append('riscv-arch-test/' + mapping)
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    simulated = validation.execute

    def execute(argv, cwd, log, timeout, track, env, **kwargs):
        if log.stem == 'udb_parameters':
            assert argv == ['mise', 'exec', '--', 'uv', 'run', 'udb', 'list', 'parameters', '-f', 'json']
            output = {'mixed': ['MXLEN', {'name': 'WIDTH'}], 'duplicate': ['MXLEN', 'MXLEN']}.get(invalid, ['MXLEN'])
            log.write_text(json.dumps(output))
            kwargs['stderr_log'].write_bytes(b'')
            return {'status': 'passed'}
        assert log.stem not in {'ctp_testplans', 'ctp_suite_parameters'}
        if log.stem == 'ctp_suite_tables':
            assert argv[5:7] == ['ctpgen', 'docs']
            view = Path(argv[argv.index('--root') + 1])
            if assets.kind == 'privileged':
                assert (view / 'coverpoints/general/shared.svh').exists()
            simulated(argv, cwd, log.with_name('ctp_testplans.log'), timeout, track, env)
            if invalid != 'missing_table':
                simulated(argv, cwd, log.with_name('ctp_suite_parameters.log'), timeout, track, env)
        if log.stem == 'ctp_suite_render':
            assert '--old-file=build/generated/.stamp' in argv
        return simulated(argv, cwd, log, timeout, track, env)

    monkeypatch.setattr(validation, 'execute', execute)
    ok, result = runner.checker.do_check(action='validate')
    assert ok == (not invalid), result
    if invalid:
        assert ('ctp_suite_tables' if invalid == 'missing_table' else 'udb_parameters') in result['error']


@pytest.mark.parametrize("stdout,code,success", [('[{"name":"MXLEN"}]', 0, True), ('not JSON', 0, False),
                                                ('[{"name":"OTHER"}]', 0, False), ('{}', 0, False),
                                                ('[{"name":"MXLEN"}]', 1, False)])
def test_native_udb_stdout_and_failure_receipts(runner, monkeypatch, stdout, code, success):
    """Keep diagnostics out of JSON and publish an attributable current receipt even on malformed output."""
    assets = runner.assets
    assets.contract['parameters'] = {'status': 'required', 'names': ['MXLEN'], 'rationale': 'Select supported XLEN'}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    mapping = 'coverpoints/param/Example.yaml'
    write(assets.root, mapping, "parameter_definitions: [{name: MXLEN, coverpoint: ['all tests'], effect: ['Width']}]\n")
    runner.manifest['contribution_set'].append('riscv-arch-test/' + mapping)
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    simulated = validation.execute

    def execute(argv, cwd, log, timeout, track, env, **kwargs):
        """Exercise real subprocess redirection while keeping unrelated consumers offline."""
        if log.stem == 'udb_parameters':
            script = f'import sys; print("info", file=sys.stderr); print({stdout!r}); sys.exit({code})'
            return execute_command([sys.executable, '-c', script], cwd, log, timeout, env=env, **kwargs)
        return simulated(argv, cwd, log, timeout, track, env)

    monkeypatch.setattr(validation, 'execute', execute)
    passed, report = runner.checker.do_check(action='validate')
    assert passed is success, report
    receipt = json.loads(runner.receipt.read_bytes())
    record = next(item for item in receipt['results'] if item['name'] == 'udb_parameters')
    assert receipt['validation_complete'] is success
    assert (runner.receipt.parent / record['log']).read_text().strip() == stdout
    stderr = runner.receipt.parent / record['stderr_log']
    assert stderr.read_text().strip() == 'info'
    if not success:
        assert not receipt['preflight_passed'] and not any(item['name'].startswith(('ctp_', 'build_', 'run_', 'coverage_')) for item in receipt['results'])
        assert report['observed'][0]['log'] == record['log']
        assert report['artifact'].endswith(record['stderr_log'] if code else record['log'])
    stderr.write_text('tampered')
    passed, diagnosis = runner.checker.do_check(is_complete=True)
    assert not passed and 'stderr' in diagnosis['error']


def test_aborted_native_attempt_withdraws_previous_receipt(runner, monkeypatch):
    """A new run cannot leave an old passing receipt next to overwritten or incomplete logs."""
    assert runner.checker.do_check(action="validate")[0]

    def unavailable(*args, **kwargs):
        """Interrupt the isolated checkout before any consumer can publish a new result."""
        raise OSError("test checkout interrupted")

    monkeypatch.setattr(validation, "clone_local", unavailable)
    passed, diagnostic = runner.checker.do_check(action="validate")
    assert not passed and "checkout interrupted" in diagnostic["error"]
    partial = json.loads(runner.receipt.read_bytes())
    assert not partial["validation_complete"] and partial["results"][0]["status"] == "incomplete"
    assert not runner.checker.do_check(is_complete=True)[0]


def test_repeated_isolation_permission_failure_has_stable_identity(runner, monkeypatch):
    """Random checkout names must not reset the stalled-round budget."""
    attempts = iter(['act4-native-111', 'act4-native-222'])

    def denied(*args, **kwargs):
        """Simulate an inaccessible native asset in successive isolated checkouts."""
        raise PermissionError(13, 'Permission denied', f'/tmp/{next(attempts)}/checkout/plan.yaml')

    monkeypatch.setattr(validation, 'replace_snapshot_file', denied)
    results = [runner.checker.do_check(action='validate') for _ in range(2)]
    assert all(not passed and failure['progress_requires_check'] for passed, failure in results)
    assert results[0][1]['location'] == results[1][1]['location'] == 'checkout/plan.yaml'
    assert results[0][1]['failure_key'] == results[1][1]['failure_key']


def test_validator_change_requires_new_native_receipt(runner, monkeypatch):
    """A receipt created under a different validator implementation cannot be reused."""
    assert runner.checker.do_check(action='validate')[0]
    calls = len(runner.controls['calls'])
    monkeypatch.setattr(validation, 'validation_implementations', lambda *args: {'validator': 'changed'})
    passed, error = runner.checker.do_check(is_complete=True)
    assert not passed and 'validate' in error['error'] and len(runner.controls['calls']) == calls


def test_cached_native_evidence_requires_current_schema(runner):
    """A registered digest cannot substitute for a receipt with the current evidence contract."""
    assert runner.checker.do_check(action="validate")[0]
    data = json.loads(runner.receipt.read_bytes())
    data.pop("schema_version")
    runner.receipt.write_text(json.dumps(data))
    runner.state[f"act4_native_validation:{runner.receipt.parent}"] = validation.sha256(runner.receipt)
    passed, report = runner.checker.do_check(is_complete=True)
    assert not passed and 'action' in report['error'] and 'validate' in report['error']


@pytest.mark.parametrize('case', ['partial', 'no_database', 'no_bins', 'failed_reader', 'unavailable', 'failed_preflight'])
def test_sail_coverage_independent_targets_and_bound_readback(runner, monkeypatch, case):
    """Preserve compile diagnostics, reject vacuous evidence, and allow partial hits or a tool limitation."""
    assets = runner.assets
    configs = [f'config/sail/rv{xlen}/test_config.yaml' for xlen in (64, 32)]
    for config in configs:
        write(assets.root, config, 'name: test\n')
        write(assets.root, str(Path(config).parent / 'run_cmd.txt'), 'sail_riscv_sim\n')
    commit(assets.root)
    head = validation.git_text(assets.root, 'rev-parse', 'HEAD')
    validation.read_generation_inputs(None, None)['act4']['head'] = head
    runner.manifest['baseline']['git_head'] = head
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    contract = yaml.safe_load(assets.path.read_bytes())
    contract['validation_configs'] = configs
    assets.path.write_text(yaml.safe_dump(contract))
    tools = {} if case == 'unavailable' else {name: {'status': 'ready'} for name in ('verilator', 'verilator_coverage')}
    write(assets.workspace, 'out/environment/receipt.json', json.dumps({'tools': tools}))
    if case == 'failed_preflight':
        runner.controls['failure'] = 'ctp_suite_render'
        passed, diagnosis = runner.checker.do_check(action='validate')
        assert not passed and diagnosis['failure_key'] == 'ctp_suite_render:failed'
        assert not any(argv[:2] in (['make', 'elfs'], ['make', 'coverage']) or 'run_tests.py' in argv for argv, cwd in runner.controls['calls'])
        return
    simulated = validation.execute

    def execute(argv, cwd, log, timeout, track, env):
        """Mimic a fatal compiler warning on RV64 and independently observable RV32 readback."""
        result = simulated(argv, cwd, log, timeout, track, env)
        if log.stem == 'build_1':
            write(cwd, 'work_native/rv32/elfs/test.elf', 'elf')
        if argv[:2] == ['make', 'coverage']:
            index = int(log.stem.split('_')[-1])
            assert f'CONFIG_FILES={configs[index]}' in argv and 'COVERAGE_SIMULATOR=verilator' in argv
            group = f'work_native_cov_{index}/{Path(configs[index]).parent.name}/coverage/priv/Example'
            if index == 0:
                write(cwd, group + '/dat_work/verilator.log', '%Warning-WIDTHEXPAND: example.svh:42')
                result['status'] = 'failed'
            elif case == 'no_database':
                write(cwd, group + '/dat_work/obj_dir/Vtestbench__verFiles.dat', 'metadata')
            else:
                write(cwd, group + '/Example.dat', 'database')
        if argv[0] == 'verilator_coverage':
            log.write_text(' pkg::Example_cg : 50.0% ( 2/ 4)\n pkg::Example_cg.cp_rd : 50.0% (2/4)' if case != 'no_bins' else 'no covergroups')
            if case == 'failed_reader':
                result['status'] = 'failed'
        return result

    monkeypatch.setattr(validation, 'execute', execute)
    passed, diagnosis = runner.checker.do_check(action='validate')
    assert passed == (case == 'unavailable'), diagnosis
    records = {item['config']: item for item in json.loads(runner.receipt.read_bytes())['results'] if 'config' in item}
    if case == 'unavailable':
        assert all(item['status'] == 'coverage_unavailable' for item in records.values())
        return
    assert diagnosis['artifact'].endswith('coverage_0-verilator-0.log')
    record = records[configs[1]]
    assert record['status'] == ('passed' if case == 'partial' else 'failed')
    if case == 'partial':
        database, = record['groups_by_database']
        assert record['groups_by_database'][database] == {'pkg::Example_cg': {'hit': 2, 'total': 4}}
        (runner.receipt.parent / database).write_bytes(b'changed')
        assert 'evidence changed' in runner.checker.do_check(is_complete=True)[1]['error']


@pytest.mark.parametrize("case", ["unrelated_mapping", "changed_chapter", "suite_error", "missing_plan",
                                  "tables_failed", "render_failed", "no_pdf"])
def test_native_ctp_validation_checks_only_selected_suite(runner, monkeypatch, case):
    """Unrelated CTP mappings do not block the selected suite's native tables and render."""
    assets = runner.assets
    chapter = "docs/ctp/src/example.adoc"
    family = "priv/" if assets.kind == "privileged" else ""
    write(assets.root, chapter, f"include::{{testplansdir}}/{family}Example.adoc[]\ninclude::norm/Example_norm_rules.adoc[]\n")
    unrelated = ['coverpoints/norm/Other.yaml', 'coverpoints/param/Other.yaml',
                 'testplans/priv/Other.yaml', 'testplans/Other.csv']
    for path in unrelated:
        write(assets.root, path, 'invalid: [\n')
    subprocess.run(['git', '-C', str(assets.root), 'add', '--', chapter, *unrelated], check=True)
    subprocess.run(['git', '-C', str(assets.root), '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org',
                    '-c', 'commit.gpgsign=false', 'commit', '-qm', 'CTP baseline'], check=True)
    head = validation.git_text(assets.root, 'rev-parse', 'HEAD')
    validation.read_generation_inputs(None, None)['act4']['head'] = head
    runner.manifest['baseline']['git_head'] = head
    if case != 'changed_chapter':
        runner.manifest['contribution_set'].remove('riscv-arch-test/' + chapter)
    else:
        with (assets.root / chapter).open('a') as stream:
            stream.write('\nChanged CTP content\n')
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    simulated = validation.execute

    def execute(argv, cwd, log, timeout, track, env):
        """Simulate native tool outcomes but use the real fresh candidate and pinned baseline checkouts."""
        result = simulated(argv, cwd, log, timeout, track, env)
        name = log.stem
        if name == 'ctp_testplans':
            if assets.kind == 'privileged':
                assert {path.name for path in Path(argv[argv.index('--plans') + 1]).iterdir()} == {'Example.yaml'}
            else:
                assert [Path(arg).name for arg in argv if arg.endswith('.csv')] == ['Example.csv']
            if case == 'missing_plan':
                (cwd / f'docs/ctp/build/generated/testplans/{family}Example.adoc').unlink()
        if name == 'ctp_suite_tables':
            view = Path(argv[argv.index('--yaml') + 1]).parents[1]
            assert sorted(path.name for path in (view / 'coverpoints/norm').glob('*.yaml')) == ['Example.yaml']
            assert all(not (view / path).exists() for path in unrelated)
            if case == 'tables_failed':
                (cwd / 'docs/ctp/build/generated/norm/Example_norm_rules.adoc').unlink()
            if case == 'suite_error':
                result['status'] = 'failed'
        if name == 'ctp_suite_render':
            if case == 'no_pdf':
                (cwd / 'docs/ctp/build/act4-suite-tables.pdf').unlink()
            if case == 'render_failed':
                result['status'] = 'failed'
        return result

    monkeypatch.setattr(validation, 'execute', execute)
    passed, report = runner.checker.do_check(action='validate')
    assert passed == (case in {'unrelated_mapping', 'changed_chapter'}), report
    receipt = json.loads(runner.receipt.read_bytes())
    assert receipt['validation_complete'] == passed
    records = {item['name']: item for item in receipt['results']}
    if passed:
        assert not {'ctp', 'ctp_baseline', 'ctp_scope'} & records.keys()
        assert 'ctp_suite_parameters' not in records
        assert records['ctp_testplans']['status'] == records['ctp_suite_tables']['status'] == 'passed'
        assert set(records['ctp_suite_render']['outputs']) == {'act4-suite-tables.pdf', 'act4-suite-tables.html'}
        assert runner.checker.do_check(is_complete=True)[0]
        summary = {key: receipt[key] for key in ('asset_completeness', 'validation_complete', 'source_limitations', 'submission_requirements')}
        summary['limitations'] = []
        final = write(assets.workspace, 'out/final.md', '```yaml\n' + yaml.safe_dump({'generation_result': summary}) + '```\n')
        runner.checker.final_report = 'out/final.md'
        assert runner.checker.do_check()[0]
        summary['limitations'] = ['ctp']
        final.write_text('```yaml\n' + yaml.safe_dump({'generation_result': summary}) + '```\n')
        assert not runner.checker.do_check()[0]
        runner.checker.final_report = None
        (runner.receipt.parent / 'act4-suite-tables.pdf').write_text('modified')
        assert 'Native evidence changed' in runner.checker.do_check(is_complete=True)[1]['error']
    else:
        assert not records.get('ctp_baseline')
        assert not receipt['preflight_passed'] and not any(name.startswith(('build_', 'run_', 'coverage_')) for name in records)
        if case == 'render_failed':
            assert report['artifact'].endswith('ctp_suite_render.log') and report['failure_key'] == 'ctp_suite_render:failed'
        if case == 'suite_error':
            assert report['failure_key'] == 'ctp_suite_tables:failed'
        if case == 'missing_plan':
            assert report['failure_key'] == 'ctp_testplans:failed'
        assert not runner.checker.do_check(is_complete=True)[0]


def test_ctp_dependencies_exclude_other_chapters(assets):
    """Bind only an include chain from the book to each selected chapter."""
    directory = assets.root / 'docs/ctp/src'
    write(directory, 'ctp.adoc', 'include::other.adoc[]\ninclude::family.adoc[]\n')
    write(directory, 'other.adoc', 'include::missing.adoc[]\n')
    write(directory, 'family.adoc', 'include::example.adoc[]\n')
    assert check_assets(assets)['ctp_dependencies'] == [f'docs/ctp/src/{name}.adoc' for name in ('ctp', 'example', 'family')]


@pytest.mark.parametrize('assets', ['privileged'], indirect=True)
def test_ctp_validates_selected_child_mapping(assets):
    """A broken sibling outside the plan set is irrelevant; a selected child's mapping must reach the native consumer."""
    child = 'testplans/priv/Example_H.yaml'
    write(assets.root, child, 'suite: Example_H\ncoverpoints: []\n')
    for name in ('Example_H', 'Example_H_other'):
        write(assets.root, f'coverpoints/norm/{name}.yaml', 'invalid: [\n')
    selected = check_assets(assets)
    selected['native_plans'].append(child)

    def run(name, argv, checkout):
        if name == 'ctp_testplans':
            for plan in selected['native_plans']:
                write(checkout, f'docs/ctp/build/generated/{Path(plan).with_suffix(".adoc")}', 'Plan table')
            return {'name': name, 'status': 'passed'}
        assert name == 'ctp_suite_tables'
        norm_dir = Path(argv[argv.index('--yaml') + 1])
        assert {path.stem for path in norm_dir.glob('*.yaml')} == {'Example', 'Example_H'}
        return {'name': name, 'status': 'failed'}

    results = []
    validation.validate_ctp_scope(assets.root, 'Example', assets.kind, selected, assets.contract['ctp_sources'],
                                  assets.inputs / 'published-norm-rules.json', assets.workspace, run, results)
    assert results[-1]['status'] == 'failed' and results[-1]['norm_mappings'] == ['Example', 'Example_H']


@pytest.mark.parametrize('failure', [None, 'source_hooks', 'asset_preflight', 'coverage', 'unselected_config', 'inherited_plan'])
def test_each_pr_uses_a_fresh_import_and_separate_native_evidence(runner, monkeypatch, failure):
    """Validate every PR, distinguishing a failing consumer from a coverage advisory."""
    root, workspace = runner.assets.root, runner.assets.workspace
    baseline = workspace / 'selected-inputs'
    if failure == 'coverage':
        config = 'config/sail/rv64/test_config.yaml'
        write(root, config, 'name: rv64\n')
        write(root, 'config/sail/rv64/run_cmd.txt', 'sail_riscv_sim\n')
        contract = yaml.safe_load(runner.assets.path.read_bytes())
        contract['validation_configs'] = [config]
        runner.assets.path.write_text(yaml.safe_dump(contract))
        tools = {name: {'status': 'ready'} for name in ('verilator', 'verilator_coverage')}
        write(workspace, 'out/environment/receipt.json', json.dumps({'tools': tools}))
    shutil.copytree(root, baseline)
    paths = ['docs/ctp/src/example.adoc', 'coverpoints/norm/Example.yaml']
    if failure == 'inherited_plan':
        if runner.assets.kind == 'privileged':
            paths[1] = 'testplans/priv/Example.yaml'
            original = yaml.safe_load((baseline / paths[1]).read_bytes())
            del original['coverpoints'][0]['check']
            write(baseline, paths[1], yaml.safe_dump(original))
        commit(baseline)
        head = validation.git_text(baseline, 'rev-parse', 'HEAD')
        runner.manifest['baseline']['git_head'] = head
        runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
        validation.read_generation_inputs(None, None)['act4']['head'] = head
    if failure == 'asset_preflight':
        write(baseline, paths[1], 'normative_rule_definitions: []\n')
    imported = {'repositories': {'act4': {'baseline': 'selected-inputs', 'baseline_state': validation.source_state(baseline)}}}
    monkeypatch.setattr(validation, 'run_settings', lambda cfg: {'suite': 'Example', 'output': 'out'})
    monkeypatch.setattr(validation, 'import_receipt', lambda *args: imported)
    base = workspace / 'out/intermediate/Example'
    patch, changes, entries = [], [], []
    for index, name in enumerate(paths, 1):
        before = (baseline / name).read_text()
        after = (root / name).read_text() + '\n'
        write(root, name, after)
        patch.extend([f'diff --git a/{name} b/{name}\n', *difflib.unified_diff(
            before.splitlines(keepends=True), after.splitlines(keepends=True), f'a/{name}', f'b/{name}')])
        change = {'paths': [name], 'issues': [f'I{index}']}
        changes.append(change)
        entries.append({**change, 'title': f'Example: Update {name}',
            'review_focus': {'path': name, 'check': 'Does the new entry match the source?',
                             'dut': 'Verify the selected register width on the target.'}, 'body': {
            'problem': f'Missing entry in {name}.', 'cause': f'{name}:1 lacks the record.',
            'changes': ['Select the input.', 'Add a record.', 'Verify the output.'], 'impact': 'Example only.',
            'reproduce': 'make tests', 'conflicts': 'Open PRs not checked.'}})
    reviewed = {'audit_snapshot': 'audit', 'changed_paths': paths, 'findings': [], 'source_changes': changes,
                'coverage_closure': unmeasured_closure(),
                'patch_sha256': hashlib.sha256(''.join(patch).encode()).hexdigest()}
    if failure in {'coverage', 'unselected_config'}:
        coverage = 'Example_cg : 100% (1/1)\nExample_cg.cp : 100% (1/1)\nExample_cg.cp.a : 100% (1/1)\n'
        artifact = write(base, 'review/Example_report.txt', coverage)
        reference = {'path': artifact.name, 'sha256': validation.sha256(artifact)}
        reviewed['coverage_closure'].update(status='closed', unverified=[], reports=[{
            'target': 'rv64', 'config': 'config/sail/rv64/test_config.yaml', 'report': artifact.name,
            'after': reference, 'before': reference, 'refined': {}}])
    monkeypatch.setattr(validation, 'reviewed_generation', lambda *args: reviewed)
    write(base, 'review-results/changes.patch', ''.join(patch))
    plan = write(base, 'pr-series/plan.yaml', yaml.safe_dump({'prs': entries}))
    execute = validation.execute
    observations = []

    def check_snapshot(argv, cwd, log, timeout, track, env):
        """Observe the files seen by each hook and simulate a missing cross-PR definition."""
        outcome = execute(argv, cwd, log, timeout, track, env)
        if log.stem == 'source_hooks':
            modified = [name for name in paths if (cwd / name).read_bytes() != (baseline / name).read_bytes()]
            observations.append(modified)
            if failure == 'source_hooks' and modified == paths[:1]:
                outcome.update(status='failed', reason='Missing definition in the other PR')
        if argv[:2] == ['make', 'coverage']:
            write(cwd, 'work_native_cov_0/rv64/coverage/priv/Example/Example.dat', 'database')
        if argv[0] == 'verilator_coverage':
            text = coverage.replace('Example_cg', 'pkg::Example_cg')
            log.write_text(text.replace('100% (1/1)', '0% (0/1)') if log.parent.name == 'PR-01' else text)
        return outcome

    monkeypatch.setattr(validation, 'execute', check_snapshot)
    passed, report = runner.checker.do_check(action='validate')
    assert passed == (failure not in {'source_hooks', 'asset_preflight'}), report
    native = json.loads(runner.receipt.read_bytes())
    assert native['basis']['pr_base'] == ('upstream' if failure == 'inherited_plan' else 'imported')
    assert native['basis']['pr_issues'] == {'PR-01': ['I1'], 'PR-02': ['I2']}
    assert native['validation_complete'] == passed
    assert all(row['status'] == 'passed' for row in native['results'])
    drafts = workspace / 'out/prs'
    if not passed:
        assert not drafts.exists()
        expected = [paths] if failure == 'asset_preflight' else [paths, paths[:1]]
        assert observations == expected
        assert f'PR-01/{failure}.log' in report['artifact'] and 'regroup' in report['next_action']
        assert native['prs']['PR-01']['results'][0]['status'] == 'failed'
        if failure == 'asset_preflight':
            assert 'normative mapping' in (workspace / report['artifact']).read_text()
        assert not runner.checker.do_check(is_complete=True)[0]
        entries[0].update(paths=paths, issues=['I1', 'I2'])
        plan.write_text(yaml.safe_dump({'prs': entries[:1]}))
        assert runner.checker.do_check(action='validate')[0]
        assert observations == [*expected, paths]
        return
    assert observations == [paths, paths[:1], paths[1:]]
    assert set(native['prs']) == set(native['basis']['pr_patches']) == {'PR-01', 'PR-02'}
    for label, record in native['prs'].items():
        assert validation.sha256(drafts / label / 'changes.patch') == native['basis']['pr_patches'][label]
        assert (drafts / label / 'message.md').read_text().endswith('and Reviewed by Expert [TO FILL]\n')
        assert {'source_hooks', 'regeneration', 'build_0', 'run_0'} <= {row['name'] for row in record['results']}
    assert runner.checker.do_check(is_complete=True)[0]
    if failure == 'coverage':
        assert native['results'][-1]['bin_checks']['Example']['status'] == 'compared'
        assert native['prs']['PR-01']['results'][-1]['bin_checks']['Example']['examples'] == ['Example_cg.cp.a']
        assert native['prs']['PR-02']['results'][-1]['bin_checks']['Example']['status'] == 'compared'
        assert report['coverage_closure']['status'] == 'limited'
        assert any('PR-01' in note and 'limited' in note for note in report['source_limitations'])
        artifact.write_text('altered')
        assert 'report changed' in runner.checker.do_check(is_complete=True)[1]['error']
        return
    if failure == 'unselected_config':
        assert report['coverage_closure']['status'] == 'unverified'
        assert any('outside native validation' in note for note in report['source_limitations'])
    plan.write_text(yaml.safe_dump({'prs': entries[::-1]}))
    passed, report = runner.checker.do_check(is_complete=True)
    assert not passed and 'PR split' in report['error']
    plan.write_text(yaml.safe_dump({'prs': entries}))
    write(runner.receipt.parent, 'PR-02/run_0.log', 'changed')
    passed, report = runner.checker.do_check(is_complete=True)
    assert not passed and 'PR-02/run_0' in report['error']
    assert observations == [paths, paths[:1], paths[1:]]


def test_incremental_native_validation_allows_unchanged_imported_sources(runner, monkeypatch):
    """Validate a zero-diff imported overlay without demanding fictitious contributions or Git commits."""
    baseline = runner.assets.workspace / "selected-inputs"
    shutil.copytree(runner.assets.root, baseline)
    state = validation.source_state(baseline)
    imported = {"repositories": {"act4": {"baseline": "selected-inputs", "working": "riscv-arch-test",
                "baseline_state": state, "working_initial": state, "removed": []}}}
    monkeypatch.setattr(validation, "run_settings", lambda cfg: {"suite": "Example", "output": "out"})
    monkeypatch.setattr(validation, "import_receipt", lambda *args: imported)
    audit = write(runner.assets.workspace, 'out/intermediate/Example/review/review-accepted.json', '{}')
    accepted = write(runner.assets.workspace, 'out/intermediate/Example/review/final-accepted.json', json.dumps({
        'audit_snapshot': validation.sha256(audit), 'changed_paths': [], 'coverage_closure': unmeasured_closure()}))
    runner.state['act4_review:out/intermediate/Example/review:Example'] = {'audit_snapshot': validation.sha256(audit), 'final_snapshot': validation.sha256(accepted),
        'generation_snapshot': tree_state(runner.assets.root, git_source_files(runner.assets.root))}
    runner.manifest["contribution_set"] = []
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    passed, report = runner.checker.do_check(action="validate")
    assert passed, report
    assert report["validation_complete"]
    assert runner.checker.do_check(is_complete=True)[0]
    assert validation.source_state(baseline) == state
    audit.write_text('{"new":true}')
    current = runner.state['act4_review:out/intermediate/Example/review:Example']
    current['audit_snapshot'] = validation.sha256(audit)
    assert 'current accepted audit' in runner.checker.do_check()[1]['error']
    accepted.write_text(json.dumps({'audit_snapshot': current['audit_snapshot'], 'changed_paths': [],
                                    'coverage_closure': unmeasured_closure()}))
    current['final_snapshot'] = validation.sha256(accepted)
    assert not runner.checker.do_check(is_complete=True)[0]
    assert runner.checker.do_check(action='validate')[0]


def test_protected_import_through_query_and_report(runner, monkeypatch, tmp_path_factory):
    """Drive a real protected import, contribution overlay, query subprocess and cached report."""
    assets = runner.assets
    parameter_file = 'coverpoints/param/Example.yaml'
    write(assets.root, parameter_file, "parameter_definitions: [{name: MXLEN, coverpoint: ['all tests'], effect: ['Width']}]\n")
    assets.contract['parameters'] = {'status': 'required', 'names': ['MXLEN'], 'rationale': 'Select supported XLEN'}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    commit(assets.root)
    head = validation.git_text(assets.root, 'rev-parse', 'HEAD')
    upstream = tmp_path_factory.mktemp('external-act4') / 'upstream'
    assets.root.rename(upstream)
    monkeypatch.setattr('ucagent_act4.run_config.validate_suite_target', lambda *args, **kwargs: None)
    settings = resolve_run_config({'schema_version': 1, 'suite': 'Example', 'output': 'out',
        'workflow': assets.kind + '-suite-generation', 'workspace': str(assets.workspace),
        'upstream': {'act4_root': str(upstream)}}, assets.workspace.parent)
    review_dir = 'out/intermediate/Example/review'
    plan = {'plan': {'requirements': []}}
    write(assets.workspace, review_dir + '/isa-plan-accepted.json', json.dumps(plan))
    state = {'isa_plan': digest(plan)}
    runner.state[f'act4_review:{review_dir}:Example'] = state
    selection = {category: {'files': [], 'requirements': [], 'reason': 'Inspect native source'} for category in settings['assets']}
    write(assets.workspace, 'out/intermediate/Example/asset-inputs/selection.yaml', yaml.safe_dump({
        'schema_version': 1, 'suite': 'Example', 'repositories': {}, 'assets': selection}))
    runner.checker.cfg = {'act4_run': settings}
    importer = ACT4GenerationRunChecker('Example', 'out', cfg=runner.checker.cfg)
    importer.set_workspace(str(assets.workspace)).set_stage_manager(runner.checker.stage_manager)
    passed, report = importer.do_check(action='import')
    assert passed, report
    protected = chmode_ro_by_pattern(str(assets.workspace), ['act4-inputs'])
    try:
        original = assets.workspace / 'act4-inputs' / parameter_file
        contents = original.read_bytes()
        edited = contents.replace(b'Width', b'Reviewed width')
        (assets.root / parameter_file).write_bytes(edited)
        audit = write(assets.workspace, review_dir + '/review-accepted.json', '{}')
        state['audit_snapshot'] = validation.sha256(audit)
        patch = subprocess.check_output(['git', '-C', str(assets.root), 'diff', '--', parameter_file])
        write(assets.workspace, 'out/intermediate/Example/review-results/changes.patch', patch.decode())
        change = {'issues': ['F1'], 'paths': [parameter_file]}
        accepted = write(assets.workspace, review_dir + '/final-accepted.json', json.dumps({
            'coverage_closure': unmeasured_closure(),
            'audit_snapshot': state['audit_snapshot'], 'patch_sha256': hashlib.sha256(patch).hexdigest(),
            'changed_paths': [parameter_file], 'source_changes': [change], 'findings': [{'id': 'F1', 'status': 'fixed'}]}))
        write(assets.workspace, 'out/intermediate/Example/pr-series/plan.yaml', yaml.safe_dump({'prs': [{
            **change, 'title': 'Example: Clarify the width parameter',
            'review_focus': {'path': parameter_file, 'check': 'Does the description preserve MXLEN?',
                             'dut': 'Match MXLEN to the configured machine register width.'}, 'body': {
                'problem': 'The width effect is unclear.', 'cause': 'Example.yaml:1 omits the scope.',
                'changes': ['Clarify the width.', 'Retain MXLEN.', 'Keep the same tests.'], 'impact': 'Parameter text only.',
                'reproduce': 'make tests', 'conflicts': 'Open PRs not checked.'}}]}))
        state.update(final_snapshot=validation.sha256(accepted), generation_snapshot=tree_state(assets.root, git_source_files(assets.root)))
        validation.read_generation_inputs(None, None)['act4']['head'] = head
        runner.manifest.update(baseline={'git_head': head}, contribution_set=['riscv-arch-test/' + parameter_file])
        runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
        original_execute = validation.execute

        def execute(argv, cwd, log, timeout, track, env, **kwargs):
            """Query in the real overlay while recording stdout and stderr independently."""
            if log.stem == 'udb_parameters':
                assert argv == ['bundle', 'exec', 'udb', 'list', 'parameters', '-f', 'json']
                assert (Path(env['MISE_TRUSTED_CONFIG_PATHS']) / parameter_file).read_bytes() == edited
                return execute_command([sys.executable, '-c', 'print(\'[ {"name":"MXLEN"} ]\')'], cwd, log, timeout, env=env, **kwargs)
            return original_execute(argv, cwd, log, timeout, track, env)

        monkeypatch.setattr(validation, 'execute', execute)
        passed, report = runner.checker.do_check(action='validate')
        assert passed, report
        assert original.read_bytes() == contents and original.stat().st_mode & 0o222 == 0
        count = len(runner.controls['calls'])
        runner.checker.final_report = 'out/final.md'
        report_path = write(assets.workspace, runner.checker.final_report, 'Inspector notes\n\n<!-- ACT4 generation_result -->\n<!-- /ACT4 generation_result -->\n')
        assert runner.checker.do_check()[0]
        assert 'validation_complete: true' in report_path.read_text()
        report_path.write_text(report_path.read_text().replace('Inspector notes', 'Revised notes'))
        assert runner.checker.do_check(is_complete=True)[0]
        assert len(runner.controls['calls']) == count
        (assets.root / parameter_file).write_bytes(contents)
        passed, error = runner.checker.do_check()
        assert not passed and 'review_repair' in error['error']
    finally:
        chmode_rw(protected)


def test_native_validation_accepts_deleted_source_from_pinned_git_baseline(runner):
    """Allow a valid source deletion when the pinned commit proves its original bytes existed."""
    if runner.assets.kind != "privileged":
        pytest.skip("Unprivileged assets restrict contributions to declared assembly sources")
    name = "riscv-arch-test/Makefile"
    runner.manifest["contribution_set"].append(name)
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    (runner.assets.root / "Makefile").unlink()
    passed, report = runner.checker.do_check(action="validate")
    assert passed, report
    assert report["validation_complete"]


@pytest.mark.parametrize("change", ["source", "receipt", "log", "contract", "environment", "mode"])
def test_native_execution_rejects_stale_or_forged_evidence(runner, change):
    """Changed assets, logs or prepared inputs cannot reuse a successful native run."""
    assert runner.checker.do_check(action="validate")[0]
    path = {"source": runner.assets.root / "coverpoints/norm/Example.yaml", "receipt": runner.receipt,
            "log": runner.receipt.parent / "ctp_suite_render.log", "contract": runner.assets.path,
            "environment": runner.assets.workspace / "out/environment/receipt.json",
            "mode": runner.assets.root / "coverpoints/norm/Example.yaml"}[change]
    if change == "mode":
        path.chmod(0o755)
    else:
        path.write_text(path.read_text() + "\n")
    assert not runner.checker.do_check(is_complete=True)[0]


@pytest.mark.parametrize("control,value", [("failure", "regeneration"), ("failure", "ctp_suite_render"), ("failure", "build_0"),
                                         ("zero_elf", True), ("mutate", "Makefile")])
def test_native_execution_does_not_accept_false_success(runner, control, value):
    """Failing consumers, empty runs and hook changes outside the contribution never pass."""
    runner.controls[control] = value
    passed, report = runner.checker.do_check(action="validate")
    assert not passed and report["error_code"] == "act4_native_validation"


def test_unavailable_free_native_executable_requires_completion(runner):
    """Free native consumers must be installed or implemented, not excused as commercial tools."""
    runner.controls["unavailable"] = "source_hooks"
    passed, report = runner.checker.do_check(action="validate")
    assert not passed and "source_hooks" in report["error"]
    receipt = json.loads(runner.receipt.read_text())
    assert not receipt["validation_complete"]
    assert next(result for result in receipt["results"] if result["name"] == "source_hooks")["status"] == "unavailable"


def test_preflight_stops_real_dispatch_and_a_retry_starts_fresh(runner):
    """A passing hook that rewrites a tracked file blocks even regeneration, including after a prior pass."""
    assert runner.checker.do_check(action='validate')[0]
    runner.controls['mutate'] = 'Makefile'
    runner.controls['calls'].clear()
    passed, diagnostic = runner.checker.do_check(action='validate')
    assert not passed and diagnostic['failure_key'] == 'source_hooks:failed'
    assert 'Makefile' in diagnostic['observed'][0]['files'] and 'No ELF build' in diagnostic['next_action']
    receipt = json.loads(runner.receipt.read_bytes())
    assert not receipt['preflight_passed'] and not receipt['validation_complete']
    assert [item['name'] for item in receipt['results']] == ['source_hooks']
    assert len(runner.controls['calls']) == 1 and not runner.checker.do_check(is_complete=True)[0]
    runner.controls['mutate'] = ''
    assert runner.checker.do_check(action='validate')[0]
    names = [item['name'] for item in json.loads(runner.receipt.read_bytes())['results']]
    assert names[:2] == ['source_hooks', 'regeneration'] and names.index('ctp_suite_render') < names.index('build_0') < names.index('run_0')


def test_missing_contribution_cannot_use_local_only_assets(runner):
    """The isolated validation must be reproducible from the declared contribution alone."""
    runner.manifest["contribution_set"].pop()
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    passed, report = runner.checker.do_check(action="validate")
    assert not passed and "omits" in report["error"]


def test_existing_unchanged_native_dependency_need_not_be_contributed(runner):
    """An unchanged CTP chapter already in the baseline is a dependency, not a required diff."""
    chapter = "docs/ctp/src/example.adoc"
    subprocess.run(["git", "-C", str(runner.assets.root), "add", "--", chapter], check=True)
    subprocess.run(["git", "-C", str(runner.assets.root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.org",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "chapter"], check=True)
    head = subprocess.check_output(["git", "-C", str(runner.assets.root), "rev-parse", "HEAD"], text=True).strip()
    runner.manifest["baseline"]["git_head"] = head
    runner.manifest["contribution_set"].remove("riscv-arch-test/" + chapter)
    runner.manifest_path.write_text(yaml.safe_dump(runner.manifest))
    captured = validation.read_generation_inputs(None, None)
    captured["act4"]["head"] = head
    passed, report = runner.checker.do_check(action="validate")
    assert passed, report


def test_native_asset_checker_returns_actionable_error(assets, monkeypatch):
    """Invalid native schema/content produces a bounded artifact-specific diagnostic."""
    checker = ACT4NativeAssetsChecker("Example", assets.kind, "out/inputs", "out/asset_contract.yaml")
    checker.set_workspace(str(assets.workspace))
    monkeypatch.setattr("ucagent_act4.checkers.act4_native_assets_checker.read_generation_inputs",
                        lambda directory, get_value: {"suite": "Example", "kind": assets.kind, "act4": {"path": str(assets.root)},
                                                      "native_plans": json.loads((assets.inputs / "receipt.json").read_text())["native_plans"]})
    mapping = "coverpoints/norm/Example.yaml"
    for names, code, rule in [(["unknown_enc"], "act4_uncaptured_rules", "unknown_enc"),
                              (["test_rule", "test_rule"], "act4_duplicate_rules", "test_rule"),
                              (["test_rule"], "act4_duplicate_rules", "test_rule")]:
        rows = [{"names": names, "coverpoint": ["cp_rd"]}]
        if names == ["test_rule"]:
            rows.append({"name": "test_rule", "coverpoint": ["cp_rd"]})
        write(assets.root, mapping, yaml.safe_dump({"normative_rule_definitions": rows}))
        passed, report = checker.do_check()
        assert not passed and report["error_code"] == code and rule in report["error"]
        assert report["artifact"] == "riscv-arch-test/" + mapping and report["next_action"]
    assets.path.write_text("schema_version: 99\n")
    passed, report = checker.do_check()
    assert not passed and report["artifact"] == "out/asset_contract.yaml" and report["next_action"]


@pytest.mark.parametrize("mutation", ["parameter_target", "detached_ctp", "invalid_schema", "incomplete_row"])
def test_native_contract_failure_boundaries(assets, mutation):
    """Reject parameter typos, unreachable chapters and schema-invalid or incomplete plans."""
    if mutation == "parameter_target":
        assets.contract["parameters"] = {"status": "required", "names": ["MXLEN"], "rationale": "Register width"}
        assets.path.write_text(yaml.safe_dump(assets.contract))
        write(assets.root, "coverpoints/param/Example.yaml", "parameter_definitions: [{name: MXLEN, coverpoint: ['cp_rd, cp_typo'], effect: ['Select XLEN']}]\n")
    elif mutation == "detached_ctp":
        write(assets.root, "docs/ctp/src/ctp.adoc", "Unrelated chapter\n")
    elif assets.kind == "privileged":
        if mutation == "invalid_schema":
            write(assets.inputs, "testplan.schema.json", json.dumps({"type": "string"}))
        else:
            path = assets.root / "testplans/priv/Example.yaml"
            plan = yaml.safe_load(path.read_text())
            plan["coverpoints"][0]["check"] = ""
            path.write_text(yaml.safe_dump(plan))
    else:
        if mutation == "invalid_schema":
            write(assets.root, "testplans/Example.csv", "Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,x,x\nadd,R,x,x,x\n")
        else:
            (assets.root / "tests/rv32i/Example/Example-add-00.S").unlink()
    from jsonschema import ValidationError

    with pytest.raises((ValueError, ValidationError)):
        check_assets(assets)


@pytest.mark.parametrize("assets", ["unprivileged"], indirect=True)
def test_unprivileged_extension_sources_are_bounded(assets):
    """An extension list cannot authorize changes to framework, configuration or build internals."""
    assets.contract["extension_sources"] = ["Makefile"]
    assets.path.write_text(yaml.safe_dump(assets.contract))
    with pytest.raises(ValueError, match="Invalid instruction"):
        check_assets(assets)


@pytest.mark.parametrize("assets", ["unprivileged"], indirect=True)
def test_coverage_target_and_variant_must_exist(assets):
    """A real rule name alone cannot legitimize a nonexistent coverage target or template."""
    path = assets.root / "coverpoints/norm/Example.yaml"
    original = path.read_text()
    path.write_text(original.replace("cp_rd", "cp_missing"))
    with pytest.raises(ValueError, match="does not exist"):
        check_assets(assets)
    path.write_text(original)
    (assets.root / "generators/coverage/src/covergroupgen/templates/cp_rd.sv").unlink()
    with pytest.raises(ValueError, match="missing native coverage template"):
        check_assets(assets)


def test_modified_unsubmitted_framework_blocks_validation(runner):
    """Fresh or final validation cannot silently ignore a tracked framework mutation."""
    assert runner.checker.do_check(action="validate")[0]
    write(runner.assets.root, "Makefile", "tests:\n\t@echo changed\n")
    passed, report = runner.checker.do_check(is_complete=True)
    assert not passed and "outside the contribution" in report["error"]


def test_fresh_regeneration_diff_blocks_delivery(runner):
    """The native generator must reproduce the committed coverage/test source bytes."""
    execute = validation.execute

    def regenerate(argv, cwd, log, timeout, track, env):
        """Simulate an upstream consumer revealing a stale delivered coverage artifact."""
        result = execute(argv, cwd, log, timeout, track, env)
        if log.stem == "regeneration":
            coverage = "priv" if runner.assets.kind == "privileged" else "unpriv"
            path = write(cwd, f"coverpoints/{coverage}/Example_coverage.svh", "regenerated new content\n")
            validation.git_text(cwd, 'add', '--', str(path))
        return result

    from unittest.mock import patch

    with patch.object(validation, "execute", regenerate):
        passed, report = runner.checker.do_check(action="validate")
    assert not passed and "regeneration" in report["error"]
    assert 'coverpoints/' in report['observed'][0]['changed']
    assert [item['name'] for item in json.loads(runner.receipt.read_bytes())['results']] == ['source_hooks', 'regeneration']


def test_native_variants_and_vector_metadata_are_not_duplicate_requests(tmp_path):
    """Instruction identity includes formatter and extra extensions; EFFEW is not a coverpoint."""
    path = write(tmp_path, "Vector.csv", "Instruction,Type,RV32,RV64,ExtraExtensions,EFFEW8,EFFEW16,cp_rd\n"
                 "vadd.vv,VVV,x,x,,x,x,x\nvadd.vv,VVV,x,x,Zvbb,x,x,x\nvadd.vv,VVV_MASK,x,x,,x,x,x\n")
    records = plan_records(path, "unprivileged", "Vector")
    assert set(records) == {"vadd.vv|VVV|", "vadd.vv|VVV|Zvbb", "vadd.vv|VVV_MASK|"}
    path.write_text(path.read_text() + "vadd.vv,VVV,x,x,,x,x,x\n")
    with pytest.raises(ValueError, match="duplicate"):
        plan_records(path, "unprivileged", "Vector")


@pytest.mark.parametrize("assets", ["privileged"], indirect=True)
def test_incomplete_source_plan_is_input_not_a_generation_prerequisite(assets):
    """Empty or descriptive source plans may be completed while preserving their requests."""
    receipt = json.loads((assets.inputs / "receipt.json").read_text())
    snapshot = "plans/testplans/priv/Example.yaml"
    receipt["source_plans"]["testplans/priv/Example.yaml"] = snapshot
    write(assets.inputs, "receipt.json", json.dumps(receipt))
    write(assets.inputs, snapshot, "suite: Example\ncoverpoints: []\n")
    assert check_assets(assets)["requests"] == 1
    write(assets.inputs, snapshot, "suite: Example\ncoverpoints: [{name: Register access behavior}]\n")
    with pytest.raises(ValueError, match="drops source requests"):
        check_assets(assets)
    request = "testplans/priv/Example.yaml#Register access behavior"
    assets.contract["source_request_map"] = {request: ["testplans/priv/Example.yaml#cp_rd"]}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    assert check_assets(assets)["requests"] == 1
    assets.contract["source_request_map"][request] = []
    assets.path.write_text(yaml.safe_dump(assets.contract))
    with pytest.raises(ValueError, match="existing final"):
        check_assets(assets)


@pytest.mark.parametrize("assets", ["privileged"], indirect=True)
def test_composite_plans_preserve_namespaced_requests_and_all_ctp_tables(assets):
    """Identical point names in different privilege-mode plans remain separate source requests."""
    prototype = yaml.safe_load((assets.root / "testplans/priv/Example.yaml").read_text())
    plans = [f"testplans/priv/Example_{member}.yaml" for member in ("common", "S", "H")]
    receipt = json.loads((assets.inputs / "receipt.json").read_text())
    receipt.update(native_plans=plans, source_plans={name: "plans/" + name for name in plans})
    write(assets.inputs, "receipt.json", json.dumps(receipt))
    for name in plans:
        plan = dict(prototype, suite=Path(name).stem)
        if name.endswith("_common.yaml"):
            plan["coverpoints"] = [{"heading": "Shared setup for both execution modes"}]
        text = yaml.safe_dump(plan)
        write(assets.root, name, text)
        write(assets.inputs, "plans/" + name, text)
    chapter = "\n".join(f"include::{{testplansdir}}/priv/{Path(name).stem}.adoc[]" for name in plans)
    chapter += "\ninclude::norm/Example_norm_rules.adoc[]\n"
    write(assets.root, "docs/ctp/src/example.adoc", chapter)
    result = check_assets(assets)
    assert result["requests"] == 2 and set(plans) <= set(result["required_sources"])
    write(assets.root, "docs/ctp/src/example.adoc", chapter.replace("Example_H.adoc", "Unrelated.adoc"))
    with pytest.raises(ValueError, match="Example_H.adoc"):
        check_assets(assets)
    write(assets.root, "docs/ctp/src/example.adoc", chapter)
    path = assets.root / plans[-1]
    path.write_text(path.read_text().replace("cp_rd", "cp_new"))
    with pytest.raises(ValueError, match="drops source requests"):
        check_assets(assets, "plan")
    assets.contract["source_request_map"] = {plans[-1] + "#cp_rd": [plans[-1] + "#cp_new"]}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    assert check_assets(assets, "plan")["requests"] == 2
    derived = assets.workspace / "out/plan.csv"
    validate_native_assets(assets.root, assets.inputs, "Example", assets.kind, assets.path, "plan", derived)
    findings = []
    sheet = parse_canonical_sheet(derived, findings)
    assert not findings and sheet["rules"] == {"test_rule"}
    assert plans[-1] + "#cp_rd" in derived.read_text()
    path.write_text(path.read_text().replace("cp_new", "cp_rd"))
    assets.contract["source_request_map"] = {}
    assets.path.write_text(yaml.safe_dump(assets.contract))
    validate_native_assets(assets.root, assets.inputs, "Example", assets.kind, assets.path, "plan", derived)
    findings = []
    assert parse_canonical_sheet(derived, findings)["row_count"] == 1
    assert not findings


@pytest.fixture
def deferred_plan(assets):
    """Capture one external request with two rules alongside an active request."""
    name = "testplans/priv/Example.yaml"
    plan = yaml.safe_load((assets.root / name).read_text())
    point = dict(plan["coverpoints"][0], name="cp_external", rules=["test_rule", "external_rule"],
                 notes="Should be added in External testplan")
    plan["coverpoints"].append(point)
    write(assets.inputs, "plans/" + name, yaml.safe_dump(plan))
    receipt = json.loads((assets.inputs / "receipt.json").read_text())
    receipt["source_plans"] = {name: "plans/" + name}
    write(assets.inputs, "receipt.json", json.dumps(receipt))
    point["status"] = "Deferred to External. Requires a separate controller."
    write(assets.root, name, yaml.safe_dump(plan))
    rules = json.loads((assets.inputs / "norm-rules.json").read_text())
    rules["normative_rules"].append({"name": "external_rule", "text": "An external requirement."})
    write(assets.inputs, "norm-rules.json", json.dumps(rules))
    waiver = "OUT-OF-SCOPE: cp_external needs a separate controller."
    mapping = {"normative_rule_definitions": [{"name": "test_rule", "coverpoint": ["Example_cg/cp_rd", waiver]},
                                             {"name": "external_rule", "coverpoint": [waiver]}]}
    mapping_path = write(assets.root, "coverpoints/norm/Example.yaml", yaml.safe_dump(mapping))
    return name, plan, mapping, mapping_path


@pytest.mark.parametrize("assets", ["privileged"], indirect=True)
@pytest.mark.parametrize("waiver", [None, "OUT-OF-SCOPE: cp_external_extra needs a controller.", "OUT-OF-SCOPE: cp_external"])
def test_deferred_request_requires_waiver_per_point_and_rule(assets, deferred_plan, waiver):
    """Waivers retain every source/rule and never satisfy missing coverage of an active request."""
    name, _, mapping, mapping_path = deferred_plan
    derived = assets.workspace / "out/plan.csv"
    validate_native_assets(assets.root, assets.inputs, "Example", assets.kind, assets.path, "assets", derived)
    findings = []
    sheet = parse_canonical_sheet(derived, findings)
    assert not findings and set(sheet["coverpoints"]) == {"cp_rd"} and set(sheet["deferred"]) == {"cp_external"}
    row = next(row for row in sheet["rows"] if row["disposition"] == "deferred")
    assert json.loads(row["source_requests"]) == json.loads(row["plan_requests"]) == [name + "#cp_external"]
    assert set(row["rules_parsed"]) == {"test_rule", "external_rule"}
    args = dict(suite="Example", act4_root=assets.root, sheet_csv=derived, norm_rules=assets.inputs / "norm-rules.json")
    report = run_asset_checks(**args)
    assert report["status"] == "complete", report["findings"]
    assert report["checks"]["sheet_coverpoints"] == report["checks"]["sheet_deferred_coverpoints"] == 1
    mapping["normative_rule_definitions"][1]["coverpoint"] = [waiver or "Example_cg/cp_rd"]
    mapping_path.write_text(yaml.safe_dump(mapping))
    with pytest.raises(ValueError, match="cp_external.*external_rule"):
        check_assets(assets)
    write(assets.root, "coverpoints/priv/Example_coverage.svh", "covergroup Example_cg;\nendgroup\n")
    errors = {item["check"] for item in run_asset_checks(**args)["findings"] if item["severity"] == "error"}
    assert {"sheet_deferred_waiver", "sheet_coverpoint_exists"} <= errors


@pytest.mark.parametrize("assets", ["privileged"], indirect=True)
def test_deferral_cannot_hide_active_or_uncaptured_scenarios(assets, deferred_plan):
    """Identical names across plans keep independent obligations; a live note cannot authorize deferral."""
    name, plan, _, _ = deferred_plan
    extra = "testplans/priv/Example_S.yaml"
    receipt = json.loads((assets.inputs / "receipt.json").read_text())
    receipt["native_plans"].append(extra)
    write(assets.inputs, "receipt.json", json.dumps(receipt))
    active = dict(plan["coverpoints"][0], name="cp_external")
    write(assets.root, extra, yaml.safe_dump({"suite": "Example_S", "coverpoints": [active]}))
    derived = assets.workspace / "plan.csv"
    validate_native_assets(assets.root, assets.inputs, "Example", assets.kind, assets.path, "plan", derived)
    findings = []
    sheet = parse_canonical_sheet(derived, findings)
    assert not findings and "cp_external" in sheet["deferred"] and "cp_external" in sheet["coverpoints"]
    plan["coverpoints"][0].update(status=plan["coverpoints"][1]["status"], notes="Should be added in External testplan")
    write(assets.root, name, yaml.safe_dump(plan))
    with pytest.raises(ValueError, match="captured rules and external testplan assignment"):
        check_assets(assets, "plan")
    plan["coverpoints"][0].pop("status")
    plan["coverpoints"].append(dict(plan["coverpoints"][0], name="cp_external"))
    write(assets.root, name, yaml.safe_dump(plan))
    with pytest.raises(ValueError, match="separate active scenarios"):
        check_assets(assets, "plan")


@pytest.mark.parametrize("assets", ["privileged"], indirect=True)
@pytest.mark.parametrize("status", ["Deferred", "Deferred to External.", "Deferred to Example. Skip the suite.",
                                    "Deferred to WrongOwner. Separate controller."])
def test_native_deferral_needs_external_owner_and_reason(assets, deferred_plan, status):
    """A malformed, self-assigned, or redirected request must not be excused by a waiver."""
    name, plan, _, _ = deferred_plan
    write(assets.inputs, "plans/" + name, yaml.safe_dump(plan))
    plan["coverpoints"][1]["status"] = status
    write(assets.root, name, yaml.safe_dump(plan))
    with pytest.raises(ValueError, match="Deferred to|external testplan"):
        check_assets(assets, "plan")


def test_repeated_privileged_point_preserves_all_scenarios(tmp_path):
    """Repeated logical points aggregate rules and descriptions without dropping a scenario."""
    rows = [{"name": "cp_access / cp_result", "goal": "Check access", "description": "Machine access",
             "expectation": "Allowed", "check": "Compare result", "rules": ["machine"]},
            {"name": "cp_access", "goal": "Check access", "description": "User access", "expectation": "Trap",
             "check": "Compare cause", "rules": ["user"]}]
    path = write(tmp_path, "Example.yaml", yaml.safe_dump({"suite": "Example", "coverpoints": rows}))
    records = plan_records(path, "privileged", "Example")
    assert set(records) == {"cp_access", "cp_result"}
    assert records["cp_access"]["rules"] == ["machine", "user"]
    assert records["cp_access"]["description"] == "Machine access\nUser access"


@pytest.mark.parametrize("assets", ["privileged"], indirect=True)
def test_shared_generator_and_priv_csv_are_real_contribution_sources(assets):
    """A nested/shared generator and a privileged instruction matrix need not have a top-level twin."""
    original = assets.root / "generators/testgen/src/testgen/priv/extensions/Example.py"
    nested = "generators/testgen/src/testgen/priv/extensions/memory/shared.py"
    write(assets.root, nested, original.read_text())
    original.unlink()
    assets.contract["extension_sources"] = [nested]
    assets.path.write_text(yaml.safe_dump(assets.contract))
    matrix = "Instruction,Type,RV32,RV64,cp_rd\nadd,R,x,x,x\nsub,R,x,x,\n"
    write(assets.inputs, "plans/testplans/priv/Example.csv", matrix)
    receipt = json.loads((assets.inputs / "receipt.json").read_text())
    receipt["companion_plans"] = {"testplans/priv/Example.csv": "plans/testplans/priv/Example.csv"}
    write(assets.inputs, "receipt.json", json.dumps(receipt))
    write(assets.root, "testplans/priv/Example.csv", matrix)
    result = check_assets(assets)
    assert nested in result["required_sources"]
    assert "testplans/priv/Example.csv" in result["required_sources"]
    write(assets.root, "testplans/priv/Example.csv", matrix.replace("sub,R,x,x,\n", ""))
    with pytest.raises(ValueError, match="preserve source"):
        check_assets(assets)


def test_pending_rules_require_explicit_native_tracking(assets):
    """Source-bound IDs are usable, but cannot be silently represented as published normative tags."""
    rules = json.loads((assets.inputs / "norm-rules.json").read_text())
    rules["normative_rules"][0]["status"] = "pending_source_binding"
    write(assets.inputs, "norm-rules.json", json.dumps(rules))
    with pytest.raises(ValueError, match="untagged_upstream"):
        check_assets(assets)
    mapping = assets.root / "coverpoints/norm/Example.yaml"
    mapping.write_text("untagged_upstream: Pending Example rule-tag proposal\n" + mapping.read_text())
    assert check_assets(assets)["pending_rules"] == ["test_rule"]


@pytest.mark.parametrize("assets", ["unprivileged"], indirect=True)
def test_vector_sew_outputs_use_native_paths_and_recursive_templates(assets):
    """Vector metadata selects per-SEW files and uses native regeneration to validate SEW templates."""
    write(assets.root, "testplans/Example.csv", "Instruction,Type,RV32,RV64,EFFEW8,EFFEW16,cp_rd\nadd,R,x,x,x,x,x\n")
    assets.contract["native_suites"] = ["Example8", "Example16"]
    assets.path.write_text(yaml.safe_dump(assets.contract))
    (assets.root / "generators/coverage/src/covergroupgen/templates/cp_rd.sv").unlink()
    for width in (8, 16):
        for suffix in ("coverage", "coverage_init"):
            write(assets.root, f"coverpoints/unpriv/Example{width}_{suffix}.svh",
                  (assets.root / f"coverpoints/unpriv/Example_{suffix}.svh").read_text().replace("Example_cg", f"Example{width}_cg"))
        for xlen in (32, 64):
            source = assets.root / f"tests/rv{xlen}i/Example/Example-add-00.S"
            write(assets.root, f"tests/rv{xlen}i/Example{width}/Example{width}-add-00.S", source.read_text())
    result = check_assets(assets)
    assert result["native_suites"] == ["Example8", "Example16"]
    assert len(result["generated_tests"]) == 4
    (assets.root / "tests/rv64i/Example16/Example16-add-00.S").unlink()
    with pytest.raises(ValueError, match="Example16"):
        check_assets(assets)


def test_new_native_configs_are_generated_and_validated_in_isolation(runner):
    """Generated target configuration sources can be contributed without altering existing configs."""
    assets = runner.assets
    config, command = "config/new-model/rv64/test_config.yaml", "config/new-model/rv64/run_cmd.txt"
    write(assets.root, config, "name: rv64\n")
    write(assets.root, command, "model {elf}\n")
    assets.contract["extension_sources"].extend([config, command])
    assets.contract["validation_configs"] = [config]
    assets.path.write_text(yaml.safe_dump(assets.contract))
    manifest = yaml.safe_load(runner.manifest_path.read_text())
    manifest["contribution_set"].extend(["riscv-arch-test/" + config, "riscv-arch-test/" + command])
    runner.manifest_path.write_text(yaml.safe_dump(manifest))
    passed, report = runner.checker.do_check(action="validate")
    assert passed, report
