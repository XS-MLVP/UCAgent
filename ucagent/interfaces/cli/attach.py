"""Connect a TUI to an existing Agent without constructing a workflow."""


def add_attach_arguments(parser):
    """Declare the target session directory and Agent ID."""
    parser.add_argument("session_dir")
    parser.add_argument("--agent", required=True)


def discover_task_views(directory):
    """Bind an independent attachment to the Master named by its session directory."""
    import json
    from pathlib import Path
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    from ucagent.runtime.views.tasks import TaskViews

    state = json.loads((Path(directory) / "session.json").read_text())
    client = MasterTaskClient.discover(state["workspace_dir"])
    if client is None:
        raise ValueError("Master is offline; reopen this project's Global or Web manager")
    return TaskViews(client)


def attach(session_dir, agent):
    """Open the named Agent's session in a TUI."""
    from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView
    from ucagent.interfaces.terminal.tui.global_app import AttachApp

    view = SuperAgentView(discover_task_views(session_dir), agent)
    view.initial_snapshot()
    AttachApp(view).run()
