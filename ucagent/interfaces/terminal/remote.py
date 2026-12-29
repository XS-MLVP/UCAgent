"""Non-owning console and TUI session attached to one specific live execution."""
from __future__ import annotations

from contextlib import closing
from copy import copy
from enum import Enum, auto
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4

from ucagent.interfaces.terminal.presentation import format_operation, format_result
from ucagent.runtime.control.commands import CommandResult, CommandSession
from ucagent.runtime.control.controller import ControlError
from ucagent.runtime.output import OutputBuffer
from ucagent.runtime.session import TerminalState
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.runtime.transcript import event_channel
from ucagent.util.text_buffer import OMITTED


class RemoteTerminal(TerminalState):
    """Cache read-only display state off the UI thread. Never replay control requests."""

    def __init__(self, request, client_id):
        super().__init__(result_formatter=format_result, operation_formatter=format_operation)
        self._request = request
        self.client_id = client_id
        self.key = uuid4().hex
        self._stop = threading.Event()
        self._controls = {}
        self._after = 0
        self._generation = None
        self._next_panel = time.monotonic() + 1
        self._released = False
        self._activity = {"instance": "ready", "operations": []}
        self._done = []
        self.failure = None
        self.stop_requested = False
        self.host = self.views = self.registry = self
        self.output = OutputBuffer()
        self.output.subscribe(self.queue_output)
        opened = self.call("open")
        self.session = CommandSession(Path(opened["workspace"]), id=opened["id"])
        self._panel = opened["panel"]
        import os
        from ucagent.runtime.executions import workspace_key
        terminal_id = os.ttyname(0).replace("/", "_") if os.isatty(0) else self.session.id
        self.load_cmd_history(Path.home() / ".ucagent" / "terminal-history" /
                              workspace_key(opened["workspace"]) / (terminal_id + ".json"))
        self._thread = threading.Thread(target=self._poll, daemon=True, name="terminal-events")
        self._thread.start()

    def call(self, action, **options):
        return self._request("POST", "/api/terminal/session", params={"expected_client_id": self.client_id},
                             body={"action": action, "session_id": self.key, **options})

    def _poll(self):
        failures = 0
        while not self._stop.is_set():
            try:
                panel = time.monotonic() >= self._next_panel
                data = self.call("read", after=self._after, generation=self._generation,
                                 completion=self._completion_cursor, panel=panel)
            except (TaskUnavailable, ValueError) as error:
                failures += 1
                if isinstance(error, TaskUnavailable) and failures < 3:
                    self._stop.wait(.3 * failures)
                    continue
                self.failure = str(error)
                self._activity = {"instance": "closed", "operations": []}
                return
            failures = 0
            page = data["events"]
            with self._lock:
                if panel:
                    self._panel = data["panel"]
                    self._next_panel = time.monotonic() + 1
                self._activity = data["activity"]
                if page["reset"] or page["gap"]:
                    self.queue_output(OMITTED)
                for row in page["data"]:
                    if row.get("kind") == "command" and row.get("session_id") == self.session.id:
                        continue
                    if event_channel(row) == "message":
                        self.queue_message(row["text"])
                    else:
                        self.queue_output(row["text"])
                self._generation, self._after = page["generation"], page["cursor"]
                self._completion_cursor = data["completion"]
                self._done.extend(data["completed"])
            if not page["has_more"]:
                self._stop.wait(.2)

    def execute_line(self, line, *, foreground=True, confirmed=False):
        try:
            data = self.call("submit", line=line, foreground=foreground, confirmed=confirmed)
        except (ValueError, TaskUnavailable) as error:
            raise ControlError("connection", str(error)) from error
        if error := data.get("error"):
            raise ControlError(error["code"], error["message"], **error["details"])
        if (data.get("result") or {}).get("command") == "stop":
            self.stop_requested = True
        self.session.cwd = Path(data["cwd"])
        self.session.last_command = data["last_command"]
        self.record_cmd_history(data["last_command"])
        return CommandResult(**data["result"]) if data["result"] else None

    def drain_console(self):
        """Display model events once when no separate Messages pane is consuming them."""
        with self._lock:
            return self.drain_output() + self.drain_messages()

    def completed_output(self):
        with self._lock:
            rows, self._done = self._done, []
        return self.format_completions(rows)

    def format_result(self, result):
        return format_result(result, use_skills=self._panel["use_skills"])

    def complete(self, line, session):
        return self.call("complete", line=line)["candidates"]

    def cancel_foreground(self):
        """Select foreground work on the worker even before this view's next poll."""
        return self.call("cancel")["accepted"]

    def panel(self):
        return self._panel

    def activity(self):
        return self._activity

    def snapshot(self):
        return self._activity

    def changed_files(self, count):
        return self.call("files")["files"][:count]

    def attach_control(self, name, *, interrupt, messages=False):
        self._controls[name] = interrupt
        if messages and self._released:
            self.call("display", messages=True)

    def detach_control(self, name):
        self._controls.pop(name, None)
        if name.startswith("tui:") and not self.failure and self._activity["instance"] == "ready":
            try:
                self.call("display", messages=False)
            except (TaskUnavailable, ValueError) as error:
                self.failure = str(error)

    def interrupt(self):
        handler = next(reversed(self._controls.values()), None)
        return handler() if handler else False

    def release_startup(self):
        if not self._released and not self.failure:
            self.call("ready", messages=any(name.startswith("tui:") for name in self._controls))
            self._released = True

    def close(self):
        self._stop.set()
        self._thread.join(timeout=2)
        self.output.close()
        if not self.failure:
            try:
                self.call("close")
            except (ValueError, TaskUnavailable):
                # The execution may already have closed its listener.
                pass


def run_terminal(terminal, interface, *, task=None, client=None, sub=None, attempt=None):
    """Keep one server session, output cursor and foreground owner through every UI change."""
    import signal
    from ucagent.interfaces.terminal.console import Console
    from ucagent.interfaces.terminal.tui import enter_tui

    factory = enter_tui
    if task and task["agent_role"] == "super":
        from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
        from ucagent.interfaces.terminal.tui.global_app import AttachApp
        from ucagent.interfaces.terminal.tui.page_state import PageStateStore
        from ucagent.runtime.views.tasks import TaskViews

        root = SuperAgentView(TaskViews(client), task["task_id"], snapshot=task, terminal=terminal)
        initial = root
        if sub:
            initial = SubAgentView(root, sub, client_id=terminal.client_id, attempt=attempt)
            initial.snapshot()
        pages = PageStateStore()

        def factory(session):
            """Select a child once and always reopen on the Super root."""
            nonlocal initial
            app = AttachApp(initial, terminal=session)
            app.page_states = pages
            initial = root
            app.run()
            return ""
    elif sub:
        raise ValueError("Select a Super task to open a Sub.")
    console = Console(terminal, session=terminal, tui_factory=factory)
    previous = signal.getsignal(signal.SIGINT)
    try:
        signal.signal(signal.SIGINT, lambda *_: terminal.interrupt())
        if interface == "tui":
            console.output.write(factory(terminal))
            console.output.flush()
        if not terminal.failure and terminal.snapshot()["instance"] == "ready" and not terminal.stop_requested:
            console.run()
    finally:
        signal.signal(signal.SIGINT, previous)
        terminal.save_cmd_history()
    return terminal.failure


class TerminalExit(Enum):
    """A disconnected user can leave immediately. A closing worker still needs its receipt."""
    DETACHED = auto()
    CLOSING = auto()


def attach_terminal(client, task, interface, *, sub=None, attempt=None, follow_result=False) -> TerminalExit:
    """Bind to the selected execution and distinguish a disconnection from natural completion."""
    from ucagent.interfaces.terminal.presentation import task_exit_text

    task_id, client_id = task["task_id"], task["client_id"]
    root = Path(task["workspace_dir"]).parent

    def request(method, path, **kwargs):
        """Keep the selected task on each request through the private Master proxy."""
        return client.cmd(task_id, path.removeprefix("/api/"), method=method, **kwargs)

    reader = copy(client)
    try:
        terminal = RemoteTerminal(request, client_id)
    except TaskUnavailable:
        # The worker can exit after its last live heartbeat. Re-read only the
        # owner record, never retry a session open or submit another command.
        deadline = time.monotonic() + 5
        while True:
            reader.timeout = max(.1, deadline - time.monotonic())
            current = reader.task(task_id)
            if current["client_id"] != client_id:
                raise TaskUnavailable(f"{task_id} was replaced. Inspect execution {client_id} in history.")
            if current["process_status"] in {"stopped", "failed", "stopping"}:
                if not follow_result:
                    print(task_exit_text(task_id, client_id, current, root), file=sys.stderr, flush=True)
                return TerminalExit.CLOSING
            if time.monotonic() >= deadline:
                raise
            time.sleep(.2)
    with closing(terminal):
        failure = run_terminal(terminal, interface, task=task, client=client, sub=sub, attempt=attempt)
    deadline = time.monotonic() + 5
    try:
        while True:
            reader.timeout = max(.1, deadline - time.monotonic())
            current = reader.task(task_id)
            ended = current["process_status"] in {"stopped", "failed"}
            if current["client_id"] != client_id or ended or time.monotonic() >= deadline:
                break
            if not (terminal.stop_requested or failure or terminal.snapshot()["instance"] != "ready"):
                if current.get("cmd_api", {}).get("status") == "running":
                    reader.timeout = max(.1, deadline - time.monotonic())
                    current = reader.status(task_id)
                break
            time.sleep(.2)
    except (ValueError, TaskUnavailable):
        current = None
    closing_task = current and current["client_id"] == client_id and (
        current["process_status"] in {"stopped", "failed", "stopping"} or terminal.stop_requested)
    if closing_task and follow_result:
        # The caller will print the final status after checking this execution's receipt.
        return TerminalExit.CLOSING
    print(task_exit_text(task_id, client_id, current, root), file=sys.stderr, flush=True)
    if closing_task:
        return TerminalExit.CLOSING
    if terminal.stop_requested:
        raise TaskUnavailable(f"Cannot confirm the stop request for {task_id}/{client_id}.")
    if failure:
        raise TaskUnavailable(failure)
    return TerminalExit.DETACHED


def run_browser_terminal(workspace, task_id, client_id, interface):
    """Connect a local PTY to an existing worker once its first heartbeat publishes the CMD endpoint."""
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    root = Path(workspace).resolve().parent
    client = MasterTaskClient.discover(root)
    if client is None:
        raise TaskUnavailable("The scheduling Master is offline. Reconnect to the existing execution.")
    deadline = time.monotonic() + 30
    while True:
        task = client.task(task_id)
        if task["client_id"] != client_id or Path(task["workspace_dir"]).resolve() != Path(workspace).resolve():
            raise TaskUnavailable("The selected execution changed. Reopen its terminal from Tasks.")
        if task["process_status"] in {"stopped", "failed"} or time.monotonic() >= deadline:
            raise TaskUnavailable("The execution did not publish a live command endpoint.")
        if task.get("cmd_api", {}).get("status") == "running":
            break
        time.sleep(.2)
    attach_terminal(client, task, interface)


class GlobalConnection(TerminalState):
    """Expose only the scoped conversation and task controls of an attached Global client."""

    def __init__(self, client):
        """Keep one user identity and message position when switching views."""
        super().__init__(result_formatter=format_result, operation_formatter=format_operation)
        self.client = client
        self.host = self.registry = self
        self.session = CommandSession(client.workspace, id=client.session_id)
        self.output = OutputBuffer()
        self.prompt = "(Global) "
        self.cursor, self.generation = 0, None
        self.next_poll = 0.0
        self.poll_failures = 0

    def snapshot(self):
        """Keep the console responsive between remote reads."""
        return self.client.state

    def drain_output(self):
        """Transfer only scoped conversation messages, without redelivering the TUI tail."""
        if time.monotonic() < self.next_poll:
            return ""
        self.next_poll = time.monotonic() + .4
        try:
            self.client.state = self.client.snapshot()
            page = self.client.views.conversation(self.cursor, self.generation)
        except TaskUnavailable as error:
            self.poll_failures += 1
            self.next_poll = time.monotonic() + min(30, 2 ** min(self.poll_failures - 1, 5))
            return f"Global temporarily unavailable. Retrying. {error}\n" if self.poll_failures == 1 else ""
        except ValueError as error:
            self.client.state = {**self.client.state, "instance": "closed"}
            return f"Global connection closed. {error}\n"
        self.poll_failures = 0
        self.cursor, self.generation = page["cursor"], page["generation"]
        return "".join(row["text"] for row in page["data"])

    def complete(self, line, session):
        """Offer only commands supported on this connection."""
        return [cmd for cmd in ("q", "tui", "/agents", "/pause", "/stop", "/continue", "/resume", "/help") if cmd.startswith(line)]

    def execute_line(self, line, *, confirmed=False):
        """Never expose the controller's local command registry through attachment."""
        import shlex
        from ucagent.core.orchestration.display import session_summary
        from ucagent.interfaces.cli.resume import resume_arguments

        self.record_cmd_history(line)
        parts = line.split(maxsplit=1)
        verb = parts[0] if parts else ""
        tail = parts[1].strip() if len(parts) > 1 else ""
        try:
            if line in {"/help", "help"}:
                return CommandResult("navigation", "tui · q · /agents · /pause TASK · /stop TASK · /continue TASK · /resume TASK [options]")
            if line == "/agents":
                return CommandResult("agents", session_summary(self.client.views.tasks()))
            if verb == "/resume" and tail:
                options = resume_arguments(shlex.split(tail), global_session=True)
                task_id = options.pop("task")
                row = self.client.initial_snapshot(task_id)
                return CommandResult("control", self.client.control("resume", task_id, row["client_id"], options=options))
            if verb in {"/pause", "/stop", "/continue"} and tail and len(tail.split()) == 1:
                row = self.client.initial_snapshot(tail)
                return CommandResult("control", self.client.control(verb[1:], tail, row["client_id"]))
            if line.startswith("/") or verb in {"stop", "loop"}:
                raise ValueError("Use /help for available Global commands.")
            return CommandResult("message", self.client.submit_input(line))
        except (TaskUnavailable, ValueError) as error:
            raise ControlError("global", str(error)) from error

    def format_result(self, result):
        """Use the same command result presentation as local sessions."""
        return format_result(result)

    def cancel_foreground(self):
        """The controller verifies both turn and submitting session before cancelling."""
        operation = self.client.snapshot()["inbox"]["active_operation"]
        return self.client.cancel_turn(operation) if operation else False


def global_terminal(client):
    """Return an attached Global UI to a non-owning console on the same transport."""
    from ucagent.interfaces.terminal.console import Console
    from ucagent.interfaces.terminal.tui.global_app import GlobalApp

    connection = GlobalConnection(client)

    def show(session):
        """Hand the conversation cursor back to Console after Textual restores the terminal."""
        app = GlobalApp(remote=client)
        app.run()
        session.cursor, session.generation = app.cursor, app.event_generation

    try:
        show(connection)
        Console(connection, session=connection, tui_factory=show).run()
    finally:
        connection.output.close()


if __name__ == "__main__":
    import sys
    try:
        run_browser_terminal(*sys.argv[1:])
    except (TaskUnavailable, ValueError) as error:
        sys.exit(str(error))
