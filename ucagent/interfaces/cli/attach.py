"""Connect a TUI to a workspace without constructing a workflow."""


def add_attach_arguments(parser):
    """Select a workspace, optional managed actor and optional archived controller."""
    parser.add_argument("workspace", help="Management root or task directory")
    parser.add_argument("--agent", help="Single or Super task ID in the management root")
    parser.add_argument("--sub", help="Sub ID under the selected Super")
    parser.add_argument("--attempt", type=int, help="Saved Sub attempt number, with --sub and --execution")
    parser.add_argument("--execution", help="Saved workspace execution ID")


def attach(workspace, agent=None, sub=None, execution=None, attempt=None):
    """Open a non-owning TUI and leave the original controller running on detach."""
    from ucagent.interfaces.server.workspace_client import WorkspaceClient
    from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
    from ucagent.interfaces.terminal.tui.global_app import AttachApp, GlobalApp

    from pathlib import Path
    from ucagent.util.workspace_identity import read_workspace_identity, workspace_entry_path
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    from ucagent.runtime.task_contracts import TaskNotFound
    from ucagent.runtime.views.tasks import TaskViews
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
        if live and not sub:
            failure = attach_terminal(manager, task_id, current["client_id"], "tui")
            if failure:
                raise RuntimeError(failure)
            return
        if current or execution or not task_dir or identity.get("agent_mode") == "multi":
            views = TaskViews(manager) if live else SavedTaskViews(root, task_id, execution)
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
        raise ValueError("--agent requires a management root with the selected task")
    if client.role == "global" and not agent:
        GlobalApp(remote=client).run()
        return
    view = SuperAgentView(client, agent or client.task_id)
    view.initial_snapshot()
    if sub:
        view = SubAgentView(view, sub)
        view.snapshot()
    AttachApp(view).run()
