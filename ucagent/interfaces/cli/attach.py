"""Connect a TUI to a workspace without constructing a workflow."""


def add_attach_arguments(parser):
    """Select a workspace, optional managed actor and optional archived controller."""
    parser.add_argument("workspace", help="Single or multi workspace root")
    parser.add_argument("--agent", help="Super task ID in the Global tree")
    parser.add_argument("--sub", help="Sub ID under the selected Super")
    parser.add_argument("--execution", help="Saved workspace execution ID")


def attach(workspace, agent=None, sub=None, execution=None):
    """Open a non-owning TUI and leave the original controller running on detach."""
    from ucagent.interfaces.server.workspace_client import WorkspaceClient
    from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
    from ucagent.interfaces.terminal.tui.global_app import AttachApp, GlobalApp

    client = WorkspaceClient(workspace, client_id=execution)
    if agent and client.role != "global":
        raise ValueError("--agent requires a multi workspace")
    if client.role == "global" and not agent:
        GlobalApp(remote=client).run()
        return
    view = SuperAgentView(client, agent or client.task_id)
    view.initial_snapshot()
    if sub:
        view = SubAgentView(view, sub)
        view.snapshot()
    AttachApp(view).run()
