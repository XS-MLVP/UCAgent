"""Temporary, pure-Python contract fixtures; these tests make no hardware PASS claim."""

from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from toffee_ut.workspace.project_setup import inspect_inputs, scaffold
from toffee_ut.workspace.paths import digest, file_revision, source_identity, write_json
from toffee_ut.workspace.spec_sources import capture_source_documents, record_source_documents
from toffee_ut.simulation.pytest_runner import current_run, runtime_info


@pytest.fixture(scope='session')
def coverage_stress():
    """Use production-scale coverage inputs on demand with the same assertions as the small fixtures."""
    return os.environ.get('TOFFEE_UT_STRESS') == '1'


def write_contract(path, data):
    """Write one complete Markdown contract with the canonical typed YAML block."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n# Contract\n\n```yaml\n" + yaml.safe_dump(data, sort_keys=False) + "```\n")


@pytest.fixture
def contract_writer():
    """Provide the same complete contract writer to tests without cross-conftest imports."""
    return write_contract


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Create source/contract files without a native DUT or any compilation."""
    # The signing directory must be private and outside the test workspace.
    monkeypatch.setattr('ucagent.util.waveform_viewer._METADATA_KEY_DIRECTORY', tmp_path.parent / 'viewer-keys')
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "interface.md").write_text("\n# Independent test fixture contract\n\nIdentity is preserved.\n")
    (inputs / "Block.sv").write_text("// Inventory fixture only, never compiled.\n")
    root = tmp_path / "ut_project"
    # An existing grouped project, not an alternate production scaffold.
    (root / 'testbenches/block/tests').mkdir(parents=True)
    (root / '__init__.py').touch()
    (root / 'testbenches/block/env.py').write_text('"""Fixture environment placeholder, no hardware."""\n')
    scaffold(tmp_path, "Block")
    (root / "conftest.py").write_text('"""Pure-Python adapter self-test; deliberately no native DUT."""\n')
    (root / "testbenches/block/tests/test_contract.py").write_text(
        '"""Pure adapter test, not hardware evidence."""\nimport pytest\n'
        '@pytest.mark.scenario("S1")\ndef test_value():\n    actual = int("1")\n    assert actual == 1\n')
    write_contract(root / "docs/spec/design/Block.md", {
        "kind": "design", "dut": "Block",
        "behavior_groups": [{"id": "G1", "behavior": "Identity", "source": "inputs/interface.md",
                             "responsibility": "Block", "requirements": ["R1"]}],
        "checkpoints": [{"id": "C1", "requirement": "R1", "stimulus": "Send one input",
                         "observation": "Response", "comparison": "Compare with input"}],
        "requirements": [{"id": "R1", "statement": "Identity is preserved",
        "precondition": "Legal input", "observation": "Returned value", "timing": "On response",
        "source": "inputs/interface.md", "basis": "confirmed"}]})
    write_contract(root / "docs/spec/verification/Block.md", {
        "kind": "verification", "dut": "Block",
        "behavior_matrix": [{"id": "M1", "scenario": "S1", "checkpoint": "C1", "outcome": "identity", "status": "planned"}],
        "scenarios": [{"id": "S1", "requirement": "R1",
        "stimulus": "Offer one legal input", "expected": "Same value", "oracle": "Independent fixture contract",
        "completion": "Compare the returned value", "status": "active"}]})
    record_source_documents(tmp_path, "Block", "ut_project", capture_source_documents(
        tmp_path, "Block", "ut_project", ["inputs/interface.md"]))
    return tmp_path


@pytest.fixture
def functional_report():
    """Attach single-case hit deltas to synthetic Toffee groups sampled by that case."""
    from toffee import CoverageDatabase

    def report(groups, node='testbenches/block/tests/test_contract.py::test_value'):
        """Model one worker's case checkpoint, including point and cross origins."""
        data = CoverageDatabase(groups).report()
        hits = [[origin, section, item['name'], bucket, stats['count']]
                for group in data['groups'] for section in ('points', 'crosses') for item in group[section]
                for bucket, origins in item['provenance'].items() for origin, stats in origins.items()]
        data['test_cases'] = [{'nodeid': node, 'hits': hits}]
        return data

    return report


@pytest.fixture
def checked_evidence(project, monkeypatch, functional_report):
    """Inject typed audit input, not a runnable claim of real native execution."""
    from toffee import Bin, CoverGroupDef, CoverPointDef
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json", inspect_inputs(
        project, "Block", documents=["inputs/interface.md"], rtl_dirs=["inputs/Block.sv"], mode="provided"))
    scaffold(project, "Block")
    write_contract(root / 'docs/spec/verification/Block-line-map.md', {
        'kind': 'line_map', 'dut': 'Block', 'sources': [{'path': 'inputs/interface.md', 'lines': [
            {'start': 1, 'end': 4, 'checkpoint': 'R1'}]}]})
    write_contract(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block",
        "sources": [{"path": "inputs/Block.sv",
                     "review": "One-line inventory fixture has no actual simulator logic"}], "candidates": []})
    from toffee_ut.workspace.layout import project_layout
    from toffee_ut.workspace.source_review import source_review

    layout = project_layout(project, 'Block', 'ut_project')
    for phase in ('line_map', 'static'):
        review = source_review(project, layout, 'Block', phase, record=True)
        assert set(review['completed']) == set(review['paths']), review
    source = root / "dut/Block/__init__.py"
    source.parent.mkdir(parents=True)
    source.write_text('"""Audit input fixture, not a native simulator."""\n')
    definition = CoverGroupDef("checks", (CoverPointDef("result", {"matched": Bin.values(1)}, description="[C1]"),))
    group = definition.instantiate("unit-audit-only", capture=False)
    group.sample({"result": 1})
    coverage = root / "results/unit-audit-only/functional-coverage.json"
    node = "testbenches/block/tests/test_contract.py::test_value"
    write_json(coverage, functional_report([group], node))
    phases = {phase: {"outcome": "passed", "duration": 0.01, "wasxfail": None}
               for phase in ("setup", "call", "teardown")}
    phases['call']['comparisons'] = {'M1': 'PASS'}
    native = root / "results/unit-audit-only/native/coverage.dat"
    native.parent.mkdir(parents=True, exist_ok=True)
    native.write_bytes(b"# SystemC::Coverage-3\nC '\x01f\x02inputs/Block.sv\x01l\x021\x01page\x02v_line' 1\n")
    data = {"record": {"dut": "Block", "run": "results/unit-audit-only", "full_selection": True,
                        "seed": 17, "runtime": runtime_info(), "schema_version": 3, "line_coverage_required": False,
                        "files": {}},
            "cases": {"cases": {node: {"phases": phases, "scenarios": ["S1"], "selftest": False,
                                       "native_duts": [{"class": "DUTBlock", "source": str(source)}], "status": "PASS"}}},
             "manifest": {"functional_groups": 1, "artifacts": [{"kind": "native", "path": str(native), "sha256": digest(native),
                                         "build": {"name": "DUTBlock", "build_id": "unit-only", "files": {str(source): "unit-only"}}},
                                         {"kind": "functional", "path": str(coverage), "sha256": digest(coverage)}]}}
    monkeypatch.setattr("toffee_ut.verification_report.summary.current_run", lambda *args, **kwargs: data)
    monkeypatch.setattr("toffee_ut.checkers.rules.execution.current_case_runs", lambda *_, **kwargs: [(data, data["cases"]["cases"])])
    return data


@pytest.fixture
def publish_full(project):
    """Publish synthetic per-run files through the same DUT index as managed executions."""
    from toffee_ut.simulation.run_state import edit_run_state, finish_run

    def publish(record):
        """Bind an existing fixture's full selection to its run ID."""
        dut, run = record['dut'], record['run']
        with edit_run_state(project, 'ut_project', dut) as state:
            state['sequence'] += 1
            record['order'] = state['sequence']
            state['latest'] = {'run': run, 'order': record['order'], 'status': 'running'}
        finish_run(project, 'ut_project', dut, run, record['order'], record['seed'], {}, full=True, receipt=record)

    return publish


@pytest.fixture
def audit_case_writer(project):
    """Publish a typed audit fixture without claiming that a synthetic DUT actually ran."""
    from toffee_ut.failure_review.publication_records import origin_path, original_receipt

    root = project / 'ut_project'
    prose = (root / 'docs/bugs/issue_template.md').read_text().split('\n## 机器关联', 1)[0]

    def write_case(path, issue):
        """Attach a minimal reader report and log to this fixture's run."""
        from toffee_ut.verification_report.summary import current_run

        assert path.name == 'report.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(prose)
        log = path.with_name('original.log')
        log.write_text('Synthetic audit diagnostic\n')
        files = {p.name: digest(p) for p in (path, log)}
        record = {**current_run(project, 'ut_project')['record'], 'run': issue['run']}
        receipt = original_receipt('ut_project', 'Block', path, record, issue, files, 'fixture-only')
        write_json(origin_path(root, path), receipt)
        return path

    return write_case


@pytest.fixture
def attach_wave(project, checked_evidence):
    """Attach a known four-state trace to one exact case and return its expected sample."""
    def attach(node, filename="test.vcd", *, trace=None):
        """Create physical waveform bytes independently of the decoder under test."""
        relative = f"{checked_evidence['record']['run']}/waveforms/{filename}"
        path = project / "ut_project" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        vcd = path.with_suffix(".vcd")
        vcd.write_text(trace if trace is not None else '''$timescale 1ns $end
$scope module TOP $end
$var wire 1 ! clk $end
$var wire 1 " request $end
$var wire 4 # response [3:0] $end
$upscope $end
$enddefinitions $end
#0
0!
0"
b0000 #
#5
1!
1"
b10xz #
#10
0!
#15
1!
b0011 #
#20
0!
''')
        if path != vcd:
            converter = shutil.which("vcd2fst")
            if converter is None:
                pytest.skip("Generating the FST fixture requires vcd2fst")
            subprocess.run([converter, str(vcd), str(path)], check=True, capture_output=True)
            vcd.unlink()
        case = checked_evidence["cases"]["cases"][node]
        case.setdefault("waveforms", []).append({"path": relative, "native_dut": case["native_duts"][0]})
        checked_evidence["record"].setdefault("waveforms", {})[relative] = list(file_revision(path))
        return {"nodeid": node, "waveform": relative, "at_time": 5,
                "signal_groups": {"inputs": ["TOP.request"], "outputs": ["TOP.response"], "clocks": ["TOP.clk"]},
                "values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "10xz"},
                "analysis": "The synthetic request is asserted while two output bits remain unknown or undriven."}
    return attach


@pytest.fixture
def waveform_input(project, checked_evidence, attach_wave, monkeypatch, request, publish_full):
    """Record a temporary two-case run: both files exist but each belongs to one node."""
    data = checked_evidence
    root = project / "ut_project"
    node, case = next(iter(data["cases"]["cases"].items()))
    other = node + "[other]"
    data["cases"]["cases"][other] = deepcopy(case)
    case["status"] = "FAIL"
    case['phases']['call']['comparisons'] = {'M1': 'FAIL'}
    case["phases"]["call"]["outcome"] = "failed"
    sample = attach_wave(node, "test." + getattr(request, "param", "vcd"))
    attach_wave(other, "other.vcd")
    folder = root / data["record"]["run"]
    cases = {**data["cases"], "rootdir": str(root), "collection": [node, other], "errors": [], "collect_only": False,
             "exitstatus": 1, "counts": {"FAIL": 1, "PASS": 1}, "deselected": [], "requested_seed": data['record']['seed']}
    manifest = {**data["manifest"], "state": "committed", "coverage_complete": True,
                "tests": cases["counts"], "pytest_exitstatus": 1}
    for artifact in manifest["artifacts"]:
        artifact["sha256"] = digest(artifact["path"])
        if "build" in artifact:
            artifact["build"]["files"] = {name: digest(name) for name in artifact["build"]["files"]}
    write_json(folder / "cases.json", cases)
    write_json(folder / "manifest.json", manifest)
    identity = source_identity(root, project)
    record = {**data["record"], "schema_version": 3,
              "files": {name: digest(folder / name) for name in ('cases.json', 'manifest.json')},
              "extra_inputs": [], "source_after": identity, "returncode": 1}
    publish_full(record)
    monkeypatch.setattr("toffee_ut.verification_report.summary.current_run", current_run)
    return current_run(project, "ut_project"), sample


@pytest.fixture(scope="session", autouse=True)
def candidate_imports():
    """Assert every plugin import remains in this isolated candidate, never the live plugin."""
    root = Path(__file__).resolve().parents[1] / "src"
    yield
    modules = {name: module.__file__ for name, module in tuple(sys.modules.items())
               if name == "toffee_ut" or name.startswith("toffee_ut.")}
    for name, filename in modules.items():
        assert filename and Path(filename).resolve().is_relative_to(root), (name, filename)
    print({"isolated_src": str(root), "checked_plugin_modules": len(modules), "all_isolated": True})


@pytest.fixture
def attach_batch_checker(project):
    """Attach isolated batch gates to real stage metadata and its normal progress writer."""
    from types import SimpleNamespace
    from ucagent.core.stage.vmanager import StageManager
    from ucagent.core.stage.vstage import VerifyStage
    from ucagent.core.agent.configuration import resolve_task_configuration

    cfg = resolve_task_configuration(str(project), "Block", output="ut_project", applications=[], cfg_override={"stage": [],
        "vmanager.llm_suggestion.check_fail_refinement.enable": False,
        "vmanager.llm_suggestion.check_pass_refinement.enable": False}).cfg
    agent = SimpleNamespace(cfg=cfg, get_stat_info=lambda: {}, is_exit=lambda: False)
    manager = StageManager(str(project), cfg, agent, tool_read_text=None,
                           ucagent_info={}, tool_inspect_file=[])
    manager.load_stages()

    def attach(checker):
        """Keep phase metadata when reconstructing a checker against changed source files."""
        stage = checker.get_stage()
        if stage is None:
            stage = next((stage for stage in manager.stages if stage.name == checker.phase), None)
        if stage is None:
            stage = VerifyStage(cfg, str(project), checker.phase, checker.phase, [], [], [], [], [])
        if stage not in manager.stages:
            manager.stages.append(stage)
        stage.checker = [checker]
        checker.set_workspace(str(project)).set_stage(stage)
        stage.set_stage_manager(manager)
        manager.stage_index = manager.stages.index(stage)
        return checker

    return attach
