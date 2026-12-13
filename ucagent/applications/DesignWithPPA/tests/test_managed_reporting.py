"""Exercise the actual managed pytest plugin, subprocesses, and report gates."""

from html import escape
import json
import shutil

import pytest

from design_with_ppa.checkers import DesignRandomTestCasesChecker, RTLBackendBuildChecker, RTLLineCoverageChecker, runtime
from design_with_ppa.consistency import RunDesignConsistency
from design_with_ppa.doc_marks import get_doc_marks, parse_marks_from_file
from design_with_ppa.managed_testing import ManagedDesignRun
from helpers import PLUGIN_SOURCE, _config


@pytest.fixture
def suite(tmp_path):
    """Exercise both backend selections with real parameter IDs and the shipped seed provider."""
    tests = tmp_path / "output/tests"
    tests.mkdir(parents=True)
    shutil.copy(PLUGIN_SOURCE / "design_with_ppa/templates/unit_design/tests/test_utils.py", tests)
    (tests / "conftest.py").write_text(
        '''from design_with_ppa.python_dut import register_managed_test_options as pytest_addoption
from design_with_ppa.checkpoint_coverage import CovGroup
from design_with_ppa.pytest_report import set_func_coverage
import pytest

@pytest.fixture
def env(request):
    group = CovGroup("FG-A")
    group.add_watch_point(None, {"CK-C": lambda _: group.value > 127}, "FC-B")
    yield group
    set_func_coverage(request, [group])
'''
    )
    (tests / "test_dut_random.py").write_text('''import random
import pytest
import test_utils

@pytest.mark.parametrize("seed", [1234, 42], ids=["<tag>&", "test_dut_performance sample"])
def test_random_sequence(env, seed):
    env.mark_function("FC-B", test_random_sequence, ["CK-C"])
    rng = random.Random(test_utils.get_seed(seed))
    expected = random.Random(seed)
    assert test_utils.repeat_count() > 0
    for _ in range(test_utils.repeat_count()):
        env.value = rng.getrandbits(8)
        assert env.value == expected.getrandbits(8)
        env.sample()
''')
    (tmp_path / "contract.md").write_text("<FG-A>\n<FC-B>\n<CK-C>\n")
    return tests


def test_random_gate_uses_shipped_provider_and_live_hits(tmp_path, suite):
    """Require a real random run with the canonical helper and coverage association."""
    checker = DesignRandomTestCasesChecker(
        target_test_file="output/tests/test_dut_random*.py", test_dir="output/tests",
        doc_func_check="contract.md", args_check=False,
    ).set_workspace(str(tmp_path))
    checker.batch_task.tbd_task_list = ["FG-A/FC-B/CK-C"]
    passed, result = checker.test_check()
    assert passed, result
    report = json.loads((tmp_path / "uc_test_report/toffee_report.json").read_text())
    point = report["coverages"]["functional"]["groups"][0]["points"][0]
    assert point["bins"][0]["hints"] > 0 and point["functions"]["CK-C"]


def test_doc_marks_never_collapse_whitespace(tmp_path):
    """Keep path spaces in values and reject aliases for a checkpoint ID."""
    document = tmp_path / "contract.md"
    document.write_text("<LINE_IGNORE>*/my design/dut.v:2-2</LINE_IGNORE>\n<FG-A>\n<FC-B>\n<CK-C D>\n")
    assert parse_marks_from_file(document, "LINE_IGNORE")["marks"] == ["*/my design/dut.v:2-2"]
    with pytest.raises(ValueError, match="whitespace"):
        get_doc_marks(document, "CK")


def test_consistency_publishes_final_rtl_nodes(tmp_path, suite, monkeypatch):
    """Stub hardware preparation only; use real collection and both subprocess runs."""
    (tmp_path / "manifest.json").write_text("{}")
    monkeypatch.setattr(RTLBackendBuildChecker, "do_check", lambda self: (True, {}))
    monkeypatch.setattr(runtime, "_validate_workspace_python_dut", lambda *_: ("dut", "DUTdut"))
    result = RunDesignConsistency(workspace=str(tmp_path), cfg=_config())._run(
        run_ppa=False, rtl_manifest_file="manifest.json", timeout=30)
    assert result.get("status") == "pass", result
    receipt = json.loads((tmp_path / result["validation"]["path"]).read_text())
    assert receipt["same_test_cases"] and receipt["test_case_count"] == 2
    html = (tmp_path / receipt["toffee_report"]["html_path"]).read_text()
    assert "results: rtl" in html and "<tag>" not in html
    for case in receipt["rtl"]["test_cases"]:
        assert escape(case["node_id"]) in html
    assert html.count("<td>PASSED</td>") == 2


def test_managed_report_publishes_failures_and_clears_stale_html(tmp_path, suite):
    """A real assertion failure is visible; an invalid selection cannot reuse its page."""
    runner = ManagedDesignRun()
    runner.set_workspace(tmp_path)
    (suite / "test_failure.py").write_text("def test_failure():\n    assert 1 == 2\n")
    report, _, stderr = runner.do(suite, return_stderr=True)
    assert report["execution"]["pytest_returncode"] == 1, stderr
    path = tmp_path / "uc_test_report/index.html"
    assert "test_failure.py::test_failure</td><td>FAILED" in path.read_text()
    assert "&lt;tag&gt;&amp;" in path.read_text()
    report, _, _ = runner.do(suite, ["missing.py"])
    assert not report["run_test_success"] and not path.exists()


def test_line_evidence_rejects_shared_counter_paths(tmp_path, suite):
    """Passing nodes cannot share a single counter file and claim full line evidence."""
    with (suite / "conftest.py").open("a") as stream:
        stream.write('''
from design_with_ppa.pytest_report import set_line_coverage

@pytest.fixture(autouse=True)
def counters(request):
    set_line_coverage(request, "shared.dat", ignore=None)
''')
    runner = ManagedDesignRun()
    runner.set_workspace(tmp_path)
    report, _, stderr = runner.do(suite, ["--design-backend=rtl"], return_stderr=True)
    assert report["execution"]["pytest_returncode"] == 0, stderr
    raw = json.loads((tmp_path / "uc_test_report/toffee_report.json").read_text())
    assert "own line counters" in raw["coverages"]["line"]["error"]
    assert not (tmp_path / "uc_test_report/line_dat/code_coverage.json").exists()


@pytest.mark.parametrize("drop_parameter", [False, True])
def test_line_gate_requires_every_parameter(tmp_path, suite, drop_parameter):
    """A green subset must fail even when the function summary still looks complete."""
    (suite / "test_dut_performance.py").write_text("def test_performance():\n    assert False\n")
    if drop_parameter:
        with (suite / "conftest.py").open("a") as stream:
            stream.write('''
def pytest_collection_modifyitems(config, items):
    if config.getoption("design_backend") == "rtl":
        items.pop()
''')
    checker = RTLLineCoverageChecker(
        rtl_architecture_file="arch.md", rtl_manifest_file="manifest.json", cfg=_config(),
        test_dir="output/tests", doc_func_check="contract.md", ignore_tc_prefix=["test_dut_performance"],
        exclude_test_globs=["output/tests/test_dut_performance*.py"],
    ).set_workspace(str(tmp_path))
    passed, result = checker._run_design_regression(timeout=30)
    assert passed is not drop_parameter, result
    if drop_parameter:
        assert result["error_code"] == "rtl_design_test_set_mismatch", result
    else:
        assert result["test_case_count"] == 2
