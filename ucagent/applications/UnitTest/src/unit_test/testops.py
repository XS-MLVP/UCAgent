# -*- coding: utf-8
"""Pytest execution tools for the UnitTest plugin.

``RunPyTest`` is the generic pytest execution substrate (directory/file
targets, environment assembly, execution classification);
``RunUnityChipTest`` wraps it with the toffee report contract: it runs the
workspace tests, summarizes ``uc_test_report/toffee_report.json``, and
publishes the current test report snapshot consumed by the stage checkers.
"""

from langchain_core.callbacks import (
    CallbackManagerForToolRun,
)
from ucagent import UCTool
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field


from ucagent.util.test_tools import ucagent_lib_path
from ucagent.util.log import debug, info, warning
import os
import shutil
from typing import Tuple
import subprocess
import json
import re
import shlex
import sys
from pathlib import Path
from tempfile import mkdtemp

from .report_store import save_current_test_report


def _pytest_target_path(target: str) -> tuple[str, str]:
    """Split a pytest target into its filesystem path and node suffix."""

    text = str(target)
    if "::" not in text:
        return text, ""
    path, node = text.split("::", 1)
    return path, "::" + node


def _pytest_target_directory_errors(
    targets: list[str], work_dir: str
) -> list[dict]:
    """Diagnose redundant directory prefixes without rewriting test identity."""

    errors = []
    work_dir = os.path.abspath(work_dir)
    for target in targets:
        if not target or target.startswith("-"):
            continue
        path_part, node_suffix = _pytest_target_path(target)
        if not path_part.endswith((".py", ".pyc")) and not os.path.isabs(path_part):
            continue
        direct_candidate = os.path.abspath(os.path.join(work_dir, path_part))
        if not os.path.isabs(path_part) and os.path.isfile(direct_candidate):
            continue
        candidates = []
        if os.path.isabs(path_part):
            candidates.append(os.path.abspath(path_part))
        else:
            ancestor = os.path.dirname(work_dir)
            while ancestor and ancestor != os.path.dirname(ancestor):
                candidates.append(os.path.abspath(os.path.join(ancestor, path_part)))
                ancestor = os.path.dirname(ancestor)
        resolved = next((candidate for candidate in candidates if os.path.isfile(candidate)), None)
        if resolved is None:
            continue
        try:
            relative = os.path.relpath(resolved, work_dir)
        except ValueError:
            continue
        if relative == "." or relative.startswith("../"):
            continue
        correct_target = relative + node_suffix
        if correct_target != target:
            errors.append(
                {
                    "error_code": "PYTEST_TARGET_DIRECTORY_PREFIX",
                    "provided_target": target,
                    "pytest_working_directory": work_dir,
                    "correct_target": correct_target,
                    "message": (
                        "RunTestCases target paths are relative to pytest_working_directory. "
                        "Remove the duplicated configured test-directory prefix and retry "
                        "with correct_target exactly. This diagnostic does not make the two "
                        "node-ID strings equivalent."
                    ),
                }
            )
    return errors


_PYTEST_OUTPUT_PATTERNS = (
    r"timed out",
    r"file or directory not found",
    r"error collecting|errors during collection|error during collection|"
    r"importerror while importing test module|internalerror|syntaxerror|indentationerror|taberror",
    r"collected\s+0\s+items?|no tests ran",
)
_PYTEST_LOG_TAIL = 64 * 1024


def _read_pytest_log(path):
    """Scan all diagnostics with bounded memory and return a marked UTF-8 log tail."""
    matches = set()
    overlap = ""
    whitespace_overlap = ""
    with path.open(encoding="utf-8", errors="replace") as stream:
        while chunk := stream.read(_PYTEST_LOG_TAIL):
            window = overlap + chunk.lower()
            for pattern in _PYTEST_OUTPUT_PATTERNS:
                for match in re.finditer(pattern, window):
                    matches.add(re.sub(r"\s+", " ", match.group()))
            # The no-tests expression permits unbounded whitespace between words.
            normalized = whitespace_overlap + re.sub(r"\s+", " ", chunk.lower())
            if re.search(r"collected\s+0\s+items?", normalized):
                matches.add("collected 0 items")
            whitespace_overlap = re.sub(r"\s+", " ", normalized)[-128:]
            overlap = window[-128:]
    size = path.stat().st_size
    with path.open("rb") as stream:
        stream.seek(max(0, size - _PYTEST_LOG_TAIL))
        tail = stream.read(_PYTEST_LOG_TAIL).decode("utf-8", errors="replace")
    if size > _PYTEST_LOG_TAIL:
        tail = f"[Earlier output omitted; full log: {path}]\n" + tail
    return tail, "\n".join(sorted(matches))


def classify_pytest_execution(
    returncode: int | None,
    stdout: str,
    stderr: str,
    *,
    report_exists: bool = False,
    report_has_tests: bool = False,
) -> dict:
    """Classify pytest process state without hiding its original output."""

    output = "\n".join(part for part in (stdout, stderr) if part)
    lowered = output.lower()
    # Substring diagnostics are trusted only for failing runs: a passing run
    # (returncode 0) may legitimately print phrases like "timed out" inside
    # assertion messages or logs, and those must not flip the classification.
    failed_run = returncode != 0
    matched = next((index for index, pattern in enumerate(_PYTEST_OUTPUT_PATTERNS)
                    if failed_run and re.search(pattern, lowered)), None)
    if matched is not None:
        code = ("PYTEST_TIMEOUT", "PYTEST_TARGET_NOT_FOUND", "PYTEST_COLLECTION_ERROR",
                "PYTEST_NO_TESTS_COLLECTED")[matched]
        success = False
    elif returncode == 0 and report_exists and not report_has_tests:
        code = "PYTEST_NO_TESTS_COLLECTED"
        success = False
    elif returncode == 0:
        code = "OK"
        success = True
    elif returncode == 1:
        # A normal assertion failure is distinguishable from invocation failure;
        # A report-aware runner marks it usable only when a non-empty test report is
        # available.  The report remains authoritative for DUT-vs-test analysis.
        code = "PYTEST_ASSERTION_FAILURE"
        success = report_exists and report_has_tests
    elif returncode in (2, 3, 4, 5):
        code = {
            2: "PYTEST_INTERRUPTED",
            3: "PYTEST_INTERNAL_ERROR",
            4: "PYTEST_USAGE_ERROR",
            5: "PYTEST_NO_TESTS_COLLECTED",
        }[returncode]
        success = False
    else:
        code = "PYTEST_PROCESS_ERROR"
        success = False
    return {
        "pytest_returncode": returncode,
        "invocation_success": success,
        "diagnostic_code": code,
        "report_exists": report_exists,
        "report_has_tests": report_has_tests,
    }


class ArgRunPyTest(BaseModel):
    """Arguments for running a Python test."""
    test_dir_or_file: str = Field(
        ...,
        description="The directory or file containing the Python tests to run."
    )
    pytest_ex_args: str = Field(
        default="",
        description="Additional arguments to pass to pytest, e.g., '-v --capture=no'."
    )
    return_stdout: bool = Field(
        default=False,
        description="Return the last 64 KiB of stdout, with the full log path if truncated."
    )
    return_stderr: bool = Field(
        default=False,
        description="Return the last 64 KiB of stderr, with the full log path if truncated."
    )
    timeout: int = Field(
        default=15,
        description="Timeout for the test run in seconds. Default is 15 seconds."
    )


class RunPyTest(UCTool):
    """Tool to run pytest tests in a specified directory or a test file."""

    name: str = "RunPyTest"
    description: str = ("Run pytest tests in a specified directory or a test file."
                        "By default only return if all tests is pass or not.\n"
                        "If arg `return_stdout` is True, it returns the last 64 KiB of stdout with a full log path when truncated.\n"
                        "If arg `return_stderr` is True, it returns the last 64 KiB of stderr with a full log path when truncated.\n"
                        )
    args_schema: ArgsSchema = ArgRunPyTest
    return_direct: bool = False

    # custom variables
    pytest_args: dict = Field(
        default={},
        description="Additional arguments to pass to pytest, e.g., {'verbose': True, 'capture': 'no'}."
    )
    last_execution: dict = Field(
        default_factory=dict,
        description="Structured state from the most recent pytest invocation.",
    )
    extra_python_paths: list[str] = Field(
        default_factory=list,
        description="Trusted import roots prepended for isolated pytest execution.",
        exclude=True,
    )
    _last_process_stdout: str = ""
    _last_process_stderr: str = ""
    _last_process_diagnostics: str | None = None

    def set_extra_python_paths(self, paths: list[str]) -> "RunPyTest":
        """Set trusted import roots that precede caller-provided Python paths."""

        if not isinstance(paths, list) or any(
            not isinstance(path, str) or not path.strip() for path in paths
        ):
            raise ValueError("extra Python paths must be a list of non-empty strings")
        self.extra_python_paths = list(paths)
        return self

    def do(self,
             test_dir_or_file: str,
             pytest_ex_args: str = "",
             return_stdout: bool = False,
             return_stderr: bool = False,
             timeout: int = 15,
             pytest_ex_env: dict = {},
             run_manager: CallbackManagerForToolRun = None, python_paths: list = None) -> Tuple[int, str, str]:
        """Run pytest with file-backed logs, bounded excerpts and complete diagnostic scanning."""
        self._last_process_diagnostics = None
        if not os.path.exists(test_dir_or_file):
            diagnostic = {
                "error_code": "PYTEST_TARGET_NOT_FOUND",
                "provided_test_directory_or_file": test_dir_or_file,
                "resolved_path": os.path.abspath(test_dir_or_file),
                "message": "The configured pytest directory or file does not exist.",
            }
            self.last_execution = {
                "pytest_returncode": None,
                "invocation_success": False,
                "diagnostic_code": diagnostic["error_code"],
                "report_exists": False,
                "report_has_tests": False,
                "target_error": diagnostic,
            }
            self._last_process_stdout = ""
            self._last_process_stderr = json.dumps(diagnostic, indent=2)
            return False, "", self._last_process_stderr if return_stderr else ""
        env = os.environ.copy()
        pythonpath = env.get("PYTHONPATH", "")
        requested_python_paths = [
            *self.extra_python_paths,
            *(python_paths or []),
        ]
        import_roots = []
        for path in [ucagent_lib_path(), *requested_python_paths, os.getcwd()]:
            if os.path.exists(path):
                resolved = os.path.realpath(path)
                if resolved not in import_roots:
                    import_roots.append(resolved)
                    debug(f"Add python path: {path}")
        if pythonpath:
            import_roots.extend(
                path
                for path in pythonpath.split(os.pathsep)
                if path and path not in import_roots
            )
        env["PYTHONPATH"] = os.pathsep.join(import_roots)
        env.update(pytest_ex_env)
        if pytest_ex_env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") == "1":
            env.pop("PYTEST_PLUGINS", None)
        # Determine the correct working directory and test target
        abs_test_path = os.path.abspath(test_dir_or_file)
        if os.path.isdir(abs_test_path):
            # If it's a directory, set cwd to the directory itself and use relative path
            work_dir = abs_test_path
            if not pytest_ex_args:
                test_target = ["."]
            elif isinstance(pytest_ex_args, str):
                test_target = shlex.split(pytest_ex_args)
            elif isinstance(pytest_ex_args, list):
                test_target = pytest_ex_args
            else:
                raise ValueError(f"pytest_ex_args ({pytest_ex_args}) must be a string or a list.")
        else:
            # If it's a file, set cwd to the directory containing the file
            work_dir = os.path.dirname(abs_test_path)
            file_basename = os.path.basename(abs_test_path)
            test_target = [file_basename]
            # Handle pytest_ex_args that may contain absolute paths
            if pytest_ex_args:
                if isinstance(pytest_ex_args, str):
                    test_target.extend(shlex.split(pytest_ex_args))
                elif isinstance(pytest_ex_args, list):
                    test_target.extend(pytest_ex_args)
                else:
                    raise ValueError(f"pytest_ex_args ({pytest_ex_args}) must be a string or a list.")

        target_errors = _pytest_target_directory_errors(test_target, work_dir)
        if target_errors:
            diagnostic = target_errors[0]
            self.last_execution = {
                "pytest_returncode": None,
                "invocation_success": False,
                "diagnostic_code": diagnostic["error_code"],
                "report_exists": False,
                "report_has_tests": False,
                "working_directory": work_dir,
                "command_targets": test_target,
                "target_error": diagnostic,
            }
            self._last_process_stdout = ""
            self._last_process_stderr = json.dumps(diagnostic, indent=2)
            return (
                False,
                "",
                self._last_process_stderr if return_stderr else "",
            )
        ENV_ARGS = shlex.split(env.get("UCA_PYTEST_ARGS", "").replace(";", " ").strip())
        cmd = [sys.executable, "-P", "-m", "pytest", *ENV_ARGS, "-s", *self.get_pytest_args(), *test_target]
        info(f"Run command: PYTHONPATH={env['PYTHONPATH']} {' '.join(cmd)} (in {work_dir})\n")
        worker = None
        try:
            log_root = Path(getattr(self, "workspace", work_dir)) / ".ucagent" / "test_logs"
            log_root.mkdir(parents=True, exist_ok=True)
            log_dir = Path(mkdtemp(prefix="pytest-", dir=log_root)).resolve()
            stdout_path, stderr_path = log_dir / "stdout.log", log_dir / "stderr.log"
            timed_out = False
            with stdout_path.open("wb") as stdout_log, stderr_path.open("wb") as stderr_log:
                worker = subprocess.Popen(cmd, stdout=stdout_log, stderr=stderr_log, env=env, cwd=work_dir)
                try:
                    self.pre_call(worker)
                    worker.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    worker.terminate()
                    try:
                        worker.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        worker.kill()
                        worker.wait()
                    stderr_log.write(
                        f"\nTest run timed out after {timeout} seconds. "
                        "You may try increasing the timeout argument.\n".encode("utf-8"))
                finally:
                    # A callback failure must not leave pytest writing to closed logs.
                    if worker.poll() is None:
                        worker.kill()
                        worker.wait()
            invocation_stdout, stdout_diagnostics = _read_pytest_log(stdout_path)
            invocation_stderr, stderr_diagnostics = _read_pytest_log(stderr_path)
            self._last_process_stdout = invocation_stdout
            self._last_process_stderr = invocation_stderr
            self._last_process_diagnostics = stdout_diagnostics + "\n" + stderr_diagnostics
            self.last_execution = classify_pytest_execution(
                worker.returncode, self._last_process_diagnostics, "")
            if timed_out:
                self.last_execution.update(diagnostic_code="PYTEST_TIMEOUT", invocation_success=False)
            self.last_execution.update(working_directory=work_dir, command_targets=test_target,
                                       stdout_log=str(stdout_path), stderr_log=str(stderr_path))
            return (not timed_out and worker.returncode == 0,
                    invocation_stdout if return_stdout else "",
                    invocation_stderr if return_stderr else "")
        except Exception as error:
            invocation_stderr = f"Exception: {error}"
            self._last_process_stdout = ""
            self._last_process_stderr = invocation_stderr
            self._last_process_diagnostics = None
            self.last_execution = classify_pytest_execution(None, "", invocation_stderr)
            self.last_execution["diagnostic_code"] = "PYTEST_INVOCATION_ERROR"
            return False, "Test Fail" if return_stdout else "", invocation_stderr if return_stderr else ""

    def _run(self,
             test_dir_or_file: str,
             pytest_ex_args: str = "",
             return_stdout: bool = False,
             return_stderr: bool = False,
             timeout: int = 15,
             run_manager: CallbackManagerForToolRun = None) -> str:
        """Run the Python tests and return the output."""
        all_pass, pyt_out, pyt_err = self.do(
            test_dir_or_file,
            pytest_ex_args=pytest_ex_args,
            return_stdout=return_stdout,
            return_stderr=return_stderr,
            timeout=timeout,
            run_manager=run_manager,
        )
        ret_str = "Test Pass" if all_pass else "Test Fail\n"
        if return_stdout:
            ret_str += f"Stdout:\n{pyt_out}\n"
        if return_stderr:
            ret_str += f"Stderr:\n{pyt_err}\n"
        return ret_str

    def get_pytest_args(self) -> list:
        """Get additional arguments for pytest."""
        args = []
        for key, value in self.pytest_args.items():
            if isinstance(value, bool):
                if value:
                    args.append(f"--{key}")
            elif isinstance(value, (list, tuple)):
                args.extend(f"--{key}={item}" for item in value)
            else:
                args.append(f"--{key}={value}")
        return args

    def set_pytest_args(self, py_args):
        """Set additional arguments for pytest."""
        self.pytest_args.update(py_args)
        return self


class RunUnityChipTest(RunPyTest):
    """Tool to run tests in a specified directory or a test file."""

    name: str = "RunUnityChipTest"
    description: str = ("Run tests in a specified directory or a test file. "
                        "This tool is specifically designed for UnityChip tests.\n"
                        "Afert running the tests, it will return:\n"
                        "- The stdout/stderr output of the test run (default off).\n"
                        "- a json test report, include how many tests passed/failed, an overview of the functional coverage/un-coverage data.\n"
                        "If arg `return_stdout` is True, it returns the last 64 KiB of stdout with a full log path when truncated.\n"
                        "If arg `return_stderr` is True, it returns the last 64 KiB of stderr with a full log path when truncated.\n"
                        )

    # custom variables
    workspace: str = Field(
        default=".",
        description="The workspace directory where the Unit tests are located."
    )
    result_dir: str = Field(
        default="uc_test_report",
        description="Directory to save the Unit test results."
    )
    result_json_path: str = Field(
        default="toffee_report.json",
        description="Path to save the JSON results of the Unit tests."
    )
    report_context: dict = Field(
        default_factory=dict,
        description="Identity of the stage or tool invocation publishing the report.",
    )

    def set_report_context(self, context):
        """Set diagnostic identity for the next published test report."""
        self.report_context = dict(context or {})
        return self

    def do(self,
             test_dir_or_file: str,
             pytest_ex_args: str = "",
             return_stdout: bool = False,
             return_stderr: bool = False,
             timeout: int = 15,
             pytest_ex_env:dict = {},
             run_manager: CallbackManagerForToolRun = None, return_all_checks=False,
             **kw) -> dict:
        """Run the Unity chip tests."""
        # The UnityChip simulator stack logs through XSPCOMM; default the child
        # pytest log level to ERROR unless the caller or environment set one.
        pytest_ex_env = dict(pytest_ex_env or {})
        pytest_ex_env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        if "XSPCOMM_LOG_LEVEL" not in os.environ:
            pytest_ex_env.setdefault("XSPCOMM_LOG_LEVEL", "4")

        # Imported here so this tool module does not import the checkers
        # package at import time; the checkers construct this tool, so a
        # module-level import here closes an import cycle.
        from .checkers.toffee_report import load_toffee_report

        return_test_details = kw.get("return_test_details", False)
        self.result_dir = self._resolve_result_dir()
        shutil.rmtree(self.result_dir, ignore_errors=True)
        all_pass, pyt_out, pyt_err = RunPyTest.do(self,
                                          os.path.join(self.workspace, test_dir_or_file),
                                          pytest_ex_args,
                                          return_stdout,
                                          return_stderr,
                                          timeout,
                                          pytest_ex_env,
                                          run_manager,
                                          python_paths = [os.path.dirname(os.path.dirname(__file__)), self.workspace,
                                                          os.path.join(self.workspace, test_dir_or_file)])
        result_json_path = os.path.join(self.result_dir, self.result_json_path)
        report_exists = os.path.exists(result_json_path)
        report_error_code = None
        ret_data = {
            "run_test_success": False,
        }
        if report_exists:
            try:
                ret_data = load_toffee_report(
                    result_json_path,
                    self.workspace,
                    all_pass,
                    return_all_checks,
                    return_test_details=return_test_details,
                )
            except (OSError, ValueError, RuntimeError, TypeError, KeyError) as error:
                ret_data = {
                    "run_test_success": False,
                    "execution_error": {
                        "diagnostic_code": "TOFFEE_REPORT_INVALID",
                        "message": str(error),
                        "report_path": result_json_path,
                    },
                }
                report_error_code = "TOFFEE_REPORT_INVALID"
        report_has_tests = bool(
            isinstance(ret_data.get("tests"), dict)
            and ret_data["tests"].get("total", 0) > 0
        )
        execution = classify_pytest_execution(
            self.last_execution.get("pytest_returncode"),
            self._last_process_stdout if self._last_process_diagnostics is None else self._last_process_diagnostics,
            self._last_process_stderr if self._last_process_diagnostics is None else "",
            report_exists=report_exists and report_error_code is None,
            report_has_tests=report_has_tests,
        )
        if self.last_execution.get("diagnostic_code") == "PYTEST_TIMEOUT":
            execution.update(diagnostic_code="PYTEST_TIMEOUT", invocation_success=False)
        if (
            self.last_execution.get("pytest_returncode") is None
            and self.last_execution.get("diagnostic_code")
        ):
            execution.update(self.last_execution)
        execution.update(
            {
                key: value
                for key, value in self.last_execution.items()
                if key not in execution
            }
        )
        if report_error_code is not None:
            execution["pytest_diagnostic_code"] = execution["diagnostic_code"]
            execution["invocation_success"] = False
            execution["diagnostic_code"] = report_error_code
            execution["report_exists"] = report_exists
        elif (
            not report_exists
            and execution["diagnostic_code"]
            in {"OK", "PYTEST_ASSERTION_FAILURE"}
        ):
            execution["pytest_diagnostic_code"] = execution["diagnostic_code"]
            execution["invocation_success"] = False
            execution["diagnostic_code"] = "TOFFEE_REPORT_MISSING"
        ret_data["run_test_success"] = execution["invocation_success"]
        ret_data["execution"] = execution
        try:
            save_current_test_report(
                self.workspace,
                ret_data,
                context={
                    **self.report_context,
                    "test_dir_or_file": test_dir_or_file,
                    "pytest_ex_args": pytest_ex_args,
                    "result_path": result_json_path,
                },
            )
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            # A report publication failure must remain visible but must not turn
            # a real pytest result into a different test result.
            warning(f"Failed to publish current test report: {error}")
        info(f"Run UnityChip test report:\n{json.dumps(ret_data, indent=2)}\n")
        return ret_data, pyt_out, pyt_err

    def _run(self,
             test_dir_or_file: str,
             pytest_ex_args: str = "",
             return_stdout: bool = False,
             return_stderr: bool = False,
             timeout: int = 15,
             run_manager: CallbackManagerForToolRun = None) -> str:
        """Run the Unity chip tests and return the output."""
        data, pyt_out, pyt_err = self.do(
            test_dir_or_file,
            pytest_ex_args=pytest_ex_args,
            return_stdout=return_stdout,
            return_stderr=return_stderr,
            timeout=timeout,
            run_manager=run_manager,
        )
        ret_str = "[Test Report]:\n" + json.dumps(data, indent=2) + "\n"
        if return_stdout:
            ret_str += f"[Stdout]:\n{pyt_out}\n"
        if return_stderr:
            ret_str += f"[Stderr]:\n{pyt_err}\n"
        return ret_str

    def __init__(self, workspace:str=None, report_dir: str = "uc_test_report", **kwargs):
        """Initialize the tool with custom arguments."""
        super().__init__(**kwargs)
        self._result_dir_name = self._normalize_report_dir(report_dir)
        self.result_dir = self._result_dir_name
        if workspace is None:
            return
        self.set_workspace(workspace)

    @staticmethod
    def _normalize_report_dir(report_dir: str) -> str:
        """Return a workspace-relative result directory or reject the value."""

        if not isinstance(report_dir, str) or not report_dir.strip():
            raise ValueError(
                "report_dir must be a non-empty directory relative to the workspace"
            )
        normalized = os.path.normpath(report_dir.strip())
        if os.path.isabs(normalized):
            raise ValueError(
                f"report_dir must be relative to the workspace: {report_dir!r}"
            )
        if normalized == os.curdir or normalized.split(os.sep)[0] == os.pardir:
            raise ValueError(
                f"report_dir must name a directory inside the workspace: {report_dir!r}"
            )
        return normalized

    def _resolve_result_dir(self) -> str:
        """Resolve the result directory and require it to stay in the workspace."""

        workspace = os.path.realpath(os.path.abspath(self.workspace))
        result_dir = os.path.realpath(os.path.join(workspace, self._result_dir_name))
        try:
            inside = os.path.commonpath([workspace, result_dir]) == workspace
        except ValueError:
            inside = False
        if not inside or result_dir == workspace:
            raise ValueError(
                f"report_dir {self._result_dir_name!r} escapes the workspace "
                f"{workspace!r}"
            )
        return result_dir

    def set_workspace(self, workspace: str):
        """Set the workspace directory that contains the result directory."""

        self.workspace = os.path.abspath(workspace)
        self.result_dir = self._resolve_result_dir()
        self.set_pytest_args({
            "ucagent-report-dir": self.result_dir,
        })
        return self

    def get_pytest_args(self):
        """Load the report collector, asyncio and xdist in the active interpreter."""
        return ["-p", "unit_test.pytest_report", "-p", "pytest_asyncio.plugin",
                "-p", "xdist", *super().get_pytest_args()]
