"""Exercise the actual launch gate with isolated signed synthetic native artifacts."""

from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from toffee_ut.paths import digest, source_identity, write_json
from toffee_ut.run_state import edit_run_state, finish_run, read_run_state
from toffee_ut.runner import _signature, execute, run_tests, runtime_info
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


def sign(workspace, run, values, *, full, build="native", seed=7, pass_=True, nodes=(NODE,), line_counts=None):
    """Publish a synthetic native receipt for the specified exact outcomes."""
    root = workspace / "ut_project"
    path = root / run
    path.mkdir(parents=True, exist_ok=True)
    native = path / "coverage.dat"
    native.write_bytes(b"# SystemC::Coverage-3\n" + b"".join(
        f"C '{point(name)}' {count}\n".encode() for name, count in values.items()))
    status = "PASS" if pass_ else "FAIL"
    rc = int(not pass_)
    phases = {n: {"outcome": "failed" if not pass_ and n == "call" else "passed", "wasxfail": None}
              for n in ("setup", "call", "teardown")}
    cases = {node: {"status": status, "phases": phases, "selftest": False,
                    "native_duts": [{"class": "DUTBlock"}]} for node in nodes}
    counts = dict(Counter(row["status"] for row in cases.values()))
    write_json(path / "cases.json", {"cases": cases, "collection": list(nodes), "errors": [], "collect_only": False,
                                    "deselected": [], "counts": counts, "exitstatus": rc})
    artifacts = [{"kind": "native", "path": str(native), "sha256": digest(native),
                  "build": {"name": "DUTBlock", "build_id": build}}]
    if line_counts is not None:
        lcov = native.with_suffix(".info")
        entries = "".join(f"DA:{line},{count}\n" for line, count in line_counts.items())
        lcov.write_text(f"SF:{SOURCE}\n{entries}end_of_record\n")
        artifacts.append({"kind": "lcov", "path": str(lcov), "sha256": digest(lcov)})
    write_json(path / "manifest.json", {"state": "committed", "coverage_complete": True, "tests": counts,
                                        "pytest_exitstatus": rc, "artifacts": artifacts})
    sources = source_identity(root, workspace, ["inputs/interface.md"])
    with edit_run_state(workspace, "ut_project", "Block") as state:
        order = state["sequence"] = state["sequence"] + 1
        state["latest"] = {"run": run, "order": order, "status": "running"}
    record = {"dut": "Block", "run": run, "order": order, "full_selection": full, "line_coverage_required": True,
              "seed": seed, "runtime": runtime_info(),
              "selection": {"targets": ["testbenches/block/tests"] if full else list(nodes), "keyword": "", "markers": ""},
              "returncode": rc, "waveforms": {}, "extra_inputs": ["inputs/interface.md"],
              "source_before": sources, "source_after": sources,
              "files": {n: digest(path / n) for n in ("cases.json", "manifest.json")}}
    record["signature"] = _signature(workspace, record, create=True)
    finish_run(workspace, "ut_project", "Block", run, order, seed, dict.fromkeys(nodes, status), full=full, receipt=record)
    return record


@pytest.fixture
def launch_gate(project, monkeypatch, request):
    """Drive the public tool, with real pytest collection and synthetic baseline counters."""
    root = project / "ut_project"
    calls = []
    stage = SimpleNamespace(name="line_coverage_analysis_and_improvement")
    config = {"runtime_options.ut_coverage_batch_preflight": True,
              "runtime_options.ut_workers": getattr(request, "param", 1), "write_dirs": ["ut_project"]}
    cfg = SimpleNamespace(get_value=config.get, seed=7)
    tool = RunToffee(manager=SimpleNamespace(cfg=cfg, get_current_stage=lambda: stage,
                                            agent=SimpleNamespace(is_break=lambda: False)),
                     workspace=str(project), project="ut_project", dut="Block")
    monkeypatch.setattr("toffee_ut.tools.load_runtime_config", lambda *_: {"ucagent_python_path": str(project)})
    def observe_execution(command, *args):
        """Run real collection and distinguish it from executing test bodies."""
        if "--collect-only" not in command:
            calls.append(command)
        return execute(command, *args)

    monkeypatch.setattr("toffee_ut.runner.execute", observe_execution)
    sign(project, OLD, {"way0-rise": 0, "known": 2, "unrelated": 0}, full=True)
    source = root / NODE.split("::")[0]
    source.write_text(source.read_text() + "\n# changed candidate\n")
    batch = {"baseline": OLD, "targeted": NEW, "expect_hits": [selector("way0-rise")], "retain_hits": [selector("known")]}
    return tool, calls, stage, source, batch


@pytest.mark.parametrize("targets", [None, ["testbenches/block/tests"]])
def test_no_probe_cannot_launch_full_or_invalidate_pointer(project, launch_gate, targets):
    tool, calls, _, _, _ = launch_gate
    sign(project, NEW, {"way0-rise": 0}, full=False)
    before = read_run_state(project, "ut_project", "Block")
    result = tool._run(targets=targets)
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT"
    assert not calls
    assert read_run_state(project, "ut_project", "Block") == before


@pytest.mark.parametrize("values, kwargs, why", [
    ({"way0-rise": 0, "known": 4, "unrelated": 5}, {}, "expect_hits[0]"),
    ({"way0-rise": 1, "known": 0}, {}, "retain_hits[0]"),
    ({"known": 4, "unrelated": 5}, {}, "expect_hits[0]"),
    ({"way0-rise": 1, "known": 4}, {"build": "different"}, "same native builds"),
    ({"way0-rise": 1, "known": 4}, {"seed": 8}, "inputs and seed"),
    ({"way0-rise": 1, "known": 4}, {"pass_": False}, "PASS outcomes"),
])
def test_wrong_or_regressed_evidence_does_not_launch(project, launch_gate, values, kwargs, why):
    tool, calls, _, _, batch = launch_gate
    sign(project, NEW, values, full=False, **kwargs)
    result = tool._run(coverage_batch=batch)
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT" and why in result["error"]
    assert not calls


def test_exact_signed_current_evidence_launches_once(project, launch_gate):
    """A completed rerun prevents reuse of the same old baseline and probe."""
    tool, calls, _, _, batch = launch_gate
    sign(project, NEW, {"way0-rise": 1, "known": 4, "unrelated": 0}, full=False)
    full = tool.invoke({"coverage_batch": batch})
    assert full["ok"] and full["full_selection"], full
    assert len(calls) == 1
    result = tool._run(coverage_batch=batch)
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT" and full["run"] in result["error"]
    assert len(calls) == 1
    coverage = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    baseline = coverage.invoke({"run": OLD, "metric": "toggle"})
    assert baseline["ok"] and baseline["comparison_baseline"], baseline


def test_delta_preview_and_scope_gate_detect_unverified_sibling_points(project, launch_gate, monkeypatch):
    """Even with all cases accounted for, a single native hit cannot close a partially covered group."""
    from toffee_ut import tools

    tool, calls, _, source, batch = launch_gate
    sign(project, OLD, {"way0-rise": 0, "way1-rise": 0, "way2-rise": 0, "known": 2, "unrelated": 0}, full=True)
    source.write_text(source.read_text() + "\n# adjust target stimulus\n")
    sign(project, NEW, {"way0-rise": 1, "way1-rise": 0, "known": 2, "unrelated": 4}, full=False)
    state = read_run_state(project, "ut_project", "Block")
    preview = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    args = {"view": "delta", "run": NEW, "metric": "toggle", "source": SOURCE, "line": 10, "limit": 1}
    first = preview.invoke(args)
    assert first["ok"] and first["baseline"] == OLD, first
    assert (first["baseline_zeros"], first["new_hits"], first["unverified"]) == (3, 1, 2)
    assert first["pending_coverage_total"] == 2 and first["justified_unhit"] == 0
    assert first["points"] == [{"selector": selector("way0-rise"), "targeted_count": 1}]
    with monkeypatch.context() as hot:
        hot.setattr(tools, "compare_native_counts", lambda *_: pytest.fail("reread unchanged counters"))
        next_page = preview.invoke({**args, "offset": first["next_offset"], "limit": 2})
    assert next_page["points"] == [{"selector": selector("way1-rise"), "targeted_count": 0},
                                    {"selector": selector("way2-rise"), "targeted_count": None}]
    native = project / "ut_project" / NEW / "coverage.dat"
    saved = native.read_bytes()
    native.write_bytes(saved.replace(b"way0-rise' 1", b"way0-rise' 7"))
    tampered = preview.invoke(args)
    assert not tampered["ok"] and "changed" in tampered["error"], tampered
    native.write_bytes(saved)
    result = tool.invoke({"coverage_batch": batch})
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT", result
    assert result["pending_coverage"] == [selector("way1-rise"), selector("way2-rise")]
    assert result["pending_coverage_total"] == 2 and not calls
    assert read_run_state(project, "ut_project", "Block") == state
    pending = {**selector("way2-rise"), "reason": "Way 2 requires a separate protocol configuration",
               "evidence": "inputs/interface.md"}
    sign(project, NEW, {"way0-rise": 1, "way1-rise": 1, "way2-rise": 0, "known": 2, "unrelated": 0}, full=False)
    denied = tool.invoke({"coverage_batch": {**batch, "deferred": [{**pending, "evidence": "missing.md"}]}})
    assert not denied["ok"] and "evidence" in denied["error"] and not calls
    allowed = tool.invoke({"coverage_batch": {**batch, "deferred": [pending]}})
    assert allowed["ok"] and allowed["full_selection"] and len(calls) == 1, allowed


def test_scoped_preflight_reuses_justified_baseline_points(project, launch_gate, contract_writer):
    """The delta preview and launch gate agree which baseline zeros need more work."""
    tool, calls, _, source, batch = launch_gate
    sign(project, OLD, {"way0-rise": 0, "reserved": 0, "known": 2}, full=True, line_counts={10: 2})
    root = project / "ut_project"
    review_path = root / "docs/reviews/Block-stage-evidence.md"
    review = {"kind": "stage_evidence", "dut": "Block", "reviews": {
        "line_coverage": {"run": OLD, "source": "inputs/interface.md", "observation": "Review only enabled modes",
                          "next_action": "Target way 0", "uncovered": [
            {**selector("way0-rise"), "status": "gap", "reason": "Add legal activation for way 0"},
            {**selector("reserved"), "status": "justified", "reason": "Independent contract reserves this encoding"},
        ]}}}
    contract_writer(review_path, review)
    source.write_text(source.read_text() + "\n# cover the legal activation\n")
    sign(project, NEW, {"way0-rise": 1, "reserved": 0, "known": 2}, full=False, line_counts={10: 3})

    preview = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    query = {"view": "delta", "run": NEW, "metric": "toggle", "source": SOURCE}
    closed = preview.invoke(query)
    assert (closed["unverified"], closed["justified_unhit"], closed["pending_coverage_total"]) == (1, 1, 0)
    assert {"selector": selector("reserved"), "targeted_count": 0, "disposition": "justified"} in closed["points"]
    assert "Reuse the baseline review" in closed["next_action"] and not calls

    reserved = review["reviews"]["line_coverage"]["uncovered"][1]
    reserved["status"] = "gap"
    contract_writer(review_path, review)
    reopened = preview.invoke(query)
    assert (reopened["unverified"], reopened["justified_unhit"], reopened["pending_coverage_total"]) == (1, 0, 1)
    assert tool.invoke({"coverage_batch": batch})["pending_coverage"] == [selector("reserved")]
    assert not calls

    reserved["status"] = "justified"
    contract_writer(review_path, review)
    result = tool.invoke({"coverage_batch": batch})
    assert result["ok"] and len(calls) == 1, result


def test_line_batch_checks_the_source_range_across_metrics(project, launch_gate):
    """One newly hit line cannot close a range with other line or toggle gaps."""
    tool, calls, _, source, batch = launch_gate
    later_lines = dict.fromkeys(range(20, 45), 0)
    sign(project, OLD, {"adjacent": 0}, full=True, line_counts={10: 0, 12: 0, **later_lines})
    source.write_text(source.read_text() + "\n# exercise the data path\n")
    sign(project, NEW, {"adjacent": 0}, full=False, line_counts={10: 1, 12: 0, **later_lines})
    filters = {"build": "native", "source": SOURCE}
    scope = {**filters, "line": 10, "end_line": 12}
    first, last = ({"metric": "line", **filters, "line": line} for line in (10, 12))
    batch = {**batch, "expect_hits": [first], "retain_hits": []}

    preview = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    query = {"view": "delta", "run": NEW, **scope}
    line_delta = preview.invoke(query)
    assert line_delta["points"] == [{"selector": first, "targeted_count": 1}, {"selector": last, "targeted_count": 0}]
    assert (line_delta["baseline_zeros"], line_delta["new_hits"], line_delta["unverified"]) == (2, 1, 1)
    toggle_delta = preview.invoke({**query, "metric": "toggle"})
    assert toggle_delta["points"] == [{"selector": selector("adjacent"), "targeted_count": 0}]
    absent = preview.invoke({**query, "metric": "branch"})
    assert absent["baseline_state"] == absent["targeted_state"] == "not_collected"

    source_result = tool.invoke({"coverage_batch": batch})
    assert source_result["pending_coverage_total"] == len(later_lines) + 2 and not calls
    assert len(source_result["pending_coverage"]) == 20 and source_result["pending_coverage"][0] == last
    scoped_batch = {**batch, "scope": [scope]}
    scoped_result = tool.invoke({"coverage_batch": scoped_batch})
    assert scoped_result["pending_coverage"] == [last, selector("adjacent")] and not calls
    omitted = tool.invoke({"coverage_batch": {**batch, "scope": [{**scope, "line": 11}]}})
    assert "expect_hits" in omitted["error"] and not calls
    empty_range = {**scope, "line": 100, "end_line": 101}
    empty = tool.invoke({"coverage_batch": {**batch, "scope": [scope, empty_range]}})
    assert "no baseline counters" in empty["error"] and not calls

    sign(project, NEW, {"adjacent": 2}, full=False, line_counts={10: 1, 12: 2, **later_lines})
    ready = tool.invoke({"coverage_batch": scoped_batch})
    assert ready["ok"] and ready["full_selection"] and len(calls) == 1, ready


def test_native_threshold_controls_the_delta_and_full_preflight(project, launch_gate, contract_writer):
    """A targeted gain can reach the target without forcing optional cases or changing raw counts."""
    tool, calls, _, source, batch = launch_gate
    sign(project, OLD, {"known": 2}, full=True, line_counts={10: 0, 11: 0, 12: 1, 13: 0})
    line_point = {"metric": "line", "build": "native", "source": SOURCE, "line": 10}
    contract_writer(project / "ut_project/docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {
            "run": OLD, "source": "inputs/interface.md", "observation": "Review optional debug and disabled mode",
            "next_action": "Activate the main path", "uncovered": [
                {**line_point, "status": "gap", "reason": "The main path is required"},
                {**line_point, "line": 11, "status": "optional", "reason": "Debug stimulus is optional"},
                {**line_point, "line": 13, "status": "justified", "reason": "The extended mode is disabled"},
            ]}}})
    source.write_text(source.read_text() + "\n# add main path stimulus\n")
    sign(project, NEW, {"known": 2}, full=False, line_counts={10: 1, 11: 0, 12: 0, 13: 0})
    batch = {**batch, "expect_hits": [line_point], "retain_hits": []}
    options = {"ut_native_coverage_thresholds": "default"}
    cfg = tool.manager.cfg
    get_value = cfg.get_value
    cfg.get_value = lambda key, default=None: (Config(options) if key == "runtime_options" else get_value(key, default))
    blocked = tool.invoke({"coverage_batch": batch})
    assert blocked["pending_coverage"] == [{**line_point, "line": 11}] and not calls
    assert blocked["unmet_coverage_targets"]["line"]["effective_coverage"] == 200 / 3
    assert blocked["unmet_coverage_targets"]["line"]["threshold"] == 99
    assert set(blocked["unmet_coverage_targets"]) == {"line"}

    options["ut_native_coverage_thresholds"] = {"line": 60}
    config = Config({"runtime_options": options})
    preview = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=config)
    scope = preview.invoke({"view": "delta", "run": NEW, "source": SOURCE})
    assert scope["new_hits"] == 1 and scope["pending_coverage_total"] == 0
    assert scope["tolerated_unhit"] == scope["justified_unhit"] == 1
    assert scope["projected_target"]["state"] == "met"
    full = tool.invoke({"coverage_batch": batch})
    assert full["ok"] and full["full_selection"] and len(calls) == 1, full


@pytest.mark.parametrize("coverage_gain", [False, True])
def test_random_and_native_changes_publish_one_full(project, launch_gate, contract_writer, coverage_gain):
    """Collect actual random and coverage test nodes before publishing a single full."""
    tool, calls, coverage_stage, source, batch = launch_gate
    sign(project, OLD, {"known": 2}, full=True, line_counts={10: int(not coverage_gain)})
    random_stage = SimpleNamespace(name="generate_random_test_cases")
    coverage_stage.is_skipped = lambda: False
    manager = tool.manager
    manager.stages, manager.stage_index = [random_stage, coverage_stage], 0
    manager.get_current_stage = lambda: manager.stages[manager.stage_index]
    declined = tool.invoke({})
    assert declined["error_code"] == "UT_COVERAGE_PREFLIGHT" and "exact random cases" in declined["next_action"]
    assert not calls

    root = project / "ut_project"
    random_file = source.with_name("test_random.py")
    random_file.write_text('import pytest\n\n@pytest.mark.random\ndef test_random():\n    assert int("2") == 2\n')
    random_node = random_file.relative_to(root).as_posix() + "::test_random"
    directed = tool.invoke({"targets": [random_node]})
    assert directed["ok"] and not directed["full_selection"], directed
    manager.stage_index = 1
    line_point = {"metric": "line", "build": "native", "source": SOURCE, "line": 10}
    batch = {**batch, "expect_hits": [line_point] if coverage_gain else [], "retain_hits": []}
    if coverage_gain:
        source.write_text(source.read_text() + "\n# add independent coverage stimulus\n")
        sign(project, NEW, {"known": 2}, full=False, line_counts={10: 1})
    else:
        sign(project, NEW, {"known": 2}, full=False, line_counts={10: 1}, nodes=(random_node,))
        rejected = tool.invoke({"coverage_batch": batch})
        assert "accepted full baseline review" in rejected["error"] and len(calls) == 1
        contract_writer(root / "docs/reviews/Block-stage-evidence.md", {
            "kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {
                "run": OLD, "source": "inputs/interface.md", "observation": "The baseline has no zero points",
                "next_action": "Publish the random test changes", "uncovered": []}}})
    coverage = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    comparison = coverage.invoke({"run": OLD})
    assert comparison["ok"] and comparison["comparison_baseline"], comparison
    full = tool.invoke({"coverage_batch": batch})
    assert full["ok"] and full["full_selection"] and full["tests"] == {"PASS": 2}, full
    assert len(calls) == 2
    assert tool.invoke({"coverage_batch": batch})["error_code"] == "UT_COVERAGE_PREFLIGHT"
    assert len(calls) == 2


def test_stale_target_returns_before_launch(project, launch_gate):
    """A previously signed probe does not confirm later input edits."""
    tool, calls, _, source, batch = launch_gate
    sign(project, NEW, {"way0-rise": 1, "known": 2}, full=False)
    source.write_text(source.read_text() + "\n# changed again\n")
    result = tool._run(coverage_batch=batch)
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT" and "stale" in result["error"]
    assert not calls


def test_same_inputs_require_reusing_the_full_baseline(project, launch_gate):
    tool, calls, _, _, batch = launch_gate
    sign(project, OLD, {"way0-rise": 0, "known": 1}, full=True)
    sign(project, NEW, {"way0-rise": 1, "known": 1}, full=False)
    assert "reuse" in tool._run(coverage_batch=batch)["error"]
    assert not calls


def test_targeted_and_noncoverage_stages_still_launch(launch_gate):
    tool, calls, stage, _, _ = launch_gate
    targeted = tool._run(targets=[NODE])
    assert targeted["ok"] and f"CoverageInfo(view='delta', run={targeted['run']!r})" in targeted["next_action"]
    stage.name = "other_stage"
    assert tool._run()["ok"]
    assert len(calls) == 2


def test_late_source_mismatch_preserves_pointer(project, launch_gate, monkeypatch):
    sign(project, NEW, {"way0-rise": 1}, full=False)
    before = read_run_state(project, "ut_project", "Block")
    monkeypatch.setattr("toffee_ut.runner.execute", lambda *a, **k: pytest.fail("started pytest"))
    assert run_tests(project, "Block", expected_sources={"stale": "value"})["error_code"] == "UT_COVERAGE_PREFLIGHT"
    assert read_run_state(project, "ut_project", "Block") == before


@pytest.mark.parametrize("launch_gate", [1, 2], indirect=True)
def test_full_rerun_requires_current_parameters_and_reuses_unaffected_full(project, launch_gate):
    """Reuse an unaffected test and require each new parameter at the selected seed."""
    tool, calls, _, source, batch = launch_gate
    root = project / "ut_project"
    unaffected = source.with_name("test_independent.py")
    unaffected.write_text('def test_stable():\n    assert int("1") == 1\n')
    stable = unaffected.relative_to(root).as_posix() + "::test_stable"
    sign(project, OLD, {"way0-rise": 0, "known": 1}, full=True, nodes=(NODE, stable))
    source.write_text(source.read_text() + '''
@pytest.mark.parametrize("value", [1, 2], ids=["one::nested", "two"])
def test_added(value):
    assert value > 0
''')
    added = source.relative_to(root).as_posix() + "::test_added"
    missing = [f"{added}[one::nested]", f"{added}[two]"]
    sign(project, NEW, {"way0-rise": 1, "known": 1}, full=False)
    assert run_tests(project, "Block", targets=missing, seed=8)["ok"]
    calls.clear()
    result = tool.invoke({"coverage_batch": batch})
    assert result["error_code"] == "UT_COVERAGE_PREFLIGHT" and not calls, result
    assert result["missing_nodeids"] == missing and result["missing_total"] == 2
    assert run_tests(project, "Block", targets=missing, seed=7)["ok"]
    calls.clear()
    full = tool.invoke({"coverage_batch": batch})
    assert full["ok"] and full["tests"] == {"PASS": 4}, full
    assert len(calls) == 1


def test_first_coverage_full_can_establish_a_baseline(project, launch_gate):
    """A coverage task starting without any published full can collect its first baseline."""
    tool, calls, _, _, _ = launch_gate
    (project / "ut_project/results/Block-runs.json").unlink()
    first = tool.invoke({})
    assert first["ok"] and first["full_selection"], first
    assert len(calls) == 1
    assert tool.invoke({})["error_code"] == "UT_COVERAGE_PREFLIGHT"
    assert len(calls) == 1


def test_plugin_workflow_enables_preflight():
    config = Path(__file__).resolve().parents[1] / "src/toffee_ut/workflows/ut.yaml"
    data = yaml.safe_load(config.read_text())
    assert data["runtime_options"]["ut_coverage_batch_preflight"] is True


def test_mcp_schema_exposes_exact_point_members_without_refs():
    schema = to_mcp_tool(RunToffee()).parameters
    assert '"$ref"' not in json.dumps(schema)
    batch = next(item for item in schema["properties"]["coverage_batch"]["anyOf"] if item.get("type") == "object")
    assert set(batch["required"]) == {"baseline", "targeted", "expect_hits", "retain_hits"}
    assert set(batch["properties"]["expect_hits"]["items"]["properties"]) == set(selector("bit"))
    assert set(batch["properties"]["scope"]["items"]["required"]) == {"build", "source", "line", "end_line"}
    assert set(batch["properties"]["deferred"]["items"]["properties"]) == {*selector("bit"), "reason", "evidence"}
