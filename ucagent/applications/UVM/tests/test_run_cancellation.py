"""Regression tests for stopping a managed compile or simulation run."""

import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from ucagent_uvm.tools.run_workflow import RunUvmPhase
from ucagent_uvm.tools.runner import _run_prepared
from ucagent_uvm.utils.run_workflow import request_run_stop, validate_run_report
from ucagent_uvm.utils.runner import RUN_STOP_REQUEST, _write_json, execute_run


SIMULATION = """\
import sys
import time
from pathlib import Path

Path('wave.vcd').write_text('simulation data\\n')
print('simulation started', flush=True)
if sys.argv[1] != 'fast':
    time.sleep(10)
print('UVM_ERROR : 0\\nUVM_FATAL : 0')
"""


def wait_for_log(path: Path, expected: str) -> None:
    deadline = monotonic() + 5
    while monotonic() < deadline:
        if path.is_file() and expected in path.read_text():
            return
        sleep(0.02)
    raise AssertionError(f"{path} did not contain {expected!r}")


class RunCancellationTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve()
        self.project = self.workspace / "uvm_project"
        self.run = self.project / "runs" / "001"
        self.run.mkdir(parents=True)
        _write_json(self.run / "config.json", {
            "cases": ["fast", "hang", "queued_first", "queued_last"], "seeds": [1],
            "effective_jobs": 2, "timeout_seconds": 11, "compile_timeout_seconds": 11,
            "run_command": [sys.executable, "-c", SIMULATION, "{case_id}"],
        })

    def test_stop_tool_cancels_active_cases_and_preserves_completed_result(self):
        _write_json(self.run / "build.json", {"status": "passed"})
        stage = SimpleNamespace(name="execute_uvm_run")
        session = {"number": self.run.name, "pid": os.getpid()}
        manager = SimpleNamespace(
            workspace=self.workspace,
            agent=SimpleNamespace(output_dir=self.project.name),
            cfg=SimpleNamespace(write_dirs=[self.project.name], un_write_dirs=[], get_value=lambda key, default: default),
            get_current_stage=lambda: stage,
            get_data=lambda key: session,
        )
        tool = RunUvmPhase().bind(manager)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(execute_run, self.run)
            try:
                for case in ("hang", "queued_first"):
                    wait_for_log(self.run / "cases" / case / "1/001/sim.log", "simulation started")
                self.assertIn("请填写", tool.invoke({"action": "stop"}))
                self.assertIn("已请求停止", tool.invoke({"action": "stop", "reason": "Incorrect reset polarity"}))
                tool.invoke({"action": "stop", "reason": "Repeated request"})
                future.result(timeout=4)
            finally:
                request_run_stop(self.run, "Test cleanup", self.workspace)

        receipt = validate_run_report(self.run)
        self.assertEqual(receipt["status"], "cancelled")
        self.assertEqual(receipt["stop_request"], {"reason": "Incorrect reset polarity"})
        self.assertEqual([row["status"] for row in receipt["results"]],
                         ["passed", "cancelled", "cancelled", "not_run"])
        for row in receipt["results"][:3]:
            self.assertIn("simulation started", (self.run / row["log"]).read_text())
            self.assertTrue((self.run / row["waveform"]).is_file())
        self.assertFalse((self.run / "cases" / "queued_last").exists())
        self.assertIn("cancelled", tool.invoke({"action": "stop"}))

    def test_stop_while_compiling_preserves_log_without_starting_cases(self):
        compiler = [sys.executable, "-c", "import time; print('compile started', flush=True); time.sleep(10)"]
        with patch("ucagent_uvm.utils.runner._prepare_compile", return_value=compiler):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(_run_prepared, self.project, self.run)
                try:
                    wait_for_log(self.run / "build/compile.log", "compile started")
                    request_run_stop(self.run, "Stop during compile", self.workspace)
                    future.result(timeout=4)
                finally:
                    request_run_stop(self.run, "Test cleanup", self.workspace)

        receipt = validate_run_report(self.run)
        self.assertEqual(receipt["status"], "cancelled")
        self.assertEqual(receipt["build"]["status"], "cancelled")
        self.assertTrue((self.run / RUN_STOP_REQUEST).is_file())
        self.assertEqual({row["status"] for row in receipt["results"]}, {"not_run"})
        self.assertFalse((self.run / "cases").exists())


if __name__ == "__main__":
    unittest.main()
