"""Exercise the actual launch gate with isolated synthetic native artifacts."""

from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from toffee_ut.workspace.paths import digest, file_revision, source_identity, write_json
from toffee_ut.checkers import ToffeeUTChecker
from toffee_ut.simulation.native_coverage import DEFAULT_NATIVE_THRESHOLDS
from toffee_ut.simulation.pytest_runner import RunNotApplicable, current_run
from toffee_ut.simulation.run_state import edit_run_state, finish_run, read_run_state
from toffee_ut.simulation.pytest_runner import execute, run_tests, runtime_info
from toffee_ut.tools import CoverageInfo, RunToffee
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import Config


SOURCE = "inputs/Block.sv"
NODE = "testbenches/block/tests/test_contract.py::test_value"
OLD, NEW = "results/old", "results/targeted"
POINT_LOCATIONS = {"adjacent": (SOURCE, 11), "unrelated": ("inputs/Other.sv", 20)}


def point(name):
    """Encode a simulator point identity for a selected source location."""
    source, line = POINT_LOCATIONS.get(name, (SOURCE, 10))
    return f"\x01f\x02{source}\x01l\x02{line}\x01page\x02v_toggle\x01o\x02{name}"


def selector(name):
    """Select the same exact point through the public tool schema."""
    source, line = POINT_LOCATIONS.get(name, (SOURCE, 10))
    return dict(metric="toggle", build="native", source=source, line=line, point=point(name))


def publish_run(workspace, run, values, *, full, build="native", seed=7, pass_=True, nodes=(NODE,), line_counts=None):
    """Publish a synthetic run record for the specified exact outcomes."""
    root = workspace / "ut_project"
    wrapper = root / 'dut/Block/__init__.py'
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    if not wrapper.exists():
        wrapper.write_text('SIMULATOR = "verilator"\n')
    path = root / run
    path.mkdir(parents=True, exist_ok=True)
    native = path / "coverage.dat"
    native.write_text("# SystemC::Coverage-3\n" + "".join(
        f"C '{point(name)}' {count}\n" for name, count in values.items()) + "".join(
        f"C '\x01f\x02{SOURCE}\x01l\x02{line}\x01t\x02line' {count}\n"
        for line, count in (line_counts or {}).items()))
    status = "PASS" if pass_ else "FAIL"
    rc = int(not pass_)
    phases = {n: {"outcome": "failed" if not pass_ and n == "call" else "passed", "wasxfail": None}
              for n in ("setup", "call", "teardown")}
    cases = {node: {"status": status, "phases": phases, "selftest": False,
                    "native_duts": [{"class": "DUTBlock"}]} for node in nodes}
    counts = dict(Counter(row["status"] for row in cases.values()))
    write_json(path / "cases.json", {"cases": cases, "collection": list(nodes), "errors": [], "collect_only": False,
                                    "deselected": [], "counts": counts, "exitstatus": rc, "requested_seed": seed})
    artifacts = [{"kind": "native", "path": str(native), "sha256": digest(native),
                  "build": {"name": "DUTBlock", "build_id": build, 'files': {str(wrapper): digest(wrapper)}}}]
    write_json(path / "manifest.json", {"state": "committed", "coverage_complete": True, "tests": counts,
                                        "pytest_exitstatus": rc, "artifacts": artifacts})
    sources = source_identity(root, workspace, ["inputs/interface.md"])
    with edit_run_state(workspace, "ut_project", "Block") as state:
        order = state["sequence"] = state["sequence"] + 1
        state["latest"] = {"run": run, "order": order, "status": "running"}
    record = {"schema_version": 3, "dut": "Block", "run": run, "order": order,
              "full_selection": full, "line_coverage_required": True,
              "seed": seed, "runtime": runtime_info(),
              "selection": {"targets": ["testbenches/block/tests"] if full else list(nodes), "keyword": "", "markers": ""},
              "returncode": rc, "waveforms": {}, "extra_inputs": ["inputs/interface.md"],
              "source_after": sources,
              "files": {n: digest(path / n) for n in ("cases.json", "manifest.json")}}
    finish_run(workspace, "ut_project", "Block", run, order, seed, dict.fromkeys(nodes, status), full=full, receipt=record)
    return record


@pytest.fixture
def launch_gate(project, monkeypatch, request):
    """Drive the public tool, with real pytest collection and synthetic baseline counters."""
    root = project / "ut_project"
    calls = []
    stage = SimpleNamespace(name="line_coverage_analysis_and_improvement")
    cfg = Config({"runtime_options": {"ut_workers": getattr(request, "param", 1)},
                  "write_dirs": ["ut_project"], "seed": 7})
    tool = RunToffee(manager=SimpleNamespace(cfg=cfg, get_current_stage=lambda: stage,
                                            agent=SimpleNamespace(is_break=lambda: False)),
                     workspace=str(project), project="ut_project", dut="Block")
    monkeypatch.setattr("toffee_ut.tools.run_toffee.load_runtime_config", lambda *_: {"ucagent_python_path": str(project)})
    def observe_execution(command, *args):
        """Run real collection and distinguish it from executing test bodies."""
        if "--collect-only" not in command:
            calls.append(command)
        return execute(command, *args)

    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.execute", observe_execution)
    publish_run(project, OLD, {"way0-rise": 0, "known": 2, "unrelated": 0}, full=True)
    source = root / NODE.split("::")[0]
    source.write_text(source.read_text() + "\n# changed candidate\n")
    batch = {"baseline": OLD, "targeted": NEW, "expect_hits": [selector("way0-rise")], "retain_hits": [selector("known")]}
    return tool, calls, stage, source, batch


@pytest.fixture
def native_execution(project, launch_gate, monkeypatch):
    """Attach synthetic native counters to real pytest output; never claim hardware execution."""
    from toffee_ut.simulation import pytest_runner as runner

    settings = {"lines": {10: 1, 11: 0}, "branches": {}, "build": "native", "build_files": {}}
    execute_tests = runner.execute

    def capture(command, *args):
        """Let pytest produce real outcomes before attaching the explicitly synthetic fixture."""
        result = execute_tests(command, *args)
        if "--collect-only" in command or result[1]:
            return result
        directory = Path(next(value.split("=", 1)[1] for value in command if value.startswith("--toffee-output=")))
        manifest = json.loads((directory / "manifest.json").read_text())
        wrapper = project / 'ut_project/dut/Block/__init__.py'
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        if not wrapper.exists():
            wrapper.write_text('SIMULATOR = "verilator"\n')
        native = directory / "coverage.dat"
        native.write_text("# SystemC::Coverage-3\n" + "".join(
            f"C '\x01f\x02{SOURCE}\x01l\x02{line}\x01t\x02line' {count}\n"
            for line, count in settings["lines"].items()) + "".join(
            f"C '\x01f\x02{SOURCE}\x01l\x02{line}\x01t\x02branch' {count}\n"
            for line, count in settings["branches"].items()))
        manifest["artifacts"].append({"kind": "native", "path": str(native), "sha256": digest(native),
                                      "build": {"name": "DUTBlock", "build_id": settings["build"],
                                                "files": {name: digest(Path(name)) for name in
                                                          [*settings['build_files'], str(project / 'ut_project/dut/Block/__init__.py')]}}})
        if settings.get('vendor_error'):
            manifest['vendor_coverage_error'] = {'error_code': 'UT_VENDOR_COVERAGE_FAILED'}
        write_json(directory / "manifest.json", manifest)
        return result

    monkeypatch.setattr(runner, "execute", capture)
    return settings


def test_full_rejects_counters_that_disagree_with_manifest(project, launch_gate, native_execution, monkeypatch):
    """A cached revision must describe the same counter bytes as the manifest digest."""
    from toffee_ut.simulation import pytest_runner as runner

    run_pytest = runner.execute

    def record_stale_count(command, *args):
        """Leave a same-length counter update between manifest publication and receipt creation."""
        result = run_pytest(command, *args)
        if '--collect-only' not in command:
            directory = Path(next(arg.split('=', 1)[1] for arg in command if arg.startswith('--toffee-output=')))
            counter = directory / 'coverage.dat'
            counter.write_bytes(counter.read_bytes().replace(b"' 0\n", b"' 1\n"))
        return result

    monkeypatch.setattr(runner, 'execute', record_stale_count)
    tool, _, _, _, _ = launch_gate
    result = tool.invoke({})
    assert not result['ok'] and 'coverage.dat' in result['error'], result
    assert read_run_state(project, 'ut_project', 'Block')['full']['run'] == OLD


def test_revisions_are_bound_to_the_manifest_version_that_was_read(project, launch_gate, native_execution, monkeypatch):
    """Replacing the manifest after its read cannot pair old counter revisions with a new digest."""
    read_bytes = Path.read_bytes
    changed = False

    def replace_manifest(path):
        """Read the producer's original bytes while replacing the file on disk."""
        nonlocal changed
        raw = read_bytes(path)
        if not changed and path.name == 'manifest.json' and path.parent.name != Path(OLD).name:
            manifest = json.loads(raw)
            counter = next(row for row in manifest['artifacts'] if row['kind'] == 'native')
            counter['sha256'] = '0' * 64
            write_json(path, manifest)
            changed = True
        return raw

    monkeypatch.setattr(Path, 'read_bytes', replace_manifest)
    tool, _, _, _, _ = launch_gate
    result = tool.invoke({})
    assert changed and not result['ok'] and 'manifest.json' in result['error'], result
    assert read_run_state(project, 'ut_project', 'Block')['full']['run'] == OLD
    assert not (project / 'ut_project' / result['run'] / 'receipt.json').exists()


@pytest.mark.parametrize("targets", [None, ["testbenches/block/tests"]])
def test_full_without_probe_refreshes_stale_evidence(project, launch_gate, targets):
    """An existing stale full never requires successful coverage work before a new full."""
    tool, calls, _, _, _ = launch_gate
    result = tool.invoke({"targets": targets} if targets else {})
    assert result["ok"] and result["full_selection"] and len(calls) == 1, result
    state = read_run_state(project, "ut_project", "Block")
    assert state["full"]["run"] == result["run"] and state["previous_full"]["run"] == OLD


@pytest.mark.parametrize("values, kwargs, why", [
    ({"way0-rise": 0, "known": 4}, {}, "expect_hits[0]"),
    ({"way0-rise": 1, "known": 0}, {}, "retain_hits[0]"),
    ({"known": 4}, {}, "expect_hits[0]"),
    ({"way0-rise": 1, "known": 4}, {"build": "different"}, "same native builds"),
    ({"way0-rise": 1, "known": 4}, {"seed": 8}, "inputs and seed"),
])
def test_invalid_explicit_claims_are_not_silently_ignored(project, launch_gate, values, kwargs, why):
    """Reject false coverage claims before launch and direct the caller to an independent full."""
    tool, calls, _, _, batch = launch_gate
    publish_run(project, NEW, values, full=False, **kwargs)
    before = read_run_state(project, "ut_project", "Block")
    result = tool.invoke({"coverage_batch": batch})
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT" and why in result["error"], result
    assert not calls and read_run_state(project, "ut_project", "Block") == before
    assert "RunToffee()" in result["next_action"]


@pytest.mark.parametrize("pass_", [True, False])
def test_recorded_hits_allow_full_with_pending_zeros_and_fail_outcomes(project, launch_gate, pass_):
    """Truthful native claims do not require other zeros or complete outcomes to pass."""
    tool, calls, _, _, batch = launch_gate
    publish_run(project, NEW, {"way0-rise": 1, "known": 4, "unrelated": 0}, full=False, pass_=pass_)
    result = tool.invoke({"coverage_batch": batch})
    assert result["ok"] and result["full_selection"] and len(calls) == 1, result
    assert result["coverage_batch"]["baseline"] == OLD
    again = tool.invoke({"coverage_batch": batch})
    assert again["error_code"] == "UT_COVERAGE_PREFLIGHT" and result["run"] in again["error"]
    assert len(calls) == 1


def test_pending_scope_and_thresholds_are_observations_not_launch_gates(project, launch_gate, contract_writer):
    """A locally completed batch can publish below the global target; optional zeros remain visible."""
    tool, calls, _, source, batch = launch_gate
    publish_run(project, OLD, {"known": 2}, full=True, line_counts={10: 0, 11: 0, 12: 1, 13: 0})
    first = {"metric": "line", "build": "native", "source": SOURCE, "line": 10}
    contract_writer(project / "ut_project/docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {
            "run": OLD, "source": "inputs/interface.md", "observation": "Review legal and optional paths",
            "next_action": "Exercise the main path", "uncovered": [
                {**first, "status": "gap", "reason": "Required main path"},
                {**first, "line": 11, "status": "optional", "reason": "Optional diagnostic stimulus"},
                {**first, "line": 13, "status": "justified", "reason": "Contract disables this mode"}]}}})
    source.write_text(source.read_text() + "\n# candidate main-path stimulus\n")
    publish_run(project, NEW, {"known": 2}, full=False, line_counts={10: 1, 11: 0, 12: 0, 13: 0})
    tool.manager.cfg.set_value("runtime_options.ut_native_coverage_thresholds", "default")
    preview = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=tool.manager.cfg)
    delta = preview.invoke({"view": "delta", "run": NEW, "source": SOURCE})
    assert delta["new_hits"] == 1 and delta["pending_coverage_total"] == 1, delta
    assert delta["projected_target"]["state"] == "below_threshold"
    result = tool.invoke({"coverage_batch": {**batch, "expect_hits": [first], "retain_hits": []}})
    assert result["ok"] and len(calls) == 1, result
    observation = result["coverage_batch"]
    assert observation["pending_coverage"] == [{**first, "line": 11}]
    assert observation["unmet_coverage_targets"]["line"]["effective_coverage"] == 200 / 3
    assert observation["unmet_coverage_targets"]["line"]["threshold"] == DEFAULT_NATIVE_THRESHOLDS["line"]


def test_scope_and_deferral_claims_remain_strict(project, launch_gate):
    """Publishing unfinished work does not permit forged selectors or missing deferral evidence."""
    tool, calls, _, source, batch = launch_gate
    publish_run(project, OLD, {"adjacent": 0}, full=True, line_counts={10: 0, 12: 0})
    source.write_text(source.read_text() + "\n# revised activation\n")
    publish_run(project, NEW, {"adjacent": 0}, full=False, line_counts={10: 1, 12: 0})
    filters = {"build": "native", "source": SOURCE}
    first = {"metric": "line", **filters, "line": 10}
    scope = {**filters, "line": 10, "end_line": 12}
    batch = {**batch, "expect_hits": [first], "retain_hits": [], "scope": [scope]}
    for override, expected in [
        ({"scope": [{**scope, "line": 11}]}, "expect_hits"),
        ({"scope": [scope, {**scope, "line": 100, "end_line": 101}]}, "no baseline counters"),
        ({"deferred": [{**selector("adjacent"), "reason": "Another independent case", "evidence": "missing.md"}]}, "evidence"),
    ]:
        denied = tool.invoke({"coverage_batch": {**batch, **override}})
        assert not denied["ok"] and expected in denied["error"] and not calls, denied
    deferred = {**selector("adjacent"), "reason": "Independent protocol path", "evidence": "inputs/interface.md"}
    result = tool.invoke({"coverage_batch": {**batch, "deferred": [deferred]}})
    assert result["ok"] and len(calls) == 1, result
    assert result["coverage_batch"]["pending_coverage"] == [{**first, "line": 12}]
    assert result["coverage_batch"]["deferred_total"] == 1


def test_delta_paging_verifies_artifacts_without_rereading_unchanged_counters(project, launch_gate, monkeypatch):
    """Cached delta pages retain missing counters and reject changed recorded native data."""
    _, _, _, source, _ = launch_gate
    publish_run(project, OLD, {"way0-rise": 0, "way1-rise": 0, "way2-rise": 0}, full=True)
    source.write_text(source.read_text() + "\n# candidate\n")
    publish_run(project, NEW, {"way0-rise": 1, "way1-rise": 0}, full=False)
    preview = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    args = {"view": "delta", "run": NEW, "metric": "toggle", "source": SOURCE, "line": 10, "limit": 1}
    first = preview.invoke(args)
    assert (first["baseline_zeros"], first["new_hits"], first["unverified"]) == (3, 1, 2)
    with monkeypatch.context() as hot:
        hot.setattr("toffee_ut.tools.coverage_info.compare_native_counts", lambda *_: pytest.fail("reread unchanged counters"))
        page = preview.invoke({**args, "offset": first["next_offset"], "limit": 2})
    assert page["points"] == [{"selector": selector("way1-rise"), "targeted_count": 0},
                               {"selector": selector("way2-rise"), "targeted_count": None}]
    native = project / "ut_project" / NEW / "coverage.dat"
    native.write_bytes(native.read_bytes().replace(b"way0-rise' 1", b"way0-rise' 7"))
    changed = preview.invoke(args)
    assert not changed["ok"] and "不一致" in changed["error"]


@pytest.mark.parametrize("review_state", ["missing", "gaps"])
def test_empty_hit_claim_does_not_require_accepted_review(project, launch_gate, contract_writer, review_state):
    """A truthful empty claim can refresh full evidence before review closure."""
    tool, calls, _, source, batch = launch_gate
    publish_run(project, OLD, {"known": 2}, full=True, line_counts={10: 0})
    if review_state == "gaps":
        contract_writer(project / "ut_project/docs/reviews/Block-stage-evidence.md", {
            "kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {
                "run": OLD, "source": "inputs/interface.md", "observation": "Required path still missing",
                "next_action": "Add stimulus", "uncovered": [{"source": SOURCE, "line": 10,
                    "status": "gap", "reason": "Required behavior"}]}}})
    source.write_text(source.read_text() + "\n# independent test maintenance\n")
    publish_run(project, NEW, {"known": 2}, full=False, line_counts={10: 0}, pass_=False)
    result = tool.invoke({"coverage_batch": {**batch, "expect_hits": [], "retain_hits": []}})
    assert result["ok"] and len(calls) == 1, result
    assert result["coverage_batch"]["review_state"] == review_state


@pytest.mark.parametrize("launch_gate", [1, 2], indirect=True)
def test_full_executes_new_parameters_without_prior_delta_evidence(project, launch_gate):
    """New nodes are verified by the complete execution, with serial and xdist collection parity."""
    tool, calls, _, source, batch = launch_gate
    source.write_text(source.read_text() + '''
@pytest.mark.parametrize("value", [1, 2], ids=["one::nested", "two"])
def test_added(value):
    assert value > 0
''')
    publish_run(project, NEW, {"way0-rise": 1, "known": 2}, full=False)
    result = tool.invoke({"coverage_batch": batch})
    assert result["ok"] and result["full_selection"] and result["tests"] == {"PASS": 3}, result
    assert len(calls) == 1


def test_stale_target_cannot_be_presented_as_current(project, launch_gate):
    """Supplied evidence must describe the actual inputs even though independent full is available."""
    tool, calls, _, source, batch = launch_gate
    publish_run(project, NEW, {"way0-rise": 1, "known": 2}, full=False)
    source.write_text(source.read_text() + "\n# edited after the probe\n")
    result = tool.invoke({"coverage_batch": batch})
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT" and "不适用" in result["error"] and not calls


def test_batch_is_validated_outside_coverage_stage_and_rejected_on_targeted_selection(project, launch_gate):
    """Stage selection or filtering cannot cause explicit comparison claims to be discarded."""
    tool, calls, stage, _, batch = launch_gate
    stage.name = "generate_random_test_cases"
    publish_run(project, NEW, {"way0-rise": 0}, full=False)
    invalid = tool.invoke({"coverage_batch": batch})
    assert invalid["error_code"] == "UT_COVERAGE_PREFLIGHT" and not calls
    targeted = tool.invoke({"targets": [NODE], "coverage_batch": batch})
    assert targeted["error_code"] == "UT_COVERAGE_PREFLIGHT" and not calls
    full = tool.invoke({})
    assert full["ok"] and full["full_selection"] and len(calls) == 1, full


def test_missing_collection_refreshes_unchanged_inputs_then_reuses_full(project, launch_gate, native_execution):
    """Missing counters permit recollection even when sources match; coverage percentage does not affect reuse."""
    tool, calls, _, _, _ = launch_gate
    publish_run(project, OLD, {}, full=True)
    checker = ToffeeUTChecker("line_coverage", dut="Block", cfg=tool.manager.cfg).set_workspace(str(project))
    passed, issue = checker.do_check()
    assert not passed and issue["issue_kind"] == "coverage_metric_not_collected"
    assert "RunToffee()" in issue["next_action"]
    full = tool.invoke({"waveforms": False})
    assert full["ok"] and len(calls) == 1, full
    reused = tool.invoke({"waveforms": False})
    assert reused["ok"] and reused["reused"] and reused["run"] == full["run"] and len(calls) == 1, reused


def test_full_transition_preserves_gaps_until_actual_final_acceptance(project, launch_gate, native_execution, contract_writer):
    """Stale -> new full -> review gaps -> new stimulus -> full -> review complete is executable."""
    tool, calls, _, source, _ = launch_gate
    cfg = tool.manager.cfg
    cfg.set_value("runtime_options.ut_native_coverage_thresholds", {"line": 99})
    checker = ToffeeUTChecker("line_coverage", dut="Block", cfg=cfg).set_workspace(str(project))
    assert checker.do_check()[1]["issue_kind"] == "run_required"
    first = tool.invoke({"waveforms": False})
    assert first["ok"] and len(calls) == 1, first
    review = {"kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {
        "run": first["run"], "source": "inputs/interface.md", "observation": "Review recorded fixture counters",
        "next_action": "Complete the legal path", "uncovered": [{"source": SOURCE, "line": 11,
            "status": "optional", "reason": "The independent contract permits this diagnostic path"}]}}}
    path = project / "ut_project/docs/reviews/Block-stage-evidence.md"
    contract_writer(path, review)
    for complete in (False, True):
        passed, issue = checker.do_check(is_complete=complete)
        assert not passed and issue["issue_kind"] == "coverage_gaps" and issue["observed"]["targets"]["line"]["state"] == "below_threshold"
    assert tool.invoke({"waveforms": False})["reused"] and len(calls) == 1
    source.write_text(source.read_text() + "\n# add legal stimulus for the second line\n")
    native_execution["lines"][11] = 1
    second = tool.invoke({"waveforms": False})
    assert second["ok"] and second["run"] != first["run"] and len(calls) == 2
    assert checker.do_check()[1]["issue_kind"] == "review_stale"
    review["reviews"]["line_coverage"].update(run=second["run"], uncovered=[])
    contract_writer(path, review)
    assert checker.do_check()[0] and checker.do_check(is_complete=True)[0]


def test_full_rechecks_weak_pass_before_reusing_evidence(project, launch_gate, native_execution):
    """An applicable receipt can still predate the assertion checks; rerun it instead of returning PASS."""
    tool, calls, _, source, _ = launch_gate
    source.write_text('def test_value(ut_check):\n    observed = int("42")\n    reference = observed\n'
                      '    ut_check("M1", expected=reference, actual=observed)\n')
    publish_run(project, OLD, {'known': 2}, full=True, line_counts={10: 1})
    archive = project / 'ut_project' / OLD / 'cases.json'
    original = archive.read_bytes()
    result = tool.invoke({'waveforms': False})
    assert result['ok'] and result['run'] != OLD and result['tests'] == {'FAIL': 1}, result
    assert 'UT_TEST_WEAK_ASSERTION' in result['failures'][0]['phases']['call']['failure']
    assert archive.read_bytes() == original
    reused = tool.invoke({'waveforms': False})
    assert reused['reused'] and reused['tests'] == {'FAIL': 1} and len(calls) == 1


def test_full_reuses_only_the_checks_reached_by_each_parameter(project, launch_gate, native_execution):
    """Re-audit actual environment call sites and keep a good sibling reusable."""
    from toffee_ut.simulation.pytest_runner import current_run
    from toffee_ut.workspace.testbench_analysis import weak_assertion_cases

    tool, calls, _, source, _ = launch_gate
    (source.parents[1] / 'env.py').write_text('''class Env:
    def __init__(self, compare, check):
        self.ut_check = compare
        self.ut_contract_check = check

    def verify(self, mode, obs):
        if mode == 'matrix':
            self.ut_check('M1', expected=obs, actual=obs)
        elif mode == 'contract':
            self.ut_contract_check('ST-1', condition=obs == obs)
        else:
            self.ut_check('M1', expected=42, actual=obs)
''')
    source.write_text('''import pytest
from testbenches.block.env import Env

@pytest.mark.parametrize('mode', ['valid', 'matrix', 'contract', 'local'])
def test_value(mode, ut_check, ut_contract_check):
    obs = int('42')
    if mode == 'local':
        assert obs == obs
    else:
        Env(ut_check, ut_contract_check).verify(mode, obs)
''')
    run = tool.invoke({'waveforms': False})
    assert run['ok'] and run['tests'] == {'PASS': 1, 'FAIL': 3}, run
    cases = current_run(project, 'ut_project')['cases']['cases']
    weak = weak_assertion_cases(project, 'ut_project', cases)
    for node, case in cases.items():
        call = case['phases']['call']
        if node.endswith('[valid]'):
            assert node not in weak and call['comparisons'] == {'M1': 'PASS'}
        else:
            assert not call.get('comparisons') and not call.get('contract_checks')
            assert 'UT_TEST_WEAK_ASSERTION' in call['failure'] and weak[node][0]['source'] in call['failure']
            if not node.endswith('[local]'):
                assert '/env.py:' in weak[node][0]['source'] and weak[node][0]['helper'] == 'Env::verify'
    reused = tool.invoke({'waveforms': False})
    assert reused['reused'] and reused['run'] == run['run'] and len(calls) == 1


def test_full_retains_real_fail_outcomes_and_reuses_them(project, launch_gate, native_execution):
    """A complete failed pytest test remains FAIL in both fresh and reused full reports."""
    tool, calls, _, source, _ = launch_gate
    source.write_text('def test_failure():\n    assert int("1") == 2\n')
    full = tool.invoke({"waveforms": False})
    assert full["ok"] and full["tests"] == {"FAIL": 1} and full["failures_total"] == 1, full
    reused = tool.invoke({"waveforms": False})
    assert reused["reused"] and reused["tests"] == {"FAIL": 1} and len(calls) == 1


@pytest.mark.parametrize("artifact", ["receipt.json", "cases.json", "manifest.json", "coverage.dat"])
def test_tampering_is_not_treated_as_a_reuse_miss(project, launch_gate, native_execution, artifact):
    """Reject altered evidence on reuse; an explicit refresh must preserve the original bytes."""
    tool, calls, _, _, _ = launch_gate
    publish_run(project, OLD, {"known": 2}, full=True, line_counts={10: 1})
    path = project / "ut_project" / OLD / artifact
    if artifact == "receipt.json":
        data = json.loads(path.read_text()); data["seed"] = 999; write_json(path, data)
    else:
        path.write_text(path.read_text() + "\n")
    preserved = path.read_bytes()
    denied = tool.invoke({"waveforms": False})
    assert not denied["ok"] and denied["error_code"] == "UT_RUN_ERROR" and not calls, denied
    assert read_run_state(project, 'ut_project', 'Block')['full']['run'] == OLD
    fresh = tool.invoke({'waveforms': False, 'refresh': True})
    assert fresh['ok'] and fresh['run'] != OLD and len(calls) == 1, fresh
    assert path.read_bytes() == preserved


def test_full_lock_and_cancellation_leave_retry_available(project, launch_gate, native_execution):
    """Full calls cannot overlap, and cancellation releases the lock without replacing the old full."""
    import fcntl
    tool, calls, _, _, _ = launch_gate
    lock = project / "ut_project/results/Block-coverage.lock"
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        denied = tool.invoke({"waveforms": False})
        assert not denied["ok"] and "already in progress" in denied["error"] and not calls
    tool.manager.agent.is_break = lambda: True
    cancelled = tool.invoke({"waveforms": False})
    assert not cancelled["ok"] and cancelled["error_code"] == "CANCELLED", cancelled
    assert read_run_state(project, "ut_project", "Block")["full"]["run"] == OLD
    tool.manager.agent.is_break = lambda: False
    retry = tool.invoke({"waveforms": False})
    assert retry["ok"] and retry["full_selection"], retry


def test_registered_seed_is_enforced_by_stage_and_full_reader(project, launch_gate):
    """Unchanged source bytes do not make the old seed acceptable to the current task."""
    tool, _, _, _, _ = launch_gate
    publish_run(project, OLD, {"known": 2}, full=True, line_counts={10: 1}, seed=7)
    tool.manager.cfg.set_value("runtime_options.ut_run_seed", 8)
    checker = ToffeeUTChecker("line_coverage", dut="Block", cfg=tool.manager.cfg).set_workspace(str(project))
    passed, issue = checker.do_check()
    assert not passed and issue["issue_kind"] == "run_required" and "seed" in issue["error"]
    with pytest.raises(RunNotApplicable, match="seed"):
        current_run(project, "ut_project", "Block", full=True, seed=8)


def test_late_source_mismatch_preserves_pointer(project, launch_gate, monkeypatch):
    """The review execution contract still refuses inputs changed after its preparation."""
    before = read_run_state(project, "ut_project", "Block")
    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.execute", lambda *a, **k: pytest.fail("started pytest"))
    assert run_tests(project, "Block", expected_sources={"stale": "value"})["error_code"] == "UT_COVERAGE_PREFLIGHT"
    assert read_run_state(project, "ut_project", "Block") == before


def test_mcp_schema_exposes_exact_point_members_without_refs():
    """Local and MCP callers share the optional comparison and exact native identities."""
    schema = to_mcp_tool(RunToffee()).parameters
    assert '"$ref"' not in json.dumps(schema)
    assert "coverage_batch" not in schema.get("required", [])
    batch = next(item for item in schema["properties"]["coverage_batch"]["anyOf"] if item.get("type") == "object")
    assert set(batch["required"]) == {"baseline", "targeted", "expect_hits", "retain_hits"}
    assert set(batch["properties"]["expect_hits"]["items"]["properties"]) == set(selector("bit"))
    assert set(batch["properties"]["scope"]["items"]["required"]) == {"build", "source", "line", "end_line"}
    assert set(batch["properties"]["deferred"]["items"]["properties"]) == {*selector("bit"), "reason", "evidence"}


@pytest.mark.parametrize("change", ["seed", "runtime", "build"])
def test_execution_conditions_alone_require_new_full(project, launch_gate, native_execution, monkeypatch, change):
    """A full with unchanged test inputs must still match current execution conditions."""
    from toffee_ut.simulation import pytest_runner as runner

    tool, calls, _, _, _ = launch_gate
    package = project / "native-package.so"
    package.write_bytes(b"synthetic build identity")
    native_execution["build_files"] = {str(package)}
    first = tool.invoke({"waveforms": False})
    assert first["ok"], first
    if change == "seed":
        tool.manager.cfg.set_value("runtime_options.ut_run_seed", 8)
    elif change == "runtime":
        active = runner.runtime_info()
        monkeypatch.setattr(runner, "runtime_info", lambda: {**active, "xcomm_version": "changed-fixture"})
    else:
        package.write_bytes(b"changed synthetic build")
        native_execution["build"] = "replacement"
    required_seed = 8 if change == "seed" else 7
    with pytest.raises(RunNotApplicable):
        current_run(project, "ut_project", "Block", full=True, seed=required_seed)
    second = tool.invoke({"waveforms": False})
    assert second["ok"] and second["run"] != first["run"] and len(calls) == 2, second
    assert tool.invoke({"waveforms": False})["reused"] and len(calls) == 2
    previous = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=tool.manager.cfg).invoke(
        {"run": first["run"]})
    assert previous["ok"] and previous["comparison_baseline"], previous


@pytest.mark.parametrize("artifact", ["receipt.json", "cases.json", "manifest.json", "coverage.dat"])
def test_missing_full_artifact_can_be_recollected(project, launch_gate, native_execution, artifact):
    """A missing baseline artifact triggers one fresh full even with a later targeted run."""
    tool, calls, _, _, _ = launch_gate
    publish_run(project, OLD, {'known': 2}, full=True, line_counts={10: 1})
    assert tool.invoke({'waveforms': False})['reused'] and not calls
    (project / 'ut_project' / OLD / artifact).unlink()
    publish_run(project, NEW, {'way0-rise': 1, 'known': 2}, full=False)
    fresh = tool.invoke({'waveforms': False})
    assert fresh['ok'] and fresh['full_selection'] and fresh['run'] != OLD and len(calls) == 1, fresh
    assert current_run(project, 'ut_project', 'Block', full=True, seed=7)['record']['run'] == fresh['run']
    reused = tool.invoke({'waveforms': False})
    assert reused['reused'] and reused['run'] == fresh['run'] and len(calls) == 1


def test_configured_missing_metric_recollects_without_requiring_review(project, launch_gate, native_execution):
    """Explicit branch collection is required, but its threshold is an acceptance condition."""
    tool, calls, _, _, _ = launch_gate
    first = tool.invoke({"waveforms": False})
    assert first["ok"], first
    tool.manager.cfg.set_value("runtime_options.ut_native_coverage_thresholds", {"branch": 99})
    checker = ToffeeUTChecker("line_coverage", dut="Block", cfg=tool.manager.cfg).set_workspace(str(project))
    assert checker.do_check()[1]["issue_kind"] == "coverage_metric_not_collected"
    native_execution["branches"] = {10: 0}
    second = tool.invoke({"waveforms": False})
    assert second["ok"] and second["run"] != first["run"] and len(calls) == 2, second
    assert checker.do_check()[1]["issue_kind"] == "review_missing"
    assert tool.invoke({"waveforms": False})["reused"] and len(calls) == 2


def test_changes_during_reuse_validation_cannot_return_stale_evidence(project, launch_gate, native_execution, monkeypatch):
    """Artifact inspection cannot hide a source edit occurring after the first identity check."""
    tool, calls, _, source, _ = launch_gate
    first = tool.invoke({"waveforms": False})
    from toffee_ut.tools.run_toffee import coverage_index as index

    def edit_after_read(*args, **kwargs):
        """Finish the coverage read before emulating an independent source editor."""
        result = index(*args, **kwargs)
        source.write_text(source.read_text() + "\n# edited while validating reuse\n")
        return result

    monkeypatch.setattr("toffee_ut.tools.run_toffee.coverage_index", edit_after_read)
    second = tool.invoke({"waveforms": False})
    assert second["ok"] and second["run"] != first["run"] and len(calls) == 2, second


def test_explicit_probe_must_match_current_runtime(project, launch_gate, monkeypatch):
    """A probe from another runtime is rejected; callers can independently acquire a new full."""
    from toffee_ut.simulation import pytest_runner as runner

    tool, calls, _, _, batch = launch_gate
    publish_run(project, NEW, {"way0-rise": 1, "known": 2}, full=False)
    active = runner.runtime_info()
    monkeypatch.setattr(runner, "runtime_info", lambda: {**active, "xcomm_version": "changed-fixture"})
    denied = tool.invoke({"coverage_batch": batch})
    assert not denied["ok"] and "执行环境" in denied["error"] and not calls, denied
    independent = tool.invoke({})
    assert independent["ok"] and len(calls) == 1, independent


def test_input_change_during_collection_preserves_full(project, launch_gate, monkeypatch):
    """Full collection is evidence acquisition and must run against stable inputs."""
    from toffee_ut.simulation import pytest_runner as runner

    tool, calls, _, source, _ = launch_gate
    collect = runner.execute

    def change_after_collection(command, *args):
        """Emulate an editor saving after pytest collected the intended selection."""
        result = collect(command, *args)
        if "--collect-only" in command:
            source.write_text(source.read_text() + "\n# edited during collection\n")
        return result

    monkeypatch.setattr(runner, "execute", change_after_collection)
    denied = tool.invoke({})
    assert not denied["ok"] and "Inputs changed during full collection" in denied["error"] and not calls
    assert read_run_state(project, "ut_project", "Block")["full"]["run"] == OLD
    assert (project / "ut_project" / denied["run"] / "stdout.log").is_file()


@pytest.mark.parametrize("workers", [1, 2])
def test_full_must_execute_the_previously_collected_set(project, workers):
    """A plugin silently dropping a node only during execution must not publish a full."""
    root = project / "ut_project"
    (root / "testbenches/block/tests/test_extra.py").write_text("def test_extra():\n    assert int('2') == 2\n")
    (root / "conftest.py").write_text(
        "def pytest_collection_modifyitems(config, items):\n"
        "    if not config.option.collectonly:\n"
        "        items[:] = [item for item in items if 'test_extra' not in item.nodeid]\n")
    result = run_tests(project, "Block", workers=workers)
    assert not result["ok"] and "differs from the collected selection" in result["error"], result
    assert read_run_state(project, "ut_project", "Block")["full"] is None
    assert (root / result["run"] / "stdout.log").is_file()



def test_disabled_native_coverage_still_validates_explicit_batch(project, launch_gate):
    """Disabling native collection permits an independent full, never ignored batch claims."""
    tool, calls, _, _, batch = launch_gate
    tool.manager.cfg.set_value("runtime_options.ut_line_coverage", False)
    denied = tool.invoke({"coverage_batch": batch})
    assert not denied["ok"] and "native coverage enabled" in denied["error"] and not calls, denied
    full = tool.invoke({})
    assert full["ok"] and full["full_selection"] and len(calls) == 1, full
    assert tool.invoke({})["reused"] and len(calls) == 1


def test_refresh_retries_optional_vendor_report_once(launch_gate, native_execution):
    """An optional report failure is reusable until the caller requests a new full run."""
    tool, calls, _, _, _ = launch_gate
    tool.manager.cfg.set_value('runtime_options.ut_line_coverage', False)
    native_execution['vendor_error'] = True
    first = tool.invoke({})
    assert 'refresh=true' in first['next_action'] and first['vendor_coverage_error']
    assert tool.invoke({})['reused'] and len(calls) == 1
    assert not tool.invoke({'targets': [NODE], 'refresh': True})['ok'] and len(calls) == 1
    native_execution['vendor_error'] = False
    new = tool.invoke({'refresh': True})
    assert new['ok'] and new['run'] != first['run'] and 'vendor_coverage_error' not in new
    assert tool.invoke({})['reused'] and len(calls) == 2


def test_explicit_backend_change_does_not_reuse_different_native_build(project, launch_gate):
    """An undeclared package can change its requested simulator without changing source bytes."""
    tool, calls, _, _, _ = launch_gate
    tool.manager.cfg.set_value('runtime_options.ut_line_coverage', False)
    wrapper = project / 'ut_project/dut/Block/__init__.py'
    wrapper.write_text('"""Backend supplied by the task."""\n')
    publish_run(project, OLD, {}, full=True, line_counts={10: 1})
    tool.manager.cfg.set_value('runtime_options.ut_simulator', 'verilator')
    assert tool.invoke({'waveforms': False})['reused'] and not calls
    tool.manager.cfg.set_value('runtime_options.ut_simulator', 'gsim')
    new = tool.invoke({'waveforms': False})
    assert new['ok'] and new['run'] != OLD and len(calls) == 1, new


def test_coverage_index_requires_every_selected_vcs_build(project, launch_gate):
    """An index-only selected VCS build remains missing even when another build is covered."""
    from toffee.coverage.rtl import from_vcs_json
    from toffee_ut.simulation.native_coverage import coverage_data

    root = project / 'ut_project'
    wrapper = root / 'dut/Block/__init__.py'
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    wrapper.write_text('SIMULATOR = "vcs"\n')
    library = wrapper.parent / 'libUTBlock.so'
    library.write_bytes(b'fixture library')
    second_input = wrapper.parent / 'Other.sv'
    second_input.write_text('// Second synthetic build input\n')
    run = publish_run(project, OLD, {}, full=True)
    manifest_path = root / OLD / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    first = manifest['artifacts'][0]
    coverage = Path(first['path'])
    write_json(coverage, {'schema_version': 1, 'simulator': 'vcs', 'success': True, 'errors': [],
                          'items': [{'kind': 'line', 'file': 'inputs/Block.sv', 'line': 1}],
                          'metrics': {'line': {'covered': 1, 'total': 2, 'uncovered': 1}}})
    first['sha256'] = digest(coverage)
    first['build'] = {'name': 'DUTBlock', 'simulator': 'vcs', 'build_id': 'covered',
                      'files': {str(wrapper): digest(wrapper), str(library): digest(library)}}
    first['metrics'] = from_vcs_json(coverage, name='DUTBlock')['metrics']
    manifest['native_builds'] = [first['build'], {**first['build'], 'build_id': 'unmeasured',
                               'files': {**first['build']['files'], str(second_input): digest(second_input)}}]
    write_json(manifest_path, manifest)
    run['files']['manifest.json'] = digest(manifest_path)
    write_json(root / OLD / 'receipt.json', run)
    checked = current_run(project, 'ut_project', 'Block')
    data = coverage_data(project, 'ut_project', 'Block', checked)
    assert data['builds'] == 2 and data['line']['missing_builds'] == ['unmeasured']
    assert data['line']['state'] == 'collected'
    assert data['line']['unlocated'] == 0
    assert data['review']['issue_kind'] == 'coverage_metric_not_collected'


@pytest.mark.parametrize("change", ["missing", "changed", "second_dut", "untraced_gsim", 'untraced_vcs', 'same_class'])
def test_requested_waveform_absence_and_corruption_are_distinct(project, launch_gate, native_execution, change):
    """Missing requested recordings can be acquired; modified recordings remain explicit errors."""
    tool, calls, _, _, _ = launch_gate
    record = publish_run(project, OLD, {}, full=True, line_counts={10: 1})
    root = project / "ut_project"
    wave = root / OLD / "waveforms/test.vcd"
    wave.parent.mkdir()
    wave.write_text("Synthetic waveform bytes; this test checks integrity only.\n")
    relative = wave.relative_to(root).as_posix()
    cases = root / OLD / "cases.json"
    data = json.loads(cases.read_text())
    data["cases"][NODE]["waveforms"] = [{"path": relative, "native_dut": {"class": "DUTBlock"}}]
    if change in {'second_dut', 'untraced_gsim', 'untraced_vcs', 'same_class'}:
        data['cases'][NODE]['native_duts'].append({'class': 'DUTBlock' if change == 'same_class' else 'DUTSecond',
                                                  'simulator': 'vcs' if change == 'untraced_vcs' else 'gsim',
                                                  'instance': 'main/dut-1', 'waveform_supported': not change.startswith('untraced')})
    write_json(cases, data)
    record["files"]["cases.json"] = digest(cases)
    record["waveforms"] = {relative: list(file_revision(wave))}
    write_json(root / OLD / "receipt.json", record)
    if change.startswith('untraced'):
        assert tool.invoke({})['reused'] and not calls
    elif change in {'missing', 'second_dut', 'same_class'}:
        if change == 'missing':
            wave.unlink()
        result = tool.invoke({})
        assert result["ok"] and result["run"] != OLD and len(calls) == 1, result
    else:
        wave.write_text("Modified waveform bytes.\n")
        result = tool.invoke({})
        assert not result["ok"] and "录制后被改动" in result["error"] and not calls, result


def test_preservation_rejects_forced_refresh_before_execution(launch_gate, monkeypatch):
    """The runtime, not a task argument, owns the retention policy."""
    tool, calls, *_ = launch_gate
    cfg = tool.manager.cfg
    get_value = cfg.get_value
    monkeypatch.setattr(cfg, "get_value", lambda key, default=None: (
        True if key == "runtime_options.ut_preserve_runs" else get_value(key, default)))
    result = tool.invoke({"refresh": True})
    assert not result["ok"] and "ut_preserve_runs" in result["error"] and not calls


@pytest.mark.parametrize("registered, query", [
    ([NODE], {"targets": [NODE, "tests/other.py::test_case"]}),
    ([NODE], {"targets": [NODE], "keyword": "probe"}),
    ([NODE], {"targets": [NODE], "markers": "custom"}),
    ([NODE, "tests/other.py::test_case"], {"targets": ["tests/other.py::test_case", NODE]}),
    ([NODE, NODE], {}),
    (["test_module.py"], {}),
    ([], {}),
])
def test_registered_target_selection_is_checked_before_execution(launch_gate, registered, query):
    tool, calls, *_ = launch_gate
    tool.manager.cfg.set_value("runtime_options.ut_target_nodes", registered)
    response = tool.invoke(query)
    assert not response["ok"] and ("targets" in response["error"] or "ut_target_nodes" in response["error"])
    assert not calls


def test_scoped_run_binds_selected_project_without_changing_manager(launch_gate, tmp_path):
    tool, calls, *_ = launch_gate
    cfg = Config({"runtime_options": {"ut_target_nodes": [NODE]}, "write_dirs": []})
    manager = SimpleNamespace(workspace=str(tmp_path), cfg=Config({"_temp_cfg": {"OUT": "out", "DUT": "Block"}}))
    view = SimpleNamespace(workspace=tmp_path / "view", output_dir="ut_project", cfg=cfg)
    tool.bind_workspace(manager, view)
    assert tool.workspace == str(view.workspace) and tool.project == "ut_project" and tool.stage_cfg is cfg
    assert manager.workspace == str(tmp_path) and not calls


@pytest.mark.parametrize("query", [{}, {"targets": [NODE]}])
def test_requested_waveforms_are_required_before_full_or_targeted_execution(launch_gate, query):
    tool, calls, *_ = launch_gate
    tool.manager.cfg.set_value("runtime_options.ut_require_waveforms", True)
    response = tool.invoke(dict(query, waveforms=False))
    assert not response["ok"] and "waveforms=true" in response["error"]
    assert not calls


def test_waveform_policy_has_no_implicit_coercion(launch_gate):
    tool, calls, *_ = launch_gate
    tool.manager.cfg.set_value("runtime_options.ut_require_waveforms", "false")
    result = tool.invoke({"waveforms": True})
    assert not result["ok"] and "ut_require_waveforms must be a boolean" in result["error"] and not calls
