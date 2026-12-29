"""Expose the portable DVSpec reference without selecting a task workflow."""

from ucagent import Plugin, PluginLaunchHooks

from . import API, INTEGRATION, README, ROOT, SPEC


def cli_help() -> str:
    """Locate the installed reference for readers and implementers."""
    return (
        f"DVSpec overview: {README}\n"
        f"Integration guide: {INTEGRATION}\n"
        f"API reference: {API}\n"
        f"Model schema: {SPEC / 'Model/schema.yaml'}\n"
        f"Example: {SPEC / 'Model/example/GenericBlock_model.yaml'}\n"
        "Use ReadDVSpec to read the overview, individual sections or examples inside a task."
    )


def create_tools(context):
    """Load the reader only when the plugin is active."""
    from .reader import ReadDVSpec

    return [ReadDVSpec()]


def get_plugin() -> Plugin:
    """Declare the bundled reference as an ordinary plugin, not an application."""
    from .checkers import DVSpecModelChecker, DVSpecPackageChecker, DVSpecRevisionChecker

    return Plugin(
        name="dvspec",
        version="0.1.0",
        description="DVSpec: design and verification templates, model validation, traceability and examples.",
        root=ROOT,
        assets=(README, INTEGRATION, API, SPEC),
        checkers=(DVSpecModelChecker, DVSpecPackageChecker, DVSpecRevisionChecker),
        tool_factories=(create_tools,),
        launch_hooks=PluginLaunchHooks(cli_help=cli_help),
    )
