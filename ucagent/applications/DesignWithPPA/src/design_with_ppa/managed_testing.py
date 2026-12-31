"""Run DesignWithPPA's selected Python and RTL pytest suites through ToffeeUT."""

from functools import cache
from pathlib import Path
import os
import shlex
from uuid import uuid4

from pydantic import BaseModel, Field

from ucagent import ManagerTool
from ucagent.core.plugins import load_plugin
from ucagent.util.test_tools import ucagent_lib_path

from .contracts import atomic_text, resolve_workspace_path


@cache
def toffee_backend():
    """Resolve the same runner from the bundled or installed ToffeeUT application."""
    load_plugin("toffee-ut", check_dependencies=False)
    from toffee_ut.simulation import process

    return process


class ManagedDesignRun:
    """Execute one real suite and retain its run artifacts for the design gates."""

    def __init__(self):
        """Keep process diagnostics and configured import roots on this checker instance."""
        self.workspace = None
        self.extra_python_paths = []
        self.on_start = None
        self.last_execution = {}
        self._last_process_stdout = self._last_process_stderr = ""

    def set_workspace(self, workspace):
        """Resolve artifacts within the workspace owned by the checker."""
        self.workspace = Path(workspace).resolve()

    def set_extra_python_paths(self, paths):
        """Save the authorized native/runtime import roots for the child process."""
        self.extra_python_paths = list(paths)

    def set_pre_call_back(self, callback):
        """Give the framework an active process handle for cancellation."""
        self.on_start = callback

    def do(self, test_dir, pytest_ex_args=(), *, timeout=1200, pytest_ex_env=None,
           return_stdout=False, return_stderr=False, return_all_checks=False,
           return_test_details=False, publish=True, cancelled=lambda: False, **kwargs):
        """Execute existing tests and load only reports produced by this invocation."""
        from .checkers.report_data import load_toffee_report

        root = self.workspace
        tests = Path(test_dir)
        tests = resolve_workspace_path(root, (root / tests).relative_to(root).as_posix(), must_exist=True)
        results = resolve_workspace_path(root, "uc_test_report")
        run = results / "results" / uuid4().hex
        run.mkdir(parents=True)
        runner = toffee_backend()
        args = shlex.split(pytest_ex_args) if isinstance(pytest_ex_args, str) else list(pytest_ex_args)
        command = [*runner.pytest_command(plugins=("design_with_ppa.pytest_report",), safe_path=True),
                   f"--rootdir={root}", "-q", f"--toffee-output={run / 'toffee'}", "--toffee-export-coverage-json",
                   f"--design-report-dir={run}", "-o", f"cache_dir={run / '.pytest_cache'}", *(args or ["."])]
        env = runner.pytest_environment([*self.extra_python_paths, ucagent_lib_path(),
                                         Path(__file__).resolve().parents[1], root, tests], pytest_ex_env)
        env.setdefault("XSPCOMM_LOG_LEVEL", "4")
        stdout, stderr = run / "stdout.log", run / "stderr.log"
        code, interrupted = runner.execute(command, tests, stdout, stderr, timeout, cancelled, lambda _: None, env,
                                            on_start=self.on_start)
        streams = []
        for path in (stdout, stderr):
            with path.open("rb") as handle:
                size = handle.seek(0, os.SEEK_END)
                handle.seek(max(0, size - 65536))
                streams.append(handle.read().decode(errors="replace"))
        self._last_process_stdout, self._last_process_stderr = streams
        report_path = run / "toffee_report.json"
        manifest = run / "toffee/manifest.json"
        report = {"run_test_success": False}
        diagnostic = {2: "PYTEST_INTERRUPTED", 3: "PYTEST_INTERNAL_ERROR", 4: "PYTEST_USAGE_ERROR",
                      5: "PYTEST_NO_TESTS_COLLECTED"}.get(code, "PYTEST_PROCESS_ERROR")
        if interrupted:
            diagnostic = "PYTEST_" + interrupted.upper()
        elif code in (0, 1):
            from .contracts import load_json

            diagnostic = "TOFFEE_REPORT_MISSING"
            if report_path.is_file() and manifest.is_file() and load_json(manifest).get("state") == "committed":
                report = load_toffee_report(str(report_path), str(root), True, return_all_checks,
                                            return_test_details=return_test_details)
                diagnostic = "OK" if code == 0 else "PYTEST_ASSERTION_FAILURE"
        self.last_execution = {"diagnostic_code": diagnostic, "pytest_returncode": code,
            "invocation_success": report["run_test_success"], "report_exists": report_path.is_file(),
            "report_has_tests": bool(report.get("tests", {}).get("total")), "run": run.relative_to(root).as_posix()}
        report["execution"] = self.last_execution
        if publish:
            for relative in ("toffee_report.json", "index.html", "line_dat/code_coverage.json", "line_dat/merged.info"):
                source, target = run / relative, resolve_workspace_path(root, f"uc_test_report/{relative}")
                if report["run_test_success"] and source.is_file():
                    atomic_text(target, source.read_text())
                else:
                    target.unlink(missing_ok=True)
        return report, streams[0] if return_stdout else "", streams[1] if return_stderr else ""


class DesignTestArgs(BaseModel):
    """Select precise existing pytest paths for Python-side debugging."""

    targets: list[str] = Field(default_factory=list, description="Existing paths or exact pytest nodes relative to the configured test directory.")
    timeout: int = Field(default=0, ge=0, description="Optional timeout in seconds; zero uses the workflow default.")


class RunDesignTests(ManagerTool):
    """Debug DesignWithPPA reference tests through the same ToffeeUT runner as Check."""

    name: str = "RunDesignTests"
    budget_category: str = Field(default="execution", exclude=True)
    description: str = "Run existing Python-reference pytest tests with Toffee. Use Check for managed RTL validation."
    args_schema: type[BaseModel] = DesignTestArgs
    workspace: str = ""
    test_dir: str = ""
    python_paths: list[str] = Field(default_factory=list)

    def bind(self, manager):
        """Bind the managed test selection without loading the test code."""
        self.workspace = manager.workspace
        self.test_dir = manager.cfg.get_value("tools.RunDesignTests.test_dir")
        self.python_paths = list(manager.test_python_import_roots)
        return self

    def _run(self, targets=None, timeout=0, run_manager=None):
        """Run only existing pytest targets inside this test directory."""
        root = Path(self.workspace).resolve()
        test_dir = resolve_workspace_path(root, self.test_dir, must_exist=True)
        targets = list(targets or ())
        try:
            for target in targets:
                if not target or target.startswith("-"):
                    raise ValueError("Select existing pytest paths or nodes, without command-line options")
                resolve_workspace_path(test_dir, target.partition("::")[0], must_exist=True)
            runner = ManagedDesignRun()
            runner.set_workspace(root)
            runner.set_extra_python_paths(self.python_paths)
            report, stdout, stderr = runner.do(test_dir, targets, timeout=timeout or self.get_call_time_out(),
                return_stdout=True, return_stderr=True, return_test_details=True, publish=False, cancelled=self.is_force_exit)
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}
        return {"ok": report["execution"]["pytest_returncode"] == 0 and report["run_test_success"]
                and all(word == "PASSED" for word in report["tests"]["test_cases"].values()),
                "report": report, "stdout": stdout[-5000:], "stderr": stderr[-5000:]}
