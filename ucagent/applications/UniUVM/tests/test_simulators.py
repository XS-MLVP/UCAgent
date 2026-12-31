import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ucagent import Config, PluginLaunchContext
from uniuvm.plugin import _guide_simulator, get_plugin
from uniuvm.simulators import get_backend
from uniuvm.simulators.verilator.coverage import coverage_databases, read_counters
from uniuvm.tools.run_workflow import RunUvmPhase
from uniuvm.tools.sync_compile import CompileUvmSync
from uniuvm.utils.runner import (
    _run_command, _settings, load_compile_config, load_run_config, same_run_commands, selected_simulator,
)
from uniuvm.utils.targeted_coverage import collect_coverage
from uniuvm.utils.verification_report import _coverage


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    @patch.dict(os.environ, {"UCAGENT_UVM_SIMULATOR": "verilator"})
    def test_sync_and_yaml_priority(self):
        self.assertEqual(selected_simulator(self.root), "verilator")
        path = self.root / "run.yaml"
        path.write_text("simulator: vcs\njobs: auto\n")
        self.assertEqual(load_compile_config(self.root)["compile_command"][0], "vcs")
        path.write_text("simulator: typo\n")
        with self.assertRaises(ValueError):
            load_compile_config(self.root)

    def test_tools_require_authored_config_and_do_not_write_it(self):
        project = self.root / "uvm_project"
        project.mkdir()
        path = project / "run.yaml"
        stage = SimpleNamespace(name="sync_case_implementations")
        manager = SimpleNamespace(
            workspace=self.root, agent=SimpleNamespace(output_dir=project.name),
            cfg=SimpleNamespace(write_dirs=[project.name], un_write_dirs=[], get_value=lambda k, d: d),
            get_current_stage=lambda: stage, get_data=lambda k: None,
        )
        self.assertIn("uvm-run.md", CompileUvmSync().bind(manager)._run())
        stage.name = "prepare_uvm_run"
        tool = RunUvmPhase().bind(manager)
        self.assertIn("uvm-run.md", tool._run())
        self.assertFalse(path.exists())
        (project / "testplan.yaml").write_text("testpoints: [{cases: [{id: smoke}]}]\n")
        original = "# keep this comment\nsimulator: vcs\njobs: 2\n"
        path.write_text(original)
        self.assertIn("运行配置可用", tool._run())
        self.assertEqual(load_compile_config(project)["simulator"], "vcs")
        self.assertEqual(path.read_text(), original)
        path.write_text(original + "run_command: [broken]\n")
        with self.assertRaisesRegex(ValueError, "run_command"):
            load_run_config(project, phase="config")

    def test_invalid_setup_can_be_repaired_after_launch(self):
        (self.root / "run.yaml").write_text("simulator: verilator\nenvironment: {setup: missing.sh}\n")
        self.assertEqual(selected_simulator(self.root), "verilator")
        with self.assertRaisesRegex(ValueError, "environment.setup"):
            load_compile_config(self.root)

    def test_isolated_setup_and_paths(self):
        script = self.root / "test env.sh"
        script.write_text("export UNI_TEST_VALUE=ready\n")
        (self.root / "run.yaml").write_text(
            "simulator: vcs\nenvironment:\n  setup: test env.sh\n"
            "  executable: ./bin/vcs\n  coverage_executable: ./bin/urg\n"
        )
        config = load_compile_config(self.root)
        env = config["environment"]
        self.assertEqual(config["compile_command"][0], str(self.root / "bin/vcs"))
        self.assertEqual(env["coverage_executable"], str(self.root / "bin/urg"))
        log = self.root / "test.log"
        args = ["/bin/bash", "-c", 'echo "$UNI_TEST_VALUE $1"', "test", "$(echo bad)"]
        result = _run_command(args, self.root, log, 5, environment=env)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(log.read_text(), "ready $(echo bad)\n")
        self.assertNotIn("UNI_TEST_VALUE", os.environ)
        script.write_text("return 1\n")
        changed = load_compile_config(self.root)["environment"]
        self.assertNotEqual(changed, env)
        self.assertEqual(_run_command(args, self.root, log, 5, environment=changed)["status"], "failed")

    def test_bad_environment(self):
        for value in (None, {"unknown": "x"}, {"setup": "missing.sh"}, {"executable": []}):
            with self.assertRaises(ValueError):
                _settings({"environment": value}, self.root)

    def test_backend_mismatch(self):
        for options in ({"executable": "/opt/bin/vcs"}, {"coverage_executable": "urg"}):
            with self.assertRaisesRegex(ValueError, "不匹配"):
                _settings({"simulator": "verilator", "environment": options})

    def test_switch_and_custom_commands(self):
        old = _settings({"simulator": "vcs"})
        new = _settings({**old, "simulator": "verilator"})
        self.assertFalse(same_run_commands(old, new))
        self.assertIn("+verilator+seed+{seed}", new["run_command"])
        self.assertEqual(new["compile_command"][0], "verilator")
        command = ["my-wrapper", "{compile_args}"]
        self.assertEqual(_settings({"compile_command": command})["compile_command"], command)
        with self.assertRaises(ValueError):
            _settings({"simulator": "verilator", "compile_command": ["vcs", "{compile_args}"]})

    @patch.dict(os.environ, {"UCAGENT_UVM_SIMULATOR": "verilator"})
    def test_default_workflow_launch_guides_simulator(self):
        plugin = get_plugin()
        workflow = f"{plugin.name}:{plugin.default_workflow}"
        self.assertEqual(workflow, "uniuvm:verify")
        cfg = Config({"stage": [{"name": "sync_agent_definitions", "task": ["implement"]}]})
        cfg.freeze()
        context = PluginLaunchContext(
            cfg=cfg, workspace=self.root, dut_name="Adder", output_dir="uvm_project",
            workflow=workflow, plugin_root=plugin.root,
        )
        self.assertIsNone(plugin.launch_hooks.before_launch(context))
        self.assertIn("verilator", cfg.stage[0].task[0])

    def test_stage_instructions(self):
        for name in ("vcs", "verilator"):
            cfg = Config({"stage": [{"name": "sync_agent", "stage": [
                {"name": "sync_agent_definitions", "task": ["implement"]},
                {"name": "plan", "task": ["plan"]},
            ]}]})
            cfg.freeze()
            for _ in range(2):
                _guide_simulator(cfg.stage, get_backend(name))
            impl, plan = cfg.stage[0].stage
            self.assertIn(name, impl.task[0])
            self.assertEqual(impl.task[1:], ["implement"])
            self.assertEqual(plan.task, ["plan"])
            with self.assertRaises(RuntimeError):
                impl.task = []

    def test_counters_and_weighted_subtree(self):
        path = self.root / "coverage.dat"
        with path.open("w") as stream:
            def point(hits, **attrs):
                raw = "".join(f"\x01{k}\x02{v}" for k, v in attrs.items())
                stream.write(f"C '{raw}' {hits}\n")
            point(2, t="covergroup", h="x_env_pkg::x_coverage::cg_g.cp_p.bin_b")
            point(1, t="line", h="tb_top.dut", f="top.v", l=1)
            point(0, t="line", h="tb_top.dut.sub", f="sub.v", l=2)
            point(0, t="line", h="tb_top.dut.sub", f="sub.v", l=3)
            point(1, t="toggle", h="tb_top.dut.sub", o="bit:0->1")
            point(1, t="line", h="tb_top.dut2")
        bins, points, own, tree = read_counters(path, "x")
        self.assertEqual(bins, {"g.p.b": 2})
        self.assertEqual(len(points), 4)
        self.assertEqual(own["tb_top.dut"]["line"], 100)
        self.assertEqual(tree["tb_top.dut"], {"line": 33.33, "tgl": 100})
        for status, expected in (("passed", {path}), ("failed", set())):
            report = {"results": [{"status": status, "coverage_paths": ["coverage.dat"]}]}
            self.assertEqual(coverage_databases(self.root, report), expected)

    def test_report_uses_normalized_scores_without_raw_files(self):
        code = {
            "status": "available", "reason": None, "points": [], "unavailable_metrics": [],
            "items": [{"instance": "tb_top.dut", "metric": "line", "percent": 100}],
            "subtree": {"tb_top.dut": {"line": 72.5}},
            "notes": ["Example metric definition"], "detail": "removed.raw",
        }
        data = {"run": "001", "coverage_status": "available", "reason": None,
                "code_coverage": code, "bins": []}
        state = {"baseline_run": "001", "coverage_run": "001"}
        report = _coverage(self.root, {"covergroups": []}, {"env": {}}, state, data, data)
        tree, own = report.split("#### 仅实例自身")
        self.assertIn("72.50", tree.split("#### 含各自子实例")[1])
        self.assertIn("100.00", own)
        self.assertIn("| 分支 | N/A | N/A |", report)
        self.assertIn("Example metric definition", report)
        self.assertNotIn("removed.raw", report)

    def test_cross_backend_merge_rejected(self):
        (self.root / "testbench.yaml").write_text("name: demo\n")
        for number, name in (("001", "vcs"), ("002", "verilator")):
            directory = self.root / "runs" / number
            directory.mkdir(parents=True)
            (directory / "report.json").write_text('{"simulator":"' + name + '","results":[]}')
        with self.assertRaisesRegex(ValueError, "跨仿真器"):
            collect_coverage(self.root, directory, [], code_runs=["001", "002"])
