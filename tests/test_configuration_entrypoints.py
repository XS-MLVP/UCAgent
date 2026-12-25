"""Public configuration decisions against real files, worker commands and CLI execution."""
import json
from pathlib import Path
import pytest

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.entry import run
from ucagent.runtime.management.command import launch_environment
from ucagent.util.config import get_config


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def test_init_and_read_only_inspection(tmp_path, capsys):
    assert run(["config", "init"])
    file = tmp_path / "config.yaml"
    initial = file.read_bytes()
    with pytest.raises(FileExistsError):
        run(["config", "init"])
    assert file.read_bytes() == initial
    file.write_text("applications: []\nsingle: {agent: {connection: {api_key: fixture-not-for-output}}}\n"
                    "skill: {enabled: false}\n")
    capsys.readouterr()
    for action in ("show", "explain", "validate"):
        assert run(["config", action])
        captured = capsys.readouterr()
        assert "fixture-not-for-output" not in captured.out + captured.err
        if action == "show":
            assert json.loads(captured.out)["skill.enabled"] is False
        elif action == "explain":
            report = json.loads(captured.out)
            assert report["project"] == str(file)
            assert next(row for row in report["settings"] if row["field"] == "skill.enabled")["source"] == str(file)
    assert not (tmp_path / "workspace").exists()


@pytest.mark.parametrize("flag, expected", [(None, False), ("--skills", True), ("--no-skills", False)])
def test_literal_paths_and_inherited_booleans(tmp_path, flag, expected):
    Path("config.yaml").write_text("applications: []\nskill: {enabled: false}\n")
    argv = ["run", "--standalone", "work", "--dut", "Example", "--log-file", "task-1@dut@flow/log",
            "--loop-msg", "check a@b", "--override", "logging.message_file=@@delete"]
    args = get_args(argv + ([flag] if flag else []))
    opts = parse_launch_options(args)["task_options"]
    cfg = get_config(None, opts["cfg_override"], str(tmp_path / "work"))
    assert cfg.skill.enabled is expected
    assert cfg.logging.file == "task-1@dut@flow/log"
    assert cfg.logging.message_file == "@delete"
    assert cfg.single.execution.loop_msg == "check a@b"


@pytest.mark.parametrize("name, field", [
    ("skills", "skill.enabled"),
    ("loop", "single.execution.loop"),
    ("exit-on-completion", "single.execution.exit_on_completion"),
    ("stream", "ui.stream"),
    ("context-tools", "tools.context_management"),
    ("force-todo", "single.direct.force_todo"),
    ("todo-tools", "single.direct.use_todo_tools"),
    ("history", "history.enabled"),
    ("cmd-api", "services.cmd.enabled"),
    ("web-terminal", "services.web_terminal.enabled"),
    ("log", "logging.enabled"),
])
@pytest.mark.parametrize("inherited", [False, True])
def test_run_preference_inherits_or_overrides_project(name, field, inherited):
    """Each compact help entry represents two switches and an inherited value."""
    from ucagent.core.agent.settings import resolve_agent_config

    config = {"applications": []}
    node = config
    *parents, key = field.split(".")
    for parent in parents:
        node = node.setdefault(parent, {})
    node[key] = inherited
    Path("config.yaml").write_text(json.dumps(config))
    argv = ["run", "--standalone", "work", "--dut", "Adder", "--ui", "console"]
    for flags, expected in [([], inherited), ([f"--{name}"], True), ([f"--no-{name}"], False)]:
        launch = parse_launch_options(get_args([*argv, *flags]))
        task = launch["task_options"]
        cfg = resolve_agent_config(get_config(task["config_file"], task["cfg_override"], task["workspace"]))
        assert cfg.get_value(field) is expected, flags
        startup = {
            "log": launch["log"],
            "stream": task["stream_output"],
            "history": not task["no_history"],
            "cmd-api": "http" in launch["services"],
            "web-terminal": "terminal" in launch["services"],
        }
        if name in startup:
            assert startup[name] is expected, flags


def test_conflicts_rejected_before_allocation():
    for values in (["--skills", "--no-skills"], ["--seed", "0", "--seed", "1"], ["--skills", "false"]):
        with pytest.raises(SystemExit):
            get_args(["run", "Example", *values])
    for flags in (["--no-skills", "--override", "skill.enabled=True"], ["--seed", "1", "--override", "seed=2"]):
        with pytest.raises(ValueError, match="Conflicting"):
            parse_launch_options(get_args(["run", "Example", *flags]))
    assert not Path("workspace").exists()


@pytest.mark.parametrize("command, role", [
    (["run", "Adder"], "single"), (["plan", "Adder", "--multi"], "multi.super"),
    (["global", "--message", "status"], "global"),
])
def test_model_flag_selects_current_connection_only(command, role, monkeypatch):
    """A connection model never rewrites the external client's free-form arguments."""
    from ucagent.core.agent.settings import resolve_agent_config
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS", "-m deepseek-flash")
    args = get_args([*command, "--model", "project@model"])
    overrides = parse_launch_options(args)["task_options"]["cfg_override"]
    cfg = get_config(None, overrides)
    assert cfg.get_value(role + ".agent.connection.model_name") == "project@model"
    resolved = resolve_agent_config(cfg)
    assert resolved.agent.openai.model_name == "project@model"
    assert resolved.agent.cli_backend.extra_args == "-m deepseek-flash"
    with pytest.raises(ValueError, match="Conflicting"):
        parse_launch_options(get_args([*command, "--model", "model-a", "--override",
                                       role + ".agent.connection.model_name=model-b"]))


def test_single_options_are_scoped_to_the_initial_global_task():
    """Global exposes Single preferences only for a specifically selected initial Single."""
    options = ["--no-force-todo", "--todo-tools", "--interaction-mode", "enhanced"]
    for command in (["global", "--message", "status"], ["global", "--start", "Adder", "--multi"]):
        with pytest.raises(ValueError, match="--start SOURCE --single"):
            parse_launch_options(get_args([*command, *options]))
    request = parse_launch_options(get_args(["global", "--start", "Adder", "--single", *options]))
    assert request["initial_options"] == {"single.direct.force_todo": False, "single.direct.use_todo_tools": True,
                                           "single.direct.interaction_mode": "enhanced"}
    assert not any(key.startswith("single.direct.") for patch in request["task_options"]["cfg_override"]
                   for key in patch)


def test_bare_command_only_shows_quick_start_examples(capsys):
    """No arguments should show common scenarios without launching anything."""
    with pytest.raises(SystemExit) as result:
        run([])
    assert result.value.code == 0
    output = capsys.readouterr().out
    assert "ucagent --help" in output and "  ucagent master\n" in output
    assert "Manage tasks" not in output and not Path("workspace").exists()


@pytest.mark.parametrize("value", [None, "", "-m deepseek-flash"])
def test_worker_environment_overrides_host(value):
    key = "UC_ENV_CMD_BACKEND_EX_ARGS"
    env = launch_environment({"client_launch": {"active": True}, "task_environment": {key: value}}, {key: "-m host"})
    assert env.get(key) == value
    assert (key in env) == (value is not None)
    assert launch_environment({"env": {key: "-m web"}}, {key: "-m host"})[key] == "-m web"


def test_global_once_rejects_disabled_turn():
    from ucagent.launcher.plan import LaunchRequest, build_launch_plan

    Path("config.yaml").write_text("global: {execution: {loop: false}}\n")
    options = parse_launch_options(get_args(["global", "--once", "--message", "status"]))
    cfg = get_config(None, options["task_options"]["cfg_override"])
    with pytest.raises(ValueError, match="requires a model turn"):
        build_launch_plan(LaunchRequest(**options), cfg)


@pytest.mark.parametrize("option", [["--web-terminal"], []])
def test_global_local_interface_only(option):
    if not option:
        Path("config.yaml").write_text("ui: {mode: web}\n")
    with pytest.raises(ValueError, match="local terminal"):
        run(["global", "--message", "status", *option])
    assert not Path("workspace").exists()


def test_web_listener_port_and_credentials(tmp_path, monkeypatch):
    from ucagent.interfaces.server import api_terminal
    secret = tmp_path / "key"
    secret.write_text("test-password")
    received = []
    def listen(argv, *, spec, **kwargs):
        received.append(api_terminal._resolve_web_console_bind(spec))
        assert "test-password" not in " ".join(argv)
    monkeypatch.setattr(api_terminal, "_serve_web_console", listen)
    run(["run", "Adder", "--ui", "web", "--web-listen", "127.0.0.1:0", "--web-password-file", str(secret)])
    assert received == [("127.0.0.1", 0, "test-password")]


def test_cluster_command_dependencies_are_scoped(tmp_path, monkeypatch):
    from ucagent.interfaces.server.api_master import MasterApiServer

    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS", "-m deepseek-flash")
    monkeypatch.setenv("UNRELATED_SESSION_VALUE", "private")
    server = MasterApiServer(workspace=str(tmp_path / "root"), cfg=get_config())
    try:
        env = server._launch_environment({})
        selected = server._cluster_env(env, {})
        assert selected["UC_ENV_CMD_BACKEND_EX_ARGS"] == "-m deepseek-flash"
        assert "UNRELATED_SESSION_VALUE" not in selected
    finally:
        server.stop()


def test_console_explains_the_live_snapshot_and_masks_private_fields(tmp_path):
    from types import SimpleNamespace
    from ucagent.core.agent.settings import resolve_agent_config
    from ucagent.runtime.control.commands import CommandSession, create_registry
    from ucagent.runtime.control.controller import Controller, ControlError

    file = tmp_path / "config.yaml"
    file.write_text("applications: []\nskill: {enabled: false}\n"
                    "single: {agent: {connection: {api_key: fixture-not-for-output}}}\n")
    cfg = resolve_agent_config(get_config(None, [], str(tmp_path)), "single")
    registry = create_registry(Controller(SimpleNamespace(workspace=str(tmp_path), cfg=cfg)))
    session = CommandSession(tmp_path)
    file.write_text("skill: {enabled: true}\n")
    row, = registry.execute("config_explain skill.enabled", session).data["fields"]
    assert row["value"] is False and row["source"] == str(file)
    assert "fixture-not-for-output" not in json.dumps(registry.execute("config_explain", session).data)
    with pytest.raises(ControlError, match="Unknown or private"):
        registry.execute("config_explain private_setting", session)


@pytest.mark.parametrize("command", [["master"], ["config", "validate"], ["plan", "work"]])
def test_inspection_and_launch_reserve_worker_identity(command):
    with pytest.raises(ValueError, match="agent_run"):
        get_args([*command, "--override", "agent_run.agent_role=global"])


def test_explain_argument_precedence_without_printing_values(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS", "-m deepseek-flash")
    monkeypatch.delenv("UC_ENV_CMD_BACKEND_EX_ARGS_N", raising=False)
    monkeypatch.setenv("TEAM_MODEL", "private-test-model")
    path = tmp_path / "config.yaml"
    path.write_text('applications: []\nsingle:\n  agent:\n    cli_backend:\n'
                    '      extra_args: "-m $(TEAM_MODEL: default)"\n'
                    '    backend:\n      opencode:\n        args:\n          extra_args: ""\n')
    assert run(["config", "explain", "common.agent.cli_backend", "--role", "single"])
    captured = capsys.readouterr()
    for secret in ("deepseek-flash", "private-test-model"):
        assert secret not in captured.out + captured.err
    rows = {item["field"]: item for item in json.loads(captured.out)["fields"]}
    args = rows["agent.cli_backend.extra_args"]
    assert args["value"] == "<redacted>" and args["cleared"] and args["overridden"]
    assert args["overridden_by"]["field"] == "agent.backend.opencode.args.extra_args"
    assert [item["environment"] for item in args["declarations"]] == [
        {"UC_ENV_CMD_BACKEND_EX_ARGS": True}, {"TEAM_MODEL": True}, {}]
    assert rows["agent.cli_backend.extra_new_args"]["declarations"][0]["environment"] == {
        "UC_ENV_CMD_BACKEND_EX_ARGS_N": False}
    assert run(["config", "explain", "common.agent.cli_backend.extra_args", "--role", "global"])
    global_row, = json.loads(capsys.readouterr().out)["fields"]
    assert not global_row["overridden"] and not global_row["cleared"]
    with pytest.raises(ValueError, match="Conflicting"):
        run(["config", "explain", "--role", "single", "--override", "runtime_options.agent_mode=multi"])


def test_extraction_base_is_specific_to_archived_workspaces():
    for argv in (["run", "src"], ["run", "--standalone", "work", "--dut", "DUT"],
                 ["global", "--start", "src"]):
        with pytest.raises(SystemExit):
            get_args([*argv, "--extract-dir", "base"])
    with pytest.raises(SystemExit):
        get_args(["run", "https://example.invalid/data", "--dut", "DUT"])
    for path in ("design.TAR.GZ", "https://example.invalid/design.tar.gz?part=2"):
        with pytest.raises(SystemExit):
            get_args(["run", path])
        args = get_args(["run", path, "--dut", "DUT", "--extract-dir", "base"])
        assert args.workspace == path and args.source is None and args.workspace_base == "base"


def test_stage_edits_use_executable_indices_before_admission(tmp_path):
    from ucagent.core.agent.stages import validate_stage_selection
    from ucagent.util.config import Config

    stage = dict(name="A", desc="test", task="verify")
    cfg = Config({"stage": [dict(stage, stage=[stage, dict(stage, ignore=True)]), dict(stage, skip=True)]})
    validate_stage_selection(cfg, [0], [1], 0)
    for skip, unskip in (([1], [1]), ([-1], []), ([], [2]), ([True], [])):
        with pytest.raises(ValueError, match="stage"):
            validate_stage_selection(cfg, skip, unskip)

    source = Path(__file__).resolve().parents[1] / "examples/Adder"
    for edits in (["--skip", "0", "--unskip", "0"], ["--skip", "100000"]):
        with pytest.raises(ValueError, match="stage"):
            run(["plan", str(source), *edits])
    assert not (tmp_path / "workspace").exists()


@pytest.mark.parametrize("command", [
    "", "run", "plan", "master", "global", "resume", "config init", "config show", "config explain",
    "config validate", "config test", "plugin show", "plugin validate", "hook message", "hook message continue", "upgrade", "delete",
])
def test_help_is_task_free_even_with_invalid_project_settings(command, tmp_path, capsys, monkeypatch):
    """Help must work before a project can load, and must not execute the requested action."""
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS", "-m private-model-example")
    project = tmp_path / "config.yaml"
    project.write_text("invalid: [")
    with pytest.raises(SystemExit) as exit_info:
        run([*command.split(), "--help"])
    assert exit_info.value.code == 0
    output = capsys.readouterr()
    assert output.out.startswith("usage: ucagent ")
    assert "private-model-example" not in output.out + output.err
    assert project.read_text() == "invalid: ["
    assert not (tmp_path / "workspace").exists()
