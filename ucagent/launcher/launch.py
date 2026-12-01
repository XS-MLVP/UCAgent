"""Launch services and frontends, handing acquired resources to RuntimeHost."""

from contextlib import ExitStack
import os
import sys
import shlex
from pathlib import Path

from ucagent.core.multi_agent.global_agent.result import write_workflow_run_result
from ucagent.core.plugins import PluginError, PluginLaunchContext
from ucagent.launcher.preparation import prepare_launch
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.global_agent import configure_agent_sessions


def run_application(request: LaunchRequest):
    """Prepare one task and retain startup cleanup until its host accepts ownership."""
    with ExitStack() as workspace_cleanup:
        prepared, plan, agent_options = prepare_launch(request, cleanup=workspace_cleanup)
        if not request.emulate_config:
            for loaded in prepared.plugins:
                plugin = loaded.plugin
                hook = plugin.launch_hooks.before_launch
                if hook is None:
                    continue
                context = PluginLaunchContext(
                    cfg=prepared.cfg, workspace=Path(prepared.workspace),
                    dut_name=prepared.dut_name, output_dir=prepared.output,
                    workflow=prepared.plugin_workflow, plugin_root=plugin.root,
                )
                try:
                    exit_code = hook(context)
                except Exception as exc:
                    raise PluginError(f"Plugin {plugin.name!r} before_launch hook failed") from exc
                if exit_code is None:
                    continue
                if type(exit_code) is not int or not 0 <= exit_code <= 255:
                    raise PluginError(
                        f"Plugin {plugin.name!r} before_launch must return None or an exit code from 0 to 255"
                    )
                # A managed Super must produce the workflow result through the runtime stage gates.
                if prepared.cfg.get_value("agent_run.result_path", None):
                    raise PluginError(f"Plugin {plugin.name!r} before_launch must return None for a managed Super run")
                return exit_code
            if prepared.cfg.get_value("runtime_options.workflow_handoff_enabled", False):
                from ucagent.launcher.workflow_handoff import run_workflow_application
                return run_workflow_application(request, prepared, plan, agent_options)

        from ucagent.core.agent.execution import VerifyAgent
        from ucagent.runtime.host import RuntimeHost
        from ucagent.interfaces.terminal.console import Console
        from ucagent.runtime.session import RuntimeSession
        from ucagent.interfaces.terminal.presentation import format_result, format_operation
        from ucagent.interfaces.server.api_cmd.server import ControlApiServer
        from ucagent.interfaces.terminal.tui import enter_tui

        agent = VerifyAgent(**agent_options)
        # The workspace is released last, after backend and file-policy cleanup.
        acquired = workspace_cleanup.pop_all()
        acquired.callback(agent._startup_cleanup.close)
        agent._startup_cleanup = acquired
        with acquired:
            if request.web_console_session is not None:
                agent.web_console_session_info = dict(request.web_console_session)

            mode = plan.mode
            host = RuntimeHost(agent, mode=mode, exit_on_completion=request.task_options.get("exit_on_completion", False), force_exit=os._exit)
            try:
                configure_services(host.services, no_file_ops=request.mcp_no_file_tools)
                configure_agent_sessions(agent, prepared)
                session = RuntimeSession(host, result_formatter=format_result, operation_formatter=format_operation)
                console = (Console(host, session=session, tui_factory=enter_tui)
                           if mode == "console" or (request.interface == "tui") or (mode == "master" and sys.stdin.isatty()) else None)
                host.services.command_factory = lambda **options: ControlApiServer(
                    host.controller, registry=host.registry, operations=host.operations,
                    services=host.services, host_control=host, **options)
                host.services.console_input = lambda line: session.execute_line(line, foreground=False)
                host.services.last_command = lambda: session.session.last_command
                host.services.terminal_prepare = lambda server: server.enter_pty_mode()
                host.start()
                with host.signals():
                    if "mcp" in plan.services:
                        result = host.services.start_mcp(
                            host=request.mcp_host, port=request.mcp_port,
                            no_file_ops=request.mcp_no_file_tools)
                        if not result["ok"]:
                            raise RuntimeError(result["message"])
                    # Service readiness precedes all user/model work, independently of the display.
                    for command in plan.service_commands:
                        result = host.registry.execute(command, session.session)
                        host.output.emit(session.format_result(result) + "\n")
                        if isinstance(result.data, dict) and result.data.get("ok") is False:
                            raise RuntimeError(result.data.get("message", "Service startup failed"))
                    commands = [command for command in plan.commands if command != "tui"]
                    commands.extend(agent.cfg.get_value("init_cmds", []))
                    if getattr(host, "agent_sessions", None) is not None:
                        remaining = []
                        for command in commands:
                            words = shlex.split(command)
                            if words and words[0] in {"chat", "loop", "continue_with_message", "next_round_with_message"}:
                                if len(words) > 1:
                                    host.agent_sessions.submit_input(" ".join(words[1:]))
                            else:
                                remaining.append(command)
                        commands = remaining
                    if prepared.initial_workflow and not request.emulate_config:
                        host.agent_sessions.start_initial_task(
                            workflow_ref=prepared.initial_workflow,
                            dut_name=prepared.dut_name,
                            instruction=request.initial_instruction,
                        )
                    if request.emulate_config:
                        agent.emulate_config()
                        host.request_shutdown("emulation_finished")
                    else:
                        agent.pre_run()
                        host.startup.start(commands, session, wait_for_display=(request.interface == "tui"),
                                           interactive=mode in {"console", "service", "master"},
                                           default_model=plan.default_model)
                        if request.interface == "tui":
                            console.output.write(enter_tui(session))
                            console.output.flush()
                        if mode == "console" or (mode == "master" and sys.stdin.isatty()):
                            console.run()
                            # EOF is a launch-policy decision; detaching a view never shuts down its host.
                            if host.snapshot()["instance"] == "ready" and host.services.status("cmd")["state"] != "ready":
                                host.request_shutdown("console_eof")
                state = host.wait()
                if getattr(agent, "multi_agent", None) is None and isinstance(agent.cfg.get_value("agent_run.result_path"), str):
                    completed = state.get("task_outcome") == "completed" and not state["exit_code"]
                    write_workflow_run_result(agent, "succeeded" if completed else "failed",
                        error=None if completed else state.get("stop_reason") or "Workflow did not complete.")
                if state["exit_code"]:
                    for error in state.get("errors", []):
                        print(f"Cleanup failed ({error['step']}): {error['message']}")
                    raise SystemExit(state["exit_code"])
            except BaseException:
                host.request_shutdown("startup_or_runtime_failure", exit_code=1)
                host.wait(host.shutdown_timeout)
                raise



def configure_services(services, *, no_file_ops=False):
    """Bind concrete service constructors while runtime retains their lifetime ownership."""
    from ucagent.interfaces.server.api_master.client import MasterClient
    from ucagent.interfaces.server.api_master.server import MasterApiServer
    from ucagent.interfaces.server.api_mcp import McpServer, _collect_mcp_tools
    from ucagent.interfaces.server.api_terminal import WebTerminalServer

    from ucagent.interfaces.server.worker_mcp import worker_endpoint
    session = getattr(services.agent, "execution_session", None)
    if getattr(services.agent, "multi_agent", None) is not None:
        services.agent.multi_agent.endpoint_factory = worker_endpoint
    elif session is not None and services.agent.backend.requires_mcp:
        def endpoint(tools, cfg):
            """Apply workflow tool requirements before exposing the private endpoint."""
            visible = _collect_mcp_tools(services.agent, no_file_ops)
            return worker_endpoint(visible if no_file_ops else tools, cfg)
        session.mcp_factory = endpoint
    services.client_factory = MasterClient
    services.master_factory = MasterApiServer
    services.terminal_factory = WebTerminalServer
    services.mcp_factory = lambda host, port, no_file_ops: McpServer(
        _collect_mcp_tools(services.agent, no_file_ops), cfg=services.agent.cfg,
        host=host, port=port, no_file_ops=no_file_ops,
        logger=getattr(services.agent, "_mcps_logger", None),
    )
