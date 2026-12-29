"""Resolve a management request and attach one console to the workspace owner."""
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
import os
import signal
import stat
import sys
import threading
import time

from ucagent.core.agent.settings import validate_scopes
from ucagent.core.task.launch import DEFAULT_CMD_PORT, DEFAULT_MASTER_PORT
from ucagent.launcher.master import WebPublication, ensure_master, management_root, management_settings
from ucagent.runtime.services import DEFAULT_WEB_TERMINAL, listener_address
from ucagent.util.config import get_config


@dataclass(frozen=True)
class ManagementRequest:
    root: Path
    cfg: object = field(repr=False)
    settings: dict = field(repr=False)
    listeners: dict = field(repr=False)
    interface: str
    logs: tuple[Path, ...]


def management_request(args):
    """Validate options and policy before acquiring any listeners or filesystem leases."""
    root = management_root(args.workspace)
    overrides = list(args.override)
    from ucagent.core.configuration.resolver import check_conflicts, log_overrides
    if args.backend:
        overrides.append({"management.task_defaults.common.agent.backend.key_name": args.backend})
    for name, value in (("master", args.listen), ("cmd", args.cmd_listen), ("web_terminal", args.terminal_listen)):
        if value:
            host, port = value.rsplit(":", 1)
            overrides.append({f"services.{name}.host": host, f"services.{name}.port": int(port)})
    for key, value in (("services.cmd.enabled", args.cmd_api), ("services.web_terminal.enabled", args.terminal_enabled),
                       ("logging.enabled", args.log), ("logging.file", args.log_file),
                       ("logging.message_file", args.msg_file), ("ui.mode", args.ui)):
        if value is not None:
            overrides.append({key: value.replace("@", "@@") if isinstance(value, str) else value})
    if reset := log_overrides(overrides):
        overrides.append(reset)
    check_conflicts(overrides)
    cfg = get_config(args.config, overrides, str(root), discovery=True)
    cfg.update_template({"WORKSPACE": str(root)})
    validate_scopes(cfg)
    if cfg.get_value("ui.mode") not in (None, "none", "console", "tui"):
        raise ValueError("Master ui.mode must be none, console or tui")
    settings = management_settings({"config_file": args.config, "cfg_override": overrides}, cfg, management=True)
    listeners = {}
    for name, key, address, defaults in (("master", "master", args.listen, ("127.0.0.1", DEFAULT_MASTER_PORT)),
                                         ("cmd", "cmd", args.cmd_listen, ("127.0.0.1", DEFAULT_CMD_PORT)),
                                         ("terminal", "web_terminal", args.terminal_listen, DEFAULT_WEB_TERMINAL)):
        if name != "master" and not cfg.get_value(f"services.{key}.enabled", False):
            if address:
                raise ValueError(f"Enable {key} before selecting its listener")
            continue
        requested = cfg.get_value(f"services.{key}.port") if address or name == "master" else None
        host, port = listener_address(cfg, name + "_api", None, requested, *defaults)
        listeners[name] = dict(host=host, port=port, password="")
    from ucagent.util.credentials import credential
    for name, file in (("cmd", args.cmd_password_file), ("terminal", args.terminal_password_file)):
        if file:
            if name not in listeners:
                raise ValueError(f"Enable {name} before selecting its password")
            listeners[name]["password"] = credential(file)
    listeners["master"].update(password=credential(args.password_file), access_key=credential(args.key_file))
    args.log = cfg.get_value("logging.enabled", False)
    args.log_file = args.log_file or cfg.get_value("logging.file")
    args.msg_file = args.msg_file or cfg.get_value("logging.message_file")
    logs = tuple((root / (path or f"log/master/ucagent-{name}.log")).resolve()
                 for path, name in ((args.log_file, "log"), (args.msg_file, "msg")) if path or args.log)
    if len(set(logs)) != len(logs):
        raise ValueError("System and message logs must use different files")
    return ManagementRequest(root, cfg, settings, listeners, cfg.get_value("ui.mode") or "console", logs)


def run_management(request):
    """Only the background Master owns the database, task processes and public Web app."""
    from ucagent.interfaces.server.api_client import RequestError
    from ucagent.runtime.task_contracts import TaskUnavailable
    from ucagent.interfaces.server.api_cmd.server import ControlApiServer
    from ucagent.interfaces.server.api_terminal import WebTerminalServer
    from ucagent.interfaces.terminal.console import Console
    from ucagent.interfaces.terminal.management import format_management_info, management_tui
    from ucagent.interfaces.terminal.presentation import format_result, format_operation
    from ucagent.runtime.management.console import ManagementConsole, ManagementSession

    client = ensure_master(request.root, settings=request.settings)
    host = ManagementConsole(request.root, request.cfg, client, listeners=request.listeners,
                             web_factory=lambda **options: WebPublication(client, **options),
                             terminal_factory=WebTerminalServer)
    with ExitStack() as stack:
        for signum in (signal.SIGINT, signal.SIGTERM):
            handler = signal.SIG_IGN if signum == signal.SIGINT and request.interface != "none" and sys.stdin.isatty() else lambda *_: host.shutdown()
            previous = signal.signal(signum, handler)
            stack.callback(signal.signal, signum, previous)
        for path in request.logs:
            path.parent.mkdir(parents=True, exist_ok=True)
            stream = stack.enter_context(path.open("a", encoding="utf-8", buffering=1))
            host.output.subscribe(stream.write)
        stack.callback(host.close)
        session = ManagementSession(host, result_formatter=format_result, operation_formatter=format_operation)
        host.services.command_factory = lambda **options: ControlApiServer(
            host, registry=host.registry, services=host.services, **options)
        host.services.console_input = lambda line: session.execute_line(line, foreground=False)
        for name in request.listeners:
            result = host.start_listener(name)
            if not result["ok"]:
                raise RuntimeError(result["message"])
            if name == "master":
                host.workspace_queries.task_status = host.services.get("master").saved_task_status
        # A console can remain open after master_api_stop, including while
        # blocked in terminal input. Never silently attach it to a new owner.
        disconnected = []

        def keep_alive():
            delay = 2
            while not host.stopping.wait(delay):
                try:
                    client.local("ping")
                    if delay > 2:
                        host.output.emit("Management connection restored.\n")
                    delay = 2
                except TaskUnavailable:
                    if delay == 2:
                        host.output.emit("Management connection interrupted. Retrying the same owner.\n")
                    delay = min(delay * 2, 30)
                    continue
                except RequestError as error:
                    disconnected.append(error)
                    host.shutdown()
                    return

        monitor = threading.Thread(target=keep_alive, name="management-connection", daemon=True)
        monitor.start()
        stack.callback(monitor.join, 2)
        stack.callback(host.shutdown)
        console = Console(host, session=session, tui_factory=management_tui)
        host.output.inject(format_management_info(host.snapshot(), startup=True, interactive=request.interface != "none"))
        console.flush_output()
        if request.interface == "tui":
            management_tui(session)
        if request.interface == "none":
            pass
        elif sys.stdin.isatty():
            console.run()
            host.shutdown()
        elif sys.stdin and not sys.stdin.closed:
            # A service with stdin connected to /dev/null remains available until signalled.
            if stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode):
                console.run()
                host.shutdown()
        host.stopping.wait()
        if disconnected:
            raise RuntimeError("Management connection lost. Reopen ucagent master for this workspace.") from disconnected[0]
    if request.interface != "none":
        from ucagent.interfaces.terminal.presentation import management_exit_text
        print(management_exit_text(client, request.root), file=sys.stderr, flush=True)
    return 0


def stop_task_execution(root, task_id, client_id):
    """Stop one observed execution and wait for Master to confirm process termination."""
    from ucagent.util.workspace_identity import is_numbered_task_id

    root = Path(root).expanduser().absolute()
    if not root.is_dir() or root.resolve() != management_root(root):
        raise ValueError(f"Select an existing management root: {root}")
    if not is_numbered_task_id(task_id) or not isinstance(client_id, str) or not client_id:
        raise ValueError("Select a numbered task and its execution ID")
    client = ensure_master(root)
    task = client.control_task("stop", task_id, expected_client_id=client_id)
    deadline = time.monotonic() + 45
    while True:
        if task["task_id"] != task_id or task["client_id"] != client_id:
            raise RuntimeError(f"{task_id} changed execution during shutdown. Inspect its history.")
        if task["process_status"] in {"stopped", "failed"}:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Master has not confirmed shutdown of {task_id}/{client_id}")
        time.sleep(.25)
        task = client.task(task_id)


def manage_task(action, root, selector="", *, confirmed=False):
    """Resolve the same management owner for shell, Make and interactive terminal controls."""
    import json
    from ucagent.util.workspace_cleanup import task_cleanup_target
    from ucagent.util.workspace_identity import is_numbered_task_id

    root = Path(root).expanduser().absolute()
    if not root.is_dir() or root.resolve() != management_root(root):
        raise ValueError(f"Select an existing management root: {root}")
    if action != "tasks":
        task_id = selector.partition("@")[0]
        if not is_numbered_task_id(task_id) or (action != "delete" and selector != task_id):
            raise ValueError("Expected a task ID such as task-1")
        if action == "delete":
            task_cleanup_target(root, selector)
    client = ensure_master(root)
    if action == "tasks":
        for task in client.tasks():
            print(task["task_id"], task["client_id"], task["status"], task.get("dut_name", ""),
                  task.get("workflow", ""), "basic_actions=" + ",".join(task["actions"]))
        return 0
    task = client.task(task_id)
    if "@" in selector and Path(task["workspace_dir"]).name != selector:
        raise ValueError("The selected directory does not match the managed task")
    if action == "delete" and not confirmed:
        print(f"Delete {task_id} ({task['client_id']}) permanently, including {task['workspace_dir']}, history and logs?")
        if not sys.stdin.isatty() or input("Confirm [y/N] ").strip().lower() not in {"y", "yes"}:
            print("Deletion cancelled. Use --yes for non-interactive deletion.")
            return 1
    result = client.control_task(action, task_id, expected_client_id=task["client_id"])
    print(json.dumps({key: result[key] for key in ("status", "deleted", "cancelled", "operation_id", "execution",
                                                   "process_status", "task_id") if key in result}, ensure_ascii=False))
    return 0


def resume_task(root, task, *, preview=False, **options):
    """Restart the recorded Single or Super execution. A cold preview must never start a Master."""
    from contextlib import redirect_stdout
    import json
    from uuid import uuid4
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    from ucagent.runtime.management.continuation import continuation_request, continuation_preview
    from ucagent.runtime.management.service import WorkflowAdmission
    from ucagent.runtime.task_store import TaskStore
    from ucagent.runtime.executions import execution_owner
    from ucagent.util.config import get_config
    from ucagent.util.workspace_identity import is_numbered_task_id

    root = Path(root).expanduser().resolve()
    if not root.is_dir() or management_root(root) != root or not is_numbered_task_id(task):
        raise ValueError("Select an existing management root and task ID")
    with redirect_stdout(sys.stderr):
        client = MasterTaskClient.discover(root) if preview else ensure_master(root)
        if client:
            row = client.task(task)
        else:
            row, original = TaskStore.continuation_snapshot(root, task)
        if not row or row.get("agent_role") not in {"single", "super"}:
            raise ValueError("Select a workflow task")
        body = dict(options, task_id=task, expected_client_id=row["client_id"])
        if not client:
            path = Path(row["workspace_dir"])
            if (path.parent != root or path.is_symlink() or row["process_status"] not in {"stopped", "failed"}
                    or "deleting" in row or (execution_owner(path) or {}).get("pid")):
                raise ValueError("Wait for the original workflow process to exit")
            cfg = get_config(workspace=str(root), discovery=True)
            status = {"task_id": task, "workspace_id": row["workspace_id"], "workspace": {"workspace_dir": str(path)}}
            from ucagent.runtime.task_contracts import validate_relaunch_fields
            validate_relaunch_fields(body, (row or {}).get("agent_role"), local_source=False)
            req, _ = continuation_request(WorkflowAdmission(root, cfg), body, status, row, original)
            result = continuation_preview(req, path)
        elif preview:
            result = client.local("preview", body)
        else:
            result = client.local("relaunch", {**body, "submission_key": uuid4().hex})
            if result["process_status"] == "failed":
                raise ValueError(result.get("launch_error") or result.get("error") or "Workflow startup failed")
            result = {k: result[k] for k in ("task_id", "client_id", "process_status", "workspace_dir")}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
