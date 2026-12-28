"""Launch services and frontends, handing acquired resources to RuntimeHost."""

from dataclasses import replace
from contextlib import ExitStack
import os
import sys
import secrets
import shlex
from pathlib import Path

from ucagent.core.plugins import PluginError, PluginLaunchContext
from ucagent.launcher.preparation import prepare_launch
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.global_agent import configure_agent_sessions
from ucagent.interfaces.server.api_master.server import MasterApiServer


def run_application(request: LaunchRequest):
    """Prepare one task and retain startup cleanup until its host accepts ownership."""
    if request.master:
        from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
        existing = MasterTaskClient.discover(request.task_options["workspace"])
        if existing:
            print(f"Master already serves this workspace at {existing.url}/task/. "
                  "Use the existing Master credentials from .ucagent/master_db/connection.json.")
            return 0
    with ExitStack() as workspace_cleanup:
        prepared, plan, agent_options = prepare_launch(request, cleanup=workspace_cleanup)
        if request.prepare_only:
            print(prepared.workspace)
            return 0
        request = replace(request, interface=plan.interface)
        if not request.emulate_config:
            for loaded in prepared.plugins:
                plugin = loaded.plugin
                hook = plugin.launch_hooks.before_launch
                if hook is None:
                    continue
                context = PluginLaunchContext(
                    cfg=prepared.cfg, workspace=Path(prepared.workspace),
                    dut_name=prepared.dut_name, output_dir=prepared.output,
                    workflow=prepared.workflow_ref, plugin_root=plugin.root,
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

        from ucagent.core.agent.execution import VerifyAgent
        from ucagent.runtime.host import RuntimeHost
        from ucagent.runtime.executions import prepare_run, publish_owner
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
            host = RuntimeHost(agent, mode=mode, exit_on_completion=agent._exit_on_completion, force_exit=os._exit)
            try:
                configure_services(host.services, no_file_ops=request.mcp_no_file_tools)
                if request.master:
                    # The control Agent lives in .ucagent/master, beside the database, not the tasks.
                    host.controller.workspace_access.task_root = Path(prepared.launch_root)

                    def create_master(**kwargs):
                        """Bind saved workspace views to the current Master's execution records."""
                        master = MasterApiServer(**{**kwargs, "workspace": prepared.launch_root})
                        host.controller.workspace_queries.task_status = master.saved_task_status
                        return master

                    host.services.master_factory = create_master
                configure_agent_sessions(agent, prepared)
                local_owner = False
                if not request.master and not request.emulate_config:
                    local_owner = prepare_run(host, prepared.launch_root or agent.workspace)
                session = RuntimeSession(host, result_formatter=format_result, operation_formatter=format_operation)
                console = (Console(host, session=session, tui_factory=enter_tui)
                           if mode == "console" or (request.interface == "tui") or (mode == "master" and sys.stdin.isatty()) else None)
                host.services.command_factory = lambda **options: ControlApiServer(
                    host.controller, registry=host.registry, operations=host.operations,
                    services=host.services, host_control=host, **options)
                host.services.console_input = lambda line: session.execute_line(line, foreground=False)
                host.services.last_command = lambda: session.session.last_command
                host.services.terminal_prepare = lambda server: server.enter_pty_mode()
                if host.start()["instance"] != "ready":
                    # A restored, completed mission may already be closing under this launch policy.
                    return host.wait()["exit_code"]
                with host.signals():
                    if local_owner:
                        owner = host.services.start("attachment", lambda: host.services.command_factory(
                            host="127.0.0.1", port=0, sock="", password=secrets.token_urlsafe(32)))
                        if not owner["ok"]:
                            raise RuntimeError(owner["message"])
                        publish_owner(host, host.services.get("attachment"))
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
                            workflow=prepared.initial_workflow, task_name=request.task_name,
                            preparation=request.preparation, source_workspace=request.source,
                            applications=prepared.initial_applications, plugins=prepared.initial_plugins,
                            dut_name=prepared.dut_name,
                            instruction=request.initial_instruction or prepared.cfg.get_value("multi.global.launch.loop_msg"),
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

    from ucagent.interfaces.server.sub_mcp import sub_endpoint
    session = getattr(services.agent, "execution_session", None)
    if getattr(services.agent, "multi_agent", None) is not None:
        services.agent.multi_agent.endpoint_factory = sub_endpoint
    elif session is not None and services.agent.backend.requires_mcp:
        def endpoint(tools, cfg):
            """Apply workflow tool requirements before exposing the private endpoint."""
            visible = _collect_mcp_tools(services.agent, no_file_ops)
            return sub_endpoint(visible if no_file_ops else tools, cfg)
        session.mcp_factory = endpoint
    services.client_factory = MasterClient
    services.master_factory = MasterApiServer
    services.terminal_factory = WebTerminalServer
    services.mcp_factory = lambda host, port, no_file_ops: McpServer(
        _collect_mcp_tools(services.agent, no_file_ops), cfg=services.agent.cfg,
        host=host, port=port, no_file_ops=no_file_ops,
        logger=getattr(services.agent, "_mcps_logger", None),
    )
