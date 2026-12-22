"""Check that stopped coverage runs can be retried without losing their case selection."""

import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from test_run_cancellation import SIMULATION, wait_for_log
from ucagent_uvm.tools.targeted_workflow import RunUvmFinalRegression, RunUvmTargetedRound
from ucagent_uvm.utils.description import load_description
from ucagent_uvm.utils.run_workflow import request_run_stop, validate_run_report
from ucagent_uvm.utils.runner import RUN_STOP_REQUEST, _write_json, execute_run
from ucagent_uvm.utils.targeted_closure import CLOSURE_KEY


class TargetedCancellationTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve()
        self.project = self.workspace / "uvm_project"
        self.run = self.project / "runs" / "002"
        self.run.mkdir(parents=True)
        self.config = {
            "cases": ["hang", "queued"], "seeds": [3, 7], "effective_jobs": 1, "timeout_seconds": 11,
            "run_command": [sys.executable, "-c", SIMULATION, "{case_id}", "{test_name}", "{seed}"],
        }
        self.selection = {"baseline_run": "001", "gap_count": 3, "cases": ["hang", "queued"], "seeds": [3, 7]}
        _write_json(self.run / "config.json", self.config)
        _write_json(self.run / "targeted_plan.json", self.selection)
        _write_json(self.run / "build.json", {"status": "passed"})
        _write_json(self.project / "run.yaml", {})
        _write_json(self.project / "testplan.yaml", {})
        self.record = {"run": self.run.name, "pid": os.getpid(), "fingerprint": "original"}
        self.state = {
            "coverage_run": "001", "stop_reason": None, "rounds": [],
            "snapshot": {}, "plan": {}, "rtl": {}, "run_config": {},
        }
        self.data = {CLOSURE_KEY: self.state}
        self.manager = SimpleNamespace(
            workspace=self.workspace,
            agent=SimpleNamespace(output_dir=self.project.name),
            cfg=SimpleNamespace(write_dirs=[self.project.name], un_write_dirs=[]),
            get_data=self.data.get,
            set_data=self.data.__setitem__,
            save_stage_info=lambda: None,
        )

    def stop_run(self, tool, *, poll):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(execute_run, self.run)
            try:
                wait_for_log(self.run / "cases/hang/3/001/sim.log", "simulation started")
                self.assertIn("请填写", tool.invoke({"action": "stop"}))
                self.assertIn("已请求停止", tool.invoke({"action": "stop", "reason": "Wave shows reset held active"}))
                self.assertTrue((self.run / RUN_STOP_REQUEST).is_file())
                future.result(timeout=4)
            finally:
                request_run_stop(self.run, "Test cleanup", self.workspace)

        receipt = validate_run_report(self.run)
        self.assertEqual(receipt["stop_request"]["reason"], "Wave shows reset held active")
        self.assertEqual([row["status"] for row in receipt["results"]], ["cancelled", "not_run", "not_run", "not_run"])
        row = receipt["results"][0]
        self.assertIn("simulation started", (self.run / row["log"]).read_text())
        self.assertTrue((self.run / row["waveform"]).is_file())
        self.assertIn(poll, tool.invoke({}))

    def check_retry(self, number):
        self.assertNotEqual(number, self.run.name)
        retry = self.project / "runs" / number
        self.assertEqual(load_description(retry / "config.json"), self.config)
        self.assertFalse((retry / RUN_STOP_REQUEST).exists())
        self.assertEqual(validate_run_report(self.run)["status"], "cancelled")
        self.assertEqual(self.data[CLOSURE_KEY]["coverage_run"], "001")

    def test_stop_and_retry_a_targeted_round(self):
        self.manager.get_current_stage = lambda: SimpleNamespace(name="targeted_rounds")
        self.state["active"] = {**self.record, "selection": self.selection, "attempts": []}
        tool = RunUvmTargetedRound().bind(self.manager)
        self.stop_run(tool, poll="已取消")
        self.assertIn("取消的补测结果不能合并", tool.invoke({"action": "finish", "reason": "Partial evidence"}))

        with (
            patch("ucagent_uvm.tools.targeted_workflow.load_run_config", return_value=self.config),
            patch("ucagent_uvm.tools.targeted_workflow.round_selection", return_value=self.selection),
            patch("ucagent_uvm.tools.targeted_workflow.compile_fingerprint", return_value="original"),
            patch.object(RunUvmTargetedRound, "_check_inputs"),
            patch("ucagent_uvm.tools.targeted_workflow.start_run_worker", return_value=(os.getpid(), self.run / "worker.log")),
        ):
            self.assertIn("已启动第 1 轮", tool.invoke({"action": "retry"}))
        active = self.data[CLOSURE_KEY]["active"]
        self.assertEqual(active["attempts"], [self.run.name])
        self.assertEqual(self.data[CLOSURE_KEY]["rounds"], [])
        self.check_retry(active["run"])

    def test_stop_and_retry_final_regression(self):
        self.manager.get_current_stage = lambda: SimpleNamespace(name="targeted_final_regression")
        self.state["final_regression"] = {**self.record, "mode": "running"}
        tool = RunUvmFinalRegression().bind(self.manager)
        with (
            patch("ucagent_uvm.tools.targeted_workflow.load_run_config", return_value=self.config),
            patch("ucagent_uvm.tools.targeted_workflow.load_sync_testplan", return_value={}),
            patch("ucagent_uvm.tools.targeted_workflow._rtl_state", return_value={}),
        ):
            self.stop_run(tool, poll="已停止")
            checker = SimpleNamespace(check_changes=lambda snapshot: (True, ""))
            with (
                patch.object(RunUvmFinalRegression, "_implementation_checker", return_value=checker),
                patch("ucagent_uvm.tools.targeted_workflow.check_project_syntax"),
                patch("ucagent_uvm.tools.targeted_workflow.compile_fingerprint", return_value="fixed"),
                patch("ucagent_uvm.tools.targeted_workflow.start_run_worker", return_value=(os.getpid(), self.run / "worker.log")),
            ):
                self.assertIn("已启动全量回归", tool.invoke({"retry": True}))
        self.check_retry(self.data[CLOSURE_KEY]["final_regression"]["run"])
