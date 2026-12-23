"""Operator controls for a local management service, independent of Agent execution."""
from dataclasses import replace
from pathlib import Path
import threading

from ucagent.runtime.control.commands import (
    Argument, CommandRegistry, CommandSession, CommandSpec, DEFERRED_COMMANDS, SessionCommands,
)
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.output import OutputBuffer
from ucagent.runtime.services import ServiceManager
from ucagent.runtime.session import TerminalState
from ucagent.runtime.workspace.access import WorkspaceAccess
from ucagent.runtime.workspace.queries import WorkspaceQueries


class ManagementConsole:
    """Own only this operator's listeners, sessions and shutdown signal."""

    def __init__(self, root, cfg, client, *, web_factory, terminal_factory, listeners):
        self.workspace, self.cfg, self.client = Path(root), cfg, client
        self.workspace_access = WorkspaceAccess(root)
        self.workspace_access.task_root = self.workspace
        self.workspace_queries = WorkspaceQueries(self.workspace_access)
        self.output = OutputBuffer(events=EventBuffer())
        self.stopping = threading.Event()
        self.listeners = listeners
        self.services = ServiceManager(None, controller=self, master_factory=web_factory,
                                       terminal_factory=terminal_factory)
        self.registry = CommandRegistry(self, {"management": self})
        self.registry.register(CommandSpec("help", "Describe management commands.", owner="registry",
            arguments=(Argument("command", default=None),), aliases=("h",), handler=self.registry.describe,
            completion="commands"))
        self.registry.register(CommandSpec("status", "Show listeners and managed tasks.", handler=self.status))
        self.registry.register(CommandSpec("quit", "Close this console and its listeners. Tasks continue.",
            aliases=("exit", "q", "shutdown"), handler=self.shutdown))
        self.registry.register(CommandSpec("pwd", "Show selected workspace.", owner="management"))
        self.registry.register(CommandSpec("ls", "List saved workspaces or their files.", owner="management",
                                           arguments=(Argument("path", default="."),)))
        for action, description in (
                ("pause", "Pause the running execution"), ("continue", "Continue the live execution"),
                ("cancel", "Withdraw the queued submission"), ("delete", "Permanently remove the stopped task, files and history")):
            arguments = (Argument("task_id"),)
            if action == "delete":
                arguments += (Argument("client_id", default=None),)
            self.registry.register(CommandSpec(action + "_task", description, owner="management", arguments=arguments))
        for spec in DEFERRED_COMMANDS:
            if spec.name.startswith(("cmd_api_", "terminal_api_", "master_api_")) or spec.name == "stop_tasks":
                self.registry.register(replace(spec, owner="management"))

    def snapshot(self):
        return {"instance": "closed" if self.stopping.is_set() else "ready", "workspace": str(self.workspace),
                "services": self.services.server_info()}

    def status(self):
        return {**self.snapshot(), **self.client.task_page(limit=20),
                "resources": self.client.request("GET", "/api/management")["resources"]}

    def shutdown(self):
        self.stopping.set()
        return {"closing": True}

    def execute(self, command, arguments, session):
        """Restrict file access to recognized tasks and keep administrative credentials out of commands."""
        if command.endswith("_task"):
            from ucagent.util.workspace_identity import is_numbered_task_id
            task_id = arguments["task_id"]
            if not is_numbered_task_id(task_id):
                raise ValueError("Expected a numbered task")
            task = self.client.task(task_id)
            if command == "delete_task" and not arguments["client_id"]:
                return (f"Permanent deletion includes {task['workspace_dir']}, history and logs. "
                        f"Confirm with delete_task {task_id} {task['client_id']}")
            client_id = arguments.get("client_id") or task["client_id"]
            return self.client.control_task(command.removesuffix("_task"), task_id, expected_client_id=client_id)
        if command in {"pwd", "ls"}:
            if command == "ls" and session.workspace == self.workspace:
                if arguments["path"] in {"", "."}:
                    return [Path(path).name for path in self.workspace_access.roots(str(self.workspace))]
                target = self.workspace_access.select(arguments["path"])
                return SessionCommands().execute("ls", {}, CommandSession(Path(target.root)))
            return SessionCommands().execute(command, arguments, session)
        if command.endswith("_start") and not arguments.get("argv"):
            name = command.split("_")[0]
            if name in self.listeners:
                return self.start_listener(name)
        return self.services.execute(command, arguments, session)

    def start_listener(self, name):
        options = self.listeners[name]
        if name == "master":
            return self.services.start(name, lambda: self.services.master_factory(**options))
        if name == "cmd":
            return self.services.start(name, lambda: self.services.command_factory(**options))
        return self.services.start(name, lambda: self.services.terminal_factory(
            command=None, console_input_callback=self.services.console_input, **options))

    def close(self):
        self.stopping.set()
        try:
            self.services.close()
        finally:
            self.output.close()


class ManagementSession(TerminalState):
    """Use the same input and command handling for local and network operators."""

    def __init__(self, host, *, result_formatter, operation_formatter):
        super().__init__(result_formatter=result_formatter, operation_formatter=operation_formatter)
        self.prompt = "(Master) "
        self.host = host
        self.session = CommandSession(host.workspace, repeat=False)
        self.registry = host.registry
        self._history_writable = False
        host.output.subscribe(self.queue_output, replay=True)

    def record_console_command(self, command):
        # Listener commands may contain inline authentication options.
        if not self._has_credentials(command):
            super().record_console_command(command)

    def record_cmd_history(self, command):
        if not self._has_credentials(command):
            super().record_cmd_history(command)

    @staticmethod
    def _has_credentials(command):
        return any(option in (command or "") for option in ("--password", "--passwd", "--key"))

    def format_result(self, result):
        return self._result_formatter(result, use_skills=False)
