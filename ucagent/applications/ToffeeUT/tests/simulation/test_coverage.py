"""Native metric separation and required coverage closure, without compiling a DUT."""

from copy import deepcopy
from pathlib import Path

import pytest
from toffee.coverage.rtl import from_verilator_dat

from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.verification_report.summary import delivery_data
from toffee_ut.simulation.native_coverage import (
    DEFAULT_NATIVE_THRESHOLDS,
    collection_issues,
    coverage_data,
    native_points,
)
from toffee_ut.workspace.paths import digest
from toffee_ut.tools import CoverageInfo, UTProject
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import Config


def test_collection_issues_require_line_and_explicit_metrics():
    """Missing required counters invalidate cached execution evidence, not its percentages."""
    counters = {metric: {"state": "not_collected"} for metric in ("line", "branch", "toggle")}
    assert collection_issues(counters) == ["line"]
    assert collection_issues(counters, {"branch": 99}) == ["line", "branch"]

    counters["line"] = {"state": "collected", "missing_builds": ["build-a"]}
    assert collection_issues(counters) == ["line"]
    counters["line"]["missing_builds"] = []
    counters["toggle"] = {"state": "collected"}
    assert collection_issues(counters, "default") == []


def test_native_line_branch_toggle_are_distinct_and_gaps_block_delivery(project, checked_evidence, contract_writer, monkeypatch):
    """Listing a gap is not closing it, and a toggle hit cannot inflate physical lines."""
    data = checked_evidence
    monkeypatch.setattr("toffee_ut.checkers.rules.line_coverage.current_run", lambda *args, **kwargs: data)
    data["record"]["line_coverage_required"] = True
    native = Path(data["manifest"]["artifacts"][0]["path"])
    native.write_bytes(b"# SystemC::Coverage-3\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x022\x01t\x02line' 7\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x021\x01t\x02toggle\x01o\x02data[0]' 9\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x021\x01t\x02branch\x01o\x02true' 0\n")
    data["manifest"]["artifacts"][0]["sha256"] = digest(native)
    report = coverage_data(project, "ut_project", "Block", data)
    assert report["line"]["found"] == 2 and report["line"]["coverage"] == 50
    assert report["toggle"]["coverage"] == 100 and report["branch"]["coverage"] == 0
    assert delivery_data(project, "Block", "ut_project")["status"] == "INCOMPLETE"
    entry = {"source": "inputs/interface.md#contract", "run": data["record"]["run"],
             "observation": "Review actual uncovered physical lines", "next_action": "Fix the legal stimulus gap",
             "uncovered": [{"source": "inputs/Block.sv", "line": 1, "status": "gap", "reason": "Required path not exercised"},
                           {**report["branch"]["uncovered"][0], "metric": "branch", "status": "justified",
                            "reason": "This branch alternative is outside the independently declared fixture contract"}]}
    path = project / "ut_project/docs/reviews/Block-stage-evidence.md"
    contract_writer(path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": entry}})
    summary = delivery_data(project, "Block", "ut_project")
    assert "native_line_coverage_review_gaps" in summary["problems"] and summary["status"] == "INCOMPLETE"
    assert not audit_project(project, "Block", phase="line_coverage")["ok"]
    final = audit_project(project, "Block", phase="final")
    assert not final["ok"] and final["error_code"] == "UT_FINAL_NATIVE_COVERAGE"
    assert "CoverageInfo" in final["next_action"]
    entry["uncovered"][0].update(status="justified", reason="Independent contract excludes the unreachable fixture branch")
    contract_writer(path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": entry}})
    assert audit_project(project, "Block", phase="line_coverage")["ok"]
    assert delivery_data(project, "Block", "ut_project")["status"] == "PASS"
    for change in ({"run": "results/other"}, {"uncovered": []}, {"source": "missing.md"},
                   {"source": path.relative_to(project).as_posix()}):
        contract_writer(path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {**entry, **change}}})
        assert not audit_project(project, "Block", phase="line_coverage")["ok"]
        assert delivery_data(project, "Block", "ut_project")["status"] == "INCOMPLETE"


def test_missing_coverage_and_wrong_dut_do_not_become_full_coverage(project, checked_evidence, monkeypatch):
    """Absent line data stays unmeasured and another DUT's counters are ignored."""
    artifact = checked_evidence["manifest"]["artifacts"][0]
    native = Path(artifact["path"])
    native.write_bytes(b"# SystemC::Coverage-3\n")
    artifact["sha256"] = digest(native)
    report = coverage_data(project, "ut_project", "Block", checked_evidence)
    assert report["line"]["state"] == "not_collected" and report["line"]["coverage"] is None
    other = deepcopy(checked_evidence)
    other["manifest"]["artifacts"][0]["build"]["name"] = "DUTOther"
    assert coverage_data(project, "ut_project", "Block", other)["builds"] == 0
    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", lambda *args, **kwargs: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    assert to_mcp_tool(tool).parameters["additionalProperties"] is False
    result = tool._run(metric="toggle", limit=1)
    assert result["ok"] and result["metrics"]["toggle"]["state"] == "not_collected"


def test_native_threshold_only_tolerates_reviewed_optional_gaps(project, checked_evidence, contract_writer, monkeypatch):
    """One policy drives the stage, delivery, raw reporting and a configured missing metric."""
    data = checked_evidence
    monkeypatch.setattr("toffee_ut.checkers.rules.line_coverage.current_run", lambda *args, **kwargs: data)
    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", lambda *args, **kwargs: data)
    data["record"]["line_coverage_required"] = True
    artifact = data["manifest"]["artifacts"][0]
    native = Path(artifact["path"])
    native.write_bytes(b"# SystemC::Coverage-3\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x021\x01t\x02line' 2\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x022\x01t\x02line\x01S\x023-4' 1\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x025\x01t\x02line\x01S\x026-7' 0\n")
    artifact["sha256"] = digest(native)
    path = project / "ut_project/docs/reviews/Block-stage-evidence.md"
    uncovered = [
        {"source": "inputs/Block.sv", "line": 5, "status": "justified", "reason": "Disabled configuration"},
        {"source": "inputs/Block.sv", "line": 6, "status": "optional", "reason": "Secondary debug path is optional in this configuration"},
        {"source": "inputs/Block.sv", "line": 7, "status": "gap", "reason": "Required data path still needs stimulus"},
    ]
    review = {"kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {
        "source": "inputs/interface.md", "run": data["record"]["run"], "observation": "Review the configured paths",
        "next_action": "Cover all required paths", "uncovered": uncovered}}}
    contract_writer(path, review)
    thresholds = {"line": 60}
    required = audit_project(project, "Block", phase="line_coverage", thresholds=thresholds)
    assert not required["ok"] and required["observed"]["gap_points"] == 1
    assert required["observed"]["targets"]["line"]["state"] == "met"

    uncovered[2].update(status="optional", reason="Separate diagnostic experiment outside required scenarios")
    contract_writer(path, review)
    cfg = Config({"write_dirs": ["ut_project"], "runtime_options": {"ut_native_coverage_thresholds": thresholds}})
    args = {"workspace": str(project), "project": "ut_project", "dut": "Block", "cfg": cfg}
    tool = CoverageInfo(**args)
    info = tool.invoke({})
    assert info["metrics"]["line"]["coverage"] == 4 * 100 / 7
    target = info["targets"]["line"]
    assert target == {"threshold": 60, "state": "met", "effective_coverage": 4 * 100 / 6,
                      "eligible_points": 6, "justified_points": 1, "optional_points": 2}
    assert info["review"]["tolerated_total"] == 2 and info["review"]["state"] == "complete"
    assert audit_project(project, "Block", phase="line_coverage", thresholds=thresholds)["ok"]
    project_tool = UTProject(**args)
    output = project_tool.invoke({"action": "summary"})
    assert output["ok"] and output["status"] == "PASS", output
    assert "57.14% | 66.67% | 1 | 2 | 60% (met)" in (project / "ut_project/docs/Report.md").read_text()
    final = project_tool.invoke({"action": "audit", "phase": "final"})
    assert final["ok"] and final["verification_status"] == "PASS", final

    for too_strict in (None, {"line": 70}):
        blocked = audit_project(project, "Block", phase="line_coverage", thresholds=too_strict)
        assert not blocked["ok"] and blocked["observed"]["gap_points"] == 2
        final = audit_project(project, "Block", phase="final", thresholds=too_strict)
        assert not final["ok"] and final["error_code"] == "UT_FINAL_NATIVE_COVERAGE"
        assert "CoverageInfo" in final["next_action"]
    missing = audit_project(project, "Block", phase="line_coverage", thresholds={**thresholds, "branch": 0})
    assert missing["issue_kind"] == "coverage_metric_not_collected"


def test_default_thresholds_cover_available_metrics(project, checked_evidence, contract_writer):
    """Toggle meets its default at exactly 90%; a missing branch is not an explicit requirement."""
    data = checked_evidence
    data['record']['line_coverage_required'] = True
    artifact = data["manifest"]["artifacts"][0]
    native = Path(artifact["path"])
    toggles = [f"\x01f\x02inputs/Block.sv\x01l\x021\x01page\x02v_toggle\x01o\x02bit{bit}" for bit in range(10)]
    native.write_bytes(native.read_bytes() + b"".join(f"C '{point}' {int(bit > 0)}\n".encode()
                                                      for bit, point in enumerate(toggles)))
    artifact["sha256"] = digest(native)
    path = project / "ut_project/docs/reviews/Block-stage-evidence.md"
    contract_writer(path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"line_coverage": {
        "source": "inputs/interface.md", "run": data["record"]["run"], "observation": "Nine of ten toggle points hit",
        "next_action": "Keep the optional debug bit visible in the report", "uncovered": [
            {"metric": "toggle", "source": "inputs/Block.sv", "line": 1, "point": toggles[0],
             "status": "optional", "reason": "This debug bit is outside the required scenarios"},
        ]}}})
    defaults = coverage_data(project, "ut_project", "Block", data, thresholds="default")
    assert defaults["review"]["state"] == "complete"
    assert defaults["targets"]["line"]["threshold"] == DEFAULT_NATIVE_THRESHOLDS["line"]
    assert defaults["targets"]["toggle"]["threshold"] == defaults["targets"]["toggle"]["effective_coverage"] == 90
    assert defaults["targets"]["branch"]["state"] == "not_collected"

    explicit = coverage_data(project, "ut_project", "Block", data, thresholds={"branch": 99, "toggle": 90})
    assert explicit["review"]["issue_kind"] == "coverage_metric_not_collected"
    native.write_bytes(native.read_bytes() + b"C '\x01f\x02inputs/Block.sv\x01l\x021\x01page\x02v_branch\x01o\x02true' 1\n")
    artifact["sha256"] = digest(native)
    branch = coverage_data(project, "ut_project", "Block", data, thresholds="default")["targets"]["branch"]
    assert branch["threshold"] == DEFAULT_NATIVE_THRESHOLDS["branch"] and branch["state"] == "met"


def test_verilator_projection_matches_toffee_24_and_keeps_exact_points(project, checked_evidence):
    """Use exact DAT coordinates for gates and match the upstream report's metric basis."""
    artifact = checked_evidence["manifest"]["artifacts"][0]
    path = Path(artifact["path"])
    path.write_bytes(b"# SystemC::Coverage-3\r\n\r\n# sample\r\n"
        b"C '\x01f\x02rtl/a.sv\x01l\x0210\x01page\x02v_line/Adder\x01S\x0211-13,17' 2\r\n"
        b"C '\x01f\x02rtl/a.sv\x01l\x0213\x01t\x02line\x01S\x0214-15' 0\r\n"
        b"C '\x01f\x02rtl/a.sv\x01l\x0215\x01t\x02branch\x01S\x0213,15-16' 3\r\n"
        b"C '\x01f\x02rtl/a.sv\x01l\x0220\x01t\x02toggle\x01page\x02v_line/Adder' 9\r\n"
        b"C '\x01f\x02rtl/a.sv\x01l\x0221\x01t\x02expr' 7\r\n"
        b"C '\x01f\x02rtl/a.sv\x01l\x0222\x01t\x02fsm_arc' 8\r\n"
        b"C '\x01f\x02rtl/b.sv\x01l\x0210\x01t\x02line' 1\r\n")
    artifact["sha256"] = digest(path)
    points, artifacts, _ = native_points(project, "ut_project", "Block", checked_evidence)
    assert artifacts == [str(path)]
    assert {(row["source"], row["line"]): row["count"] for row in points["line"]} == {
        **{("rtl/a.sv", line): 2 for line in (10, 11, 12, 17)},
        ("rtl/a.sv", 13): 3, ("rtl/a.sv", 14): 0, ("rtl/a.sv", 15): 3, ("rtl/a.sv", 16): 3, ("rtl/b.sv", 10): 1,
    }
    assert points["branch"][0]["point"] == "\x01f\x02rtl/a.sv\x01l\x0215\x01t\x02branch\x01S\x0213,15-16"
    assert points["toggle"][0]["line"] == 20
    upstream = from_verilator_dat(path, name="Block")["metrics"]
    for metric, rows in points.items():
        assert (upstream[metric]["covered"], upstream[metric]["total"]) == (sum(row["count"] > 0 for row in rows), len(rows))


@pytest.mark.parametrize("content,error", [
    (b"broken", "文件头"),
    (b"# SystemC::Coverage-3\nC 'no count' -1\n", "记录"),
    (b"# SystemC::Coverage-3\n" + b"C '\x01t\x02toggle' 0\n" * 2, "重复"),
    (b"# SystemC::Coverage-3\nC '\x01f\x02rtl/a.sv\x01l\x021\x01t\x02line\x01S\x027-3' 1\n", "行段"),
])
def test_invalid_dat_cannot_supply_coverage(project, checked_evidence, content, error):
    """Reject corrupt run counters without treating them as empty coverage."""
    artifact = checked_evidence["manifest"]["artifacts"][0]
    path = Path(artifact["path"])
    path.write_bytes(content)
    artifact["sha256"] = digest(path)
    with pytest.raises(ValueError, match=error):
        native_points(project, "ut_project", "Block", checked_evidence)
