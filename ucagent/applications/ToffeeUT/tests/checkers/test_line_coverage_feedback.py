"""Coverage-stage feedback directs work without changing acceptance."""

import pytest

from toffee_ut.checkers.rules import line_coverage


@pytest.mark.parametrize("error, expected", [
    (FileNotFoundError("missing latest"), "run_required"),
    (line_coverage.RunSourceStale("changed inputs"), "run_required"),
    (line_coverage.RunNotApplicable("changed runtime"), "run_required"),
    (ValueError("Run receipt is missing or changed"), "run_invalid"),
])
def test_missing_or_invalid_run_feedback(monkeypatch, error, expected):
    def read(*args, **kwargs):
        raise error

    monkeypatch.setattr(line_coverage, "current_run", read)
    result = line_coverage.check(None, "Block", "ut_project")
    assert not result["ok"] and result["issue_kind"] == expected
    assert result["impact"]
    assert ("RunToffee()" in result["next_action"]) is (expected == "run_required")


def test_missing_run_feedback_names_the_expected_receipt(monkeypatch):
    """A missing run names a concrete receipt instead of leaving the reader with only prose."""
    def read(*args, **kwargs):
        raise FileNotFoundError("missing latest")

    monkeypatch.setattr(line_coverage, "current_run", read)
    result = line_coverage.check(None, "Block", "ut_project")
    assert result["artifact"] == "ut_project/results/Block-runs.json"


@pytest.mark.parametrize("kind", ["review_stale", "selector_mismatch", "review_incomplete", "coverage_gaps"])
def test_review_feedback_reuses_verified_run(monkeypatch, kind):
    monkeypatch.setattr(line_coverage, "current_run", lambda *args, **kwargs: {"record": {"run": "results/current"}})
    monkeypatch.setattr("toffee_ut.simulation.native_coverage.coverage_data", lambda *_, **kwargs: {"review": {
        "state": "invalid", "issue_kind": kind, "error": "example", "location": "line:test.sv:10",
        "unreviewed_by_metric": {"line": 1},
    }})
    result = line_coverage.check(None, "Block", "ut_project")
    assert not result["ok"] and result["issue_kind"] == kind
    assert result["location"] == "line:test.sv:10"
    assert result["observed"]["run"] == "results/current"
    if kind == "coverage_gaps":
        assert "RunToffee()" in result["next_action"]
    else:
        assert "RunToffee()" not in result["next_action"]


def test_stale_source_diagnostic_separates_recorded_specs_from_review_notes(monkeypatch):
    def read(*args, **kwargs):
        raise line_coverage.RunSourceStale("changed inputs", ("docs/spec/verification/Block.md",))

    monkeypatch.setattr(line_coverage, "current_run", read)
    result = line_coverage.check(None, "Block", "ut_project")
    assert not result["ok"] and result["observed"] == {
        "changed_inputs": ["docs/spec/verification/Block.md"], "changed_total": 1}
    assert "docs/reviews" in result["next_action"] and "再只更新审阅" in result["next_action"]
