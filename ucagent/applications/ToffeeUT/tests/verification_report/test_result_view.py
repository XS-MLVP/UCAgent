"""Accepted UT summaries preserve negative evidence, coverage and report links."""
import json

import pytest
from toffee_ut.verification_report.view import result_view


def report():
    node = "tests/test_units.py::test_output"
    failed = {"total": 1, "outcomes": {"FAIL": 1}}
    return {
        "status": "FAIL", "run": "results/test", "failing_nodes": [node],
        "issues": [{"nodeids": [node], "path": "docs/bugs/open/CASE-1.md"}],
        "case_details": {node: {"status": "FAIL", "selftest": False, "phases": {"call": {"outcome": "failed"}}}},
        "case_counts": {"all": failed, "functional": failed, "selftest": {"total": 0, "outcomes": {}}},
        "functional_coverage": {"state": "missing_report"},
        "native_coverage": {"line": {"coverage": 91.5}, "branch": {"coverage": 0}, "toggle": {"coverage": None}},
    }


def test_result_view():
    paths = {"project/docs/delivery-summary.json", "project/docs/bugs/open/CASE-1.md", "project/docs/Report.md"}
    result = result_view(paths, lambda path: json.dumps(report()))
    assert result["status"] == "FAIL"
    assert result["percentages"] == {"功能覆盖率": None, "行覆盖率": 91.5, "分支覆盖率": 0, "翻转覆盖率": None}
    assert result["sections"][-1]["links"] == ["project/docs/bugs/open/CASE-1.md"]
    assert result["sections"][2]["title"] == "设施自检 · 0"
    assert result["report"] == "project/docs/Report.md"
    assert result_view(set(), lambda _: None) is None
    with pytest.raises(ValueError, match="Multiple"):
        result_view(paths | {"docs/delivery-summary.json"}, lambda _: None)


def test_inconsistent_receipts_never_render():
    data = report()
    for change in [{"case_details": {}}, {"case_counts": {}}, {"issues": None},
                   {"functional_coverage": {"state": "complete", "coverage": 101}},
                   {"status": "unexpected"}, {"status": "PASS"}, {"failing_nodes": []},
                   {"case_counts": {**data["case_counts"], "all": {"total": 3, "outcomes": {"FAIL": 1}}}}]:
        with pytest.raises(ValueError):
            result_view({"docs/delivery-summary.json"}, lambda _: json.dumps({**data, **change}))
    with pytest.raises(ValueError):
        result_view({"docs/delivery-summary.json"}, lambda _: "{")
