#coding: utf-8
"""Mock test batch Checker."""


import os
from ..testops import RunUnityChipTest
import ucagent.util.functions as fc
from ucagent import Checker, BatchTask
from .unit_test import (
    _iter_test_function_defs,
    _test_function_contract_failure,
    _test_name_has_required_prefix,
)
from typing import Tuple
from ucagent.util.log import info
from collections import OrderedDict
from unit_test.test_report import check_has_assert_in_tc, is_run_report_pass


class UnityChipCheckerTestMockTestBatch(Checker):

    def __init__(self, target_file, test_file_prefix, test_prefix, test_dir="tests",
                 first_arg="",
                 last_arg="",
                 batch_size=1, 
                 min_file_tests=1, timeout=300, **kw):
        super().__init__()
        self.target_file = target_file
        self.test_file_prefix = test_file_prefix
        self.test_prefix = test_prefix
        self.test_dir = test_dir
        self.first_arg = first_arg
        self.last_arg = last_arg
        self.batch_size = batch_size
        self.min_file_tests = min_file_tests
        self.timeout = timeout
        self.run_test = RunUnityChipTest()
        self.batch_task = BatchTask("mock_test_file", self)
        self.update_dut_name(kw["cfg"])
        assert "*" in target_file, "The target_file must contain a wildcard '*' to match multiple Mock files."

    def get_template_data(self):
        ret = self.batch_task.get_template_data(
            "TOTAL_MOCKS", "COMPLETED_MOCKS", "LIST_CURRENT_MOCKS"
        )
        return ret

    def on_init(self):
        source_files = fc.find_files_by_pattern(self.workspace, self.target_file)
        note_msg = []
        self.batch_task.sync_source_task(
            source_files,
            note_msg,
            "Mock component source file list changed.",
        )
        self.batch_task.update_current_tbd()
        info(f"Found {len(self.batch_task.source_task_list)} mock component files to check.")
        return super().on_init()

    def set_workspace(self, workspace: str):
        """
        Set the workspace for the test case checker.

        :param workspace: The workspace directory to be set.
        """
        super().set_workspace(workspace)
        self.run_test.set_workspace(workspace)
        return self

    def do_check(self, timeout=0, is_complete=False, **kw) -> Tuple[bool, object]:
        """Check the Mock test implementation for correctness."""
        test_dir_full_path = self.get_path(self.test_dir)
        if not os.path.exists(test_dir_full_path):
            return False, {"error": f"test directory '{self.test_dir}' does not exist in workspace."}
        # Sync source task
        source_files = fc.find_files_by_pattern(self.workspace, self.target_file)
        note_msg = []
        self.batch_task.sync_source_task(
            source_files,
            note_msg,
            "Mock component source file list changed.",
        )
        self.batch_task.update_current_tbd()
        if len(self.batch_task.source_task_list) == 0:
            return False, {
                "error": f"No mock component files found with pattern '{self.target_file}' in workspace."
            }
        # Do check in batch
        task_map = OrderedDict()
        no_test_files = []
        mock_file_prefix = os.path.basename(self.target_file).split("*")[0]
        for task_file in self.batch_task.tbd_task_list:
            # {OUT}/tests/{DUT}_mock_*.py => {OUT}/tests/test_{DUT}_mock_*.py
            dir_path = os.path.dirname(task_file)
            base_name = os.path.basename(task_file)
            mock_name = base_name.split(".py")[0].replace(mock_file_prefix, "")
            if not mock_name:
                return False, {
                    "error": f"Cannot extract MockComponentName from file '{task_file}'. Please ensure the file name is correct: `{mock_file_prefix}<MockComponentName>.py`"
                }
            test_file = dir_path + "/" + self.test_file_prefix + mock_name + "*.py"
            test_file_list = fc.find_files_by_pattern(self.workspace, test_file)
            if not test_file_list:
                no_test_files.append(f"{task_file} => {test_file} (not found)")
                continue
            task_map[task_file] = test_file_list
        if len(no_test_files) > 0:
            return False, {
                "error": "No corresponding test files found for some mock component files.",
                "details": no_test_files
            }
        pass_results = []
        fail_results = OrderedDict()
        retry_tool = "Complete" if is_complete else "Check"
        for target_mock, target_tests in task_map.items():
            info(f"Checking mock component test file(s) for '{target_mock}': {', '.join(target_tests)}")
            ret, msg = self.do_one_check(
                target_tests, test_dir_full_path, timeout, retry_tool=retry_tool
            )
            if not ret:
                fail_results[target_mock] = msg
            else:
                pass_results.append(target_mock)
        # Complete
        completed_tasks = list(self.batch_task.gen_task_list)
        for task in pass_results:
            if task not in completed_tasks:
                completed_tasks.append(task)
        self.batch_task.sync_gen_task(
            completed_tasks,
            note_msg,
            "Completed file changed."
        )
        if fail_results:
            aggregate_issues = []
            all_have_diagnostics = True
            for target_mock, failure in fail_results.items():
                diagnostic = failure.get("diagnostic") if isinstance(failure, dict) else None
                observed = diagnostic.get("observed") if isinstance(diagnostic, dict) else None
                issues = observed.get("issues") if isinstance(observed, dict) else None
                if not isinstance(issues, list):
                    all_have_diagnostics = False
                    break
                aggregate_issues.extend(
                    f"{target_mock}: {issue}" for issue in issues
                )
            if all_have_diagnostics:
                return False, _test_function_contract_failure(
                    aggregate_issues, retry_tool=retry_tool
                )
            return False, {
                "error": "Some mock component test files check failed.",
                "details": fail_results
            }
        return self.batch_task.do_complete(note_msg, is_complete, "", "", "")


    def do_one_check(
        self, test_files, test_dir_full_path, timeout, retry_tool="Check"
    ) -> Tuple[bool, object]:
        if len(test_files) == 0:
            tfiles = ', '.join(self.target_file)
            return False, {"error": f"No test files found with pattern '{tfiles}' in workspace."}
        error_cases = []
        for tfile in test_files:
            if test_dir_full_path not in self.get_path(tfile):
                error_cases.append(f"The test file '{tfile}' is not under the test directory '{self.test_dir}'.")
                continue
            test_func_list, parse_error = _iter_test_function_defs(self.get_path(tfile))
            if parse_error is not None:
                line = getattr(parse_error, "lineno", "?")
                error_cases.append(
                    f"{tfile}:{line}-{line}: unable to inspect test functions: {parse_error}"
                )
                continue
            for test_func in test_func_list:
                location = f"{tfile}:{test_func['line']}-{test_func['line']}"
                if not _test_name_has_required_prefix(
                    test_func["name"], [self.test_prefix]
                ):
                    error_cases.append(
                        f"{location}: The '{test_func['name']}' test function's name "
                        f"must start with '{self.test_prefix}' followed by a nonempty "
                        "descriptive suffix."
                    )
                args = test_func["args"]
                if self.first_arg and (len(args) < 1 or args[0] != self.first_arg):
                    error_cases.append(
                        f"{location}: The '{test_func['name']}' test function's first "
                        f"arg must be '{self.first_arg}', but got ({', '.join(args)})."
                    )
                if self.last_arg and (len(args) < 1 or args[-1] != self.last_arg):
                    error_cases.append(
                        f"{location}: The '{test_func['name']}' test function's last "
                        f"arg must be '{self.last_arg}', but got ({', '.join(args)})."
                    )
            if len(test_func_list) < self.min_file_tests:
                error_cases.append(f"Insufficient testcases: {len(test_func_list)} test functions found, minimum required is {self.min_file_tests} in file '{tfile}'. "+
                                    "Please ensure the file contains enough pytest test definitions.")
        if len(error_cases) > 0:
            return False, _test_function_contract_failure(
                error_cases, retry_tool=retry_tool
            )
        # Run test
        timeout = timeout if timeout > 0 else self.timeout
        self.run_test.set_pre_call_back(
            lambda p: self.set_check_process(p, timeout + 10)  # Set the process for the checker
        )
        py_case_files = [fc.rm_workspace_prefix(test_dir_full_path,
                                                self.get_path(t)) for t in test_files]
        report, str_out, str_err = self.run_test.do(
            test_dir_full_path,
            pytest_ex_args=" ".join(py_case_files),
            return_stdout=True, return_stderr=True, return_all_checks=True,
            timeout=timeout
        )
        test_pass, test_msg = is_run_report_pass(report, str_out, str_err)
        if not test_pass:
            return False, test_msg
        if not report or "tests" not in report:
            return False, {
                "error": f"Test execution failed or returned invalid report.",
                "STD_OUT": str_out,
                "STD_ERR": str_err,
            }
        tc_total = report["tests"]["total"]
        nonpassing = {
            case: status for case, status in report["tests"]["test_cases"].items()
            if status != "PASSED"
        }
        if nonpassing:
            return False, {
                "error": f"{len(nonpassing)}/{tc_total} Mock tests lack a passing result. Every Mock test must pass.",
                "nonpassing_tests": dict(list(nonpassing.items())[:10]),
                "STD_OUT": str_out,
                "STD_ERR": str_err,
            }
        ret, msg = check_has_assert_in_tc(self.workspace, report)
        if not ret:
            return ret, msg
        return True, {"message": f"{self.__class__.__name__} check passed."}
