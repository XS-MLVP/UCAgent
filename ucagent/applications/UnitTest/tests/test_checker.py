#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-contained tests for representative checker modules."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from unit_test.checkers import (
    UnityChipCheckerCoverageGroup,
    UnityChipCheckerDutApi,
    UnityChipCheckerDutApiTest,
    UnityChipCheckerDutFixture,
    UnityChipCheckerLabelStructure,
    UnityChipCheckerTestCase,
)
from ucagent import Checker, BatchTask
from unit_test.checkers.unit_test import BaseUnityChipCheckerTestCase
from ucagent import Config
from unit_test.checkers import (
    UnityChipCheckerDutCreation,
    UnityChipCheckerMarkdownFileFormat,
    UnityChipCheckerTestCaseWithLineCoverage,
    UnityChipCheckerTestFree,
    UnityChipCheckerTestTemplate,
)


CHECKPOINT = "FG-API/FC-OPERATE/CK-BASIC"
TEST_NODE = "unit_test/tests/test_Demo.py:1-2::test_demo"
API_TEST_NODE = "unit_test/tests/test_Demo_api.py:1-2::test_api_Demo_operate"


def test_checker_lifecycle_callbacks_are_isolated_per_instance():
    class _BatchChecker(Checker):
        def __init__(self, batch_name):
            super().__init__()
            assert self._cb_list == {}
            self.batch_size = 1
            self.batch_task = BatchTask(batch_name, self)

    first = _BatchChecker("first")
    second = _BatchChecker("second")
    calls = []
    first.batch_task.on_init = lambda: calls.append("first")
    second.batch_task.on_init = lambda: calls.append("second")

    first.set_stage(SimpleNamespace(name="first-stage"))
    assert calls == []
    first.set_stage_manager(SimpleNamespace())
    assert calls == ["first"]

    second.set_stage(SimpleNamespace(name="second-stage"))
    assert calls == ["first"]
    second.set_stage_manager(SimpleNamespace())
    assert calls == ["first", "second"]
    assert first._cb_list is not second._cb_list


def _write_workspace_files(tmp_path):
    test_dir = tmp_path / "unit_test" / "tests"
    test_dir.mkdir(parents=True)
    (tmp_path / "unit_test" / "Demo_functions_and_checks.md").write_text(
        "# Demo functions and checks\n\n"
        "### API group <FG-API>\n"
        "#### Operate <FC-OPERATE>\n"
        "##### Basic operation <CK-BASIC>\n",
        encoding="utf-8",
    )
    (tmp_path / "unit_test" / "Demo_bug_analysis.md").write_text(
        "\n# Demo dynamic Bug analysis\n\n"
        "## Dynamic Bug records\n\n"
        "<DYNAMIC-BUGS>\n"
        "</DYNAMIC-BUGS>\n\n"
        "## Root cause analysis\n\n"
        "<ROOT-CAUSES>\n"
        "</ROOT-CAUSES>\n\n"
        "## Waveform evidence\n\n"
        "<WAVEFORM-EVIDENCE>\n"
        "</WAVEFORM-EVIDENCE>\n",
        encoding="utf-8",
    )
    (test_dir / "test_Demo.py").write_text(
        "def test_demo(env):\n"
        "    assert env is not None\n",
        encoding="utf-8",
    )
    (test_dir / "test_Demo_api.py").write_text(
        "def test_api_Demo_operate(env):\n"
        "    assert env is not None\n",
        encoding="utf-8",
    )
    return test_dir


def _passing_report(test_node=TEST_NODE):
    return {
        "run_test_success": True,
        "total_funct_point": 1,
        "total_check_point": 1,
        "test_function_with_no_check_point_mark": 0,
        "test_function_with_no_check_point_mark_list": [],
        "all_check_point_list": [CHECKPOINT],
        "unhit_check_point_list": [],
        "failed_test_case_with_check_point_list": {},
        "test_case_with_check_point_list": {test_node: [CHECKPOINT]},
        "unmarked_check_points": 0,
        "unmarked_check_point_list": [],
        "tests": {
            "total": 1,
            "fails": 0,
            "test_cases": {test_node: "PASSED"},
        },
    }


def _set_report(checker, report):
    checker.run_test = SimpleNamespace(
        set_workspace=lambda _workspace: None,
        set_pre_call_back=lambda _callback: None,
        do=lambda *args, **kwargs: (report, "", ""),
    )


def test_markdown_checker_uses_temporary_workspace(tmp_path):
    _write_workspace_files(tmp_path)
    checker = UnityChipCheckerMarkdownFileFormat(
        markdown_file_list=["unit_test/Demo_functions_and_checks.md"]
    ).set_workspace(str(tmp_path))

    passed, message = checker.do_check()

    assert passed is True
    assert "check pass" in message["message"]


def test_checker_functions_and_checks_uses_temporary_workspace(tmp_path):
    _write_workspace_files(tmp_path)
    checker = UnityChipCheckerLabelStructure(
        "unit_test/Demo_functions_and_checks.md",
        "FG",
    ).set_workspace(str(tmp_path))

    passed, message = checker.do_check()

    assert passed is True
    assert message["FG_count"] == 1


def test_checker_dut_api_and_fixtures_use_temporary_workspace(tmp_path):
    test_dir = _write_workspace_files(tmp_path)
    api_file = test_dir / "Demo_api.py"
    api_file.write_text(
        "import pytest\n\n"
        "class FakeDUT:\n"
        "    def Step(self):\n"
        "        pass\n\n"
        "    def StepRis(self):\n"
        "        pass\n\n"
        "class DUTDemo:\n"
        "    pass\n\n"
        "class TestUtilsStub:\n"
        "    @staticmethod\n"
        "    def is_imp_test_template():\n"
        "        return False\n\n"
        "    @staticmethod\n"
        "    def get_fake_dut(_dut_class):\n"
        "        return FakeDUT()\n\n"
        "test_utils = TestUtilsStub()\n\n"
        "def get_coverage_data_path(request, dut, new_path):\n"
        "    return 'coverage.dat'\n\n"
        "def set_func_coverage(request, groups):\n"
        "    pass\n\n"
        "def create_dut(request):\n"
        "    get_coverage_data_path(request, dut, new_path=True)\n"
        "    if test_utils.is_imp_test_template():\n"
        "        return test_utils.get_fake_dut(DUTDemo)\n"
        "    return FakeDUT()\n\n"
        "@pytest.fixture(scope='function')\n"
        "def dut(request):\n"
        "    groups = []\n"
        "    get_coverage_data_path(request, dut, new_path=False)\n"
        "    yield FakeDUT()\n"
        "    set_func_coverage(request, groups)\n\n"
        "def api_Demo_operate(env, value, max_cycles=10):\n"
        "    \"\"\"Run one operation.\n\n"
        "    Args:\n"
        "        env: Verification environment.\n"
        "        value: Input value.\n"
        "        max_cycles: Timeout.\n\n"
        "    Returns:\n"
        "        The input value.\n"
        "    \"\"\"\n"
        "    return value\n",
        encoding="utf-8",
    )
    target = "unit_test/tests/Demo_api.py"
    cfg = {"_temp_cfg": {"DUT": "Demo"}}
    checkers = (
        UnityChipCheckerDutApi("api_Demo", target, 1),
        UnityChipCheckerDutCreation(target, cfg=cfg),
        UnityChipCheckerDutFixture(target, cfg=cfg),
    )

    results = [checker.set_workspace(str(tmp_path)).do_check() for checker in checkers]

    assert all(passed for passed, _message in results)
    assert all("passed" in str(message) for _passed, message in results)


def test_dut_api_checker_returns_structured_failure_diagnostics(tmp_path):
    """Every DUT API source failure provides a bounded, actionable diagnostic."""

    test_dir = tmp_path / "unit_test" / "tests"
    test_dir.mkdir(parents=True)
    target = "unit_test/tests/Demo_api.py"
    target_path = tmp_path / target
    checker = UnityChipCheckerDutApi("api_Demo", target, 1).set_workspace(str(tmp_path))

    passed, diagnostic = checker.do_check()
    assert passed is False
    assert diagnostic["error_code"] == "DUT_API_FILE_MISSING"

    failure_cases = (
        (
            "def api_Demo_bad(:\n",
            "DUT_API_PARSE_FAILED",
        ),
        (
            "def unrelated(env, max_cycles=1):\n    return None\n",
            "DUT_API_COUNT_INSUFFICIENT",
        ),
        (
            "def api_Demo_bad(value):\n    return value\n",
            "DUT_API_SIGNATURE_INVALID",
        ),
        (
            "def api_Demo_bad(env, max_cycles=1):\n    return None\n",
            "DUT_API_DOCSTRING_MISSING",
        ),
        (
            "def api_Demo_bad(env, max_cycles=1):\n"
            "    \"\"\"Run one operation.\n\n"
            "    Args:\n"
            "        env: Verification environment.\n"
            "    \"\"\"\n"
            "    return None\n",
            "DUT_API_DOCSTRING_SECTION_MISSING",
        ),
    )
    for source, error_code in failure_cases:
        target_path.write_text(source, encoding="utf-8")
        passed, diagnostic = checker.do_check()
        assert passed is False
        assert diagnostic["error_code"] == error_code
        assert diagnostic["error"]
        assert diagnostic["next_action"]
        assert diagnostic["artifact"] == target
        assert diagnostic["location"].startswith(target)
        assert "observed" in diagnostic
        assert "expected" in diagnostic


def test_dut_api_checker_bounds_invalid_signature_details(tmp_path):
    """A large invalid API set is summarized instead of flooding stage context."""

    target = "Demo_api.py"
    (tmp_path / target).write_text(
        "\n".join(
            f"def api_Demo_bad_{index}(value):\n    return value"
            for index in range(25)
        ),
        encoding="utf-8",
    )
    checker = UnityChipCheckerDutApi("api_Demo", target, 1).set_workspace(str(tmp_path))

    passed, diagnostic = checker.do_check()

    assert passed is False
    assert diagnostic["error_code"] == "DUT_API_SIGNATURE_INVALID"
    assert diagnostic["observed"]["invalid_api_count"] == 25
    assert len(diagnostic["observed"]["signatures"]) == 20
    assert diagnostic["observed"]["truncated"] is True


def test_coverage_checker_uses_temporary_workspace(tmp_path):
    test_dir = _write_workspace_files(tmp_path)
    (test_dir / "Demo_function_coverage_def.py").write_text(
        "from unit_test.coverage import CovGroup\n\n"
        "def get_coverage_groups(dut):\n"
        "    group = CovGroup('FG-API')\n"
        "    group.add_watch_point(\n"
        "        dut,\n"
        "        {'CK-BASIC': lambda target: True},\n"
        "        name='FC-OPERATE',\n"
        "    )\n"
        "    return [group]\n",
        encoding="utf-8",
    )
    checker = UnityChipCheckerCoverageGroup(
        "unit_test/tests",
        "unit_test/tests/Demo_function_coverage_def.py",
        "unit_test/Demo_functions_and_checks.md",
        ["FG", "FC", "CK"],
    ).set_workspace(str(tmp_path))

    passed, message = checker.do_check()

    assert passed is True
    assert message == "All coverage checks [FG,FC,CK] passed."


def test_test_case_checkers_use_mocked_report_in_temporary_workspace(
    bind_batch_checker, tmp_path,
):
    _write_workspace_files(tmp_path)
    functions_doc = "unit_test/Demo_functions_and_checks.md"
    tests_dir = "unit_test/tests"
    bug_doc = "unit_test/Demo_bug_analysis.md"

    free_checker = UnityChipCheckerTestFree(
        functions_doc,
        tests_dir,
        bug_doc,
    ).set_workspace(str(tmp_path))
    _set_report(free_checker, _passing_report())
    free_passed, free_message = free_checker.do_check()

    template_report = _passing_report()
    template_report["tests"]["test_cases"][TEST_NODE] = "FAILED"
    template_report["tests"]["fails"] = 1
    template_report["tests"]["test_case_details"] = {
        TEST_NODE: {
            "status": "FAILED",
            "phase": "call",
            "exception_type": "AssertionError",
            "exception": "AssertionError('Not implemented')",
        }
    }
    template_checker = UnityChipCheckerTestTemplate(
        functions_doc,
        tests_dir,
        bug_doc,
    ).set_workspace(str(tmp_path))
    template_checker.set_stage(SimpleNamespace(name="templates"))
    bind_batch_checker(template_checker)
    template_checker.on_init()
    _set_report(template_checker, template_report)
    template_passed, template_message = template_checker.do_check()

    case_checker = UnityChipCheckerTestCase(
        functions_doc,
        tests_dir,
        bug_doc,
    ).set_workspace(str(tmp_path))
    _set_report(case_checker, _passing_report())
    case_passed, case_message = case_checker.do_check()

    assert free_passed is True
    assert "REPORT" in free_message
    assert template_passed is True
    assert "success" in template_message
    assert case_passed is True, case_message
    assert "Test case verification passed" in " ".join(case_message)


def test_checker_api_test_uses_mocked_report_in_temporary_workspace(tmp_path):
    test_dir = _write_workspace_files(tmp_path)
    (test_dir / "Demo_api.py").write_text(
        "def api_Demo_operate(env, max_cycles=10):\n"
        "    return None\n",
        encoding="utf-8",
    )
    checker = UnityChipCheckerDutApiTest(
        "api_Demo_",
        "unit_test/tests/Demo_api.py",
        "unit_test/tests/test_Demo_api*.py",
        "unit_test/Demo_functions_and_checks.md",
        "unit_test/Demo_bug_analysis.md",
    ).set_workspace(str(tmp_path))
    _set_report(checker, _passing_report(API_TEST_NODE))

    passed, message = checker.do_check()

    assert passed is True, message
    assert "passed" in message["success"]


def test_api_checker_rejects_nonconforming_test_function_name_before_pytest(tmp_path):
    test_dir = _write_workspace_files(tmp_path)
    (test_dir / "Demo_api.py").write_text(
        "def api_Demo_operate(env, max_cycles=10):\n"
        "    return None\n",
        encoding="utf-8",
    )
    (test_dir / "test_Demo_api_basic.py").write_text(
        "raise AssertionError('test module must not be imported before naming validation')\n\n"
        "def test_api_basic(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    (test_dir / "test_api_Demo_wrong_file.py").write_text(
        "def test_api_Demo_operate_extra(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    checker = UnityChipCheckerDutApiTest(
        "api_Demo_",
        "unit_test/tests/Demo_api.py",
        "unit_test/tests/test_Demo_api*.py",
        "unit_test/Demo_functions_and_checks.md",
        "unit_test/Demo_bug_analysis.md",
        test_func_prefix="test_api_Demo_",
        test_func_rules="standard",
        cfg=Config({"_temp_cfg": {"DUT": "Demo"}}),
    ).set_workspace(str(tmp_path))

    class _UnexpectedRunner:
        def do(self, *_args, **_kwargs):
            raise AssertionError("pytest must not run for an invalid test name")

    checker.run_test = _UnexpectedRunner()
    passed, message = checker.do_check(timeout=10)

    assert passed is False
    assert message["diagnostic"]["error_code"] == (
        "TEST_FUNCTION_CONTRACT_VIOLATION"
    )
    assert message["diagnostic"]["observed"]["issue_count"] == 2
    assert any(
        "test_api_basic" in issue and "test_api_Demo_" in issue
        for issue in message["details"]
    )
    assert any(
        "test_api_Demo_wrong_file.py:1-1" in issue
        and "reserved prefix 'test_api_'" in issue
        for issue in message["details"]
    )


def test_standard_test_naming_contract_separates_stage_namespaces(tmp_path):
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    (test_dir / "test_Demo_env_fixture.py").write_text(
        "def test_api_Demo_env_reset(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    (test_dir / "test_Demo_api_math.py").write_text(
        "def test_api_basic(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    (test_dir / "test_Demo_arithmetic.py").write_text(
        "def test_add(env):\n"
        "    assert True\n\n"
        "def test_random_misplaced(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    (test_dir / "test_Demo_random_stress.py").write_text(
        "def test_random_stress(env):\n"
        "    assert True\n\n"
        "def test_random_(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    (test_dir / "test_api_Demo_wrong_file.py").write_text(
        "def test_api_Demo_add(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    checker = BaseUnityChipCheckerTestCase(
        test_dir="tests",
        cfg=Config({"_temp_cfg": {"DUT": "Demo"}}),
    ).set_workspace(str(tmp_path))

    class _UnexpectedRunner:
        def do(self, *_args, **_kwargs):
            raise AssertionError("pytest must not run for naming conflicts")

    checker.run_test = _UnexpectedRunner()
    report, stdout, stderr = checker.do_check()
    issues = report["test_function_contract"]["details"]

    assert checker.test_func_rules == "standard"
    assert report["run_test_success"] is False
    assert stdout == ""
    assert stderr == ""
    assert len(issues) == 4
    assert any(
        "tests/test_Demo_api_math.py:1-1" in issue
        and "test_api_Demo_" in issue
        for issue in issues
    )
    assert any(
        "tests/test_Demo_arithmetic.py:4-4" in issue
        and "reserved prefix 'test_random_'" in issue
        for issue in issues
    )
    assert any(
        "tests/test_api_Demo_wrong_file.py:1-1" in issue
        and "reserved prefix 'test_api_'" in issue
        for issue in issues
    )
    assert any(
        "tests/test_Demo_random_stress.py:4-4" in issue
        and "nonempty descriptive suffix" in issue
        for issue in issues
    )
    assert all("test_add" not in issue for issue in issues)


def test_standard_test_naming_contract_does_not_fail_open_without_dut(tmp_path):
    (tmp_path / "tests").mkdir()
    checker = BaseUnityChipCheckerTestCase(
        test_dir="tests",
        test_func_rules="standard",
        cfg=Config({}),
    ).set_workspace(str(tmp_path))

    issues = checker._test_function_name_issues(checker._stage_test_files())

    assert len(issues) == 1
    assert "cannot be resolved" in issues[0]
    assert "resolved DUT name and a configured test_dir" in issues[0]


def test_standard_test_naming_contract_supports_workspace_root(tmp_path):
    (tmp_path / "test_Demo_api.py").write_text(
        "def test_api_basic(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    checker = BaseUnityChipCheckerTestCase(
        test_dir="",
        test_func_rules="standard",
        cfg=Config({"_temp_cfg": {"DUT": "Demo"}}),
    ).set_workspace(str(tmp_path))

    issues = checker._test_function_name_issues(checker._stage_test_files())

    assert len(issues) == 1
    assert "test_Demo_api.py:1-1" in issues[0]
    assert "test_api_Demo_" in issues[0]


def test_test_function_naming_scope_only_checks_configured_stage_files(tmp_path):
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    (test_dir / "test_Demo_directed.py").write_text(
        "def test_directed(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    static_file = test_dir / "test_Demo_static_verify_width.py"
    static_file.write_text(
        "def test_static_Demo_width(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    checker = BaseUnityChipCheckerTestCase(
        test_dir="tests",
        test_func_file="tests/test_Demo_static_verify_*.py",
        test_func_prefix="test_static_Demo_",
    ).set_workspace(str(tmp_path))

    assert checker._test_function_name_issues(checker._stage_test_files()) == []

    (test_dir / "test_Demo_static_verify_bad.py").write_text(
        "def test_width(env):\n"
        "    assert True\n",
        encoding="utf-8",
    )
    issues = checker._test_function_name_issues(checker._stage_test_files())

    assert len(issues) == 1
    assert "tests/test_Demo_static_verify_bad.py:1-1" in issues[0]
    assert "test_static_Demo_" in issues[0]


def test_checker_line_coverage_uses_temporary_workspace(tmp_path, monkeypatch):
    coverage_file = tmp_path / "uc_test_report" / "line_dat" / "code_coverage.json"
    coverage_file.parent.mkdir(parents=True)
    coverage_file.write_text(
        json.dumps({
            "overview": {
                "total": {"line": 10},
                "miss": {"line": 1},
            },
            "uncovered": {"data": {}},
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        UnityChipCheckerTestCase,
        "do_check",
        lambda self, timeout=0, **kwargs: (True, "Test case check passed."),
    )
    checker = UnityChipCheckerTestCaseWithLineCoverage(
        "unit_test/Demo_functions_and_checks.md",
        "unit_test/tests",
        "unit_test/Demo_bug_analysis.md",
        cfg={"_temp_cfg": {"DUT": "Demo"}},
        min_line_coverage=0.8,
    ).set_workspace(str(tmp_path))

    assert checker.test_func_rules == "standard"
    assert checker._resolved_test_func_rules()[0]["prefixes"] == (
        "test_api_Demo_env_"
    )

    passed, message = checker.do_check()

    assert passed is True
    assert "90.00% >= 80.00%" in message
    assert checker.cur_line_coverage == 0.9
