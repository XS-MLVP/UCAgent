"""Attach a terminal to an existing execution without constructing a workflow."""


def add_attach_arguments(parser):
    """Select a task by ID or path and optionally open a saved Sub attempt."""
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("agent", nargs="?", metavar="TASK", help="Task ID from ucagent tasks")
    target.add_argument("--path", metavar="PATH", help="Open a task directory or Global root directly, without --root")
    parser.add_argument("--sub", metavar="ID", help="Open a Sub. Back returns to its Super")
    parser.add_argument("--execution", metavar="ID", help="Select a saved execution by client ID")
    parser.add_argument("--attempt", type=int, metavar="N", help="Select a Sub attempt from 1 (requires --sub and --execution)")


def attach(workspace, agent=None, sub=None, execution=None, attempt=None):
    """Open a non-owning TUI and leave the original controller running on detach."""
    from ucagent.interfaces.server.workspace_client import WorkspaceClient
    from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
    from ucagent.interfaces.terminal.tui.global_app import AttachApp, GlobalApp

    from pathlib import Path
    from ucagent.util.workspace_identity import read_workspace_identity, workspace_entry_path
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    from ucagent.runtime.task_contracts import TaskNotFound
    from ucagent.runtime.views.saved_task import SavedTaskViews
    from ucagent.interfaces.terminal.remote import attach_terminal

    if attempt is not None and (not sub or not execution or attempt < 1):
        raise ValueError("--attempt requires --sub, --execution and a positive number")
    path = workspace_entry_path(workspace)
    identity = read_workspace_identity(path)
    task_dir = identity and identity["kind"] == "workflow"
    if task_dir and agent and agent != identity["task_id"]:
        raise ValueError("Task ID does not match the selected task directory")
    task_id = identity["task_id"] if task_dir else agent
    root = path.parent if task_dir else path
    if task_id and (root / ".ucagent/master_db/management.sqlite3").is_file():
        manager = MasterTaskClient.discover(root)
        try:
            current = manager.task(task_id) if manager else None
        except TaskNotFound:
            current = None
        if current and task_dir and Path(current["workspace_dir"]).resolve() != path:
            raise ValueError("Task directory does not match the registered execution")
        live = (current and current.get("cmd_api", {}).get("status") == "running"
                and execution in (None, current["client_id"]))
        if live:
            attach_terminal(manager, current, "tui", sub=sub, attempt=attempt)
            return
        if current or execution or not task_dir or identity.get("agent_mode") == "multi":
            views = SavedTaskViews(root, task_id, execution)
            view = SuperAgentView(views, task_id)
            view.initial_snapshot()
            if sub:
                view = SubAgentView(view, sub, client_id=execution or (current or {}).get("client_id"), attempt=attempt)
                view.snapshot()
            AttachApp(view).run()
            return

    if attempt is not None:
        raise ValueError("Requested Sub history is unavailable in this management root")
    client = WorkspaceClient(path, client_id=execution)
    if agent and client.role != "global":
        raise ValueError("Select a management root containing the requested task with --root DIR")
    if client.role == "global" and not agent:
        if client.transport:
            from ucagent.interfaces.terminal.remote import global_terminal
            global_terminal(client)
        else:
            GlobalApp(remote=client).run()
        return
    if client.transport and client.role == "single" and not sub:
        from ucagent.interfaces.terminal.remote import connect_workspace
        connect_workspace(client, "tui")
        return
    view = SuperAgentView(client, agent or client.task_id)
    view.initial_snapshot()
    if sub:
        view = SubAgentView(view, sub)
        view.snapshot()
    AttachApp(view).run()
