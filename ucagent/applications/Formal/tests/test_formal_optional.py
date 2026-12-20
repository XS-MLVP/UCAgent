"""Check optional counterexample tests and static links against actual published Formal evidence."""
from pathlib import Path
from textwrap import indent

import pytest

from formal.checkers import CounterexampleTestgenChecker, StaticFormalBugLinkageChecker
from formal.skills.lib.formal_tools import extract_static_bugs
from test_formal_reports import _complete_bug, run_reports


@pytest.fixture
def reported(run_reports):
    """Create one verified RTL_BUG and its matching BG-FORMAL-001 report."""
    run, paths = run_reports
    run(status="Fail")
    _complete_bug(paths)
    return paths


def _test_source(body, cleanup="dut.Finish()", before="dut = DUTBlock()"):
    """Create a complete test without executing any submitted Python."""
    return ("from Block import DUTBlock\n\ndef test_cex_ck_equal():\n"
            + indent(before, "    ") + "\n    try:\n        dut.x.value = 1\n        dut.Step(1)\n"
            + indent(body, "        ") + "\n    finally:\n" + indent(cleanup, "        ") + "\n")


@pytest.mark.parametrize("body", [
    "assert dut.y.value == 1",
    "actual = dut.y.value\nassert actual == 1",
    "actual = dut.y.S()\nassert (actual & 1) == 1",
    "assert dut.y[0] == 1",
    "if True:\n    assert dut.y.value == 1",
])
def test_counterexample_observes_dut_output(reported, body):
    """Both direct and saved pin observations in a protected block must work."""
    Path(reported.test_file).write_text(_test_source(body))
    passed, result = CounterexampleTestgenChecker("Block").set_workspace(reported.workspace).do_check()
    assert passed, result


@pytest.mark.parametrize("source", [
    _test_source("answer = True\nassert answer"),
    _test_source("actual = dut.y.value\nactual = True\nassert actual"),
    _test_source("assert dut.x.value == 1"),
    _test_source("assert dut.no_such_pin.value == 1"),
    _test_source("assert other.y.value == 1"),
    _test_source("assert True or dut.y.value == 1"),
    _test_source("assert dut.y.value == dut.y.value"),
    _test_source("return\nassert dut.y.value == 1"),
    _test_source("raise RuntimeError()\nassert dut.y.value == 1"),
    _test_source("if False:\n    assert dut.y.value == 1"),
    _test_source("for i in range(0):\n    assert dut.y.value == 1"),
    _test_source("if False and foo():\n    assert dut.y.value == 1"),
    _test_source("if 1 == 2:\n    assert dut.y.value == 1"),
    _test_source("def nested():\n    assert dut.y.value == 1"),
    _test_source("assert dut.y.value == 1", before="return"),
    _test_source("assert dut.y.value == 1", cleanup="other.Finish()"),
    _test_source("assert dut.y.value == 1", cleanup="if False:\n    dut.Finish()"),
    _test_source("assert dut.y.value == 1", cleanup="if enabled:\n    dut.Finish()"),
    _test_source("assert dut.y.value == 1", cleanup="dut.Finish()\nreturn"),
    _test_source("assert dut.y.value == 1", cleanup="return\ndut.Finish()"),
    _test_source("assert dut.y.value == 1", cleanup="pass") + "    try:\n        pass\n    finally:\n        dut.Finish()\n",
])
def test_counterexample_rejects_unreachable_or_unrelated_evidence(reported, source):
    """Names, constants, and unreachable code cannot substitute for an actual DUT read."""
    Path(reported.test_file).write_text(source)
    passed, result = CounterexampleTestgenChecker("Block").set_workspace(reported.workspace).do_check()
    assert not passed and "test_cex_ck_equal" in result["details"], result


@pytest.mark.parametrize("content,expected", [
    (None, "Missing"),
    ("", "Missing"),
    ("<BG-STATIC-1>\nNo link", "Missing LINK-BUG"),
    ("<BG-STATIC-1>\n<BG-STATIC-2>\n<LINK-BUG-[BG-FORMAL-001]>", "BG-STATIC-1"),
    ("<BG-STATIC-1>\n<LINK-BUG-[BG-FORMAL-999]>", "BG-FORMAL-999"),
    ("<BG-STATIC-1>\n<LINK-BUG-[BG-TBD]>", "BG-TBD"),
    ("<BG-STATIC-1>\n<LINK-BUG-[BG-NA]>\n<LINK-BUG-[BG-FORMAL-001]>", "Multiple"),
    ("<BG-STATIC-1>\n<LINK-BUG-[BG-FORMAL-001][BG-FORMAL-001]>", "Duplicate"),
    ("<BG-STATIC-1>\n<LINK-BUG-[BG-FORMAL-001][BG-FORMAL-999]>", "BG-FORMAL-999"),
    ("<BG-STATIC-1>\n<LINK-BUG-[BG-NA]>\n<BG-STATIC-1>\n<LINK-BUG-[BG-NA]>", "Duplicate"),
    ("<LINK-BUG-[BG-NA]>\n<BG-STATIC-1>\n<LINK-BUG-[BG-NA]>", "before"),
    ("<BG-STATIC-1-NO-BUG>\n<LINK-BUG-[BG-FORMAL-001]>", "BG-NA"),
])
def test_static_links_need_a_current_target_per_finding(reported, content, expected):
    """Missing, ambiguous and noncurrent links must identify the affected finding."""
    if content is not None:
        Path(reported.static_doc).write_text(content)
    passed, result = StaticFormalBugLinkageChecker("Block").set_workspace(reported.workspace).do_check()
    assert not passed and expected in result["details"], result


def test_static_links_are_bounded_by_entries_and_rechecked_after_publication(reported):
    """A long entry and adjacent findings must work without sharing or reusing stale links."""
    Path(reported.static_doc).write_text(
        "### <BG-STATIC-1> Output\n" + "Long description. " * 60 + "\n<LINK-BUG-[BG-FORMAL-001]>\n"
        "### <BG-STATIC-2> Reset\n<LINK-BUG-[BG-NA]>\n"
        "### <BG-STATIC-3-NO-BUG> Clock\n<LINK-BUG-[BG-NA]>\n")
    checker = StaticFormalBugLinkageChecker("Block").set_workspace(reported.workspace)
    passed, result = checker.do_check()
    assert passed, result
    assert result["statistics"]["Confirmation Rate"] == "50.0%"
    assert result["statistics"]["No Bug"] == 1
    Path(reported.bug_report).write_text("Unverified report")
    assert not checker.do_check()[0]


def test_static_no_bug_without_a_published_defect(run_reports):
    """Explicit absence is valid only when there is no corresponding formal defect to report."""
    run, paths = run_reports
    run()
    Path(paths.static_doc).write_text("<BG-STATIC-1-NO-BUG>\n<LINK-BUG-[BG-NA]>\n")
    checker = StaticFormalBugLinkageChecker("Block").set_workspace(paths.workspace)
    passed, result = checker.do_check()
    assert passed, result
    assert result["statistics"]["No Bug"] == 1
    assert result["statistics"]["Confirmation Rate"] == "N/A"
    Path(paths.static_doc).write_text("<BG-STATIC-1>\n<LINK-BUG-[BG-FORMAL-001]>\n")
    assert not checker.do_check()[0]


def test_one_link_can_reference_multiple_current_defects(tmp_path):
    """A single association tag may name several independently verified bugs."""
    path = tmp_path / "static.md"
    path.write_text("<BG-STATIC-1>\n<LINK-BUG-[BG-FORMAL-001][BG-FORMAL-003]>\n")
    result = extract_static_bugs(str(path), bug_ids={"BG-FORMAL-001", "BG-FORMAL-003"})
    assert len(result["confirmed"]) == 1
