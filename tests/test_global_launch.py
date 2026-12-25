"""Canonical CLI, make examples, catalog and configuration for persistent sessions."""
from pathlib import Path
import shlex
import subprocess
import pytest
import yaml
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.core.orchestration.session_contracts import GlobalSettings

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize("flag", ["--standalone=bad", "--from-unknown=bad"])
def test_global_rejects_invalid_entry_options(tmp_path, flag, capsys):
    with pytest.raises(SystemExit) as error:
        get_args(["global", "--root", str(tmp_path), flag])
    assert error.value.code == 2 and flag in capsys.readouterr().err


@pytest.mark.parametrize("entry", ["global", "master"])
def test_management_ui_choices_match_help(entry, capsys, tmp_path, monkeypatch):
    """Both controller commands expose only local frontends."""
    from ucagent.launcher.entry import run

    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as error:
        run([entry, "--ui", "web"])
    assert error.value.code == 2 and "invalid choice" in capsys.readouterr().err
    assert not (tmp_path / "workspace").exists()


def test_global_defaults_to_idle_tui(tmp_path):
    options = parse_launch_options(get_args(["global", "--root", str(tmp_path), "--ui", "tui"]))
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    _, plan, _ = prepare_launch(LaunchRequest(**options))
    assert plan.interface == "tui"
    assert not any(c.startswith(("chat ", "loop", "continue")) for c in options["commands"])

@pytest.mark.parametrize("flags", [
    ["--multi"],
    ["DUT", "--multi"],
])
def test_task_name_requires_an_initial_super(tmp_path, flags):
    with pytest.raises(SystemExit):
        parse_launch_options(get_args(["global", "--root", str(tmp_path), *flags, "--name", "Adder"]))


def test_single_accepts_task_name_with_source(tmp_path):
    """Single passes its explicit task name to the shared workspace allocator."""
    options = parse_launch_options(get_args(["run", str(tmp_path / "source"), "--root", str(tmp_path), "--dut", "DUT",
                                            "--name", "Adder"]))
    assert options["task_name"] == "Adder"
    assert options["source"] == str(tmp_path / "source")


def test_global_initial_prompt_is_one_turn(tmp_path):
    options = parse_launch_options(get_args(["global", "--root", str(tmp_path), "--loop", "--message", "do this", "--exit-on-completion"]))
    assert options["interface"] == "none"
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    _, plan, _ = prepare_launch(LaunchRequest(**options))
    assert "chat 'do this'" in plan.commands
    assert not any(c.startswith("loop") for c in plan.commands)


def test_global_app_selects_initial_workflow(tmp_path):
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch

    (tmp_path / "plugins").mkdir()
    config = tmp_path / "config.yaml"
    config.write_text('plugin:\n  search_paths: ["{WORKSPACE}/plugins"]\n')
    args = get_args(["global", "--app", "toffee-ut", "--root", str(tmp_path), "--start", "DUT", "--config", str(config),
                     "--multi", "--message", "Verify the DUT"])
    request = LaunchRequest(**parse_launch_options(args))
    prepared, _, _ = prepare_launch(request)

    assert prepared.initial_workflow == "toffee-ut:ut"
    assert request.initial_instruction == "Verify the DUT"
    assert not any(command.startswith("chat ") for command in request.commands)


def test_global_uses_dedicated_controller_directory(tmp_path):
    """Global session state is separate from the management root."""
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch

    config = tmp_path / "config.yaml"
    config.write_text('common:\n  agent:\n    backend:\n      key_name: langchain\n')
    args = get_args([
        "global", "--root", str(tmp_path), "--ui", "tui", "--config", str(config),
    ])
    request = LaunchRequest(**parse_launch_options(args))

    prepared, _, _ = prepare_launch(request)

    assert Path(prepared.workspace) == tmp_path / "global"
    assert (tmp_path / "global/.ucagent/global.json").is_file()
    assert not (tmp_path / ".ucagent/workspace.json").exists()

@pytest.mark.parametrize("backend", ["langchain", "codex"])
@pytest.mark.parametrize("external", [True, False])
def test_documented_policy_limits_catalog_to_toffeeut(backend, external):
    """The optional catalog restriction resolves ToffeeUT for each supported tool mode."""
    from ucagent.core.task.catalog import WorkflowCatalog
    from ucagent.util.config import Config
    document = (ROOT / "docs/content/02_usage/13_global_agent.md").read_text()
    policy = yaml.safe_load(document.split("```yaml\n", 1)[1].split("```", 1)[0])
    profile = policy["management"]["profiles"]["standard"].setdefault("super", {})
    profile.setdefault("agent", {}).setdefault("backend", {})["key_name"] = backend
    profile.setdefault("execution", {})["embed_tools"] = "off" if external else "on"
    settings = GlobalSettings(launch={"profiles": policy["management"]["profiles"]}, management=policy["management"])
    catalog = WorkflowCatalog(Config(policy))
    assert set(catalog.entries) == {"toffee-ut:ut"}
    workflow = catalog.resolve("toffee-ut:ut").workflow
    assert workflow.config_file.is_file() and workflow.purpose
    assert settings.launch.profiles["standard"].super.agent.backend["key_name"] == backend
    assert settings.launch.profiles["standard"].super.execution.embed_tools == ("off" if external else "on")


@pytest.mark.parametrize("target,workflow,interface", [
    ("global", None, "tui"), ("global_tui", None, "tui"),
    ("global_interactive", None, "console"),
    ("global", "toffee-ut:ut", "tui"), ("global", "formal:formal", "tui"),
])
def test_make_entry_contract(target, workflow, interface, tmp_path, monkeypatch):
    """One entry selects any initial workflow without restricting later requests."""
    monkeypatch.setenv("MAKELEVEL", "1")
    variables = ["WORKSPACE=" + str(tmp_path)]
    if workflow:
        variables += ["GLOBAL_DUT=Adder", "GLOBAL_TASK_WORKFLOW=" + workflow, "GLOBAL_TASK_NAME=Adder-UT"]
    result = subprocess.run(["make", "--no-print-directory", "-n", target, *variables],
                            cwd=ROOT, capture_output=True, text=True, check=True)
    launch = shlex.split(result.stdout.strip().splitlines()[-1])
    args = get_args(launch[2:])
    assert args.global_session and args.agent_mode == ("multi" if workflow else None)
    assert args.applications == ([workflow] if workflow else None)
    assert args.dut == ("Adder" if workflow else None)
    assert args.task_name == ("Adder-UT" if workflow else None)
    assert interface in launch
    assert "--message" not in launch
    assert "--exit-on-completion" not in launch
    assert "--loop" not in launch
    assert not any("management.catalog.allowed_workflows" in value for value in launch)


def test_make_accepts_codex_and_headless_request(tmp_path, monkeypatch):
    """The ordinary entry supports both backend scopes and one-shot requests."""
    monkeypatch.setenv("MAKELEVEL", "1")
    result = subprocess.run([
        "make", "--no-print-directory", "-n", "global", "WORKSPACE=" + str(tmp_path), "GLOBAL_UI=",
        "GLOBAL_PROMPT=Verify the DUT", "GLOBAL_BACKEND=codex",
        "GLOBAL_ARGS=--backend codex --exit-on-completion",
    ], cwd=ROOT, capture_output=True, text=True, check=True)
    launch = result.stdout.strip().splitlines()[-1]
    assert '--message "Verify the DUT"' in launch
    assert "--backend codex" in launch
    assert "--exit-on-completion" in launch
    assert "--ui" not in launch


def test_global_mcp_prompt_uses_available_tools(tmp_path):
    """External and embedded Global backends use the same task control policy."""
    from ucagent.util.config import get_config
    cfg = get_config(workspace=str(tmp_path), workflow_config_file=str(ROOT / "ucagent/core/orchestration/global.yaml"))
    prompt = cfg.get_value("services.mcp.init_prompt")
    assert "StartWorkflowTask" in prompt and "ListWorkflows" in prompt
    for instructions in (prompt, cfg.get_value("global.prompts.system")):
        assert "ContinueWorkflowTask for live Supers" in instructions
        assert "ResumeWorkflowTask for exited Supers" in instructions
    assert "toffee-ut:ut" in prompt and "toffee-ut:ut" in cfg.get_value("global.prompts.system")


@pytest.mark.parametrize("backend", ["langchain", "codex"])
def test_resolved_global_prompts_distinguish_stop_from_end(tmp_path, backend):
    """Default, embedded and MCP prompts all teach the same per-task control decision."""
    from ucagent.util.config import get_config
    cfg = get_config(workspace=str(tmp_path), cfg_override={"global.agent.backend.key_name": backend},
                     workflow_config_file=str(ROOT / "ucagent/core/orchestration/global.yaml"))
    for key in ("global.prompts.system", "mission.prompt.system", "services.mcp.init_prompt"):
        prompt = cfg.get_value(key)
        assert '"停止/暂停/先停一下" (stop/pause) means PauseWorkflowTask' in prompt, key
        assert '"结束/取消任务/终止进程" (end/cancel/terminate) means CancelWorkflowTask' in prompt, key
        assert "PauseWorkflowTask(A), CancelWorkflowTask(B)" in prompt, key
        assert "do not substitute cancellation or start/restart a task just to pause it" in prompt, key
        assert "ContinueWorkflowTask for live Supers" in prompt, key
        assert "ResumeWorkflowTask for exited Supers" in prompt, key
        assert "Completed Supers require a user-selected zero-based stage" in prompt, key


@pytest.mark.parametrize("config_source", ["absent", "implicit", "explicit"])
def test_global_submits_toffeeut_with_optional_user_config(tmp_path, monkeypatch, config_source):
    """Actual Global construction must preserve optional config semantics when starting a Super."""
    from types import SimpleNamespace
    from ucagent import VerifyAgent
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.interfaces.server.api_master.managed import ManagedWorkflowMixin
    from ucagent.launcher.global_agent import configure_agent_sessions
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.runtime.global_session.sessions import GlobalSession
    from ucagent.runtime.events import EventBuffer
    from ucagent.util.config import LAUNCH_CONFIG
    from test_global_agent import Client

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "Adder"
    source.mkdir()
    (source / "Adder.v").write_text("module Adder; endmodule\n")
    flags = ["global", "--root", str(tmp_path), "--backend", "codex", "--ui", "tui",
             "--override", "runtime_options.agent_model_enabled=False"]
    config = None
    if config_source != "absent":
        config = tmp_path / ("config.yaml" if config_source == "implicit" else "custom.yaml")
        config.write_text("multi:\n  super:\n    agent: {cmd_timeout: 37}\n")
        if config_source == "explicit":
            flags.extend(["--config", str(config)])
    prepared, _, options = prepare_launch(LaunchRequest(**parse_launch_options(get_args(flags))))
    options["_run_backend_startup"] = False
    agent = VerifyAgent(**options)
    client = Client()
    agent.runtime_host = SimpleNamespace(events=EventBuffer(), log_settings={})
    monkeypatch.setattr("ucagent.launcher.global_agent.MasterTaskClient.discover", lambda project: client)
    monkeypatch.setattr(GlobalSession, "start", lambda self: None)
    runtime = None
    try:
        runtime = configure_agent_sessions(agent, prepared)
        assert agent.global_service.list_launch_profiles()["standard"]["backend"] is None
        task = runtime.start_workflow({"workflow": "toffee-ut:ut", "dut_name": "Adder",
            "source_workspace": str(source), "instruction": "Verify Adder with ToffeeUT"})
        payload = next(body for method, path, body in client.calls if path == "/api/tasks")
        assert payload["config"] == (str(config) if config else None)
        assert task["process_status"] == "waiting"
        child_request = ManagedWorkflowMixin._managed_launch_request(
            SimpleNamespace(_db_dir=str(tmp_path / "master")), client.task(task["task_id"]))
        token = LAUNCH_CONFIG.set(child_request["launch_config"])
        try:
            child = resolve_task_configuration(str(source), "Adder", config_file=payload["config"],
                applications=["toffee-ut:ut"])
        finally:
            LAUNCH_CONFIG.reset(token)
        assert child.workflow_ref == "toffee-ut:ut"
        assert child.cfg.agent.backend.key_name == prepared.cfg.common.agent.backend.key_name
        assert prepared.cfg.agent.backend.key_name == "codex"
        assert prepared.cfg.runtime_options.agent_model_enabled is False
        assert child.cfg.runtime_options.agent_model_enabled is True
        assert child.cfg.agent.backend.key_name != prepared.cfg.agent.backend.key_name
        if config:
            assert child.cfg.agent.cmd_timeout == 37
    finally:
        if runtime is not None:
            runtime.close()
        agent._startup_cleanup.close()


@pytest.mark.parametrize("directory", ["clean-workspace", "attach"])
def test_global_directory_does_not_dispatch_commands(directory):
    args = get_args(["global", "--root", directory])
    assert args.global_session and args.workspace == directory
    assert args.subcommand == "global"


@pytest.mark.parametrize("flag", ["--internal-super", "--internal-switch-config", "--standalone", "--unrelated"])
def test_global_parser_rejects_task_and_master_options(flag):
    with pytest.raises(SystemExit) as error:
        get_args(["global", "--root", "workspace", flag])
    assert error.value.code == 2


def test_global_help_only_lists_controller_options(capsys):
    with pytest.raises(SystemExit) as exit:
        get_args(["global", "--help"])
    assert exit.value.code == 0
    help_text = capsys.readouterr().out
    assert "usage: ucagent global " in help_text
    assert all(flag not in help_text for flag in ("--standalone", "--internal-super", "--preview"))


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_master_is_independent_of_workflow_mode(tmp_path, mode):
    from contextlib import ExitStack
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    settings = tmp_path / ".ucagent/setting.yaml"
    settings.parent.mkdir()
    settings.write_text(f"runtime_options:\n  agent_mode: {mode}\n")
    from ucagent.launcher.management import management_request
    request = management_request(get_args(["master", str(tmp_path)]))
    assert request.cfg.get_value("runtime_options.agent_mode") == mode
    assert not (tmp_path / "global").exists()
