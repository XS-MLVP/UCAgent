"""Connect a TUI to an existing Agent without constructing a workflow."""


def add_attach_arguments(parser):
    """Declare the target session directory and Agent ID."""
    parser.add_argument("session_dir")
    parser.add_argument("--agent", required=True)


def attach(session_dir, agent):
    """Open the named Agent's session in a TUI."""
    from ucagent.interfaces.terminal.tui.agent_view import DiskRunProvider, SuperAgentView
    from ucagent.interfaces.terminal.tui.global_app import AttachApp

    provider = DiskRunProvider(session_dir)
    provider.agent_status(agent)
    AttachApp(SuperAgentView(provider, agent)).run()
