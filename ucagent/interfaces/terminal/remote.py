"""Non-owning console and TUI session attached to one specific live execution."""
from __future__ import annotations

from pathlib import Path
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
        self.session.cwd = Path(data["cwd"])
        self.session.last_command = data["last_command"]
        self.record_cmd_history(data["last_command"])
        return CommandResult(**data["result"]) if data["result"] else None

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

    def detach_control(self, name):
        self._controls.pop(name, None)

    def interrupt(self):
        handler = next(reversed(self._controls.values()), None)
        return handler() if handler else False

    def release_startup(self):
        if not self._released and not self.failure:
            self.call("ready")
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


def attach_terminal(client, task_id, client_id, interface):
    """Attach one front end using the same command IDs and view registry as the runtime."""
    from contextlib import closing
    import signal
    from ucagent.interfaces.terminal.console import Console
    from ucagent.interfaces.terminal.tui import enter_tui

    def request(method, path, **kwargs):
        return client.cmd(task_id, path.removeprefix("/api/"), method=method, **kwargs)

    with closing(RemoteTerminal(request, client_id)) as terminal:
        previous = signal.getsignal(signal.SIGINT)
        try:
            signal.signal(signal.SIGINT, lambda *_: terminal.interrupt())
            if interface == "tui":
                enter_tui(terminal)
            else:
                Console(terminal, session=terminal, tui_factory=enter_tui).run()
        finally:
            signal.signal(signal.SIGINT, previous)
        return terminal.failure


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
    failure = attach_terminal(client, task_id, client_id, interface)
    if failure:
        raise TaskUnavailable(failure)


if __name__ == "__main__":
    import sys
    try:
        run_browser_terminal(*sys.argv[1:])
    except (TaskUnavailable, ValueError) as error:
        sys.exit(str(error))
