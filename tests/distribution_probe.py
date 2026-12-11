"""Exercise one source or installed runtime without model calls or simulator dependencies."""

import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch


class SubmissionClient:
    """Capture the real Global submission boundary without starting a model process."""

    def __init__(self):
        """Retain the single submitted execution for normal status projection."""
        self.row = None

    def tasks(self, **filters):
        """Begin with no existing tasks to reuse."""
        return []

    def workspaces(self, *args, **kwargs):
        """Begin with no prepared task workspace."""
        return []

    def submit(self, request):
        """Accept a submission exactly where the network client would send it."""
        self.row = {**request, "task_id": "task-000001", "workspace_id": "workspace-1",
                    "client_id": "client-1", "workspace_dir": "/managed/workspace-1",
                    "process_status": "waiting", "cmd_api": {}}
        return self.row.copy()

    def task(self, task_id):
        """Read the submitted task by its stable identity."""
        assert task_id == self.row["task_id"]
        return self.row.copy()

    def status(self, task_id):
        """Use the production task projection after submission."""
        from ucagent.runtime.agent_view import project_task_status
        return project_task_status(self.task(task_id))


def probe(expected_root, workspace):
    """Return comparable resource and launch facts with installation paths normalized."""
    import ucagent
    from ucagent import VerifyAgent
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.core.plugins import create_plugin_runtime_hooks
    from ucagent.core.tools.skill import _get_skill_script_env
    from ucagent.core.workspace.assets import prepare_resources
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.interfaces.server.api_master.managed import ManagedWorkflowMixin
    from ucagent.interfaces.server.api_master.server import MasterApiServer
    from ucagent.launcher.global_agent import configure_agent_sessions
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.runtime.agent_sessions import AgentSessions
    from ucagent.runtime.events import EventBuffer
    from ucagent.util.config import Config, LAUNCH_CONFIG, load_runtime_config, resolve_user_config_file
    from ucagent.util.test_tools import ucagent_lib_path

    root = Path(ucagent.__file__).resolve().parent.parent
    assert root == expected_root.resolve(), (root, expected_root)
    assert ucagent_lib_path() == str(root)
    os.chdir(workspace)
    os.environ["HOME"] = str(workspace / "home")
    assert resolve_user_config_file(None, os.environ["HOME"], "zh") is None
    report = {"backends": [], "workflows": {}}

    def normalized(value):
        """Remove only run locations and declared build version from comparable text."""
        return (value.replace(str(workspace), "<workspace>")
                .replace(str(root), "<installation>").replace(ucagent.__version__, "<version>"))

    def manifest(directory):
        """Hash every rendered file, including dotfiles, without leaking config contents."""
        result = {}
        for file in sorted(directory.rglob("*")):
            if not file.is_file() or "__pycache__" in file.parts or file.suffix in {".pyc", ".pyo"}:
                continue
            content = file.read_bytes()
            try:
                content = normalized(content.decode("utf-8")).encode("utf-8")
            except UnicodeDecodeError:
                pass
            result[file.relative_to(directory).as_posix()] = hashlib.sha256(content).hexdigest()
        return result

    for name in ("claude", "codex", "copilot", "kilo", "opencode", "qwen"):
        backend = UCAgentCmdLineBackend(None, Config({}), client_config=f"config_{name}.yaml")
        assert backend.executable == name
        if backend.files:
            backend.templates.get_template(f"templates/{name}.json.j2")
        report["backends"].append(name)

    for application in ("toffee-ut:ut", "unittest:unittest"):
        for skills in (False, True):
            key = f"{application}/skills={skills}"
            work = workspace / (application.replace(":", "-") + f"-{skills}")
            (work / "Adder").mkdir(parents=True)
            (work / "Adder/Adder.v").write_text("module Adder; endmodule\n")
            task = resolve_task_configuration(str(work), "Adder", applications=[application],
                cfg_override={"skill.use_skill": skills, "common.agent.backend.key_name": "blank"}, seed=0)
            imports = [str(path) for plugin in task.plugins
                       for path in (plugin.python_import_root, *plugin.extra_python_import_roots) if path is not None]
            resources = prepare_resources(task, runtime_hooks=create_plugin_runtime_hooks(task.plugins),
                plugin_python_import_roots=imports, template_cfg={"RENDERED_AT": "2000-01-01T00:00:00+00:00"})
            try:
                snapshot = load_runtime_config(str(work))
                assert snapshot["ucagent_python_path"] == str(root)
                assert snapshot["launch_context"]["config_file"] is None
                if application.startswith("unittest:"):
                    pytest_config = work / task.output / ".pytest.ini"
                    assert pytest_config.is_file()
                    assert "-p unit_test.pytest_report" in pytest_config.read_text()
                skill_root = work / ".ucagent/skills"
                assert bool(list(skill_root.rglob("SKILL.md"))) is skills
                script_env = _get_skill_script_env(str(work))
                paths = script_env["PYTHONPATH"].split(os.pathsep)
                assert paths[:1 + len(imports)] == [str(root), *imports]
                module = "toffee_ut" if application.startswith("toffee-ut:") else "unit_test"
                code = ("import pathlib, ucagent, " + module + "; "
                        "assert pathlib.Path(ucagent.__file__).resolve().parent.parent == pathlib.Path(" + repr(str(root)) + ")")
                child = subprocess.run([sys.executable, "-c", code], cwd=work, env=script_env,
                                       capture_output=True, text=True, timeout=30)
                assert child.returncode == 0, child.stderr
                report["workflows"][key] = {
                    "workflow": task.workflow_ref, "output": task.output,
                    "stages": hashlib.sha256(normalized(json.dumps(
                        [stage.as_dict() for stage in task.cfg.stage], sort_keys=True)).encode()).hexdigest(),
                    "output_files": manifest(work / task.output),
                    "guides": manifest(work / "guide_doc"), "skills": manifest(skill_root),
                }
            finally:
                resources.permissions.restore()

    for config_name in (None, "custom.yaml"):
        project = workspace / ("global-default" if config_name is None else "global-configured")
        project.mkdir()
        flags = [str(project), "--agent-mode", "multi", "--backend", "opencode", "--tui"]
        if config_name:
            (workspace / config_name).write_text("multi:\n  super:\n    agent: {cmd_timeout: 37}\n")
            flags.extend(["--config", str(workspace / config_name)])
        prepared, plan, options = prepare_launch(LaunchRequest(**parse_launch_options(get_args(flags))))
        options["_run_backend_startup"] = False
        agent = VerifyAgent(**options)
        client = SubmissionClient()
        agent.runtime_host = SimpleNamespace(events=EventBuffer(), log_settings={})
        runtime = None
        try:
            with patch("ucagent.launcher.global_agent.MasterTaskClient.discover", return_value=client), \
                    patch.object(AgentSessions, "start"):
                runtime = configure_agent_sessions(agent, prepared)
            assert plan.interface == "tui"
            assert agent.global_service.list_launch_profiles()["standard"]["backend"] is None
            source = workspace / "toffee-ut-ut-False"
            task = runtime.start_super({"workflow": "toffee-ut:ut", "dut_name": "Adder",
                "source_workspace": str(source), "instruction": "Verify Adder with ToffeeUT"})
            assert task["process_status"] == "waiting"
            assert client.row["config"] == (str(workspace / config_name) if config_name else None)
            request = ManagedWorkflowMixin._managed_launch_request(
                SimpleNamespace(_db_dir=str(workspace / "master")), client.row.copy())
            token = LAUNCH_CONFIG.set(request["launch_config"])
            try:
                child = resolve_task_configuration(str(source), "Adder", config_file=client.row["config"],
                    applications=["toffee-ut:ut"])
            finally:
                LAUNCH_CONFIG.reset(token)
            assert child.cfg.agent.backend.key_name == "opencode"
            if config_name:
                assert child.cfg.agent.cmd_timeout == 37
            report["global/" + str(config_name)] = {"backend": child.cfg.agent.backend.key_name,
                "workflow": child.workflow_ref, "config": normalized(client.row["config"] or "")}
        finally:
            if runtime is not None:
                runtime.close()
            agent._startup_cleanup.close()

    server = MasterApiServer(workspace=str(workspace / "management"), cfg=Config({}))
    try:
        assert server._launch_roots[0]["path"] == server.workspace
        for name in ("master.html", "launch.html", "agent.html", "wave.html"):
            assert (Path(server._TEMPLATE_DIR) / name).is_file()
        command, _ = server._build_ucagent_command({"use_zip_workspace": False},
            {"workspace_dir": str(workspace), "dut_name": "Adder"},
            {"host": "127.0.0.1", "port": 8765, "password": ""})
        assert Path(command[1]).resolve() == root / "ucagent/__main__.py"
        report["master_roots"] = [normalized(row["path"]) for row in server._launch_roots]
    finally:
        server.stop()
    return report


def main():
    """Run standalone so pytest's source-path setup cannot mask installed-package failures."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-root", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    workspace.mkdir(parents=True)
    report_path = args.report.resolve()
    # Task logging includes full prompts; report only the tested contract and hashed resources.
    with redirect_stdout(io.StringIO()):
        report = probe(args.expected_root.resolve(), workspace)
    report_path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print("Distribution runtime probe passed")


if __name__ == "__main__":
    main()
