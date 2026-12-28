"""Audit and delivery contracts using explicit typed evidence fixtures, not RTL simulation."""

from copy import deepcopy
import json
from pathlib import Path
import re

import pytest
import yaml

from toffee_ut.workspace.specifications import read_spec
from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.verification_report.summary import delivery_data, summarize
from toffee_ut.simulation.dut_build import build_dut
from toffee_ut.checkers import ToffeeUTChecker
from toffee_ut.workspace.paths import digest, source_identity, write_json
from toffee_ut.workspace.project_setup import inspect_inputs, scaffold
from toffee_ut.tools import UTProject
from ucagent.util.config import Config


def test_native_index_preserves_case_identity_and_backend(project, checked_evidence):
    """Include each build once and require matching source and simulator even without counters."""
    from toffee_ut.verification_report.rendering import render_summary

    manifest = checked_evidence['manifest']
    build = manifest['artifacts'][0]['build']
    build['simulator'] = 'gsim'
    manifest['native_builds'] = [deepcopy(build)]
    cases = checked_evidence['cases']['cases']
    case, = cases.values()
    identity, = case['native_duts']
    identity.update(simulator='gsim', waveform_format='fst')
    data = delivery_data(project, 'Block', 'ut_project')
    assert len(data['provenance']['native_builds']) == 1
    assert 'unit-only' in next(line for line in render_summary(data).splitlines() if '匹配的构建 ID' in line)
    manifest['artifacts'].pop(0)
    case['status'] = 'FAIL'
    case['phases']['call']['outcome'] = 'failed'
    case['roles'] = ['api']
    result = audit_project(project, 'Block', phase='api_tests')
    assert not result['ok'] and 'open RTL issue' in result['error'], result
    identity['simulator'] = 'uvs'
    result = audit_project(project, 'Block', phase='api_tests')
    assert not result['ok'] and result['observed']['problems'][0]['problem'] == 'native_build', result
    identity.update(simulator='gsim', source='/other/__init__.py')
    assert delivery_data(project, 'Block', 'ut_project')['unregistered_cases'] == list(cases)


@pytest.fixture
def synthetic_report_evidence(project, contract_writer, monkeypatch, functional_report):
    """Inject unvalidated projection input with a genuine coverage file but no RTL execution."""
    from toffee import Bin, CoverGroupDef, CoverPointDef

    root = project / "ut_project"
    design_path = root / "docs/spec/design/Block.md"
    design = read_spec(design_path, "design", "Block")
    design["requirements"][0].update(basis="inferred", next_action="Confirm the fixture requirement independently")
    contract_writer(design_path, design)
    write_json(root / "results/input_inventory.json", inspect_inputs(
        project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive"))
    scaffold(project, "Block")
    contract_writer(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "candidates": [],
        "sources": [{"path": "inputs/Block.sv",
                      "review": "Inventory-only synthetic fixture; no hardware analysis performed"}]})
    from toffee_ut.workspace.layout import project_layout
    from toffee_ut.workspace.source_review import source_review

    review = source_review(project, project_layout(project, "Block", "ut_project"), "Block", "static", record=True)
    assert set(review["completed"]) == set(review["paths"]), review
    source = root / "dut/Block/__init__.py"
    source.parent.mkdir(parents=True)
    source.write_text('"""Text identity fixture, never imported as a DUT."""\n')
    native = root / "results/report-fixture/native/coverage.dat"
    native.parent.mkdir(parents=True)
    native.write_bytes(b"# SystemC::Coverage-3\n")
    definition = CoverGroupDef("checks", (CoverPointDef("value", {"one": Bin.values(1)}, description='[C1]'),))
    group = definition.instantiate("block.value", capture=False)
    group.sample({"value": 1})
    coverage = native.parent.parent / "functional-coverage.json"
    node = "testbenches/block/tests/test_contract.py::test_value"
    write_json(coverage, functional_report([group], node))
    case = {"phases": {phase: {"outcome": "passed", "duration": 0.01, "wasxfail": None}
                       for phase in ("setup", "call", "teardown")},
            "status": "PASS", "selftest": False, "roles": ["api"], "declared_native_seed": 17,
            "scenarios": ["S1"], "native_duts": [{"class": "DUTBlock", "source": str(source)}],
            "waveforms": [], "waveform_errors": []}
    case['phases']['call']['comparisons'] = {'M1': 'PASS'}
    data = {"record": {"dut": "Block", "run": "results/report-fixture", "full_selection": True,
                       "seed": 17, "schema_version": 3, "line_coverage_required": False,
                       "runtime": {"python": "/synthetic/python", "toffee_version": "synthetic"},
                       "selection": {"targets": ["testbenches/block/tests"], "keyword": "", "markers": ""},
                       "returncode": 0, "source_after": source_identity(root, project), "files": {}},
             "cases": {"cases": {node: case}},
             "manifest": {"functional_groups": 1, "artifacts": [{"kind": "native", "path": str(native), "sha256": digest(native), "build": {
                 "name": "DUTBlock", "build_id": "synthetic-build", "files": {str(source): digest(source)}}},
                 {"kind": "functional", "path": str(coverage), "sha256": digest(coverage)}]}}
    for name, content in (("cases.json", data["cases"]), ("manifest.json", data["manifest"]),
                          ("receipt.json", data["record"])):
        write_json(root / "results/report-fixture" / name, content)
    monkeypatch.setattr("toffee_ut.verification_report.summary.current_run", lambda *args, **kwargs: data)
    return data


@pytest.mark.parametrize("mutation", ["empty", "duplicate", "no_source", "rtl_as_oracle", "unconfirmed_no_action"])
def test_invalid_design_contracts_are_rejected(project, contract_writer, mutation):
    """Neither missing sources nor implementation guesses can silently become confirmed requirements."""
    path = project / "ut_project/docs/spec/design/Block.md"
    data = read_spec(path, "design", "Block")
    if mutation == "empty":
        data["requirements"] = []
    elif mutation == "duplicate":
        data["requirements"].append(deepcopy(data["requirements"][0]))
    elif mutation == "no_source":
        data["requirements"][0]["source"] = "missing.md"
    elif mutation == "rtl_as_oracle":
        data["requirements"][0]["source"] = "inputs/Block.sv"
    else:
        data["requirements"][0]["basis"] = "inferred"
    contract_writer(path, data)
    result = audit_project(project, "Block", phase="design")
    assert not result["ok"] and result["error_code"] and result["next_action"]


@pytest.mark.parametrize("basis,accepted", [("confirmed", False), ("inferred", True)])
def test_systemverilog_header_is_not_an_independent_confirmed_source(project, contract_writer, basis, accepted):
    """RTL headers may support candidate requirements, never independent confirmation."""
    source = project / "inputs/contract.svh"
    source.write_text("// Synthetic header source; never compiled.\n")
    path = project / "ut_project/docs/spec/design/Block.md"
    data = read_spec(path, "design", "Block")
    data["requirements"][0].update(source="inputs/contract.svh", basis=basis)
    if basis == "inferred":
        data["requirements"][0]["next_action"] = "Confirm with independent source"
    contract_writer(path, data)
    result = audit_project(project, "Block", phase="design")
    assert result["ok"] is accepted
    if not accepted:
        assert "独立确认" in result["error"]


@pytest.mark.parametrize("suffix", [".v", ".sv", ".vh", ".svh", ".SVH", ".scala"])
def test_rtl_source_alias_is_not_independent_confirmation(project, contract_writer, suffix):
    """A Markdown-named symlink cannot turn its actual RTL target into an oracle."""
    source = project / "inputs" / ("implementation" + suffix)
    source.write_text("// Synthetic source identity fixture; never compiled.\n")
    alias = project / "inputs/independent.md"
    alias.symlink_to(source)
    path = project / "ut_project/docs/spec/design/Block.md"
    data = read_spec(path, "design", "Block")
    data["requirements"][0]["source"] = "inputs/independent.md"
    contract_writer(path, data)
    result = audit_project(project, "Block", phase="design")
    assert not result["ok"] and "独立确认" in result["error"]


@pytest.mark.parametrize("mutation", ["empty", "unknown_requirement", "duplicate", "unexplained_exclusion", "no_active"])
def test_invalid_scenario_obligations_are_rejected(project, contract_writer, mutation):
    """Every real requirement needs a scenario or explicit disposition and at least one active obligation."""
    path = project / "ut_project/docs/spec/verification/Block.md"
    data = read_spec(path, "verification", "Block")
    if mutation == "empty":
        data["scenarios"] = []
    elif mutation == "unknown_requirement":
        data["scenarios"][0]["requirement"] = "absent"
    elif mutation == "duplicate":
        data["scenarios"].append(deepcopy(data["scenarios"][0]))
    else:
        data["scenarios"][0]["status"] = "deferred"
        if mutation == "no_active":
            data["scenarios"][0]["reason"] = "Deferred to another owner"
    contract_writer(path, data)
    assert not audit_project(project, "Block", phase="plan")["ok"]


def test_duplicate_yaml_keys_and_wrong_dut_are_not_ambiguous_contracts(project):
    """The parser rejects duplicate YAML keys instead of accepting the last spelling."""
    path = project / "ut_project/docs/spec/design/Block.md"
    path.write_text(path.read_text().replace("dut: Block", "dut: Other\ndut: Block"))
    assert not audit_project(project, "Block", phase="design")["ok"]


def test_two_dut_blocks_can_share_one_existing_markdown_document(project):
    """Adoption can preserve other DUTs' contract blocks in a shared specification."""
    path = project / "ut_project/docs/spec/design/Block.md"
    path.write_text(path.read_text() + '\n```yaml\nkind: design\ndut: AnotherDUT\nrequirements: []\n```\n')
    assert audit_project(project, "Block", phase="design")["ok"]


def test_skeleton_assertions_and_parallel_role_layout_are_rejected(project):
    """Structural checks reject remaining placeholders and simultaneous env.py/env packages."""
    root = project / "ut_project"
    test = root / "testbenches/block/tests/test_contract.py"
    test.write_text('def test_unfinished():\n    assert False, "Not implemented"\n')
    assert "placeholder" in audit_project(project, "Block")["error"]
    (root / "testbenches/block/env").mkdir()
    assert "not both" in audit_project(project, "Block", phase="environment")["error"]


@pytest.mark.parametrize("before,after", [
    ("(delivery-summary.json)", "(unrelated.json)"),
    ("交付状态：INCOMPLETE", "交付状态：FAIL"),
    ("全量选择：true", "全量选择：false"),
    ("| 功能候选 | 1 |", "| 功能候选 | 9 |"),
    ("本轮回执不证明", "本轮回执证明"),
    ("[C1](#case-1)", "[C1](#case-9)"),
])
def test_current_summary_is_machine_derived_and_manual_status_changes_fail(project, synthetic_report_evidence, before, after):
    """The final gate verifies the entire generated block, not just its structured totals."""
    path = project / "ut_project/docs/Report.md"
    from toffee_ut.verification_report.rendering import render_report_template

    template = render_report_template("Block")
    path.write_text(template.replace("<!-- toffee-ut-summary:start -->",
                                     "Keep this paragraph.\n\n<!-- toffee-ut-summary:start -->"))
    result = summarize(project, "Block", "ut_project")
    assert result["status"] == "INCOMPLETE"  # The underlying requirement remains inferred.
    assert audit_project(project, "Block", phase="final")["ok"]
    assert "Keep this paragraph." in path.read_text()
    assert summarize(project, "Block", "ut_project") == result
    text = path.read_text()
    assert before in text
    path.write_text(text.replace(before, after, 1))
    assert not audit_project(project, "Block", phase="final")["ok"]


@pytest.mark.parametrize('change', ['missing', 'edited'])
def test_final_validates_workspace_navigation_and_scaffold_repairs_it(project, synthetic_report_evidence, change):
    """A missing navigation page or a changed registered path fails the delivery gate."""
    summarize(project, 'Block', 'ut_project')
    path = project / 'README.md'
    if change == 'missing':
        path.unlink()
    else:
        path.write_text(path.read_text().replace('ut_project/docs/Report.md', 'wrong/Report.md'))
    result = audit_project(project, 'Block', phase='final')
    assert result['error_code'] == 'UT_FINAL_NAVIGATION_INVALID'
    assert result['artifact'] == 'README.md' and 'scaffold' in result['next_action']
    scaffold(project, 'Block')
    assert audit_project(project, 'Block', phase='final')['ok']


def test_summary_preserves_user_bytes_and_raw_evidence_and_is_idempotent(project, synthetic_report_evidence):
    """Replacing or appending the block never normalizes user newlines or trailing bytes."""
    from toffee_ut.verification_report.rendering import SUMMARY_END, SUMMARY_START

    path = project / "ut_project/docs/Report.md"
    prefix = "\r\n# Block 单元验证报告\r\n\r\nPreserve spaces.  \r\n".encode("utf-8")
    suffix = b"\r\nTail.  \t"
    path.write_bytes(prefix + SUMMARY_START.encode() + b"old block" + SUMMARY_END.encode() + suffix)
    raw = deepcopy(synthetic_report_evidence)
    run = project / "ut_project/results/report-fixture"
    raw_files = {path.name: path.read_bytes() for path in run.glob("*.json")}
    data = summarize(project, "Block", "ut_project")
    machine = path.with_name("delivery-summary.json")
    first_json = machine.read_bytes()
    assert json.loads(first_json) == data
    first = path.read_bytes()
    assert first.startswith(prefix) and first.endswith(suffix)
    assert summarize(project, "Block", "ut_project") == data and path.read_bytes() == first
    assert machine.read_bytes() == first_json
    assert synthetic_report_evidence == raw
    assert {path.name: path.read_bytes() for path in run.glob("*.json")} == raw_files
    path.write_bytes(prefix)
    summarize(project, "Block", "ut_project")
    assert path.read_bytes().startswith(prefix)


@pytest.mark.parametrize("damage", ["missing", "malformed", "hidden_field", "json_type", "trailing_space"])
def test_final_requires_the_complete_current_machine_report(project, synthetic_report_evidence, damage):
    """Tampering with fields absent from the README must fail, including bool/int substitutions."""
    from toffee_ut.verification_report.rendering import machine_summary

    data = summarize(project, "Block", "ut_project")
    sidecar = project / "ut_project/docs/delivery-summary.json"
    if damage == "missing":
        sidecar.unlink()
    elif damage == "malformed":
        sidecar.write_bytes(b"{invalid JSON")
    elif damage == "trailing_space":
        sidecar.write_bytes(sidecar.read_bytes() + b" ")
    else:
        if damage == "hidden_field":
            data["contracts"]["requirements"]["R1"]["timing"] = "invented"
        else:
            data["full_selection"] = 1
        sidecar.write_bytes(machine_summary(data))
    result = audit_project(project, "Block", phase="final")
    assert not result["ok"] and result["error_code"] == "UT_FINAL_SUMMARY_STALE"
    assert "delivery-summary.json" in result["error"] and "summary" in result["error"]
    summarize(project, "Block", "ut_project")
    assert audit_project(project, "Block", phase="final")["ok"]


def test_final_rechecks_registered_build_after_the_package_changes(project, synthetic_report_evidence, monkeypatch):
    """A fresh run projection must not grant build credit to a replaced package."""
    root = project / "ut_project"
    package = root / "dut/Block"
    package.rename(project / "previous-package-fixture")
    library = package / "libUTBlock.so"
    monkeypatch.setattr("toffee_ut.simulation.dut_build.shutil.which", lambda name: "/controlled/picker")

    def execute(*args):
        """Produce byte-identity fixtures only; no native library is compiled or loaded."""
        package.mkdir()
        (package / "__init__.py").write_text("class DUTBlock:\n    pass\n")
        library.write_bytes(b"\x7fELF original fixture")
        return 0, ""

    monkeypatch.setattr("toffee_ut.simulation.dut_build.execute", execute)
    recipe = {"source_file": "inputs/Block.sv"}
    assert build_dut(project, "Block", "ut_project", **recipe)["ok"]
    cfg = Config({"runtime_options": {"ut_native_build_recipe": recipe, "ut_line_coverage": False}})
    checker = ToffeeUTChecker("final", dut="Block", cfg=cfg)
    checker.set_workspace(str(project))
    tool = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    data = synthetic_report_evidence
    data["manifest"]["artifacts"][0]["build"]["files"][str(package / "__init__.py")] = digest(package / "__init__.py")
    data["record"]["source_after"] = source_identity(root, project)
    summarize(project, "Block", "ut_project")
    passed, result = checker.do_check()
    assert passed, result
    assert tool.invoke({"action": "audit", "phase": "final"})["ok"]

    library.write_bytes(b"\x7fELF replacement fixture")
    data["record"]["source_after"] = source_identity(root, project)
    summarize(project, "Block", "ut_project")
    assert audit_project(project, "Block", phase="final")["ok"]  # Without a registered recipe.
    passed, result = checker.do_check()
    assert not passed and result["error_code"] == "UT_FINAL_BUILD_MISMATCH", result
    assert result["artifact"] == "ut_project/dut/Block"
    assert "No current native build evidence" in result["error"]
    assert tool.invoke({"action": "audit", "phase": "final"}) == result


def test_summary_binds_phases_and_multiple_case_reports_without_changing_verdicts(
        project, synthetic_report_evidence, audit_case_writer, contract_writer):
    """Current per-node issue links and captured diagnostics stay separate from planned obligations."""
    node, case = next(iter(synthetic_report_evidence["cases"]["cases"].items()))
    case.update(status="FAIL", roles=["random"], declared_native_seed=19)
    case["phases"]["call"].update(outcome="failed", failure="Actual captured failure | </details>", comparisons={'M1': 'FAIL'})
    other = node + "[second]"
    synthetic_report_evidence["cases"]["cases"][other] = deepcopy(case)
    for index, failing in enumerate((node, other), 1):
        audit_case_writer(project / f"ut_project/docs/bugs/open/BUG-001-CASE-{index:02d}-failure/report.md", {
            "kind": "issue", "run": synthetic_report_evidence["record"]["run"], "nodeids": [failing],
            "classification": "unconfirmed", "evidence": "Review claim, not captured diagnostic",
            "next_action": "Review original capture"})
    data = summarize(project, "Block", "ut_project")
    assert data["status"] == "FAIL" and len(data["issues"]) == 2
    assert data["issue_problems"] == []
    assert data["case_counts"]["functional"] == {"total": 2, "outcomes": {"FAIL": 2}}
    path = project / "ut_project/docs/Report.md"
    report = path.read_text()
    assert "Actual captured failure &#124; &lt;/details&gt;" in report
    assert "BUG / CASE" in report and "共用 BUG 编号不代表根因已经确认" in report
    assert audit_project(project, "Block", phase="final")["ok"]
    index = path.parent / 'bugs/Block-root-causes.md'
    assert data['progress']['cell_results'] == {'FAIL': 1}
    hypothesis = {'id': 'RCA-ONE', 'hypothesis': 'Shared decoder', 'evidence': 'Two traces; no pin capture',
                  'next_action': 'Compare pins and decoded field', 'related_cases': ['BUG-001-CASE-01', 'BUG-001-CASE-02']}
    record = {'kind': 'rca', 'dut': 'Block', 'run': data['run'], 'hypotheses': [hypothesis]}
    for invalid in ({'run': 'results/stale'}, {'hypotheses': [{**hypothesis, 'related_cases': ['BUG-001-CASE-01']}]},
                    {'hypotheses': [{**hypothesis, 'related_cases': ['BUG-001-CASE-01', 'BUG-001-CASE-99']}]},
                    {'hypotheses': [{**hypothesis, 'related_cases': ['BUG-001-CASE-01'] * 2}]},
                    {'hypotheses': [{**hypothesis, 'status': 'confirmed'}]}):
        contract_writer(index, {**record, **invalid})
        annotated = summarize(project, 'Block', 'ut_project')
        assert not annotated['rca'] and annotated['rca_warnings']
        assert {**annotated, 'rca_warnings': []} == data
        assert audit_project(project, 'Block', phase='final')['ok']
    contract_writer(index, record)
    annotated = summarize(project, 'Block', 'ut_project')
    assert annotated == {**data, 'rca': {'RCA-ONE': {**hypothesis, 'failed_checks': ['C1']}}}
    assert '跨 CASE 假设' in path.read_text() and path.read_text().count('RCA-ONE') == 1
    assert audit_project(project, 'Block', phase='final')['ok']
    index.unlink()
    assert summarize(project, 'Block', 'ut_project') == data and path.read_text() == report
    path.write_text(report.replace("Actual captured failure &#124; &lt;/details&gt;", "Invented failure", 1))
    assert not audit_project(project, "Block", phase="final")["ok"]


@pytest.mark.parametrize('status', ['rtl', 'ruled-out'])
def test_static_disposition_without_evidence_cannot_make_a_clean_summary(project, checked_evidence, contract_writer, status):
    """A partial delivery with a green run still has unresolved static claims."""
    assert delivery_data(project, 'Block', 'ut_project')['status'] == 'PASS'
    contract_writer(project / 'ut_project/docs/reviews/Block-static-review.md', {
        'kind': 'static_review', 'dut': 'Block', 'candidates': [
            {'id': 'C1', 'source': 'inputs/Block.sv', 'status': status}]})
    data = delivery_data(project, 'Block', 'ut_project')
    assert data['status'] == 'INCOMPLETE' and 'static:C1' in data['scope_exclusions']


def test_static_guide_refutation_matches_the_documented_contract_and_test(tmp_path, monkeypatch):
    """Cross-check the three Queue guide examples with a synthetic audit record, not a DUT claim."""
    from toffee_ut.verification_report.summary import unverified_refutations
    from toffee_ut.workspace.testbench_analysis import collected_scenarios

    guide = Path(__file__).parents[2] / 'src/toffee_ut/guide_doc'
    requirements = read_spec(guide / 'ut_contracts.md', 'design', 'Queue')['requirements']
    scenarios = read_spec(guide / 'ut_contracts.md', 'verification', 'Queue')['scenarios']
    examples = re.findall(r'^```yaml\n(.*?)^```$', (guide / 'ut_static_review.md').read_text(), re.M | re.S)
    row, = [item for item in map(yaml.safe_load, examples) if item.get('status') == 'ruled-out']
    node, = row['nodeids']
    filename, test = node.split('::')
    path = tmp_path / 'ut_project' / filename
    path.parent.mkdir(parents=True)
    code, = [block for block in re.findall(r'^```python\n(.*?)^```$', (guide / 'ut_environment.md').read_text(), re.M | re.S)
             if f'def {test}(' in block]
    path.write_text(code)
    source = str(tmp_path / 'ut_project/dut/Queue/__init__.py')
    case = {'selftest': False, 'status': 'PASS', 'scenarios': sorted(collected_scenarios(path)),
            'native_duts': [{'class': 'DUTQueue', 'source': source}]}
    build = {'name': 'DUTQueue', 'build_id': 'guide-fixture', 'files': {source: 'unit-only'}}
    record = {'record': {'dut': 'Queue'}, 'cases': {'cases': {node: case}}, 'manifest': {'native_builds': [build]}}
    monkeypatch.setattr('toffee_ut.verification_report.summary.archived_run', lambda *_: record)
    assert not unverified_refutations(tmp_path, 'Queue', 'ut_project', [row],
                                      {item['id']: item for item in requirements}, {item['id']: item for item in scenarios})


def test_static_refutation_requires_the_matching_native_experiment(project, checked_evidence, contract_writer, monkeypatch):
    """Exercise both gates with prose, a valid targeted refutation and invalid node bindings."""
    path = project / 'ut_project/docs/reviews/Block-static-review.md'
    review = read_spec(path, 'static_review', 'Block')
    row = {'id': 'C1', 'source': 'inputs/Block.sv', 'line': 1, 'hypothesis': 'The response is inverted',
           'status': 'ruled-out', 'evidence': 'The returned value matched the independent identity oracle.'}
    review['candidates'] = [row]
    contract_writer(path, review)
    assert audit_project(project, 'Block', phase='static_validation')['error_code'] == 'UT_STATIC_REFUTATION_MISSING'
    assert delivery_data(project, 'Block', 'ut_project')['status'] == 'INCOMPLETE'
    experiment = deepcopy(checked_evidence)
    experiment['record'].update(run='results/targeted', full_selection=False)
    node, case = next(iter(experiment['cases']['cases'].items()))

    def archived(workspace, project_name, run):
        """Only the selected targeted run has current inputs for this fixture."""
        if run != experiment['record']['run']:
            raise ValueError('stale experiment')
        return experiment

    monkeypatch.setattr('toffee_ut.verification_report.summary.archived_run', archived)
    row.update(requirement='R1', scenario='S1', run='results/targeted', nodeids=[node])
    contract_writer(path, review)
    assert audit_project(project, 'Block', phase='static_validation')['ok']
    assert delivery_data(project, 'Block', 'ut_project')['status'] == 'PASS'
    for invalid in ({'evidence': 'PASS'}, {'evidence': ' passed. '}, {'evidence': 'OK'}, {'evidence': '通过'},
                    {'evidence': '测试通过。'}, {'evidence': 'ruled_out'}, {'scenario': 'unknown'}, {'scenario': None}):
        contract_writer(path, {**review, 'candidates': [{**row, **invalid}]})
        assert audit_project(project, 'Block', phase='static_validation')['error_code'] == 'UT_STATIC_REFUTATION_MISSING'
        assert 'static:C1' in delivery_data(project, 'Block', 'ut_project')['scope_exclusions']
    contract_writer(path, review)
    for invalid in ({'status': 'FAIL'}, {'selftest': True}, {'native_duts': []}, {'scenarios': []}):
        experiment['cases']['cases'][node] = {**case, **invalid}
        assert not audit_project(project, 'Block', phase='static_validation')['ok']
        assert 'static:C1' in delivery_data(project, 'Block', 'ut_project')['scope_exclusions']
    experiment['cases']['cases'][node] = case
    row['run'] = 'results/stale'
    contract_writer(path, review)
    assert not audit_project(project, 'Block', phase='static_validation')['ok']
    assert delivery_data(project, 'Block', 'ut_project')['status'] == 'INCOMPLETE'


def test_report_population_and_provenance_are_projected_without_copying_source_maps(project, synthetic_report_evidence):
    """Only selftest metadata separates populations; receipt links retain full source identities."""
    cases = synthetic_report_evidence["cases"]["cases"]
    original = next(iter(cases.values()))
    selftest = {**deepcopy(original), "selftest": True}
    cases["testbenches/shared/tests/test_self.py::test_monitor"] = selftest
    selftest['native_duts'].append({'class': 'DUTObserver', 'source': 'observer.py'})
    synthetic_report_evidence['manifest']['native_builds'] = [
        {'name': 'DUTObserver', 'build_id': 'observer', 'files': {'observer.py': 'synthetic'}},
        {'name': 'DUTUnused', 'build_id': 'unused', 'files': {}},
    ]
    data = delivery_data(project, "Block", "ut_project")
    assert data["case_counts"]["all"] == {"total": 2, "outcomes": {"PASS": 2}}
    assert data["case_counts"]["functional"] == data["case_counts"]["selftest"] == {"total": 1, "outcomes": {"PASS": 1}}
    primary, observer, unused = data['provenance']['native_builds']
    assert len(primary['native_duts']) == 1
    assert observer['native_duts'] == [{'class': 'DUTObserver', 'source': 'observer.py'}]
    assert unused['build_id'] == 'unused' and unused['native_duts'] == []
    assert data["provenance"]["runtime"] == synthetic_report_evidence["record"]["runtime"]
    assert "source_after" not in data["provenance"] and data["provenance"]["source_identity"]["sha256"]
    assert data["provenance"]["raw_artifacts"] == ["results/report-fixture/cases.json",
        "results/report-fixture/manifest.json", "results/report-fixture/receipt.json"]
    first = data["provenance"]["source_identity"]
    synthetic_report_evidence["record"]["source_after"]["new synthetic input"] = "changed"
    assert delivery_data(project, "Block", "ut_project")["provenance"]["source_identity"] != first


@pytest.mark.parametrize("change", ["requested_seed", "runtime", "phase", "contract", "issue"])
def test_final_rejects_a_summary_of_previous_projection_inputs(project, synthetic_report_evidence, contract_writer, change):
    """Current evidence or maintained-contract changes require regeneration, not stale human views."""
    summarize(project, "Block", "ut_project")
    if change == "requested_seed":
        synthetic_report_evidence["record"]["seed"] = 23
    elif change == "runtime":
        synthetic_report_evidence["record"]["runtime"]["toffee_version"] = "changed synthetic runtime"
    elif change == "phase":
        next(iter(synthetic_report_evidence["cases"]["cases"].values()))["phases"]["call"]["duration"] = 0.02
    elif change == "contract":
        path = project / "ut_project/docs/spec/verification/Block.md"
        plan = read_spec(path, "verification", "Block")
        plan["scenarios"][0]["completion"] = "Changed planned obligation, not actual completion"
        contract_writer(path, plan)
    else:
        contract_writer(project / "ut_project/docs/bugs/open/BUG-001-CASE-001-review.md", {
            "kind": "issue", "run": synthetic_report_evidence["record"]["run"],
            "nodeids": list(synthetic_report_evidence["cases"]["cases"]), "classification": "unconfirmed",
            "evidence": "New synthetic review claim", "next_action": "Review source"})
    result = audit_project(project, "Block", phase="final")
    assert not result["ok"] and "summary" in result["error"]
    summarize(project, "Block", "ut_project")
    assert audit_project(project, "Block", phase="final")["ok"]


@pytest.mark.parametrize("markers", ["missing_end", "duplicate_start", "reversed"])
def test_malformed_owned_boundaries_are_rejected_without_rewriting_user_content(project, synthetic_report_evidence, markers):
    """Byte preservation does not allow missing, duplicated or inverted ownership markers."""
    from toffee_ut.verification_report.rendering import SUMMARY_END, SUMMARY_START

    path = project / "ut_project/docs/Report.md"
    text = "\n# Block 单元验证报告\n\n" + {
        "missing_end": SUMMARY_START, "duplicate_start": SUMMARY_START * 2 + SUMMARY_END,
        "reversed": SUMMARY_END + SUMMARY_START}[markers]
    path.write_bytes(text.encode())
    assert not audit_project(project, "Block", phase="final")["ok"]
    with pytest.raises(ValueError, match="汇总起止标记格式有误"):
        summarize(project, "Block", "ut_project")
    assert path.read_bytes() == text.encode()


@pytest.mark.parametrize("gap", ["basis", "scope", "uncertain", "coverage", "partial", "missing_native", "wrong_native"])
def test_unproved_scope_never_becomes_a_pass(project, checked_evidence, contract_writer, gap):
    """Each independent incomplete-evidence condition changes the delivery verdict."""
    root = project / "ut_project"
    case = next(iter(checked_evidence["cases"]["cases"].values()))
    if gap == "basis":
        path = root / "docs/spec/design/Block.md"
        data = read_spec(path, "design", "Block")
        data["requirements"][0].update(basis="inferred", next_action="Confirm with independent contract owner")
        contract_writer(path, data)
    elif gap == "scope":
        path = root / "docs/spec/verification/Block.md"
        data = read_spec(path, "verification", "Block")
        data["scenarios"].append({**data["scenarios"][0], "id": "S2", "status": "deferred", "reason": "Need confirmation"})
        data['behavior_matrix'].append({**data['behavior_matrix'][0], 'id': 'M2', 'scenario': 'S2',
                                        'status': 'gap', 'reason': 'Need confirmation'})
        contract_writer(path, data)
    elif gap == "uncertain":
        case["status"] = "UNCERTAIN"
        case["phases"]["call"]["uncertain"] = {"reason": "Pending confirmation"}
    elif gap == "coverage":
        checked_evidence["manifest"]["artifacts"] = checked_evidence["manifest"]["artifacts"][:1]
    elif gap == "partial":
        checked_evidence["record"]["full_selection"] = False
    elif gap == "missing_native":
        case["native_duts"] = []
    else:
        checked_evidence["manifest"]["artifacts"][0]["build"]["name"] = "DUTOther"
        case["native_duts"][0]["class"] = "DUTOther"
    data = delivery_data(project, "Block", "ut_project")
    assert data["status"] == "INCOMPLETE"
    if gap == 'scope':
        assert data['checkpoints']['C1']['status'] == 'INCOMPLETE' and data['progress']['percent'] == 100
    elif gap in {'basis', 'uncertain'}:
        assert data['checkpoints']['C1']['status'] == 'UNCERTAIN'


def test_tier_results_reconcile_across_repeated_cells_and_unknowns(project, checked_evidence, contract_writer):
    """Count planned outcomes once, retaining uncertainty and precedence in JSON, Markdown and tool results."""
    root = project / 'ut_project'
    path = root / 'docs/spec/verification/Block.md'
    plan = read_spec(path, 'verification', 'Block')
    plan['scenarios'][0]['tier'] = 'L0'
    for number in range(2, 5):
        plan['behavior_matrix'].append({**plan['behavior_matrix'][0], 'id': f'M{number}', 'outcome': f'case {number}'})
    contract_writer(path, plan)
    cases = checked_evidence['cases']['cases']
    node, baseline = next(iter(cases.items()))
    baseline['phases']['call']['comparisons'].update(M2='PASS', M3='PASS')
    uncertain = cases[node + '[pending]'] = deepcopy(baseline)
    uncertain['status'] = 'UNCERTAIN'
    uncertain['phases']['call'].update(uncertain={'reason': 'Pending spec'}, comparisons={'M2': 'PASS', 'M3': 'PASS'})
    failed = cases[node + '[failed]'] = deepcopy(baseline)
    failed['status'] = 'FAIL'
    failed['phases']['call'].update(outcome='failed', comparisons={'M3': 'FAIL'})
    tool = UTProject(workspace=str(project), project='ut_project', dut='Block', cfg=Config({'write_dirs': ['ut_project']}))
    result = tool.invoke({'action': 'summary'})
    data = json.loads((root / 'docs/delivery-summary.json').read_text())
    counts = {'PASS': 1, 'FAIL': 1, 'UNCERTAIN': 1, 'MISSING': 1}
    assert data['progress']['cell_results'] == data['checkpoints']['C1']['results'] == counts
    assert data['tier_summary']['L0'] == {'scenarios': 1, 'cells': 4, **counts}
    assert result['tier_summary'] == data['tier_summary']
    assert result['status'] == 'FAIL' and result['progress']['compared'] == 3
    report = (root / 'docs/Report.md').read_text()
    assert '| PASS | FAIL | UNCERTAIN | MISSING |' in report and '| L0 | 1 | 4 | 1 | 1 | 1 | 1 |' in report


def test_excluded_checkpoint_is_distinct_from_an_open_gap(project, checked_evidence, contract_writer):
    """An out-of-scope boundary is not an unanswered DUT obligation, even with an open basis."""
    root = project / 'ut_project/docs/spec'
    design = read_spec(root / 'design/Block.md', 'design', 'Block')
    design['requirements'].append({**design['requirements'][0], 'id': 'R2', 'basis': 'open',
                                   'next_action': 'Confirm upstream reset ownership'})
    design['behavior_groups'][0]['requirements'].append('R2')
    design['checkpoints'].append({**design['checkpoints'][0], 'id': 'C2', 'requirement': 'R2'})
    contract_writer(root / 'design/Block.md', design)
    path = root / 'verification/Block.md'
    plan = read_spec(path, 'verification', 'Block')
    for scope, status, verdict in [('out-of-domain', 'out-of-domain', 'EXCLUDED'), ('deferred', 'gap', 'UNCERTAIN')]:
        plan['scenarios'].append({**plan['scenarios'][0], 'id': scope, 'requirement': 'R2',
                                  'status': scope, 'reason': 'Check reset ownership'})
        plan['behavior_matrix'].append({'id': scope, 'scenario': scope, 'checkpoint': 'C2', 'outcome': 'reset',
                                        'status': status, 'reason': 'Check reset ownership'})
        contract_writer(path, plan)
        data = delivery_data(project, 'Block', 'ut_project')
        assert data['progress']['checkpoint_results'] == {'PASS': 1, verdict: 1}
        assert data['progress']['planned'] == 1 and data['status'] == 'INCOMPLETE'


@pytest.mark.parametrize('role,comparisons', [('random', {}), ('api', {'M1': 'PASS'})])
def test_unmapped_native_failure_requires_review_without_inventing_a_cell_failure(
        project, checked_evidence, role, comparisons):
    """A counterexample cannot silently coexist with a clean checkpoint, regardless of test role."""
    cases = checked_evidence['cases']['cases']
    node, directed = next(iter(cases.items()))
    other = f'{node}[{role}]'
    failed = cases[other] = deepcopy(directed)
    failed.update(status='FAIL', roles=[role])
    failed['phases']['call'].update(outcome='failed', comparisons=comparisons, failure='Late response')
    cases[node + '[control]'] = {**deepcopy(directed), 'selftest': True}
    cfg = Config({'write_dirs': ['ut_project'], 'un_write_dirs': [], 'runtime_options': {'ut_line_coverage': False}})
    result = UTProject(workspace=str(project), project='ut_project', dut='Block', cfg=cfg)._run('summary')
    assert result['status'] == 'FAIL' and result['checkpoints_for_review'] == ['C1']
    assert result['case_counts']['functional'] == {'total': 2, 'outcomes': {'PASS': 1, 'FAIL': 1}}
    docs = project / 'ut_project/docs'
    data = json.loads((docs / 'delivery-summary.json').read_text())
    assert data['checkpoints']['C1']['unmapped_failures'] == [other]
    assert data['checkpoints']['C1']['status'] == 'INCOMPLETE' and not data['checkpoints']['C1']['cases']
    assert data['matrix']['M1']['comparisons'] == ({node: 'PASS', other: 'PASS'} if comparisons else {node: 'PASS'})
    assert data['progress']['cell_results'] == {'PASS': 1} and data['progress']['percent'] == 100
    report = (docs / 'Report.md').read_text()
    link = re.search(r'复核同场景中未归入失败矩阵项的失败用例：\[C(\d+)\]\(#case-\1\)', report)
    assert link and f'<summary>C{link[1]} · FAIL ·' in report
    failed['selftest'] = True
    assert delivery_data(project, 'Block', 'ut_project')['checkpoints']['C1']['status'] == 'PASS'
    failed['selftest'] = False
    failed['phases']['call']['comparisons'] = {'M1': 'FAIL'}
    data = delivery_data(project, 'Block', 'ut_project')
    assert data['checkpoints']['C1']['status'] == 'FAIL' and not data['checkpoints']['C1']['unmapped_failures']
    assert data['progress']['cell_results'] == {'FAIL': 1}


def test_same_scenario_and_ck_cannot_hide_an_unreached_outcome(project, checked_evidence, contract_writer):
    """A second planned result needs its own comparison even with full CK coverage."""
    path = project / 'ut_project/docs/spec/verification/Block.md'
    plan = read_spec(path, 'verification', 'Block')
    plan['behavior_matrix'].append({**plan['behavior_matrix'][0], 'id': 'M2', 'outcome': 'zero boundary'})
    contract_writer(path, plan)
    assert audit_project(project, 'Block', phase='refine')['ok']
    data = summarize(project, 'Block', 'ut_project')
    assert data['status'] == 'INCOMPLETE' and data['functional_coverage']['coverage'] == 100
    assert data['matrix']['M2']['comparisons'] == {} and data['checkpoints']['C1']['coverage'][0]['hit']
    assert data['progress']['percent'] == 50 and data['progress']['cell_results'] == {'PASS': 1, 'MISSING': 1}
    report = (project / 'ut_project/docs/Report.md').read_text()
    assert report.count('| G1 | R1 | C1 |') == 1 and '1 / 2 | INCOMPLETE |' in report
    assert 'M2 | zero boundary | planned | —' in report and 'functional-coverage.json)' in report
    assert audit_project(project, 'Block', phase='case_batch')['observed']['missing_cells'] == ['M2']
    assert audit_project(project, 'Block', phase='refine_tests')['observed']['missing_cells'] == ['M2']
    for phase in ('comprehensive', 'final'):
        result = audit_project(project, 'Block', phase=phase)
        assert result['error_code'] == 'UT_DELIVERY_MATRIX_GAP' and result['observed']['gaps'][0]['id'] == 'M2'
    node, case = next(iter(checked_evidence['cases']['cases'].items()))
    case['phases']['call']['comparisons']['M2'] = 'PASS'
    data = summarize(project, 'Block', 'ut_project')
    assert data['matrix']['M2']['comparisons'] == {node: 'PASS'} and data['status'] == 'PASS'
    assert audit_project(project, 'Block', phase='final')['ok']


def test_real_failures_remain_fail_and_require_current_open_triage(project, checked_evidence, audit_case_writer):
    """A raw RTL FAIL is preserved but cannot claim verified waveform root cause."""
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    case["status"] = "FAIL"
    case["phases"]["call"]["outcome"] = "failed"
    assert not audit_project(project, "Block", phase="triage")["ok"]
    issue = project / "ut_project/docs/bugs/open/BUG-001-CASE-001-mismatch/report.md"
    audit_case_writer(issue, {"kind": "issue", "run": checked_evidence["record"]["run"], "nodeids": [node],
                           "classification": "rtl", "requirement": "R1", "evidence": "Original assertion mismatch",
                           "next_action": "Keep the failing check and request a DUT fix"})
    assert "waveform_evidence" in audit_project(project, "Block", phase="triage")["error"]
    assert "waveform_evidence" in audit_project(project, "Block", phase="final")["error"]
    audit_case_writer(issue, {"kind": "issue", "run": checked_evidence["record"]["run"], "nodeids": [node],
                            "classification": "unconfirmed", "evidence": "Original assertion mismatch; native waveform has not been reviewed",
                            "next_action": "Acquire real waveform evidence and retest the confirmed contract"})
    summarize(project, "Block", "ut_project")
    assert audit_project(project, "Block", phase="final")["ok"]
    closed = issue.parent.parent.with_name('closed') / issue.parent.name
    closed.parent.mkdir(exist_ok=True)
    issue.parent.rename(closed)
    assert not audit_project(project, "Block", phase="triage")["ok"]


def test_verification_error_cannot_be_delivered_as_a_dut_bug(project, checked_evidence, audit_case_writer):
    """Infrastructure classification is a repair obligation, not a hardware FAIL waiver."""
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    case["status"] = "FAIL"
    case["phases"]["call"]["outcome"] = "failed"
    audit_case_writer(project / "ut_project/docs/bugs/open/BUG-001-CASE-001-fixture/report.md", {
        "kind": "issue", "run": checked_evidence["record"]["run"], "nodeids": [node],
        "classification": "verification", "evidence": "Checker decoded a field incorrectly",
        "next_action": "Fix decoder and retest both controls"})
    summarize(project, "Block", "ut_project")
    assert not audit_project(project, "Block", phase="final")["ok"]


def test_unknown_phase_and_damaged_contract_return_bounded_diagnostics(project):
    """Malformed data returns actionable error_code/error/next_action rather than a traceback."""
    assert not audit_project(project, "Block", phase="imaginary")["ok"]
    path = project / "ut_project/docs/spec/design/Block.md"
    path.write_text("\n# Damaged\n\n```yaml\nkind: design\nrequirements: [\n```\n")
    result = audit_project(project, "Block", phase="design")
    assert not result["ok"] and len(result["error"]) <= 2000 and result["next_action"]


def test_untyped_historical_issue_notes_are_preserved_but_not_current_triage(project, checked_evidence):
    """Existing Markdown history/indexes need not be rewritten into the new issue schema."""
    path = project / "ut_project/docs/bugs/open/README.md"
    path.parent.mkdir(parents=True)
    text = "\n# Existing historical notes\n\nPreserve the original evidence.\n"
    path.write_text(text)
    assert delivery_data(project, "Block", "ut_project")["status"] == "PASS"
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    case["status"] = "FAIL"
    case["phases"]["call"]["outcome"] = "failed"
    assert delivery_data(project, "Block", "ut_project")["unclassified_failures"] == [node]
    assert path.read_text() == text
