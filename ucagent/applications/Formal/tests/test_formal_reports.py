"""Exercise measured COI, proof-backed summaries and report publication."""

from pathlib import Path

import pytest

from formal.checkers import (
    BugReportConsistencyChecker, CoverageAnalysisChecker, EnvironmentAnalysisChecker, FormalSummaryChecker,
    PlanningStructureChecker, ScriptGenerationChecker,
)
from formal.skills.lib import formal_tools
from formal.skills.lib.models import FormalRecords


@pytest.fixture
def run_reports(tmp_path, monkeypatch):
    """Render the real design and substitute only the unavailable FormalMC executable."""
    rtl = tmp_path / "Block/Block.sv"
    rtl.parent.mkdir()
    rtl.write_text("module Block(input logic x, output logic y); assign y=x; endmodule")
    proof = ScriptGenerationChecker("Block").set_workspace(tmp_path)
    paths = proof.paths
    points = [
        dict(id="CK-EQUAL", style="Comb", description="Output matches input", sva_body="y == x;"),
        dict(id="CK-HIGH", style="Cover", description="Can be high", sva_body="y == 1;"),
    ]
    records = FormalRecords(
        dut="Block", spec=dict(function_groups=[dict(id="FG-IO", functions=[
            dict(id="FC-WIRE", check_points=points)])]),
        planning=dict(project_overview="Wire", design_spec_analysis={}, complexity={},
                      verification_scope={"included": ["Equality"]}, strategy=["Proof"],
                      risks=[dict(risk="Vacuity", mitigation="Cover high")], deliverables=["SVA"]),
        summary=dict(core_function="Wire", overall_result="Equality checked",
                     completeness=dict(safety="Equality", liveness="Combinational", cover="High"),
                     coi_assessment=dict(unreachable_notes=[]), severe_bugs=[],
                     acceptance_conclusion="Review the proof and coverage below."),
    )
    formal_tools.save_records(paths.records_yaml, records)

    def run(coverage="Nets: 18/20 90.0%", status="Pass"):
        def execute(cmd, exec_dir, timeout, on_start):
            Path(paths.log).write_text(f"1 Block_wrapper.u_checker.A_CK_EQUAL : {status}\n"
                                       "2 Block_wrapper.u_checker.C_CK_HIGH : Pass\n")
            if coverage is not None:
                Path(paths.fanin).parent.mkdir(exist_ok=True)
                Path(paths.fanin).write_text(coverage)
            return True, "", "", ""

        monkeypatch.setattr(formal_tools, "run_formal_command_sync", execute)
        passed, result = proof.do_check()
        assert passed, result
        monkeypatch.setattr(formal_tools, "run_formal_command_sync",
                            lambda *args: pytest.fail("Reporting must not create a different proof"))

    return run, paths


def _complete_bug(paths, severity="MEDIUM"):
    """Classify the actual failure, fill its scaffold and publish the corresponding report."""
    analysis = EnvironmentAnalysisChecker("Block").set_workspace(paths.workspace)
    passed, result = analysis.do_check()
    assert not passed and "A_CK_EQUAL" in str(result), result
    records = formal_tools.load_records(paths.records_yaml)
    entry, = records.analysis.fa_entries
    assert "property CK_EQUAL;" in entry.sva_code
    entry.resolution = "RTL_BUG"
    entry.analysis = "Observed y=0 when the independent input x was 1."
    formal_tools.save_records(paths.records_yaml, records)
    passed, result = analysis.do_check()
    assert passed, result
    report = BugReportConsistencyChecker("Block").set_workspace(paths.workspace)
    passed, result = report.do_check()
    assert not passed and "BG-FORMAL-001" in str(result), result
    records = formal_tools.load_records(paths.records_yaml)
    bug, = records.bugs
    assert bug.ck_id == "CK-EQUAL"
    bug.fc_id, bug.fg_id = "FC-WIRE", "FG-IO"
    bug.rtl_file, bug.rtl_line = "Block/Block.sv", 1
    bug.description = "Output differs from input"
    bug.root_cause = "Incorrect assignment"
    bug.trigger, bug.expected, bug.actual = "x=1", "y=1", "y=0"
    bug.fix, bug.severity, bug.confidence = "Assign x to y", severity, "HIGH"
    formal_tools.save_records(paths.records_yaml, records)
    passed, result = report.do_check()
    assert passed, result
    return records


@pytest.mark.parametrize("report", [
    "Nets: 0/100 100%", "Nets: 2/1 200%", "Nets: 1/1 101%", "Nets: 0/0 0%",
    "Nets: 0/10 0%\nNet: 10/10 100%", "Nets: 5/5 100%\nNets: 5/5 100%",
    "Inputs: 4/4 100%", "Dffs: 1/3 50.0%\nNets: 2/2 100%",
    "Nets: 4/4 100%\nOutputs: 0/1 ?", "Nets: 5/5 100% trailing text",
])
def test_bad_coi_cannot_pass_or_appear_in_summary(run_reports, report):
    """Neither stage may accept conflicting, malformed or missing coverage metrics."""
    run, paths = run_reports
    run(report)
    for cls in (CoverageAnalysisChecker, FormalSummaryChecker):
        passed, diagnostic = cls("Block").set_workspace(paths.workspace).do_check()
        assert not passed and "fanin.rep" in str(diagnostic)
    assert not Path(paths.summary).exists()


def test_threshold_uses_unrounded_counts(run_reports):
    """An honest display rounding up to 90.0% does not qualify for the 90% gate."""
    run, paths = run_reports
    run("Nets: 8996/10000 90.0%\n  - u_dut.retry\n")
    checker = CoverageAnalysisChecker("Block", coi_threshold=90).set_workspace(paths.workspace)
    passed, result = checker.do_check()
    assert not passed and "8996/10000" in result["error"] and "u_dut.retry" in result["error"]
    run("Inputs: 1/3 33.3%\nOutputs: 2/3 66.67%\nDffs: 0/0 0%\nNets: 18/20 90.0%")
    assert checker.do_check()[0]
    assert FormalSummaryChecker("Block").set_workspace(paths.workspace).do_check()[0]
    assert "| Dff | 0 | 0 | 0 | 0.0% |" in Path(paths.summary).read_text()


def test_summary_uses_log_counts_and_rejects_overrides(run_reports):
    """Persisted counters and summary edits cannot turn failures into passes."""
    run, paths = run_reports
    run(status="Fail")
    records = _complete_bug(paths)
    records.run_results.stats["pass_count"] = 9999
    records.run_results.stats["fail_count"] = 0
    records.summary["stats_override"] = {"assert_pass": 9999}
    formal_tools.save_records(paths.records_yaml, records)
    checker = FormalSummaryChecker("Block").set_workspace(paths.workspace)
    passed, diagnostic = checker.do_check()
    assert not passed and "stats_override" in str(diagnostic)
    assert not Path(paths.summary).exists()
    del records.summary["stats_override"]
    formal_tools.save_records(paths.records_yaml, records)
    passed, diagnostic = checker.do_check()
    assert passed, diagnostic
    text = Path(paths.summary).read_text()
    assert "9999" not in text and "| SVA (CK) | 1 | 0 | 1 | 0 |" in text
    assert "| Cover    | 1 | - | - | - | 1/1 |" in text
    assert "| Net | 20 | 18 | 2 | 90.0% |" in text and "| Dff | 未报告" in text


@pytest.mark.parametrize("change", ["none", "log", "fanin", "rtl", "receipt"])
def test_summary_needs_current_proof(run_reports, change):
    """A report cannot rely on stale evidence or quietly launch a replacement proof."""
    run, paths = run_reports
    if change != "none":
        run()
        if change == "receipt":
            Path(paths.workspace, ".ucagent/formal_run.json").unlink()
        elif change == "rtl":
            Path(paths.rtl_dir, "Block.sv").write_text("module Block(input x, output y); assign y=~x; endmodule")
        else:
            with Path(getattr(paths, change)).open("a") as stream:
                stream.write("\n")
    passed, diagnostic = FormalSummaryChecker("Block").set_workspace(paths.workspace).do_check()
    assert not passed and diagnostic["suggestion"]
    assert not Path(paths.summary).exists()


@pytest.mark.parametrize("cls,output", [
    (FormalSummaryChecker, "summary"), (PlanningStructureChecker, "planning"),
    (EnvironmentAnalysisChecker, "analysis"),
])
def test_render_failure_rejects_an_old_report(run_reports, monkeypatch, cls, output):
    """A stale file cannot stand in for a successful render of this check."""
    run, paths = run_reports
    run()
    checker = cls("Block").set_workspace(paths.workspace)
    passed, diagnostic = checker.do_check()
    assert passed, diagnostic
    report = Path(getattr(paths, output))
    assert report.is_file()
    render = formal_tools._render_to_file
    monkeypatch.setattr(formal_tools, "_render_to_file",
                        lambda name, context, target: False if target == str(report) else render(name, context, target))
    passed, diagnostic = checker.do_check()
    assert not passed and report.name in diagnostic["error"]


def test_summary_requires_the_current_high_severity_links(run_reports):
    """Every HIGH defect needs exactly one row tied to the proven failed assertion."""
    run, paths = run_reports
    run(status="Fail")
    records = _complete_bug(paths, severity="HIGH")
    row = dict(bug_id="BG-FORMAL-001", checker_link="A_CK_EQUAL", bug_type="RTL_BUG", desc="Wrong value")
    checker = FormalSummaryChecker("Block").set_workspace(paths.workspace)
    for invalid in ([], [row, row], [dict(row, checker_link="C_CK_HIGH")], [dict(row, bug_id="other")]):
        records.summary["severe_bugs"] = invalid
        formal_tools.save_records(paths.records_yaml, records)
        assert not checker.do_check()[0]
    records.summary["severe_bugs"] = [row]
    formal_tools.save_records(paths.records_yaml, records)
    assert checker.do_check()[0]
    assert "| BG-FORMAL-001 | RTL_BUG | Wrong value | A_CK_EQUAL |" in Path(paths.summary).read_text()
    run(status="Pass")
    assert not checker.do_check()[0]


@pytest.mark.parametrize("field,value", [
    ("overall_result", None), ("completeness", "done"), ("coi_assessment", {}),
    ("severe_bugs", {}), ("stats", {"assert_pass": 42}), ("coverage", {"nets": {}}),
])
def test_summary_rejects_invalid_fields_and_reserved_metrics(run_reports, field, value):
    """Malformed records produce a repairable diagnostic instead of a partial report."""
    _, paths = run_reports
    records = formal_tools.load_records(paths.records_yaml)
    records.summary[field] = value
    formal_tools.save_records(paths.records_yaml, records)
    passed, diagnostic = FormalSummaryChecker("Block").set_workspace(paths.workspace).do_check()
    assert not passed and field in diagnostic["details"] and diagnostic["suggestion"]


@pytest.mark.parametrize("change", ["analysis", "bugs", "both", "report", "missing_report", "unfilled"])
def test_summary_rechecks_classifications_and_published_findings(run_reports, change):
    """A prior bug check must not excuse incomplete or altered evidence at final review."""
    run, paths = run_reports
    run(status="Fail")
    records = _complete_bug(paths)
    if change in ("analysis", "both"):
        records.analysis.fa_entries.clear()
    if change in ("bugs", "both"):
        records.bugs.clear()
    if change == "report":
        Path(paths.bug_report).write_text("An old report")
    if change == "missing_report":
        Path(paths.bug_report).unlink()
    if change == "unfilled":
        records.analysis.fa_entries[0].analysis = "[LLM-TODO]"
    formal_tools.save_records(paths.records_yaml, records)
    passed, diagnostic = FormalSummaryChecker("Block").set_workspace(paths.workspace).do_check()
    assert not passed and diagnostic["suggestion"]
    assert not Path(paths.summary).exists()


@pytest.mark.parametrize("field,value", [
    ("ck_id", "CK-HIGH"), ("fc_id", "FC-UNRELATED"), ("fg_id", "FG-OTHER"), ("rtl_line", 2),
    ("rtl_file", "formal_test/tests/Block_checker.sv"), ("severity", "SEVERE"),
    ("property", "C_CK_HIGH"), ("confidence", "[LLM-TODO]"), ("actual", ""),
])
def test_bug_reports_reject_unrelated_or_incomplete_findings(run_reports, field, value):
    """Only selected RTL and the exact specification path can identify a finding."""
    run, paths = run_reports
    run(status="Fail")
    records = _complete_bug(paths)
    setattr(records.bugs[0], field, value)
    formal_tools.save_records(paths.records_yaml, records)
    for cls in (BugReportConsistencyChecker, FormalSummaryChecker):
        passed, diagnostic = cls("Block").set_workspace(paths.workspace).do_check()
        assert not passed and diagnostic["suggestion"]


def test_bug_line_must_be_an_integer(run_reports):
    """A YAML flag cannot silently become the first line of the RTL file."""
    run, paths = run_reports
    run(status="Fail")
    records = _complete_bug(paths).model_dump()
    records["bugs"][0]["rtl_line"] = True
    formal_tools.save_records(paths.records_yaml, records)
    assert not BugReportConsistencyChecker("Block").set_workspace(paths.workspace).do_check()[0]


@pytest.mark.parametrize("change", ["rtl", "property"])
def test_unchanged_labels_require_review_when_proof_inputs_change(run_reports, change):
    """An updated design or property invalidates old conclusions while preserving the findings."""
    run, paths = run_reports
    run(status="Fail")
    records = _complete_bug(paths)
    previous = records.analysis.fa_entries[0].analysis
    previous_id = records.run_results.proof_id
    if change == "rtl":
        Path(paths.rtl_dir, "Block.sv").write_text("module Block(input x, output y); assign y=~x; endmodule")
    else:
        records.spec.function_groups[0].functions[0].check_points[0].sva_body = "y != x;"
        formal_tools.save_records(paths.records_yaml, records)
    run(status="Fail")
    analysis = EnvironmentAnalysisChecker("Block").set_workspace(paths.workspace)
    bug = BugReportConsistencyChecker("Block").set_workspace(paths.workspace)
    summary = FormalSummaryChecker("Block").set_workspace(paths.workspace)
    assert not summary.do_check()[0]
    assert not bug.do_check()[0]
    assert not analysis.do_check()[0]
    records = formal_tools.load_records(paths.records_yaml)
    entry, = records.analysis.fa_entries
    assert previous_id != entry.proof_id and previous in entry.analysis and "[LLM-TODO]" in entry.analysis
    if change == "property":
        assert "y != x;" in entry.sva_code
    entry.analysis = "Rechecked the same label against the changed proof."
    formal_tools.save_records(paths.records_yaml, records)
    assert analysis.do_check()[0]
    assert not bug.do_check()[0]
    records = formal_tools.load_records(paths.records_yaml)
    assert "Output differs" in records.bugs[0].description and "[LLM-TODO]" in records.bugs[0].description
    records.bugs[0].description = "Rechecked the RTL defect under the new conditions."
    formal_tools.save_records(paths.records_yaml, records)
    assert bug.do_check()[0] and summary.do_check()[0]


def test_tt_requires_justification_and_current_status(run_reports):
    """FIXED is only valid once the proof no longer reports the vacuity."""
    run, paths = run_reports
    run(status="TRIVIALLY_TRUE")
    checkers = [cls("Block", accepted_ratio_threshold=100).set_workspace(paths.workspace)
                for cls in (EnvironmentAnalysisChecker, BugReportConsistencyChecker, FormalSummaryChecker)]
    assert not checkers[0].do_check()[0]
    records = formal_tools.load_records(paths.records_yaml)
    entry, = records.analysis.tt_entries
    entry.root_cause = "DESIGN_EXPECTED"
    for entry.action, entry.analysis in (("FIXED", "No longer vacuous."), ("ACCEPTED", ""), (None, "Unresolved")):
        formal_tools.save_records(paths.records_yaml, records)
        for checker in checkers:
            assert not checker.do_check()[0]
    entry.action, entry.analysis = "ACCEPTED", "The selected configuration permanently disables this branch."
    formal_tools.save_records(paths.records_yaml, records)
    for checker in checkers:
        assert checker.do_check()[0]
    assert not FormalSummaryChecker("Block", accepted_ratio_threshold=50).set_workspace(paths.workspace).do_check()[0]
    run(status="Pass")
    records = formal_tools.load_records(paths.records_yaml)
    records.analysis.tt_entries[0].action = "FIXED"
    formal_tools.save_records(paths.records_yaml, records)
    for checker in checkers:
        assert checker.do_check()[0]


@pytest.mark.parametrize("bad_id", ["bad", "TT-001", "FA-0", "FA-000"])
def test_invalid_historical_analysis_id_is_actionable(run_reports, bad_id):
    """Detect broken IDs before allocating a new row or writing the YAML."""
    run, paths = run_reports
    run(status="Fail")
    records = formal_tools.load_records(paths.records_yaml).model_dump()
    records["analysis"] = {"fa_entries": [{"id": bad_id, "prop_name": "A_CK_OTHER"}]}
    formal_tools.save_records(paths.records_yaml, records)
    before = Path(paths.records_yaml).read_bytes()
    passed, result = EnvironmentAnalysisChecker("Block").set_workspace(paths.workspace).do_check()
    assert not passed and bad_id in result["details"] and "fa_entries" in result["details"]
    assert Path(paths.records_yaml).read_bytes() == before


def test_summary_rechecks_exact_coverage_threshold(run_reports):
    """A valid report can still be below the required COI threshold."""
    run, paths = run_reports
    run("Nets: 8996/10000 90.0%")
    passed, diagnostic = FormalSummaryChecker("Block", coi_threshold=90).set_workspace(paths.workspace).do_check()
    assert not passed and "8996/10000" in diagnostic["details"]
    assert not Path(paths.summary).exists()
    assert FormalSummaryChecker("Block", coi_threshold=89.96).set_workspace(paths.workspace).do_check()[0]


@pytest.fixture
def invoke_skill(run_reports, monkeypatch):
    """Run the packaged script entry points in the verification workspace."""
    import json
    import runpy
    import sys
    import ucagent

    _, paths = run_reports
    snapshot = Path(paths.workspace, ".ucagent/runtime_config.json")
    snapshot.parent.mkdir(exist_ok=True)
    snapshot.write_text(json.dumps(dict(
        schema_version=1, DUT=paths.dut, OUT=paths.out, runtime_options={},
        ucagent_python_path=str(Path(ucagent.__file__).resolve().parent.parent))))
    monkeypatch.setenv("UCAGENT_WORKSPACE", paths.workspace)
    monkeypatch.chdir(paths.workspace)
    monkeypatch.setattr(sys, "path", sys.path.copy())

    def invoke(name, *args):
        script = Path(formal_tools.__file__).resolve().parents[1] / name
        monkeypatch.setattr(sys, "argv", [str(script), *args])
        runpy.run_path(str(script), run_name="__main__")

    return invoke


@pytest.mark.parametrize("script,args", [
    ("env_analysis.py", ["-mode", "update"]),
    ("update_analysis.py", ["-action", "show"]),
])
def test_analysis_skills_require_current_proof(run_reports, invoke_skill, capsys, script, args):
    """An absent or changed proof must not change YAML or silently start a new run."""
    run, paths = run_reports
    command = f"sva-audit/scripts/{script}"
    records = Path(paths.records_yaml)
    for state in ("missing", "changed"):
        if state == "changed":
            run(status="Fail")
            Path(paths.log).write_text("1 Block_wrapper.u_checker.A_CK_EQUAL : Pass\n")
        before = records.read_bytes()
        with pytest.raises(SystemExit) as exc:
            invoke_skill(command, *args)
        assert exc.value.code and "Run Check" in capsys.readouterr().err
        assert records.read_bytes() == before
    run(status="Fail")
    invoke_skill(command, *args)
    analysis = formal_tools.load_records(paths.records_yaml).analysis
    assert [entry.prop_name for entry in analysis.fa_entries] == ["A_CK_EQUAL"]


def test_analysis_skill_fills_only_after_validating_arguments(run_reports, invoke_skill):
    """Never commit partial field changes from a failed script call."""
    run, paths = run_reports
    run(status="Fail")
    records = Path(paths.records_yaml)
    before = records.read_bytes()
    command = ["sva-audit/scripts/update_analysis.py", "-type", "fa", "-id", "FA-001",
               "-analysis", "Evidence from the failed equality proof", "-resolution"]
    with pytest.raises(SystemExit) as exc:
        invoke_skill(*command, "invalid")
    assert exc.value.code and records.read_bytes() == before
    invoke_skill(*command, "RTL_BUG")
    assert EnvironmentAnalysisChecker("Block").set_workspace(paths.workspace).do_check()[0]


def test_invalid_yaml_survives_skill_and_checker(run_reports, invoke_skill, capsys):
    """An invalid RTL location must not reset the entire proof during a summary edit."""
    run, paths = run_reports
    run(status="Fail")
    records = _complete_bug(paths).model_dump()
    records["bugs"][0]["rtl_line"] = True
    formal_tools.save_records(paths.records_yaml, records)
    before = Path(paths.records_yaml).read_bytes()
    with pytest.raises(SystemExit) as exc:
        invoke_skill("summary/scripts/update_summary.py", "-action", "set", "-path", "core_function", "-value", "New")
    assert exc.value.code and "bugs.0.rtl_line" in capsys.readouterr().err
    passed, result = FormalSummaryChecker("Block").set_workspace(paths.workspace).do_check()
    assert not passed and "bugs.0.rtl_line" in result["details"]
    assert Path(paths.records_yaml).read_bytes() == before


def test_config_skill_can_edit_and_show_the_selected_environment(run_reports, invoke_skill, capsys):
    """Exercise the actual script entry point and preserve the specification."""
    _, paths = run_reports
    script = "env-config/scripts/update_extra_config.py"
    invoke_skill(script, "-action", "set", "-path", "tcl.timeout", "-value", "321")
    invoke_skill(script, "-action", "show")
    assert "timeout: 321" in capsys.readouterr().out
    records = formal_tools.load_records(paths.records_yaml)
    assert records.spec and records.extra_config == {"tcl": {"timeout": 321}}


def test_failed_serialization_preserves_records(run_reports):
    """Publishing a failed YAML edit must not truncate the previous proof."""
    import yaml

    _, paths = run_reports
    path = Path(paths.records_yaml)
    before = path.read_bytes()
    with pytest.raises(yaml.representer.RepresenterError):
        formal_tools.save_records(paths.records_yaml, {"unsupported": object()})
    assert path.read_bytes() == before
    assert not list(path.parent.glob(f"{path.name}.*"))


@pytest.mark.parametrize("threshold", [-1, 101, float("nan")])
def test_acceptance_threshold_is_a_percentage(threshold):
    with pytest.raises(ValueError, match="accepted_ratio_threshold"):
        EnvironmentAnalysisChecker("Block", accepted_ratio_threshold=threshold)
