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
from ucagent.runtime.automatic import begin_automatic_run, wait_for_result
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.master import management_settings


def run_application(request: LaunchRequest):
    """Prepare one task and retain startup cleanup until its host accepts ownership."""
    if request.emulate_config:
        # An exercise cannot own the configured deployment's listeners or logs.
        request = replace(request, interface="none", services=(), service_commands=(),
                          commands=(), log=False, log_file=None, msg_file=None)
    with ExitStack() as workspace_cleanup:
        prepared, plan, agent_options = prepare_launch(request, cleanup=workspace_cleanup)
        request = replace(request, interface=plan.interface if request.managed_interface is None else "none")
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
                # A managed workflow must produce the workflow result through the runtime stage gates.
                if prepared.cfg.get_value("agent_run.result_path", None):
                    raise PluginError(f"Plugin {plugin.name!r} before_launch must return None for a managed workflow run")
                return exit_code

        from ucagent.core.agent.execution import VerifyAgent
        from ucagent.runtime.host import RuntimeHost
        from ucagent.runtime.executions import prepare_run, publish_owner
        from ucagent.interfaces.terminal.console import Console
        from ucagent.runtime.session import RuntimeSession
        from ucagent.interfaces.terminal.presentation import format_result, format_operation, management_exit_text
        from ucagent.interfaces.server.api_cmd.server import ControlApiServer
        from ucagent.interfaces.terminal.tui import enter_tui
        if request.global_session:
            from ucagent.launcher.global_agent import configure_agent_sessions

        observer = os.environ.pop("UCAGENT_OBSERVER_ID", None)
        agent = VerifyAgent(**agent_options)
        if observer and observer.isascii() and observer.replace("_", "").isalnum() and len(observer) <= 100:
            agent.observer_id = observer
        # The workspace is released last, after backend and file-policy cleanup.
        acquired = workspace_cleanup.pop_all()
        acquired.callback(agent._startup_cleanup.close)
        agent._startup_cleanup = acquired
        with acquired:
            if request.web_console_session is not None:
                agent.web_console_session_info = dict(request.web_console_session)

            mode = plan.mode
            owner_url = request.workflow_owner_url if prepared.cfg.get_value("agent_run.result_path") else None
            restored_workflow = owner_url and agent.is_exit()
            host = RuntimeHost(agent, mode=mode, exit_on_completion=agent._exit_on_completion, force_exit=os._exit,
                               workflow_owner_url=owner_url)
            try:
                configure_services(host.services, no_file_ops=request.mcp_no_file_tools)
                if request.global_session:
                    configure_agent_sessions(agent, prepared, settings=management_settings(request, prepared.cfg))
                else:
                    configure_workflow_execution(agent)
                local_owner = False
                if not request.emulate_config:
                    local_owner = prepare_run(host, prepared.launch_root or agent.workspace)
                session = RuntimeSession(host, result_formatter=format_result, operation_formatter=format_operation)
                local_console = (request.managed_interface is None and (mode == "console" or "terminal" in plan.services))
                console = (Console(host, session=session, tui_factory=enter_tui)
                           if local_console or request.interface == "tui" else None)
                host.services.command_factory = lambda **options: ControlApiServer(
                    host.controller, registry=host.registry, operations=host.operations,
                    services=host.services, host_control=host, **options)
                host.services.console_input = lambda line: session.execute_line(line, foreground=False)
                host.services.last_command = lambda: session.session.last_command
                if request.managed_interface is not None:
                    # The submitting terminal is a separate client. Its worker has no stdin reader.
                    # Attach a second, independently scoped Console to the browser's PTY.
                    terminal_factory = host.services.terminal_factory

                    def browser_terminal(command, console_input_callback, **options):
                        identity = host.events.identity
                        argv = [sys.executable, "-P", "-m", "ucagent.interfaces.terminal.remote",
                                str(agent.workspace), identity["task_id"], identity["client_id"],
                                "tui" if request.managed_interface == "tui" else "console"]
                        return terminal_factory(command=shlex.join(argv), **options)

                    host.services.terminal_factory = browser_terminal
                else:
                    host.services.terminal_prepare = lambda server: server.enter_pty_mode()
                begin_automatic_run(host, prepared, request)
                if host.start()["instance"] != "ready":
                    # A restored, completed mission may already be closing under this launch policy.
                    return wait_for_result(host, prepared, request)["exit_code"]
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
                    if restored_workflow:
                        # A new execution needs its own receipt even when no model turn remains.
                        host.complete_mission()
                        if host.snapshot()["instance"] != "ready":
                            return wait_for_result(host, prepared, request)["exit_code"]
                    commands = [command for command in plan.commands if command != "tui"]
                    commands.extend(agent.cfg.get_value("init_cmds", []))
                    if getattr(host, "agent_sessions", None) is not None:
                        remaining = []
                        for command in commands:
                            words = shlex.split(command)
                            if words and words[0] in {"chat", "loop", "continue", "c", "cont", "next_round_with_message"}:
                                if len(words) > 1:
                                    host.agent_sessions.submit_input(" ".join(words[1:]), once=request.once)
                            else:
                                remaining.append(command)
                        commands = remaining
                    if prepared.initial_workflow and not request.emulate_config:
                        submission = host.agent_sessions.start_initial_task(
                            workflow=prepared.initial_workflow, initial_options=request.initial_options, agent_mode=request.initial_agent_mode or "multi", task_name=request.task_name,
                            preparation=request.preparation, source_workspace=request.source,
                            applications=prepared.initial_applications, plugins=prepared.initial_plugins,
                            dut_name=request.task_options["dut_name"],
                            instruction=request.initial_instruction or prepared.cfg.get_value("global.execution.loop_msg"),
                        )
                    if request.once and prepared.initial_workflow:
                        if not submission.get("task_id") or submission.get("accepted") is False:
                            raise ValueError(submission.get("next_action") or "Initial task was not accepted")
                        host.output.emit(f"Submitted {submission['task_id']}\n")
                        host.request_shutdown("global_submission_confirmed")
                    elif request.emulate_config:
                        passed = agent.emulate_config()
                        host.request_shutdown("emulation_finished", exit_code=0 if passed else 1)
                    else:
                        agent.pre_run()
                        # The construction-time checkpoint predates RuntimeHost and its
                        # generation. An idle interactive task may never advance a stage.
                        if getattr(agent, "observer_id", None):
                            agent.stage_manager.save_stage_info()
                        host.startup.start(commands, session, wait_for_display=(plan.interface == "tui"),
                                           interactive=mode in {"console", "service"},
                                           default_model=plan.default_model)
                        if request.interface == "tui":
                            console.output.write(enter_tui(session))
                            console.output.flush()
                        if local_console:
                            console.run()
                            # EOF is a launch-policy decision; detaching a view never shuts down its host.
                            if host.snapshot()["instance"] == "ready" and (request.global_session or host.services.status("cmd")["state"] != "ready"):
                                host.request_shutdown("console_eof")
                    state = wait_for_result(host, prepared, request)
                if request.global_session and local_console and not request.once:
                    sessions = host.agent_sessions
                    print(management_exit_text(sessions.client, sessions.workspace,
                                               visible=sessions.visible_task), file=sys.stderr, flush=True)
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
    elif session is not None and services.agent.backend_class.requires_mcp:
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
    )


def configure_workflow_execution(agent):
    """Bind managed execution receipts and reserve capacity before a resumed run."""
    import threading

    host = agent.runtime_host
    result_path = agent.cfg.get_value("agent_run.result_path", None)
    if result_path:
        path = Path(result_path).resolve()
        if path.is_relative_to(Path(agent.workspace).resolve()):
            raise ValueError("Runtime receipts must be outside the business workspace")
        host.events.identity = {"task_id": agent.cfg.get_value("agent_run.task_id"),
                                "client_id": agent.cfg.get_value("agent_run.client_id")}
        multi = getattr(agent, "multi_agent", None)
        from ucagent.core.task.notices import WorkflowOutbox
        host.notice_outbox = WorkflowOutbox(path.parent, host.events.identity["client_id"])
        if multi is not None:
            multi.bind_notice_outbox(host.notice_outbox)
        owner = multi if multi is not None else host.operations
        gate_lock = threading.RLock()
        def execution_gate():
            """Fence pause heartbeats and reserve capacity before each resumed execution."""
            with gate_lock:
                if multi is not None and getattr(owner, "execution_reservation", None) and multi.issue is None:
                    return
                import requests
                client = host.workflow_owner(agent.cfg.get_value("agent_run.client_id"))
                reservation = secrets.token_hex(16)
                response = requests.post(client.master_url + "/api/execution/reserve", headers=client._headers(),
                    json={"task_id": agent.cfg.get_value("agent_run.task_id"), "agent_id": client.agent_id,
                          "reservation": reservation}, timeout=10)
                if not response.ok:
                    raise RuntimeError(f"Master denied execution admission: {response.text[:1000]}")
                owner.execution_reservation = reservation
        owner.execution_gate = execution_gate
