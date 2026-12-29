"""CLI and Python startup contracts, including validation, ordering and cleanup."""

from master_workspace_fixture import yaml_worker_args
from ucagent.launcher.plan import LaunchRequest
import argparse
import json
import re
from pathlib import Path
from unittest import mock

import pytest
import yaml

from ucagent.interfaces.cli.arguments import get_args
from ucagent.launcher.entry import run
from ucagent.util.config import get_config


def parse_arguments(*arguments):
    """Parse a caller-owned argument vector without changing the real process."""
    with mock.patch("sys.argv", ["ucagent", *arguments]):
        return get_args()


def argument_contract():
    """Capture the public parser schema, excluding presentation and version text."""
    captured = []
    original = argparse.ArgumentParser.parse_args

    def capture(parser, *args, **kwargs):
        """Record the parser used by the actual public entrypoint."""
        captured.append(parser)
        return original(parser, *args, **kwargs)

    with mock.patch.object(argparse.ArgumentParser, "parse_args", capture):
        parse_arguments("run", "DUT", "--root", "workspace", "--dut", "DUT")
    return {
        action.option_strings[0] if action.option_strings else action.dest: {
            "options": action.option_strings,
            "default": action.default,
            "const": action.const,
            "nargs": action.nargs,
            "type": getattr(action.type, "__name__", None),
            "choices": list(action.choices) if action.choices else None,
            "required": action.required,
            "hidden": action.help == argparse.SUPPRESS,
        }
        for action in captured[0]._actions
    }


def test_public_argument_contract():
    """Check run option spellings, defaults, arity, types, choices and visibility."""
    expected = json.loads(Path(__file__).with_name("fixtures").joinpath(
        "cli_argument_contract.json").read_text())
    assert argument_contract() == expected


@pytest.mark.parametrize("options, enabled", [
    ([], None), (["--skills"], True), (["--no-skills"], False),
])
def test_skill_explicitness(options, enabled):
    assert parse_arguments("run", "dut", *options).use_skill is enabled


@pytest.mark.parametrize("flag", ["skills", "loop", "cmd-api", "log", "stream", "force-todo",
                                  "todo-tools", "context-tools", "web-terminal", "exit-on-completion"])
def test_reject_contradictory_switches(flag):
    """Both conflicting orders must fail instead of selecting the last value."""
    pair = ["--" + flag, "--no-" + flag]
    for arguments in (pair, pair[::-1]):
        with pytest.raises(SystemExit) as error:
            parse_arguments("run", "DUT", "--root", ".", "--dut", "DUT", *arguments)
        assert error.value.code == 2


@pytest.mark.parametrize("options, expected", [
    ([], None), (["--listen", "127.0.0.1:0"], "127.0.0.1:0"), (["--listen", "localhost:8800"], "localhost:8800"),
])
def test_master_optional_address(options, expected):
    assert parse_arguments("master", *options).listen == expected


def test_repeated_options_keep_order():
    args = parse_arguments("run", "dut", "--override", "write_dirs=+one,write_dirs=+two",
        "--override", "write_dirs=+three", "--seed", "5",
        "--icmd", "pwd", "--icmd", "status", "--plugin", "one", "--plugin", "two",
        "--meta", "label=one", "--meta", "label=two", "--stream", "--ui", "console", "--loop", "--exit-on-completion")
    assert args.override == [{"write_dirs": "+one"}, {"write_dirs": "+two"}, {"write_dirs": "+three"}]
    assert args.icmd == ["pwd", "status"]
    assert args.plugin == ["one", "two"]
    assert args.meta == {"label": "two"}
    assert args.seed == 5
    assert args.stream_output and args.ui == "console" and args.loop and args.exit_on_completion


@pytest.mark.parametrize("value", ["auto", "off", "on"])
def test_embedding_mode(value):
    assert parse_arguments("run", "dut", "--embed-tools", value).embed_tools == value


def test_invalid_interaction_choice_is_rejected():
    """Invalid choices fail at the parser boundary."""
    with pytest.raises(SystemExit) as error:
        parse_arguments("run", "DUT", "--root", "workspace", "--dut", "DUT", "--interaction-mode", "invalid")
    assert error.value.code == 2


def test_final_config_keeps_workspace_file_and_override_precedence(tmp_path, monkeypatch):
    """Workspace settings override the selected file, then an explicit request wins."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    settings = tmp_path / ".ucagent"
    settings.mkdir()
    (settings / "setting.yaml").write_text("seed: 2\n")
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("seed: 1\n")
    config = tmp_path / "config.yaml"
    config.write_text("seed: 3\n")
    cfg = get_config(str(config), [{"seed": 4}], str(tmp_path), workflow_config_file=str(workflow))
    assert cfg.seed == 4
    assert get_config(str(config), None, str(tmp_path), workflow_config_file=str(workflow)).seed == 2


@pytest.mark.parametrize("options, mode", [
    ([], "once"), (["--ui", "console"], "console"), (["--ui", "tui"], "console"),
    (["--mcp", "full"], "service"), (["--cmd-api"], "service"),
])
def test_startup_modes_preserve_initial_command_order(tmp_path, cli_runtime, options, mode):
    """Services start before ordered user commands and configuration commands."""
    config = tmp_path / "launch.yaml"
    config.write_text(yaml.safe_dump({'applications': [], 'common': {'agent': {'backend': {'key_name': 'langchain'}}}}))
    with mock.patch("sys.argv", ["ucagent", *yaml_worker_args(tmp_path), "--config", str(config),
        *options, "--icmd", "pwd", "--icmd", "status"]), \
         mock.patch("ucagent.core.agent.execution.VerifyAgent") as factory, \
         mock.patch("ucagent.interfaces.terminal.tui.enter_tui", return_value="") as tui_entry:
        factory.return_value.cfg.get_value.side_effect = lambda key, default=None: ["config-tail"] if key == "init_cmds" else default
        factory.return_value.cfg.agent.backend.key_name = "langchain"
        factory.return_value.emulate_config.return_value = None
        cli_runtime.registry.execute.return_value.data = {"ok": True}
        run()
    assert cli_runtime.startup.start.call_args.args[0] == ["logo_and_version", "pwd", "status", "config-tail"]
    if mode == "master":
        cli_runtime.services.start.assert_not_called()
    else:
        cli_runtime.services.start.assert_called_once_with("attachment", mock.ANY)
    startup_session = cli_runtime.startup.start.call_args.args[1]
    assert startup_session.session.cwd == tmp_path
    if "--cmd-api" in options:
        assert any(
            call.args[0] == "cmd_api_start 127.0.0.1 8765 --no-browser"
            for call in cli_runtime.registry.execute.call_args_list
        )
    if "tui" in options:
        tui_entry.assert_called_once_with(startup_session)
    else:
        tui_entry.assert_not_called()
    factory.return_value.pre_run.assert_called_once()
    from ucagent.runtime.host import RuntimeHost
    assert RuntimeHost.call_args.kwargs["mode"] == mode


def test_failed_service_start_stops_startup_and_shuts_down(tmp_path, cli_runtime):
    """A failed listener never reaches model/user commands and is cleaned up."""
    dut_source = tmp_path / "DUT"
    dut_source.mkdir()
    (dut_source / "DUT.v").write_text("module DUT; endmodule\n", encoding="utf-8")
    with mock.patch("sys.argv", ["ucagent", "run", str(tmp_path / "DUT"), "--root", str(tmp_path), "--dut", "DUT", "--mcp", "full"]), \
         mock.patch("ucagent.core.agent.execution.VerifyAgent"):
        cli_runtime.services.start_mcp.return_value = {"ok": False, "message": "listener failed"}
        with pytest.raises(RuntimeError, match="listener failed"):
            run()
    cli_runtime.startup.start.assert_not_called()
    cli_runtime.request_shutdown.assert_called_once_with("startup_or_runtime_failure", exit_code=1)
    cli_runtime.wait.assert_called_once_with(cli_runtime.shutdown_timeout)


def test_emulation_traverses_agent_checks(tmp_path, cli_runtime):
    """Configuration emulation runs stage validation rather than only loading YAML."""
    config = tmp_path / "launch.yaml"
    config.write_text("applications: []\nservices: {cmd: {enabled: true}, mcp: {mode: full}}\n"
                      "stage: [{name: inspect, desc: inspect, task: check}]\n")
    caller = Path.cwd()
    with mock.patch("sys.argv", ["ucagent", "config", "test", str(config)]), \
         mock.patch("ucagent.core.agent.execution.VerifyAgent") as factory:
        run()
    factory.return_value.emulate_config.assert_called_once()
    assert Path.cwd() == caller
    cli_runtime.services.start_mcp.assert_not_called()
    cli_runtime.registry.execute.assert_not_called()
    cli_runtime.services.start.assert_not_called()
    assert factory.call_args.kwargs["_run_backend_startup"] is False
    cli_runtime.startup.start.assert_not_called()
    cli_runtime.request_shutdown.assert_called_once_with("emulation_finished", exit_code=0)


@pytest.mark.parametrize("option", ["--version", "plugins"])
def test_management_does_not_construct_agent(option):
    """Task-free management succeeds without a workspace or Agent constructor."""
    with mock.patch("sys.argv", ["ucagent", option]), \
         mock.patch("ucagent.core.agent.execution.VerifyAgent") as factory, \
         mock.patch("ucagent.core.plugins.available_plugin_names", return_value=[]):
        if option == "--version":
            with pytest.raises(SystemExit) as error:
                run()
            assert error.value.code == 0
        else:
            run()
    factory.assert_not_called()


def displayed_options(output):
    """Expand compact labels only in option rows, excluding prose, usage and examples."""
    flags = []
    for short, label in re.findall(r"^  (?:(-\w), )?(--\S+)", output, re.MULTILINE):
        if short:
            flags.append(short)
        if label.startswith("--[no-]"):
            flags.extend([label.replace("[no-]", ""), label.replace("[no-]", "no-")])
        else:
            flags.append(label)
    return flags


def test_grouped_help_covers_public_options_and_hides_internal_transport():
    """Every public parameter has one help group; internal options remain invisible."""
    from ucagent.interfaces.cli.arguments import build_argument_parser
    parser = build_argument_parser()
    groups = {group.title: group for group in parser._action_groups}
    assert {"Workflow and inputs", "Execution and tools", "Interface and services"} <= groups.keys()
    help_text = displayed_options(parser.format_help())
    for action in parser._actions:
        for option in action.option_strings:
            assert (option in help_text) == (action.help != argparse.SUPPRESS), option


def test_parser_accepts_explicit_vector_without_reading_process_argv():
    """Library callers can parse arguments without mutating global process state."""
    with mock.patch("sys.argv", ["ucagent", "--invalid-process-option"]):
        args = get_args(["run", "DUT", "--root", "workspace", "--dut", "DUT", "--seed", "12"])
    assert args.workspace == "workspace" and args.seed == 12


@pytest.mark.parametrize(("selection", "workflow"), [
    ([], "toffee-ut:ut"),
    (["--app", "toffee-ut:ut"], "toffee-ut:ut"),
    (["--app", "toffee-ut"], "toffee-ut:ut"),
    (["--app", "toffee-ut:adopt"], "toffee-ut:adopt"),
    (["--app=toffee-ut:adopt"], "toffee-ut:adopt"),
])
def test_explicit_application_selects_workflow(tmp_path, selection, workflow):
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.preparation import prepare_launch
    from toffee_ut.workspace.project_setup import scaffold

    scaffold(tmp_path, "DUT")
    config = tmp_path / "launch.yaml"
    config.write_text("{}\n")
    args = get_args(["run", str(tmp_path / "DUT"), "--root", str(tmp_path), "--config", str(config), *selection])
    request = LaunchRequest(**parse_launch_options(args))
    options = dict(request.task_options, workspace=str(tmp_path), dut_name="DUT")
    prepared, _, _ = prepare_launch(LaunchRequest(**{**request.__dict__, "task_options": options,
        "temporary_prefix": None, "emulate_config": True}))
    assert prepared.workflow_ref == workflow
    assert prepared.output == "ut_project"


def test_application_resolves_in_workspace_with_templated_plugin_paths(tmp_path, monkeypatch):
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.preparation import prepare_launch

    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / "toffee-ut"
    workspace.mkdir()
    (workspace / "plugins").mkdir()
    from toffee_ut.workspace.project_setup import scaffold
    scaffold(workspace, "DUT")
    config = tmp_path / "launch.yaml"
    config.write_text('plugin:\n  search_paths: ["{WORKSPACE}/plugins"]\n')
    plugin_path = Path(__file__).resolve().parents[1] / "ucagent/applications/ToffeeUT"
    for selection in ([], ["--override", "plugin.search_paths=" + json.dumps([str(plugin_path)])]):
        args = get_args(["run", "DUT", "--app", "toffee-ut", "--root", str(workspace), "--config", str(config), *selection])
        request = LaunchRequest(**parse_launch_options(args))
        options = dict(request.task_options, workspace=str(workspace), dut_name="DUT")
        prepared, _, _ = prepare_launch(LaunchRequest(**{**request.__dict__, "task_options": options,
            "temporary_prefix": None, "emulate_config": True}))
        assert prepared.workflow_ref == "toffee-ut:ut"
        assert [item.plugin.name for item in prepared.plugins] == ["dvspec", "toffee-ut"]


def test_reserved_application_name_can_be_used_as_workspace():
    assert get_args(["run", "DUT", "--root", "toffee-ut", "--dut", "DUT"]).workspace == "toffee-ut"
    assert get_args(["run", "--config", "toffee-ut", "DUT"]).config == str(Path("toffee-ut").resolve())


@pytest.mark.parametrize(("options", "selection"), [
    (["--path", "project dir"], (None, None, None, None)),
    (["task-1", "--root", "project dir"], ("task-1", None, None, None)),
    (["task-1", "--root", "project dir", "--sub", "child", "--execution", "a" * 32],
     ("task-1", "child", "a" * 32, None)),
    (["task-1", "--root", "project dir", "--sub", "child", "--execution", "a" * 32, "--attempt", "2"],
     ("task-1", "child", "a" * 32, 2)),
])
def test_attach_subcommand_dispatches_parsed_values(options, selection):
    with mock.patch("ucagent.interfaces.cli.attach.attach") as attach:
        run(["attach", *options])
    attach.assert_called_once_with("project dir", *selection)


@pytest.mark.parametrize("arguments", [["attach"], ["attach", "task-1", "--path", "project"]])
def test_subcommands_reject_missing_required_options(arguments, capsys):
    with pytest.raises(SystemExit) as error:
        run(arguments)
    assert error.value.code == 2
    assert "--path" in capsys.readouterr().err


def test_web_console_receives_parsed_options_and_application():
    words = ["run", "DUT", "--app", "toffee-ut", "--ui", "web", "--override", "services.web_console.port=8443"]
    with mock.patch("ucagent.interfaces.server.api_terminal._serve_web_console") as serve:
        run(words)
    serve.assert_called_once_with(words, application=None, spec="127.0.0.1:8443", capture_path=None)


def test_workflow_selection_keeps_only_selected_resources(tmp_path):
    """Two workflows in one plugin preserve their own document/template pairing."""
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.plugins import LoadedPlugin, Plugin, PluginWorkflow
    workflows = []
    for name in ("alpha", "beta"):
        root = tmp_path / name
        root.mkdir()
        config = root / "workflow.yaml"
        config.write_text(f"output: {name}\n")
        docs = root / "docs"
        docs.mkdir()
        template = root / "template"
        template.mkdir()
        workflows.append(PluginWorkflow(name=name, config_file=config, guide_doc_paths=(docs,), template_dir=template))
    loaded = LoadedPlugin(Plugin(name="probe", version="1.0", description="Preparation probe", root=tmp_path,
        workflows=tuple(workflows)), selector="probe", source="test")
    config = tmp_path / "launch.yaml"
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: langchain\n')
    results = [resolve_task_configuration(str(tmp_path), "DUT", config_file=str(config), plugins=[loaded],
        applications=[f"probe:{name}"]) for name in ("alpha", "beta")]
    for result, name in zip(results, ("alpha", "beta")):
        assert result.output == name
        assert result.guide_doc_paths == (str(tmp_path / name / "docs"),)
        assert result.template_dir == str(tmp_path / name)
        assert result.workflow_config_file == str(tmp_path / name / "workflow.yaml")


def test_cli_prepared_configuration_is_reused_by_direct_construction(tmp_path):
    """Constructing from a prepared launch never reloads configuration or resources."""
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent import VerifyAgent
    args = get_args([*yaml_worker_args(tmp_path), "--config", str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
                     "--backend", "langchain", "--embed-tools", "off"])
    prepared, plan, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    with mock.patch("ucagent.core.agent.configuration.get_config", side_effect=AssertionError("duplicate config load")):
        agent = VerifyAgent(**options)
    assert agent.cfg is not prepared.cfg
    assert agent.cfg.agent.as_dict() == prepared.cfg.agent.as_dict()
    assert agent.workflow_config_file == (prepared.workflow_config_file or "")
    assert plan.backend == "langchain"
    agent._startup_cleanup.close()


def test_final_config_backend_override_determines_dependency(tmp_path):
    """An explicit local backend override supersedes a configured MCP backend."""
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    config = tmp_path / "launch.yaml"
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: codex\n')
    args = get_args([*yaml_worker_args(tmp_path), "--config", str(config), "--backend", "langchain"])
    prepared, plan, _ = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    assert prepared.cfg.agent.backend.key_name == plan.backend == "langchain"
    assert "mcp" not in plan.services


def test_resource_failure_restores_exact_original_document_modes(tmp_path):
    """A failure after making runtime docs writable restores their original modes."""
    import stat
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.workspace.assets import prepare_resources
    docs = tmp_path / "guide_doc"
    docs.mkdir()
    document = docs / "existing.md"
    document.write_text("existing task document")
    document.chmod(0o440)
    prepared = resolve_task_configuration(str(tmp_path), "DUT", config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[{"common.agent.backend.key_name": "langchain"}])
    with mock.patch("ucagent.core.workspace.assets.copy_skill_files", side_effect=RuntimeError("skill copy failed")):
        with pytest.raises(RuntimeError, match="skill copy failed"):
            prepare_resources(prepared)
    assert stat.S_IMODE(document.stat().st_mode) == 0o440
    assert document.read_text() == "existing task document"


def test_partial_protection_failure_restores_permissions(tmp_path):
    """A permission operation failing partway through cannot leave protected files."""
    import stat
    from ucagent.core.workspace.permissions import PermissionChanges, apply_file_protection
    from ucagent.util.config import Config
    target = tmp_path / "input.txt"
    target.write_text("input")
    target.chmod(0o640)
    permissions = PermissionChanges(str(tmp_path))
    cfg = Config({"un_write_dirs": ["input.txt"], "write_dirs": []})

    def fail_after_chmod(*args, **kwargs):
        """Simulate a filesystem failure after one successful chmod."""
        target.chmod(0o444)
        raise OSError("protection failed")

    with mock.patch("ucagent.core.workspace.permissions.fc.chmode_ro_by_pattern", side_effect=fail_after_chmod):
        with pytest.raises(OSError, match="protection failed"):
            apply_file_protection(cfg, str(tmp_path), None, permissions)
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    permissions.restore()
    assert not permissions.modes


def test_disabled_skills_need_no_skill_directory_or_config_reload(tmp_path):
    """Resource preparation consumes final config and honors a disabled skill setting."""
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.workspace.assets import prepare_resources
    prepared = resolve_task_configuration(str(tmp_path), "DUT", config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[{"skill.enabled": False}])
    with mock.patch("ucagent.core.agent.configuration.get_config", side_effect=AssertionError("duplicate config load")), \
         mock.patch("ucagent.core.workspace.assets.copy_skill_files", side_effect=AssertionError("disabled skills copied")):
        resources = prepare_resources(prepared)
    assert not (tmp_path / ".ucagent/skills").exists()
    resources.permissions.restore()


def test_instruction_destination_rejects_workspace_escape(tmp_path):
    """Instruction generation cannot write into the workspace parent."""
    from ucagent.core.workspace.assets import generate_instruction_file
    with pytest.raises(ValueError, match="inside the workspace"):
        generate_instruction_file(str(tmp_path), "DUT", "task", "../outside.md")


def manual_launch_args(tmp_path, *options, dut="DUT"):
    """Build a deterministic task with one protected input and no model integrations."""
    entry = yaml_worker_args(tmp_path, dut)
    target = Path(entry[2]) / "input.txt"
    target.write_text("preserved input")
    target.chmod(0o640)
    config = tmp_path / "launch.yaml"
    config.write_text(yaml.safe_dump({'applications': [], 'common': {'agent': {'backend': {'key_name': 'langchain'}, 'langfuse': {'enable': False}}}, 'skill': {'enabled': False}, 'un_write_dirs': ['input.txt'], 'vmanager': {'llm_suggestion': {'check_fail_refinement': {'enable': False}, 'check_pass_refinement': {'enable': False}}}, 'stage': [{'name': 'probe', 'desc': 'Probe', 'task': ['Inspect evidence'], 'checker': []}]}))
    return get_args([*entry, "--config", str(config), *options])


def test_agent_dispatches_bash_through_supplied_executor(tmp_path):
    """The configured Bash tool must use the dispatcher passed to the Agent."""
    from ucagent import VerifyAgent
    from ucagent.core.process import ExecutionRequest, ExecutionResult, ProcessDispatcher
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.preparation import prepare_launch

    args = manual_launch_args(tmp_path, "--override", "tools.ignore_tools=[]")
    _, _, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    backend = mock.Mock()
    backend.run.return_value = ExecutionResult(0, "injected", "")
    processes = ProcessDispatcher({"default": backend})
    agent = VerifyAgent(**options, processes=processes)
    try:
        assert agent.processes is processes
        bash = agent.get_tool_by_name("RunBashCommand")
        result = bash.invoke({"command": "printf local"})
        assert result == "[RETURN]\nCommand executed successfully.\nSTDOUT:\ninjected"
        backend.run.assert_called_once_with(
            ExecutionRequest(("/bin/bash", "-c", "printf local"), cwd=agent.workspace, timeout_s=60)
        )
    finally:
        agent._startup_cleanup.close()


@pytest.fixture
def process_plugin(tmp_path):
    """Load the example through normal startup with Bash disabled and no local executor."""
    from ucagent import ExecutionResult, ProcessDispatcher, ProcessExecutor, VerifyAgent
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.preparation import prepare_launch

    plugin = Path(__file__).resolve().parents[1] / "examples" / "ProcessPlugin"
    args = manual_launch_args(tmp_path, "--plugin", str(plugin), "--override", 'tools.ignore_tools=["RunBashCommand"]')
    _, _, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    compiler, simulator = mock.Mock(spec=ProcessExecutor), mock.Mock(spec=ProcessExecutor)

    def compile_image(request):
        """Stand in for iverilog so no simulator installation is needed."""
        assert Path(request.argv[-1]) == plugin / "src" / "smoke.sv"
        image = Path(request.argv[request.argv.index("-o") + 1])
        image.write_text("compiled")
        return ExecutionResult(0, "", "")

    compiler.run.side_effect = compile_image
    simulator.run.return_value = ExecutionResult(0, "PASS\n", "")
    processes = ProcessDispatcher({"compile": compiler, "simulation": simulator})
    agent = VerifyAgent(**options, processes=processes)
    try:
        assert agent.get_tool_by_name("RunBashCommand") is None
        yield agent.get_tool_by_name("RunIcarusSmoke"), compiler, simulator, agent.workspace
    finally:
        agent._startup_cleanup.close()


def test_plugin_dispatches_compile_and_simulation_without_bash(process_plugin):
    """One tool can use two host executors without exposing placement to the model."""
    from ucagent import to_mcp_tool

    tool, compiler, simulator, workspace = process_plugin
    assert to_mcp_tool(tool).parameters["properties"] == {}
    assert tool.invoke({}) == "PASS"
    compiler.run.assert_called_once()
    simulator.run.assert_called_once()
    build = compiler.run.call_args.args[0]
    run = simulator.run.call_args.args[0]
    assert build.cwd == run.cwd == str(workspace)
    assert build.argv[0] == "iverilog"
    assert run.argv == ("vvp", build.argv[build.argv.index("-o") + 1])
    assert not Path(run.argv[1]).exists()


def test_plugin_stops_before_simulation_on_invalid_build(process_plugin):
    """Neither a missing image nor a compiler failure can start a simulation."""
    from ucagent import ExecutionResult

    tool, compiler, simulator, _ = process_plugin
    compiler.run.side_effect = None
    compiler.run.return_value = ExecutionResult(0, "", "")
    assert "no image" in tool.invoke({})
    compiler.run.return_value = ExecutionResult(1, "", "syntax error")
    assert "syntax error" in tool.invoke({})
    compiler.run.side_effect = OSError("compiler unavailable")
    with pytest.raises(OSError, match="compiler unavailable"):
        tool.invoke({})
    simulator.run.assert_not_called()


@pytest.mark.parametrize("code, stdout", [(0, "FAIL"), (1, "PASS")])
def test_plugin_requires_success_and_simulation_evidence(process_plugin, code, stdout):
    """A valid result needs both a zero exit code and the expected output."""
    from ucagent import ExecutionResult

    tool, _, simulator, _ = process_plugin
    simulator.run.return_value = ExecutionResult(code, stdout, "")
    assert "Simulation failed" in tool.invoke({})


@pytest.mark.parametrize("boundary", ["tools", "backend", "stage"])
def test_component_failure_restores_prepared_permissions(tmp_path, boundary):
    """Failures after resource preparation restore input modes and close created backends."""
    import stat
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent import VerifyAgent
    args = manual_launch_args(tmp_path)
    _, _, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    targets = {"tools": "ucagent.core.agent.construction.create_plugin_tools",
               "backend": "ucagent.core.backends.langchain.UCAgentLangChainBackend.init",
               "stage": "ucagent.core.stage.StageManager.init_stage"}
    with mock.patch(targets[boundary], side_effect=RuntimeError("injected failure")), \
         mock.patch("ucagent.core.backends.langchain.UCAgentLangChainBackend.close") as close:
        with pytest.raises(RuntimeError, match="injected failure"):
            agent = VerifyAgent(**options)
            try:
                agent.require_backend()
            finally:
                agent._startup_cleanup.close()
    assert stat.S_IMODE((tmp_path / "task-1@DUT@ucagent@yaml/input.txt").stat().st_mode) == 0o640
    assert close.call_count == (1 if boundary == "backend" else 0)


@pytest.mark.parametrize("boundary", ["host", "session", "start", "mcp", "command"])
def test_application_failure_releases_resources_and_host_threads(tmp_path, boundary):
    """Failures before and after Host ownership leave no runtime thread or permission changes."""
    import stat
    import threading
    from ucagent.launcher.launch import run_application
    from ucagent.interfaces.cli.options import parse_launch_options
    options = ["--mcp", "full"] if boundary == "mcp" else ["--icmd", "stop"]
    if boundary == "command":
        options = ["--icmd", "unknown_initialization_command"]
    args = manual_launch_args(tmp_path, *options)
    targets = {"host": "ucagent.runtime.host.RuntimeHost.__init__",
               "session": "ucagent.runtime.session.RuntimeSession.__init__",
               "start": "ucagent.runtime.output.OutputBuffer.install",
               "mcp": "ucagent.runtime.services.ServiceManager.start_mcp"}
    from contextlib import nullcontext
    injection = mock.patch(targets[boundary], side_effect=RuntimeError("injected failure")) if boundary != "command" else nullcontext()
    before = {thread.ident for thread in threading.enumerate()}
    with injection, mock.patch("ucagent.core.backends.langchain.UCAgentLangChainBackend.close") as close:
        with pytest.raises(RuntimeError if boundary != "command" else SystemExit):
            run_application(LaunchRequest(**parse_launch_options(args)))
    close.assert_not_called()
    assert stat.S_IMODE((tmp_path / "task-1@DUT@ucagent@yaml/input.txt").stat().st_mode) == 0o640
    leaked = [thread for thread in threading.enumerate()
              if thread.ident not in before and thread.name.startswith("ucagent-")]
    for thread in leaked:
        thread.join(timeout=2)
    assert not [thread.name for thread in leaked if thread.is_alive()]


def test_host_takes_constructor_cleanup_once(tmp_path):
    """A directly constructed Agent transfers backend and exact permission cleanup to Host."""
    import stat
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.runtime.host import RuntimeHost
    from ucagent import VerifyAgent
    _, _, options = prepare_launch(LaunchRequest(**parse_launch_options(manual_launch_args(tmp_path))))
    with mock.patch("ucagent.core.backends.langchain.UCAgentLangChainBackend.close") as close:
        agent = VerifyAgent(**options)
        agent.require_backend()
        host = RuntimeHost(agent)
        agent._startup_cleanup.close()
        close.assert_not_called()
        host.start()
        host.request_shutdown()
        assert host.wait(3)["instance"] == "closed"
        host.request_shutdown()
    close.assert_called_once()
    assert stat.S_IMODE((tmp_path / "task-1@DUT@ucagent@yaml/input.txt").stat().st_mode) == 0o640


@pytest.mark.parametrize("options, automatic, requested", [
    ([], True, True), (["--ui", "console"], False, False), (["--ui", "tui"], False, False),
    (["--mcp", "full"], False, False), (["--mcp", "full", "--loop"], False, True),
    (["--mcp", "full", "--icmd", "nr"], False, True),
    (["--cmd-api"], False, False), (["--web-terminal"], False, False),
])
def test_model_launch_policy_requires_explicit_service_work(tmp_path, options, automatic, requested):
    """A service or view alone never schedules an internal model operation."""
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    args = manual_launch_args(tmp_path, *options, "--backend", "langchain")
    _, plan, _ = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    assert plan.default_model is automatic
    assert plan.model_requested is requested


@pytest.mark.parametrize("flags, enabled", [([], True), (["--no-context-tools"], False),
                                             (["--context-tools"], True)])
def test_context_tool_selection_reaches_the_agent(tmp_path, flags, enabled):
    """An omitted switch inherits the project value through tool assembly."""
    from ucagent import VerifyAgent
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.preparation import prepare_launch
    args = manual_launch_args(tmp_path, "--ui", "console", *flags)
    with Path(args.config).open("a") as project:
        project.write("tools: {context_management: true}\n")
    prepared, _, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    assert prepared.cfg.tools.context_management is enabled
    agent = VerifyAgent(**options)
    try:
        assert (agent.get_tool_by_name("ArbitContextSummary") is not None) is enabled
    finally:
        agent._startup_cleanup.close()


def test_model_free_queries_and_first_work_prepare_once(tmp_path):
    """Status, messages and context tools stay local; first work prepares one model pair."""
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent import VerifyAgent
    args = manual_launch_args(tmp_path, "--mcp", "full", "--backend", "langchain", "--context-tools")
    prepared, _, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    model = SimpleNamespace(model_name="test-model", temperature=0)
    graph = mock.Mock()
    graph.stream.return_value = []
    with mock.patch("ucagent.core.backends.langchain.agent.negotiate_openai_api_mode", return_value="responses") as probe, \
         mock.patch("ucagent.core.backends.langchain.agent.get_chat_model", return_value=model) as create_model, \
         mock.patch("ucagent.core.backends.langchain.agent.create_agent", return_value=graph) as create_graph:
        agent = VerifyAgent(**options)
        assert agent.cfg is not prepared.cfg
        assert agent.cfg.agent.as_dict() == prepared.cfg.agent.as_dict()
        for _ in range(3):
            agent.status_info()
            assert agent.messages_get_raw() == []
            assert agent.message_info()["count"] == 0
            agent.get_messages_cfg([])
            agent.message_summary()
        tool = agent.get_tool_by_name("ArbitContextSummary")
        assert "successfully" in tool.invoke({"message": "Local summary"})
        probe.assert_not_called()
        create_model.assert_not_called()
        create_graph.assert_not_called()
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(lambda _: agent.require_backend().prepare(), range(4)))
        agent.backend.do_work_values({}, {})
        agent.backend.do_work_stream({}, {})
        assert probe.call_count == 1 and create_model.call_count == 2 and create_graph.call_count == 1
        assert agent.message_manage_node.model.model is model
        agent._startup_cleanup.close()


def test_invalid_model_config_fails_only_when_model_is_requested(tmp_path):
    """An invalid model setup never blocks deterministic state access or silently degrades."""
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent import VerifyAgent
    args = manual_launch_args(tmp_path, "--mcp", "full", "--backend", "langchain")
    _, _, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    with mock.patch("ucagent.core.backends.langchain.agent.negotiate_openai_api_mode", side_effect=ValueError("invalid model configuration")) as probe, \
         mock.patch("ucagent.core.backends.langchain.agent.get_chat_model") as create:
        agent = VerifyAgent(**options)
        assert agent.backend is None and agent.messages_get_raw() == []
        probe.assert_not_called()
        for _ in range(2):
            with pytest.raises(ValueError, match="invalid model configuration"):
                agent.require_backend().do_work_values({}, {})
        probe.assert_called_once()
        create.assert_not_called()
        assert agent.cfg.agent.backend.key_name == "langchain"
        agent._startup_cleanup.close()


@pytest.mark.parametrize("capability", ["embedding", "check_fail_refinement", "check_pass_refinement"])
def test_optional_model_capabilities_keep_their_own_dependency_gate(tmp_path, capability):
    """Explicit embedding/review requirements cannot be silently disabled by MCP startup."""
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent import VerifyAgent
    options = ["--mcp", "full", "--backend", "langchain"]
    if capability == "embedding":
        options += ["--embed-tools", "on"]
    else:
        options += ["--override", f"vmanager.llm_suggestion.{capability}.enable=True"]
    args = manual_launch_args(tmp_path, *options)
    _, plan, constructor = prepare_launch(LaunchRequest(**parse_launch_options(args)))

    def review_gate(cfg, *args):
        """Expose only the explicitly enabled review dependency failure."""
        if cfg.enable:
            raise RuntimeError("review dependency unavailable")
        return None

    target = "ucagent.core.agent.construction.SemanticSearchInGuideDoc" if capability == "embedding" else "ucagent.core.stage.vmanager.get_llm_check_instance"
    failure = RuntimeError("embedding dependency unavailable") if capability == "embedding" else review_gate
    with mock.patch(target, side_effect=failure), \
         mock.patch("ucagent.core.backends.langchain.agent.get_chat_model") as main_model:
        with pytest.raises(RuntimeError, match="dependency unavailable"):
            VerifyAgent(**constructor)
        main_model.assert_not_called()
    assert not plan.default_model and not plan.model_requested


def test_live_mcp_tool_call_needs_no_main_model(tmp_path):
    """An actual MCP client discovers tools and reads a file without model preparation."""
    import asyncio
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from ucagent.runtime.host import RuntimeHost
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent import VerifyAgent
    args = manual_launch_args(tmp_path, "--mcp", "full", "--mcp-port", "0", "--backend", "langchain")
    _, plan, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    with mock.patch("ucagent.core.backends.langchain.agent.negotiate_openai_api_mode", side_effect=AssertionError("unexpected probe")) as probe, \
         mock.patch("ucagent.core.backends.langchain.agent.get_chat_model", side_effect=AssertionError("unexpected model")) as create:
        agent = VerifyAgent(**options)
        host = RuntimeHost(agent, mode=plan.mode)
        host.start()
        try:
            from ucagent.launcher.launch import configure_services
            configure_services(host.services)
            result = host.services.start_mcp(host="127.0.0.1", port=0)
            assert result["ok"], result
            server = host.services.get("mcp")

            async def exercise():
                """Use the real SDK transport against the runtime-owned endpoint."""
                async with streamable_http_client(server.url() + "/mcp") as (read, write):
                    async with ClientSession(read, write, read_timeout_seconds=5) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        assert "ReadTextFile" in {tool.name for tool in tools.tools}
                        result = await session.call_tool("ReadTextFile", {"path": "input.txt"})
                        assert not result.is_error
                        assert "preserved input" in str(result)

            asyncio.run(exercise())
            probe.assert_not_called()
            create.assert_not_called()
        finally:
            host.request_shutdown()
            assert host.wait(5)["instance"] == "closed"


def test_initialization_imports_are_explicit_and_not_exception_fallbacks():
    """Startup and model setup use exact imports, with no wildcard or try-import paths."""
    import ast
    root = Path(__file__).resolve().parents[1]
    files = [*root.joinpath("ucagent/launcher").rglob("*.py"),
             *root.joinpath("ucagent/core/workspace").rglob("*.py"),
             *root.joinpath("ucagent/core/agent/interaction").rglob("*.py"),
             root / "ucagent/__main__.py", root / "ucagent/core/agent/execution.py",
             root / "ucagent/core/backends/langchain/agent.py", root / "ucagent/util/models.py"]
    for path in files:
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert all(name.name != "*" for name in node.names), path
            if isinstance(node, ast.Try):
                imports = [child for statement in node.body for child in ast.walk(statement)
                           if isinstance(child, (ast.Import, ast.ImportFrom))]
                assert not imports, (path, [child.lineno for child in imports])


@pytest.fixture(scope="module")
def help_pages():
    """Collect the parsers actually dispatched by the shell, including config test."""
    pages = {}
    commands = ("run", "plan", "global", "master", "tasks", "attach", "pause", "continue", "stop",
                "cancel", "delete", "resume", "clean-workspace", "apps", "plugins", "plugin", "config",
                "config test", "doctor", "upgrade", "hook")

    def capture(parser, file=None):
        pages[command or "ucagent"] = (parser, parser.format_help())

    with mock.patch.dict("os.environ", COLUMNS="80"):
        for command in ("", *commands):
            with mock.patch.object(argparse.ArgumentParser, "print_help", capture), pytest.raises(SystemExit) as error:
                get_args([*command.split(), "--help"])
            assert error.value.code == 0
            assert (command or "ucagent") in pages
    return pages


def test_public_help_describes_each_command_and_argument(help_pages):
    """No command should require a launch to learn its syntax, inputs and purpose."""
    summary = help_pages["ucagent"][1].split("Examples:", 1)[0]
    assert set(re.findall(r"^  ([a-z][a-z-]*) +", summary, re.MULTILINE)) == {
        name for name in help_pages if name not in {"ucagent", "config test"}}
    for command, (parser, output) in help_pages.items():
        assert parser.description and output.startswith(f"usage: {parser.prog} ")
        flags = displayed_options(output)
        assert len(flags) == len(set(flags)), command
        assert set(flags) == {flag for action in parser._actions if action.help != argparse.SUPPRESS
                              for flag in action.option_strings}, command
        for action in parser._actions:
            if action.help == argparse.SUPPRESS:
                assert all(flag not in output for flag in action.option_strings)
                continue
            assert action.help and action.help.strip(), (command, action.dest)
    assert "127.0.0.1:8800" in help_pages["master"][1]
    assert "--ui {none,console,tui}" in help_pages["global"][1]
    assert "--start SOURCE" in help_pages["global"][1]
    assert "--message TEXT" in help_pages["global"][1]
    assert "--config FILE" in help_pages["resume"][1]
    assert "--reload-config" in help_pages["resume"][1]
    assert "temporary workspace" in help_pages["config test"][1]


def test_compact_preferences_match_the_command_scope(help_pages):
    """One row per reversible setting, with concrete syntax for one-way actions."""
    common = {"log", "cmd-api"}
    task = common | {"skills", "loop", "exit-on-completion", "stream", "context-tools"}
    workflow = task | {"force-todo", "todo-tools", "web-terminal"}
    expected = {"run": workflow, "plan": workflow, "global": task | {"force-todo", "todo-tools"},
                "master": common | {"web-terminal"}, "resume": {"log", "loop", "exit-on-completion"}}
    for command, names in expected.items():
        output = help_pages[command][1]
        rows = re.findall(r"^  --\[no-\]([\w-]+) +Enable or disable ", output, re.MULTILINE)
        assert sorted(rows) == sorted(names), command
        assert " | --no-" not in output
        for name, purpose in (("skills", "skills"), ("loop", "automatic execution"), ("log", "logging")):
            if name in names:
                assert re.search(rf"^  --\[no-\]{name} +Enable or disable {purpose}$", output, re.MULTILINE)
    assert "--no-web-terminal" in displayed_options(help_pages["global"][1])
    assert "--web-terminal" not in displayed_options(help_pages["global"][1])


def test_help_examples_parse_as_the_advertised_commands(help_pages):
    """Parse every displayed example without starting a task or service."""
    import shlex

    for page in ("ucagent", "run", "plan", "global", "master", "config"):
        output = help_pages[page][1]
        examples = output.split("Examples:\n", 1)[1].strip().splitlines()
        commands = set()
        for line in examples:
            program, command, *arguments = shlex.split(line)
            assert program == "ucagent"
            assert get_args([command, *arguments]).subcommand == command
            commands.add(command)
        if page == "ucagent":
            assert {"run", "plan", "global", "master", "apps", "tasks", "config"} <= commands
        else:
            assert commands == {page}
        if page in ("ucagent", "master"):
            assert "ucagent master" in [line.strip() for line in examples]


@pytest.mark.parametrize("language", ["", ".en"])
def test_option_reference_lists_each_public_parameter_once(language, help_pages):
    """Both guides name every visible flag, its value syntax and its command scopes."""
    from collections import defaultdict
    root = Path(__file__).resolve().parents[1]
    text = (root / f"docs/content/02_usage/03_option{language}.md").read_text()
    documented = {}
    for syntax, commands, purpose in re.findall(r"^\| `(--[^`]+)` \| ([^|]+) \| (.+) \|$", text, re.MULTILINE):
        spellings = [syntax]
        if syntax.startswith("--[no-]"):
            spellings = [syntax.replace("[no-]", prefix) for prefix in ("", "no-")]
        for spelling in spellings:
            name = spelling.split()[0]
            scopes = set(commands.split(", "))
            assert purpose.strip() and not (scopes & documented.get(name, ("", set()))[1]), syntax
            if name in documented:
                assert spelling == documented[name][0]
                scopes.update(documented[name][1])
            documented[name] = (spelling, scopes)
    visible = defaultdict(set)
    signatures = defaultdict(set)
    for command, (parser, _) in help_pages.items():
        for action in parser._actions:
            if not action.option_strings or action.dest == "help" or action.help == argparse.SUPPRESS:
                continue
            for name in action.option_strings:
                visible[name].add(command)
                argument = action.metavar
                if not argument and action.choices:
                    argument = "{" + ",".join(action.choices) + "}"
                syntax = name if action.nargs == 0 else f"{name} {argument or action.dest.upper()}"
                signatures[name].add(syntax)
    pairs = {name[5:] for name in visible if name.startswith("--no-") and "--" + name[5:] in visible}
    assert set(re.findall(r"^\| `--\[no-\]([\w-]+)`", text, re.MULTILINE)) == pairs
    assert documented.keys() == visible.keys()
    for name, (syntax, commands) in documented.items():
        assert commands == visible[name], name
        assert syntax in signatures[name], name


@pytest.mark.parametrize("pattern", ["Adder", "Adder/xspcomm/_pyxspcomm.so"])
def test_file_protection_accepts_workspace_shared_library_links(tmp_path, pattern):
    """Protect picker-style library links and restore their real target's exact mode."""
    import stat
    from ucagent.core.workspace.permissions import PermissionChanges, apply_file_protection
    from ucagent.util.config import Config
    package = tmp_path / "Adder/xspcomm"
    package.mkdir(parents=True)
    library = package / "_pyxspcomm.so.0.0.1"
    library.write_bytes(b"shared library fixture")
    library.chmod(0o750)
    alias = package / "_pyxspcomm.so"
    alias.symlink_to(library.name)
    permissions = PermissionChanges(str(tmp_path))
    cfg = Config({"un_write_dirs": [pattern], "write_dirs": []})
    try:
        protected = apply_file_protection(cfg, str(tmp_path), None, permissions)
        assert str(alias) in protected
        assert stat.S_IMODE(library.stat().st_mode) == 0o554
        assert alias.is_symlink() and alias.read_bytes() == b"shared library fixture"
        assert permissions.modes[str(library)] == 0o750
    finally:
        permissions.restore()
    assert stat.S_IMODE(library.stat().st_mode) == 0o750
    assert alias.is_symlink() and alias.readlink() == Path(library.name)


def test_file_protection_records_children_of_selected_directory_link(tmp_path):
    """A selected directory link snapshots every file the chmod traversal will touch."""
    import stat
    from ucagent.core.workspace.permissions import PermissionChanges, apply_file_protection
    from ucagent.util.config import Config
    actual = tmp_path / "actual"
    nested = actual / "nested"
    nested.mkdir(parents=True)
    library = nested / "library.so"
    library.write_bytes(b"library")
    library.chmod(0o640)
    actual.chmod(0o750)
    nested.chmod(0o700)
    alias = tmp_path / "linked"
    alias.symlink_to(actual.name, target_is_directory=True)
    permissions = PermissionChanges(str(tmp_path))
    cfg = Config({"un_write_dirs": ["linked"], "write_dirs": []})
    try:
        apply_file_protection(cfg, str(tmp_path), None, permissions)
        assert stat.S_IMODE(library.stat().st_mode) == 0o444
        assert permissions.modes[str(library)] == 0o640
    finally:
        permissions.restore()
    assert stat.S_IMODE(library.stat().st_mode) == 0o640
    assert stat.S_IMODE(actual.stat().st_mode) == 0o750
    assert stat.S_IMODE(nested.stat().st_mode) == 0o700
    assert alias.is_symlink()


@pytest.mark.parametrize("directory", [False, True])
def test_file_protection_rejects_link_targets_outside_workspace(tmp_path, directory):
    """A linked external target must never have its permissions changed."""
    import stat
    from ucagent.core.workspace.permissions import PermissionChanges, apply_file_protection
    from ucagent.util.config import Config
    workspace = tmp_path / "workspace"
    dut = workspace / "Adder"
    dut.mkdir(parents=True)
    external = tmp_path / "external"
    if directory:
        external.mkdir()
        (external / "library.so").write_bytes(b"outside")
    else:
        external.write_bytes(b"outside")
    external.chmod(0o750)
    alias = dut / "linked"
    alias.symlink_to(external, target_is_directory=directory)
    permissions = PermissionChanges(str(workspace))
    cfg = Config({"un_write_dirs": ["Adder"], "write_dirs": []})
    with pytest.raises(ValueError, match="must remain inside the workspace"):
        apply_file_protection(cfg, str(workspace), None, permissions)
    assert stat.S_IMODE(external.stat().st_mode) == 0o750
    assert alias.is_symlink()
    permissions.restore()


def test_agent_with_picker_library_link_restores_modes_on_shutdown(tmp_path):
    """Actual Agent and Host startup accept the shared-library layout reported by make."""
    import stat
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.runtime.host import RuntimeHost
    from ucagent import VerifyAgent
    args = manual_launch_args(tmp_path, "--override", "un_write_dirs=['Adder']", dut="Adder")
    package = Path(args.workspace) / "Adder/xspcomm"
    package.mkdir(parents=True)
    library = package / "_pyxspcomm.so.0.0.1"
    library.write_bytes(b"shared library fixture")
    library.chmod(0o750)
    alias = package / "_pyxspcomm.so"
    alias.symlink_to(library.name)
    _, _, options = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    agent = VerifyAgent(**options)
    host = RuntimeHost(agent)
    try:
        host.start()
        assert host.snapshot()["instance"] == "ready"
        assert stat.S_IMODE(library.stat().st_mode) == 0o554
        assert alias.read_bytes() == b"shared library fixture"
    finally:
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"
    assert stat.S_IMODE(library.stat().st_mode) == 0o750
    assert alias.is_symlink()
