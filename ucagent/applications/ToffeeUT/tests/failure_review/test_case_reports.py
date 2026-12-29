"""Per-case failure report naming and evidence validation, using synthetic evidence only."""

from copy import deepcopy

import pytest

from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.failure_review.report_index import case_report_identity
from toffee_ut.verification_report.summary import delivery_data, summarize
from toffee_ut.tools import UTProject
from ucagent.util.config import Config


@pytest.mark.parametrize("name,expected", [
    ("BUG-001-CASE-001-队列恢复/report.md", ("001", "001", "队列恢复")),
    ("BUG-001-CASE-001-参数[stall-1]/report.md", ("001", "001", "参数[stall-1]")),
    ("BUG-001-CASE-001-has space/report.md", None),
    ("BUG-12-CASE-34-two-words/report.md", ("12", "34", "two-words")),
    ("BUG-1-CASE-001-short-bug/report.md", None),
    ("BUG-001-CASE-1-short-case/report.md", None),
    ("BUG-001-CASE-001-/report.md", None),
    ("bug-001-CASE-001-lowercase/report.md", None),
    ("BUG-００１-CASE-001-fullwidth/report.md", None),
    ("BUG-001-CASE-001-not-markdown.txt", None),
])
def test_case_report_identity_is_parsed_from_its_path(tmp_path, name, expected):
    """BUG/CASE ids are decoded from the directory, never YAML."""
    result = case_report_identity(tmp_path / "docs/bugs/open" / name)
    if expected is None:
        assert result is None
    else:
        assert (result["bug"], result["case"], result["description"]) == expected


def make_failing(case):
    """Turn the synthetic PASS case into a real call-phase FAIL without simulating a DUT."""
    case["status"] = "FAIL"
    case["phases"]["call"].update(outcome="failed", failure="Synthetic call-phase mismatch")
    return case


def write_report(writer, root, name, node, **fields):
    """Write one current issue record with an exact single nodeid and no invented YAML identity."""
    data = {"kind": "issue", "run": fields.pop("run", "results/unit-audit-only"),
            "nodeids": [node], "classification": "unconfirmed",
            "evidence": "Original call-phase diagnostic", "next_action": "Review the exact node",
            **fields}
    path = root / "docs/bugs/open" / name
    writer(path, data)
    return path


def test_invalid_case_entry_blocks_delivery_without_rewriting(project, checked_evidence):
    path = project / "ut_project/docs/bugs/open/unfinished"
    path.mkdir(parents=True)
    with pytest.raises(ValueError, match="unfinished"):
        delivery_data(project, "Block", "ut_project")
    for phase in ("triage", "final"):
        result = audit_project(project, "Block", phase=phase)
        assert not result["ok"] and "unfinished" in result["error"]
    assert path.is_dir() and not list(path.iterdir())


def test_one_case_report_per_exact_node_with_a_shared_bug_number(project, checked_evidence, audit_case_writer):
    """Suspected-related cases share BUG ids but never one report; each node owns one CASE."""
    root = project / "ut_project"
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    other = node + "[stall-3]"
    checked_evidence["cases"]["cases"][other] = make_failing(deepcopy(case))
    make_failing(case)
    first = write_report(audit_case_writer, root, "BUG-007-CASE-001-first/report.md", node)
    second = write_report(audit_case_writer, root, "BUG-007-CASE-002-second/report.md", other)
    data = delivery_data(project, "Block", "ut_project")
    assert data["issue_problems"] == [] and data["unclassified_failures"] == []
    assert [(issue["bug"], issue["case"]) for issue in data["issues"]] == [("007", "001"), ("007", "002")]
    assert not any(key in first.read_text() for key in ("kind: issue", "## 机器关联"))
    summarize(project, "Block", "ut_project")
    report = (project / "ut_project/docs/Report.md").read_text()
    for path in (first, second):
        assert f"({path.relative_to(root / 'docs').as_posix()})" in report
    assert "共用 BUG 编号不代表根因已经确认" in report
    assert audit_project(project, "Block", phase="triage")["ok"]
    assert audit_project(project, "Block", phase="final")["ok"]
    # Narrowing the optional follow-up must never repair a broken full delivery.
    from toffee_ut.checkers.project_audit import StageCheckContext

    (root / 'results/case-reviews' / first.parent.name / 'original.json').unlink()
    cfg = Config({'runtime_options': {'ut_case_followup': 'reproduce', 'ut_followup_cases': [other]}})
    blocked = StageCheckContext.from_config(project, 'ut_project', 'Block', 'final', cfg).check()
    assert not blocked['ok'] and blocked['error_code'] == 'UT_TRIAGE_CASE_REPORT_INVALID', blocked
    assert 'original.json' in blocked['observed']['problems'][0]
    assert 'ut_review_cases' not in str(blocked) and 'ut_followup_cases' in blocked['next_action']


def test_duplicate_current_open_classification_for_the_same_node_is_rejected(
        project, checked_evidence, audit_case_writer):
    """The same run/node may have only one current open case report."""
    root = project / "ut_project"
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    make_failing(case)
    write_report(audit_case_writer, root, "BUG-007-CASE-001-first/report.md", node)
    write_report(audit_case_writer, root, "BUG-007-CASE-002-second/report.md", node)
    data = delivery_data(project, "Block", "ut_project")
    assert len(data["issues"]) == 1
    assert len(data["issue_problems"]) == 1 and "已由" in data["issue_problems"][0]
    assert not audit_project(project, "Block", phase="triage")["ok"]


def test_multi_node_report_cannot_be_published(project, checked_evidence, audit_case_writer):
    root = project / "ut_project"
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    other = node + "[second]"
    checked_evidence["cases"]["cases"][other] = make_failing(deepcopy(case))
    make_failing(case)
    path = root / "docs/bugs/open/BUG-001-CASE-001-multi/report.md"
    import json
    audit_case_writer(path, {"kind": "issue", "run": "results/unit-audit-only", "nodeids": [node],
                             "classification": "unconfirmed", "evidence": "Failure",
                             "next_action": "Review exact case"})
    receipt = root / "results/case-reviews" / path.parent.name / "original.json"
    record = json.loads(receipt.read_text())
    record["issue"]["nodeids"].append(other)
    receipt.write_text(json.dumps(record))
    data = delivery_data(project, "Block", "ut_project")
    assert data["issues"] == [] and len(data["issue_problems"]) == 1
    assert set(data["unclassified_failures"]) == {node, other}


def test_duplicate_current_bug_case_ids_are_rejected(project, checked_evidence, audit_case_writer):
    """Two current failing-node reports cannot share one BUG/CASE pair."""
    root = project / "ut_project"
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    other = node + "[second]"
    checked_evidence["cases"]["cases"][other] = make_failing(deepcopy(case))
    make_failing(case)
    first = write_report(audit_case_writer, root, "BUG-007-CASE-001-first/report.md", node)
    second = write_report(audit_case_writer, root, "BUG-007-CASE-001-second/report.md", other)
    data = delivery_data(project, "Block", "ut_project")
    assert data['issues'] == [] and set(data['unclassified_failures']) == {node, other}
    assert len(data['issue_problems']) == 2 and all('使用了同一个 BUG/CASE 编号' in problem for problem in data['issue_problems'])
    assert first.read_bytes() and second.read_bytes()
    for row in checked_evidence['cases']['cases'].values():
        row['status'] = 'PASS'
        row['phases']['call']['outcome'] = 'passed'
    data = delivery_data(project, 'Block', 'ut_project')
    assert data['issue_problems'] and data['status'] == 'INCOMPLETE'


def test_historical_closed_record_is_read_only_alongside_new_case(project, checked_evidence, audit_case_writer):
    """A prior run stays readable and the new run does not reuse its CASE number."""
    root = project / "ut_project"
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    make_failing(case)
    history = root / "docs/bugs/closed/BUG-007-CASE-001-same-case/report.md"
    audit_case_writer(history, {"kind": "issue", "run": "results/older-run", "nodeids": [node],
                              "classification": "ruled-out", "evidence": "Historical record",
                              "next_action": "No current action"})
    before = history.read_bytes()
    current = write_report(audit_case_writer, root, "BUG-007-CASE-002-new-run/report.md", node)
    data = delivery_data(project, "Block", "ut_project")
    assert data["issue_problems"] == []
    assert [(issue["bug"], issue["case"], issue["state"]) for issue in data["issues"]] == [("007", "002", "open")]
    assert history.read_bytes() == before and current.read_bytes()


def test_selftest_fail_also_requires_its_own_case_report(project, checked_evidence, audit_case_writer):
    """Infrastructure selftest FAILs are exact failing nodes, not exempt from per-case reports."""
    root = project / "ut_project"
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    case["selftest"] = True
    case["roles"] = ["envcheck"]
    make_failing(case)
    data = delivery_data(project, "Block", "ut_project")
    assert data["unclassified_failures"] == [node] and data["issue_problems"] == []
    for phase in ("triage", "final"):
        result = audit_project(project, "Block", phase=phase)
        assert not result["ok"] and result["error_code"] == "UT_TRIAGE_UNCLASSIFIED_FAILURES"
        assert result["observed"]["nodeids"] == [node] and result["next_action"]
    write_report(audit_case_writer, root, "BUG-001-CASE-001-selftest/report.md", node)
    data = delivery_data(project, "Block", "ut_project")
    assert data["issue_problems"] == [] and data["unclassified_failures"] == []
    assert data["case_counts"]["selftest"] == {"total": 1, "outcomes": {"FAIL": 1}}


def test_case_publisher_declares_formal_roots(project):
    """Formal CASE paths route generic writes to the publication and review tools."""
    from ucagent.core.tools.fileops import EditTextFile
    publisher = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    writer = EditTextFile(str(project), write_dirs=["ut_project"])
    writer.protected_artifacts = publisher.managed_artifacts
    report = "ut_project/docs/bugs/open/BUG-001-CASE-001-example/report.md"
    result = writer.invoke({"path": report, "content": ""})
    assert result.startswith("[ERROR]") and "export_case" in result
    assert not (project / report).exists()
    for relative in ('results/Block-runs.json', 'results/case-reviews/BUG-001-CASE-001-example/reproduce.json',
                     'results/some-run/receipt.json', 'docs/bugs/closed/BUG-001-CASE-001-example/report.md'):
        path = f'ut_project/{relative}'
        result = writer.invoke({'path': path, 'content': '{}'})
        assert result.startswith('[ERROR]') and 'ReviewUTCase' in result
        assert not (project / path).exists()
