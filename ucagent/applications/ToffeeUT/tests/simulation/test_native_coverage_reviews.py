"""Verify native coverage review groups against synthetic zero-point counters."""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest
from toffee.coverage.rtl import from_vcs_json

from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.verification_report.summary import delivery_data
from toffee_ut.checkers import ToffeeUTChecker
from toffee_ut.simulation.native_coverage import coverage_data
from toffee_ut.handoff import ToffeeUTHandoff
from toffee_ut.workspace.paths import digest, source_identity, write_json
from toffee_ut.verification_report.rendering import render_summary
from toffee_ut.tools import CoverageInfo
from ucagent.core.stage.work import StageWork, StageWorkLoop
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import Config


@pytest.fixture(scope="session", autouse=True)
def isolated_plugin_imports():
    """Assert that this entire regression session imports the isolated plugin, not live code."""
    yield
    root = Path(__file__).resolve().parents[2] / "src"
    for name, module in tuple(sys.modules.items()):
        if name == "toffee_ut" or name.startswith("toffee_ut."):
            filename = getattr(module, "__file__", None)
            assert filename and Path(filename).resolve().is_relative_to(root), (name, filename)


def point_bytes(metric, line, identity, count=0):
    """Encode one native DAT point as fixture input, without simulator construction."""
    return f"C '\x01f\x02inputs/Block.sv\x01l\x02{line}\x01page\x02v_{metric}\x01o\x02{identity}' {count}\n".encode()


def group(metric, line, build="unit-only"):
    """Declare one exact source-line zero-set selector, not a coverage exclusion."""
    return {"metric": metric, "build": build, "source": "inputs/Block.sv", "line": line,
            "group": {"scope": "source-line"}, "status": "justified",
            "reason": "Independent synthetic contract excludes this configuration at this exact location"}


@pytest.fixture
def native_review(project, checked_evidence, contract_writer, monkeypatch):
    """Extend the shared checked-evidence fixture with physical lines and separate metrics."""
    data = checked_evidence
    data["record"]["line_coverage_required"] = True
    artifact = data["manifest"]["artifacts"][0]
    native = Path(artifact["path"])
    with native.open("wb") as stream:
        stream.write(b"# SystemC::Coverage-3\n")
        stream.write(point_bytes("line", 1, "cold"))
        stream.write(point_bytes("line", 10, "executed", 5))
        for metric, line, count in (("branch", 10, 3), ("toggle", 10, 4), ("toggle", 11, 2)):
            for index in range(count):
                stream.write(point_bytes(metric, line, f"bit[{index}]"))
        stream.write(point_bytes("toggle", 12, "already-hit", 8))
    artifact["sha256"] = digest(native)
    entry = {"run": data["record"]["run"], "source": "inputs/interface.md",
             "observation": "Review every collected metric without modifying native counters",
             "next_action": "Retain the independent fixture scope and any unresolved gaps",
             "uncovered": [{"metric": "line", "build": "unit-only", "source": "inputs/Block.sv", "line": 1,
                            "status": "justified", "reason": "Independent fixture excludes this physical line"},
                           group("branch", 10), group("toggle", 10), group("toggle", 11)]}
    def inspection_run(*args, **kwargs):
        """Refresh fixture-only expected digests so parser tests can vary their counters."""
        for row in data["manifest"]["artifacts"]:
            row["sha256"] = digest(row["path"])
        return data

    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", inspection_run)
    monkeypatch.setattr("toffee_ut.checkers.rules.line_coverage.current_run", inspection_run)
    return {"workspace": project, "data": data, "native": native, "entry": entry, "writer": contract_writer,
            "fixture_run": inspection_run}


def save_review(fixture):
    """Write only the temporary fixture's maintained review document."""
    path = fixture["workspace"] / "ut_project/docs/reviews/Block-stage-evidence.md"
    fixture["writer"](path, {"kind": "stage_evidence", "dut": "Block",
                            "reviews": {"line_coverage": fixture["entry"]}})


def inspect_review(fixture):
    """Read the fixture's real counter files through the production parser."""
    return coverage_data(fixture["workspace"], "ut_project", "Block", fixture["fixture_run"]())


@pytest.fixture
def handoff(native_review, publish_full):
    """Record temporary synthetic counters, using the real receipt validator at handoff."""
    fixture = native_review
    workspace, data = fixture["workspace"], fixture["data"]
    project = workspace / "ut_project"
    results = project / "results"
    run = project / data["record"]["run"]
    node, = data["cases"]["cases"]
    cases = {**data["cases"], "collection": [node], "errors": [], "collect_only": False,
             "exitstatus": 0, "counts": {"PASS": 1}, "deselected": [], "requested_seed": data['record']['seed']}
    manifest = {**data["manifest"], "state": "committed", "coverage_complete": True,
                "tests": cases["counts"], "pytest_exitstatus": 0}
    for artifact in manifest["artifacts"]:
        artifact["sha256"] = digest(artifact["path"])
        if "build" in artifact:
            artifact["build"]["files"] = {name: digest(name) for name in artifact["build"]["files"]}
    write_json(run / "cases.json", cases)
    write_json(run / "manifest.json", manifest)
    identity = source_identity(project, workspace)
    receipt = {**data["record"], "schema_version": 3,
               "files": {"cases.json": digest(run / "cases.json"),
               "manifest.json": digest(run / "manifest.json")}, "waveforms": {}, "extra_inputs": [],
               "source_after": identity, "returncode": 0}
    publish_full(receipt)
    save_review(fixture)
    stages = []
    for phase in ("line_coverage", "final"):
        checker = ToffeeUTChecker(phase, dut="Block")
        checker.workspace = workspace
        stages.append(SimpleNamespace(name=phase, checker=[checker], is_reached=lambda: True,
                                      is_skipped=lambda: False))
    work = StageWork(workspace, "Block")
    hook = ToffeeUTHandoff()
    manager = SimpleNamespace(stages=stages, stage_index=1, stage_work=work,
                              runtime_hooks=[hook], last_check_info={"check_pass": False,
                              "failure_summary": {"stage_index": 1}})

    def set_item(state, item_id):
        work.update(stages, 1, state, item_id, "fixture observation", "inputs/interface.md")

    def row(state, item_id, **fields):
        return {"state": state, "id": item_id, "source": "inputs/interface.md#scope",
                "observation": "Exact fixture case",
                **fields}

    def save_items(*rows):
        reviews = project / "docs/reviews"
        fixture["writer"](reviews / "Block-handoff-inventory.md", {
            "kind": "handoff_inventory", "schema_version": 2, "dut": "Block", "run": receipt["run"],
             "scope_review": "Fixture reviewed the report, recorded cases and all native gap dispositions.",
            "items": list(rows)})

    def decision(loop=None):
        work.update(stages, 1, "review", "", "", "fixture inventory reviewed")
        loop = loop or StageWorkLoop(manager, 3)
        return loop.after_round(loop.before_round(), stalled=False, validated=False)

    set_item("human", "spec-field")
    external = row("external", "spec-field", owner="Protocol owner", missing_input="Versioned R1 mapping",
                   impact="No independent expected result for the reserved encoding")
    save_items(external)
    return SimpleNamespace(**fixture, results=results, receipt=receipt, set_item=set_item,
                           row=row, save_items=save_items, external=external, decision=decision, manager=manager)


@pytest.mark.parametrize('thresholds', ['default', None, {}])
def test_aggregate_only_vcs_gap_needs_assignment(handoff, monkeypatch, thresholds):
    """A cumulative miss without source coordinates cannot disappear at handoff."""
    data = handoff.data
    artifact = data['manifest']['artifacts'][0]
    artifact['build']['simulator'] = 'vcs'
    write_json(handoff.native, {'schema_version': 1, 'simulator': 'vcs', 'success': True, 'errors': [],
                                'metrics': {'line': {'covered': 1, 'total': 2, 'uncovered': 1}}, 'items': []})
    artifact['metrics'] = from_vcs_json(handoff.native, name='DUTBlock')['metrics']
    artifact['sha256'] = digest(handoff.native)
    handoff.entry['uncovered'] = []
    save_review(vars(handoff))
    monkeypatch.setattr('toffee_ut.handoff.current_run', lambda *a, **kw: data)
    handoff.manager.stages[0].checker[0].cfg = Config({'runtime_options': {'ut_native_coverage_thresholds': thresholds}})
    handoff.save_items(handoff.external)
    assert '1 组已审阅的原生 gap 未归到' in handoff.decision()[1]
    handoff.save_items({**handoff.external, 'native_gaps': [{'metric': 'line', 'group': {'scope': 'aggregate'}}]})
    reason, prompt = handoff.decision()
    assert (reason, prompt) == ('human_input_required', None)
    handoff.save_items()
    decision = handoff.decision()
    assert decision[0] is None and '缺少当前外部依赖证据' in decision[1]


def test_reenabled_coverage_requires_a_new_full_at_check_and_handoff(handoff, monkeypatch):
    """Incidental counters from an optional run cannot meet a required collection policy."""
    from toffee_ut.simulation.pytest_runner import current_run

    monkeypatch.setattr('toffee_ut.checkers.rules.line_coverage.current_run', current_run)
    receipt = handoff.results.parent / handoff.receipt['run'] / 'receipt.json'
    write_json(receipt, {**handoff.receipt, 'line_coverage_required': False})
    ok, detail = handoff.manager.stages[0].checker[0].do_check()
    assert not ok and detail['issue_kind'] == 'run_required', detail
    assert 'RunToffee()' in handoff.decision()[1]


def test_index_only_vcs_build_blocks_delivery(native_review):
    """A second selected build has no line credit from the first build's counters."""
    data = native_review['data']
    artifact = data['manifest']['artifacts'][0]
    artifact['build']['simulator'] = 'vcs'
    write_json(native_review['native'], {'schema_version': 1, 'simulator': 'vcs', 'success': True, 'errors': [],
                                        'metrics': {'line': {'covered': 2, 'total': 2, 'uncovered': 0}}, 'items': []})
    artifact['metrics'] = from_vcs_json(native_review['native'], name='DUTBlock')['metrics']
    artifact['sha256'] = digest(native_review['native'])
    data['manifest']['native_builds'] = [artifact['build'], {**artifact['build'], 'build_id': 'no-inputs'}]
    native_review['entry']['uncovered'] = []
    save_review(native_review)
    delivery = delivery_data(native_review['workspace'], 'Block', 'ut_project')
    assert delivery['native_coverage']['line']['missing_builds'] == ['no-inputs']
    assert 'native_line_coverage_not_collected' in delivery['problems']
    assert delivery['status'] != 'PASS'


@pytest.mark.parametrize("kind", ["review_stale", "selector_mismatch", "review_incomplete"])
def test_handoff_rechecks_native_diagnostic_after_report(handoff, kind):
    entry = handoff.entry
    if kind == "review_stale":
        entry["run"] = "results/old"
    elif kind == "selector_mismatch":
        entry["uncovered"][0]["line"] = 71
    else:
        entry["uncovered"].pop()
    save_review(vars(handoff))
    reason, prompt = handoff.decision()
    assert reason is None and kind in prompt and "纯审阅修订无需重跑" in prompt


@pytest.mark.parametrize("registered", [False, True])
def test_handoff_finds_omitted_or_misclassified_facility_work(handoff, registered):
    if registered:
        handoff.set_item("human", "driver-phase")
    candidate = handoff.row("ready", "driver-phase", next_action="Compare the recorded sampling waveform")
    handoff.save_items(handoff.external, candidate)
    loop = StageWorkLoop(handoff.manager, 3)
    handoff.set_item('human', 'spec-field')
    before = digest(handoff.results / "Block-runs.json")
    reason, prompt = handoff.decision(loop)
    assert reason is None and "driver-phase" in prompt and "recorded sampling waveform" in prompt
    if not registered:
        handoff.set_item("ready", "driver-phase")
    handoff.set_item("done", "driver-phase")
    handoff.save_items(handoff.external, handoff.row("done", "driver-phase", result="Verified from recorded waveform"))
    assert handoff.decision(loop) == ("human_input_required", None)
    assert digest(handoff.results / "Block-runs.json") == before


def test_handoff_requires_evidence_for_covered_and_unclassified_gaps(handoff):
    """Reference current gap identities rather than the position or formatting of a review."""
    line = {"metric": "line", "build": "unit-only", "source": "inputs/Block.sv", "line": 1}
    branch = {**line, "metric": "branch", "line": 10, "group": {"scope": "source-line"}}
    for entry in handoff.entry["uncovered"][:2]:
        entry["status"] = "gap"
    save_review(vars(handoff))
    assert "2 组已审阅的原生 gap 未归到" in handoff.decision()[1]
    handoff.save_items({**handoff.external, "native_gaps": [line, line]})
    assert "assigned more than once" in handoff.decision()[1]
    handoff.save_items({**handoff.external, "native_gaps": [line, branch]})
    assert handoff.decision() == ("human_input_required", None)
    handoff.entry["uncovered"].reverse()
    save_review(vars(handoff))
    review = handoff.results.parent / "docs/reviews/Block-stage-evidence.md"
    review.write_text(review.read_text() + "\n")
    assert handoff.decision() == ("human_input_required", None)
    assert inspect_review(vars(handoff))["review"]["state"] == "gaps"
    handoff.entry["uncovered"][-1]["status"] = "justified"
    save_review(vars(handoff))
    assert "not an exact current gap" in handoff.decision()[1]


def test_handoff_does_not_treat_native_review_itself_as_external_gap_evidence(handoff):
    handoff.entry["uncovered"][0].update(status="gap", reason="No legal responder-error case has run yet")
    save_review(vars(handoff))
    review = handoff.results.parent / "docs/reviews/Block-stage-evidence.md"
    handoff.set_item("human", "all-remaining-coverage")
    handoff.save_items(handoff.external, handoff.row(
        "external", "all-remaining-coverage", source=f"{review.relative_to(handoff.workspace)}#uncovered",
        observation="The review includes unimplemented tests", owner="Design",
        missing_input="Decide how to close coverage", impact="All native gaps remain", native_gaps=[{
            "metric": "line", "build": "unit-only", "source": "inputs/Block.sv", "line": 1}]))
    before = {path: digest(path) for path in (review, handoff.results / "Block-runs.json")}
    reason, prompt = handoff.decision()
    assert reason is None and "all-remaining-coverage" in prompt and "独立证据" in prompt
    assert "不把" in prompt and "重跑" in prompt
    assert all(digest(path) == content for path, content in before.items())
    assert inspect_review(vars(handoff))["review"]["state"] == "gaps"


def test_handoff_reports_fence_format_without_requesting_a_new_run(handoff):
    inventory = handoff.results.parent / "docs/reviews/Block-handoff-inventory.md"
    inventory.write_text(inventory.read_text().split("```yaml\n", 1)[1].split("```", 1)[0])
    reason, prompt = handoff.decision()
    assert reason is None and "单个 ```yaml 代码块" in prompt and "不要写成裸 YAML" in prompt


def test_handoff_explains_project_relative_receipt_identity(handoff):
    inventory = handoff.results.parent / "docs/reviews/Block-handoff-inventory.md"
    inventory.write_text(inventory.read_text().replace("run: results/", "run: ut_project/results/"))
    reason, prompt = handoff.decision()
    assert reason is None and "recorded project-relative value: results/unit-audit-only" in prompt


def test_handoff_stall_does_not_turn_into_external_wait(handoff):
    handoff.save_items(handoff.external, handoff.row("stalled", "driver-phase", next_action="Check narrow window"))
    loop = StageWorkLoop(handoff.manager, 3)
    decisions = [handoff.decision(loop) for _ in range(6)]
    assert "验证侧事项 driver-phase 尚停滞" in decisions[0][1]
    assert decisions[-1] == ("checker_stall", None)
    assert all(reason != "human_input_required" for reason, _ in decisions)


def test_handoff_missing_full_directs_independent_execution(handoff):
    """An unregistered archive is not current full evidence; recovery needs no accepted review."""
    latest = handoff.results / "Block-runs.json"
    latest.unlink()
    reason, prompt = handoff.decision()
    assert reason is None and "RunToffee()" in prompt
    assert "无需先完成覆盖审阅" in prompt and "无需 coverage_batch" in prompt
    assert not latest.exists()


def test_handoff_reconciles_the_same_state_that_the_inventory_validates(handoff):
    """Accepted surrounding whitespace cannot send an external or completed item down another branch."""
    done = handoff.row(' done ', 'driver-phase', result='Verified from recorded waveform')
    handoff.set_item('ready', 'driver-phase')
    handoff.set_item('done', 'driver-phase')
    handoff.save_items({**handoff.external, 'state': ' external '}, done)
    assert handoff.decision() == ('human_input_required', None)

    handoff.save_items(handoff.external, {**done, 'state': 'deferred'})
    reason, prompt = handoff.decision()
    assert reason is None and 'driver-phase: invalid state' in prompt


def test_coverage_archive_is_verified_without_reading_or_updating_latest(handoff):
    run = handoff.receipt["run"]
    latest = handoff.results / "Block-runs.json"
    latest.write_text("other latest bytes")
    archive = handoff.results.parent / run / "receipt.json"
    before = digest(archive)
    reply = coverage_tool(vars(handoff))._run(run=run, view="groups")
    assert reply["ok"] and reply["explicit_archive"] and reply["full_selection"] and reply["run"] == run
    assert reply["review"]["state"] == "complete"
    assert latest.read_text() == "other latest bytes" and digest(archive) == before


@pytest.mark.parametrize('conflict', ['coverage_digest', 'source_version'])
def test_archive_rejects_changed_counters_or_inputs(handoff, conflict):
    """Archived coverage must agree with the manifest and describe stable inputs."""
    run = handoff.receipt['run']
    path = handoff.results.parent / run / 'receipt.json'
    receipt = json.loads(path.read_bytes())
    tool = coverage_tool(vars(handoff))
    assert tool.invoke({'run': run})['ok']

    if conflict == 'coverage_digest':
        handoff.native.write_bytes(b'changed counters')
        reason = '原生覆盖工件与运行记录不一致'
    else:
        (handoff.results / 'Block-runs.json').unlink()
        (handoff.results.parent / 'pytest.ini').write_text('[pytest]\n# changed after capture\n')
        reason = '不适用'
    result = tool.invoke({'run': run})
    assert result['error_code'] == 'UT_COVERAGE_INVALID' and reason in result['error'], result


def test_coverage_reuses_run_index_but_reads_changed_review_and_counters(handoff, monkeypatch):
    """A page reuses verified counters; a review edit and a same-size counter edit stay visible."""
    from toffee_ut.workspace import paths
    from toffee_ut.tools.coverage_info import coverage_index
    from toffee_ut.simulation.pytest_runner import current_run

    hashed, indexed = [], []
    index_coverage = coverage_index

    def track_hash(path):
        """Record an actual file read so a second page cannot hide full scans."""
        hashed.append(Path(path))
        return digest(path)

    def track_index(*args, **kwargs):
        """Count the parser and index builds while still using the real loader."""
        indexed.append(True)
        return index_coverage(*args, **kwargs)

    monkeypatch.setattr(paths, "digest", track_hash)
    monkeypatch.setattr("toffee_ut.tools.coverage_info.coverage_index", track_index)
    log = handoff.results.parent / handoff.receipt["run"] / "functional-coverage.json"
    log.write_text("Changed unrelated report")
    tool = coverage_tool(vars(handoff))
    query = {"run": handoff.receipt["run"], "view": "groups", "metric": "toggle", "limit": 1}
    first = tool.invoke(query)
    assert first["ok"] and first["review"]["state"] == "complete", first
    assert hashed.count(handoff.native) == 1 and log not in hashed
    hashed.clear()
    handoff.entry["uncovered"][-1].update(status="gap", reason="Changed review disposition")
    save_review(vars(handoff))
    second = tool.invoke({**query, "offset": first["next_offset"]})
    assert second["ok"] and second["review"]["state"] == "gaps" and second["groups"][0]["line"] == 11
    assert not hashed and len(indexed) == 1

    before = handoff.native.stat()
    raw = handoff.native.read_bytes()
    handoff.native.write_bytes(raw.replace(b"' 0\n", b"' 1\n", 1))
    os.utime(handoff.native, ns=(before.st_atime_ns, before.st_mtime_ns))
    rejected = tool.invoke(query)
    assert not rejected["ok"] and "原生覆盖工件与运行记录不一致" in rejected["error"], rejected
    checked = current_run(handoff.workspace, "ut_project")
    with pytest.raises(ValueError, match="原生覆盖工件与运行记录不一致"):
        coverage_data(handoff.workspace, "ut_project", "Block", checked)


@pytest.mark.parametrize("fault", ["unpublished_stale", "tamper", "wrong_path", "redirected"])
def test_coverage_archive_rejects_invalid_or_stale_receipt(handoff, fault):
    run = handoff.receipt["run"]
    archive = handoff.results.parent / run / "receipt.json"
    if fault == "unpublished_stale":
        (handoff.results / "Block-runs.json").unlink()
        (handoff.results.parent / "pytest.ini").write_text("[pytest]\n# changed since execution\n")
    elif fault == "tamper":
        write_json(archive, {**handoff.receipt, "seed": 99})
    elif fault == "wrong_path":
        run = "results/../results/unit-audit-only"
    else:
        (handoff.results / "alias").symlink_to(archive.parent, target_is_directory=True)
        run = "results/alias"
    reply = coverage_tool(vars(handoff))._run(run=run)
    assert not reply["ok"] and reply["error_code"] == "UT_COVERAGE_INVALID"


def coverage_tool(fixture):
    """Bind the read-only tool to a synthetic workspace and controlled checked receipt."""
    return CoverageInfo(workspace=str(fixture["workspace"]), project="ut_project", dut="Block", cfg=Config({}))


def test_compact_groups_cover_all_and_only_the_location_zero_sets(native_review):
    """Branch/toggle groups close review representation, never alter counters or prove hardware."""
    before = inspect_review(native_review)
    save_review(native_review)
    result = inspect_review(native_review)
    assert result["review"]["state"] == "complete", result["review"]
    assert result["line"]["coverage"] == 50
    assert result["branch"]["coverage"] == 0
    assert result["toggle"]["coverage"] == 100 / 7
    for metric in ("line", "branch", "toggle"):
        assert {key: result[metric][key] for key in ("state", "found", "hit", "coverage", "uncovered")} == {
            key: before[metric][key] for key in ("state", "found", "hit", "coverage", "uncovered")}
    assert audit_project(native_review["workspace"], "Block", phase="line_coverage")["ok"]
    report = delivery_data(native_review["workspace"], "Block", "ut_project")
    assert "not a hardware verdict" in render_summary(report)


def test_unreviewed_metrics_are_counted_independently(native_review):
    """Omitting zero sets returns bounded, metric-specific counts and exact position examples."""
    native_review["entry"]["uncovered"] = native_review["entry"]["uncovered"][:1]
    save_review(native_review)
    review = inspect_review(native_review)["review"]
    assert review["state"] == "invalid"
    assert review["unreviewed_total"] == 9
    assert review["unreviewed_by_metric"] == {"line": 0, "branch": 3, "toggle": 6}
    assert len(review["unreviewed"]) == 3
    assert {row["metric"] for row in review["unreviewed"]} == {"branch", "toggle"}
    assert all(row["build"] == "unit-only" and row["source"] == "inputs/Block.sv" for row in review["unreviewed"])
    assert not audit_project(native_review["workspace"], "Block", phase="line_coverage")["ok"]


@pytest.mark.parametrize("index,metric,count", [(0, "line", 1), (1, "branch", 3), (3, "toggle", 2)])
def test_one_omitted_position_still_blocks_complete_review(native_review, index, metric, count):
    """All other locations being reviewed cannot hide a single remaining metric/location."""
    native_review["entry"]["uncovered"].pop(index)
    save_review(native_review)
    review = inspect_review(native_review)["review"]
    assert review["state"] == "invalid" and review["unreviewed_total"] == count
    assert review["unreviewed_by_metric"][metric] == count


def test_many_unreviewed_locations_have_bounded_examples_and_complete_totals(native_review):
    """Diagnostics do not print every location, but still count all omitted metrics and points."""
    with native_review["native"].open("ab") as stream:
        for line in range(100, 200):
            stream.write(point_bytes("line", line, "executed", 1))
            stream.write(point_bytes("branch", line, "unreviewed"))
            stream.write(point_bytes("toggle", line, "unreviewed"))
    native_review["entry"]["uncovered"] = native_review["entry"]["uncovered"][:1]
    save_review(native_review)
    tool = coverage_tool(native_review)
    page = tool._run(metric="branch", view="groups", limit=5)
    assert page["groups_total"] == 101 and page["uncovered_total"] == 103
    assert len(page["groups"]) == 5
    review = page["review"]
    assert review["state"] == "invalid" and review["unreviewed_total"] == 209
    assert review["unreviewed_by_metric"] == {"line": 0, "branch": 103, "toggle": 106}
    assert len(review["unreviewed"]) == 8
    assert len(json.dumps(page)) < 15_000


def test_group_directory_is_bounded_and_keeps_exact_point_reads(native_review):
    """Directory counts and selectors agree with point pagination and exact-location filters."""
    tool = coverage_tool(native_review)
    first = tool._run(metric="toggle", view="groups", limit=1)
    assert first["ok"], first
    assert first["groups_total"] == 2 and first["uncovered_total"] == 6
    assert len(first["groups"]) == 1 and first["next_offset"] == 1
    second = tool._run(metric="toggle", view="groups", offset=1, limit=1)
    assert second["next_offset"] is None
    rows = first["groups"] + second["groups"]
    assert [row["zero_points"] for row in rows] == [4, 2]
    for row in rows:
        selector = row["selector"]
        assert selector["group"] == {"scope": "source-line"}
        points = tool._run(metric="toggle", build=selector["build"], source=selector["source"],
                           line=selector["line"], limit=200)
        assert points["ok"] and len(points["uncovered"]) == row["zero_points"]
        assert all(point["count"] == 0 for point in points["uncovered"])
    end = tool._run(metric="toggle", view="groups", offset=200)
    assert end["groups"] == [] and end["groups_total"] == 2


@pytest.mark.parametrize("change", [
    {"metric": "line"}, {"metric": "unknown"}, {"metric": []}, {"source": "inputs/*.sv"},
    {"line": 999}, {"line": True}, {"line": 0}, {"line": "10"},
    {"build": "other-build"}, {"build": ""}, {"point": "not-a-point"},
    {"group": {}}, {"group": {"scope": "all"}}, {"group": {"scope": "source-line", "end": 999}},
    {"group": []}, {"group": None}, {"line": 12, "metric": "toggle"},
    {"reason": " "}, {"status": "ignored"}, {"status": []}, {"range": [1, 999]},
])
def test_invalid_or_unknown_group_never_covers_counters(native_review, change):
    """Selectors are finite exact identities, not arbitrary scopes, globs or extra ranges."""
    native_review["entry"]["uncovered"][1].update(change)
    save_review(native_review)
    result = inspect_review(native_review)["review"]
    assert result["state"] == "invalid", result
    assert "branch" in result["error"] or str(change.get("metric", "branch")) in result["error"]
    assert not audit_project(native_review["workspace"], "Block", phase="line_coverage")["ok"]


@pytest.mark.parametrize("kind", ["group-group", "point-group", "group-point", "point-point"])
def test_duplicate_and_overlapping_dispositions_are_invalid(native_review, kind):
    """Every zero point has exactly one disposition even when selector forms are mixed."""
    report = inspect_review(native_review)
    exact = {**report["branch"]["uncovered"][0], "metric": "branch", "status": "justified", "reason": "Fixture only"}
    selector = native_review["entry"]["uncovered"][1]
    pair = {"group-group": [selector, deepcopy(selector)], "point-group": [exact, selector],
            "group-point": [selector, exact], "point-point": [exact, deepcopy(exact)]}[kind]
    native_review["entry"]["uncovered"][1:2] = pair
    save_review(native_review)
    review = inspect_review(native_review)["review"]
    assert review["state"] == "invalid" and "重复或重叠" in review["error"], review


def test_line_stays_individual_and_exact_non_line_points_still_work(native_review):
    """Grouping is not a substitute for reviewing each physical line; exact points remain valid."""
    report = inspect_review(native_review)
    native_review["entry"]["uncovered"] = [native_review["entry"]["uncovered"][0]] + [
        {**row, "metric": metric, "status": "justified", "reason": "Independent fixture restriction"}
        for metric in ("branch", "toggle") for row in report[metric]["uncovered"]]
    save_review(native_review)
    assert inspect_review(native_review)["review"]["state"] == "complete"
    native_review["entry"]["uncovered"][0]["group"] = {"scope": "source-line"}
    save_review(native_review)
    assert inspect_review(native_review)["review"]["state"] == "invalid"


def test_exact_point_error_keeps_the_counter_identity(native_review):
    """A mismatched exact point is identified in the review diagnostic."""
    native_review["entry"]["uncovered"][1].pop("group")
    native_review["entry"]["uncovered"][1]["point"] = "unknown-counter"
    save_review(native_review)
    review = inspect_review(native_review)["review"]
    assert review["state"] == "invalid"
    for value in ("metric=branch", "build=unit-only", "inputs/Block.sv", "line=10", "unknown-counter"):
        assert value in review["error"]


def test_group_gap_blocks_stage_and_delivery_without_changing_raw_coverage(native_review):
    """A known RTL failure is still a gap, not an automatic justification or coverage hit."""
    native_review["entry"]["uncovered"][2].update(status="gap", reason="Blocked by known RTL bug; remains required")
    save_review(native_review)
    report = inspect_review(native_review)
    assert report["review"]["state"] == "gaps" and len(report["review"]["gaps"]) == 1
    assert report["toggle"]["found"] == 7 and report["toggle"]["hit"] == 1
    assert not audit_project(native_review["workspace"], "Block", phase="line_coverage")["ok"]
    assert delivery_data(native_review["workspace"], "Block", "ut_project")["status"] == "INCOMPLETE"


def test_multiple_builds_need_explicit_identity_for_each_selector(native_review):
    """The same source position in two builds is never merged or inferred from its spelling."""
    data = native_review["data"]
    original = data["manifest"]["artifacts"][0]
    second = native_review["native"].parent / "second" / "coverage.dat"
    second.parent.mkdir()
    second.write_bytes(native_review["native"].read_bytes())
    data["manifest"]["artifacts"].append(
        {**original, "path": str(second), "build": {**original["build"], "build_id": "second"}})
    native_review["entry"]["uncovered"] += [
        {**row, "build": "second"} for row in native_review["entry"]["uncovered"]]
    save_review(native_review)
    assert inspect_review(native_review)["review"]["state"] == "complete"
    native_review["entry"]["uncovered"][1].pop("build")
    save_review(native_review)
    review = inspect_review(native_review)["review"]
    assert review["state"] == "invalid" and "build" in review["error"], review
    native_review["entry"]["uncovered"][1]["build"] = "unit-only"
    native_review["entry"]["uncovered"][0].pop("build")
    save_review(native_review)
    assert inspect_review(native_review)["review"]["state"] == "invalid"


@pytest.mark.parametrize("other_build", [False, True])
def test_missing_line_projection_cannot_pass_review(native_review, other_build):
    """Missing source coordinates block the line gate for each affected build."""
    for row in native_review["entry"]["uncovered"]:
        row.pop("build")
    save_review(native_review)
    assert inspect_review(native_review)["review"]["state"] == "complete"
    native = native_review["native"]
    missing = "unit-only"
    if other_build:
        artifacts = native_review["data"]["manifest"]["artifacts"]
        original = artifacts[0]
        native = native.with_name("other.dat")
        missing = "unmapped-build"
        artifacts.append({**original, "path": str(native), "build": {**original["build"], "build_id": missing}})
    native.write_bytes(b"# SystemC::Coverage-3\n" + point_bytes("branch", 0, "unmapped"))
    result = inspect_review(native_review)
    assert result["line"]["state"] == ("collected" if other_build else "not_collected")
    assert result["line"]["missing_builds"] == [missing]
    assert result["targets"]["line"]["state"] == "not_collected"
    assert result["targets"]["line"]["effective_coverage"] is None
    assert result["review"]["issue_kind"] == "coverage_metric_not_collected"


def test_not_collected_metric_cannot_be_reviewed_by_fabricated_group(native_review):
    """An explicit selector cannot invent collection of another metric."""
    native_review["native"].write_bytes(b"# SystemC::Coverage-3\n" + point_bytes("line", 1, "cold"))
    save_review(native_review)
    result = inspect_review(native_review)
    assert result["branch"]["state"] == "not_collected"
    assert result["review"]["state"] == "invalid" and "对不上任何实际零点" in result["review"]["error"]


@pytest.mark.parametrize("change", [{"run": "results/stale"}, {"source": "missing.md"}])
def test_compact_reviews_do_not_bypass_run_or_source_freshness(native_review, change):
    """Compact syntax uses a current run and an existing independent source."""
    native_review["entry"].update(change)
    save_review(native_review)
    assert inspect_review(native_review)["review"]["state"] == "invalid"


def test_tool_keeps_missing_metrics_wrong_dut_and_stale_run_invalid(project, checked_evidence, monkeypatch):
    """The directory view never supplies evidence absent from the checked current run."""
    tool = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", lambda *args, **kwargs: checked_evidence)
    result = tool._run(metric="branch", view="groups")
    assert result["ok"] and result["metrics"]["branch"]["state"] == "not_collected"
    assert result["metrics"]["branch"]["coverage"] is None and result["groups"] == []
    assert result["metrics"]["line"]["state"] == "collected"
    checked_evidence["record"]["dut"] = "Other"
    assert not tool._run(view="groups")["ok"]

    def stale(*args, **kwargs):
        """Replace only reader input, never create or accept a stale receipt."""
        raise ValueError("Run is stale for current sources")

    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", stale)
    assert "stale" in tool._run(view="groups")["error"]


def test_mcp_schema_exposes_one_finite_directory_view(native_review):
    """The read-only MCP schema exposes bounded pagination and exact filters, no alternate selectors."""
    schema = to_mcp_tool(coverage_tool(native_review)).parameters
    assert schema["additionalProperties"] is False
    assert schema["properties"]["view"]["enum"] == ["points", "groups", "delta"]
    assert schema["properties"]["limit"]["maximum"] == 200
    assert {"build", "source", "line", "end_line"} <= schema["properties"].keys()


def test_guide_compact_example_matches_the_same_review_contract(native_review):
    """The complete guide example parses and closes only matching synthetic zero sets."""
    from toffee_ut.workspace.specifications import read_spec
    guide = Path(__file__).parents[2] / "src/toffee_ut/guide_doc/ut_coverage.md"
    example = read_spec(guide, "stage_evidence", "Queue")["reviews"]["line_coverage"]["uncovered"]
    native = native_review["native"]
    native.write_bytes(b"# SystemC::Coverage-3\n" + point_bytes("branch", 42, "alternative")
                       + point_bytes("toggle", 42, "instance-a.bit[0]") + point_bytes("toggle", 42, "instance-b.bit[1]"))
    native_review["entry"]["uncovered"] = [
        {**row, "source": "inputs/Block.sv", "build": "unit-only"} for row in example]
    save_review(native_review)
    assert inspect_review(native_review)["review"]["state"] == "complete"


def test_half_million_points_use_indexed_matching_and_bounded_output(native_review, monkeypatch):
    """Scale is enforced by lookup budgets and compact output, not fragile wall-clock limits."""
    native = native_review["native"]
    with native.open("wb") as stream:
        stream.write(b"# SystemC::Coverage-3\n")
        for index in range(500_000):
            stream.write(point_bytes("branch" if index < 250_000 else "toggle", 10 + index % 64, f"bit[{index}]"))
    entry = native_review["entry"]
    entry["uncovered"] = [{**entry["uncovered"][0], "line": line} for line in range(10, 74)] + [group(metric, line)
        for metric in ("branch", "toggle") for line in range(10, 74)]
    save_review(native_review)
    from toffee_ut.workspace import specifications
    original = specifications.read_spec
    lookups = 0

    class CountedRow(dict):
        """Fail deterministically if matching rescans all points for each disposition."""

        def get(self, *args):
            """Budget review-row lookups independently of CPU speed or test scheduling."""
            nonlocal lookups
            lookups += 1
            assert lookups <= 128 * len(entry["uncovered"]), "Quadratic review-row matching"
            return super().get(*args)

    def counted(*args, **kwargs):
        """Preserve real YAML parsing, instrumenting only the review disposition mappings."""
        value = original(*args, **kwargs)
        if value.get("kind") == "stage_evidence":
            review = value["reviews"]["line_coverage"]
            review["uncovered"] = [CountedRow(row) for row in review["uncovered"]]
        return value

    monkeypatch.setattr(specifications, "read_spec", counted)
    start = time.perf_counter()
    report = coverage_data(native_review["workspace"], "ut_project", "Block", native_review["fixture_run"](),
                           directory=("toggle", {}, 0, 10))
    assert lookups > 0
    assert report["review"]["state"] == "complete", report["review"]
    assert report["branch"]["found"] == report["toggle"]["found"] == 250_000
    assert report["directory"]["groups_total"] == 64 and report["directory"]["uncovered_total"] == 250_000
    assert len(report["directory"]["groups"]) == 10
    monkeypatch.setattr("toffee_ut.tools.coverage_info.coverage_data", lambda *args, **kwargs: report)
    page = coverage_tool(native_review)._run(metric="toggle", view="groups", limit=10)
    assert page["groups_total"] == 64 and len(page["groups"]) == 10
    assert len(json.dumps(page)) < 20_000
    import resource
    print({"zero_points": 500_064, "review_rows": len(entry["uncovered"]), "review_lookups": lookups,
           "elapsed_seconds": time.perf_counter() - start, "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
