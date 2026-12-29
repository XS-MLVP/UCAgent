"""Persistent operator session shared by terminal views, independent of their lifetimes."""

from dataclasses import dataclass, replace
import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import threading
from uuid import uuid4

from ucagent.core.agent.settings import skills_enabled
from ucagent.runtime.control.commands import CommandSession, CommandResult
from ucagent.runtime.operations import TERMINAL_STATES
from ucagent.util.text_buffer import DISPLAY_CHARS, OMITTED, TextBuffer, text_tail


@dataclass
class ConsoleEntry:
    """One persisted command or output segment shared by attached displays."""

    kind: str
    payload: str


@dataclass
class ConsoleState:
    """Keep transcript entries independent from widget lifetimes."""

    entries: list
    pending_text: str = ""


def append_console_entry(entries, entry):
    """Bound replay text and entry objects while preserving command/output order."""
    if entries and entry.kind == "output" and entries[-1].kind == "output":
        entries[-1].payload = text_tail(entries[-1].payload + entry.payload)
    else:
        entries.append(ConsoleEntry(entry.kind, text_tail(entry.payload)))
    size = sum(len(row.payload) for row in entries)
    while len(entries) > 1000 or (size > DISPLAY_CHARS and len(entries) > 1):
        size -= len(entries.pop(0).payload)


class TerminalState:
    """Per-display buffers, history and completion formatting shared by local and remote sessions."""

    def __init__(self, *, result_formatter, operation_formatter):
        self._result_formatter = result_formatter
        self._operation_formatter = operation_formatter
        self.prompt = "(UnityChip) "
        self.history = []
        self._history_writable = False
        self.tui_console_state = ConsoleState([])
        self.tui_messages_state = None
        self._lock = threading.RLock()
        self._messages = TextBuffer()
        self._model_messages = TextBuffer()
        self._completion_cursor = 0
        self._console_position = 0

    def record_console_output(self, text):
        """Append output once to the persistent session transcript."""
        if not text:
            return
        with self._lock:
            self._console_position += len(text)
            append_console_entry(self.tui_console_state.entries, ConsoleEntry("output", text))

    def record_console_command(self, command):
        """Record visible input independently from execution ownership."""
        if command and command != "tui":
            with self._lock:
                self._console_position += len(command) + 3
                append_console_entry(self.tui_console_state.entries, ConsoleEntry("command", command))

    def clear_console_state(self):
        """Clear this display's history without affecting operations or model messages."""
        self.tui_console_state.entries.clear()
        self.drain_output()

    def render_console_entries_since(self, index=0):
        """Render recorded entries for terminal replay after a UI detaches."""
        return "".join("> " + row.payload + "\n" if row.kind == "command" else row.payload
                       for row in self.tui_console_state.entries[index:])

    @property
    def console_position(self):
        """Return a monotonic replay cursor independent of retained entry boundaries."""
        with self._lock:
            return self._console_position

    def render_console_since(self, position):
        """Replay only new retained output, marking an evicted prefix explicitly."""
        with self._lock:
            text = self.render_console_entries_since()
            count = self._console_position - position
            return (OMITTED + text if count > len(text) else text[-count:]) if count > 0 else ""

    def record_cmd_history(self, command):
        """Keep consecutive duplicate inputs out of session history."""
        with self._lock:
            if command and (not self.history or self.history[-1] != command):
                self.history.append(command)

    def get_cmd_history(self):
        """Return a detached input history for frontend navigation."""
        with self._lock:
            return list(self.history)

    def load_cmd_history(self, path):
        """Load one terminal's history and quarantine unreadable data before any writes."""
        self._history_file = path
        self._history_writable = True
        try:
            history = json.loads(self._history_file.read_text(encoding="utf-8"))
            if not isinstance(history, list) or any(not isinstance(item, str) for item in history):
                raise ValueError("Expected a list of command strings")
            self.history = history
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            try:
                self._history_file.replace(self._history_file.with_name(
                    f"command_history.corrupt-{uuid4().hex}.json"))
            except OSError:
                self._history_writable = False
            logging.getLogger(__name__).warning(
                "Command history could not be loaded (%s); starting with empty history. "
                "Original data retained; persistence %s.", type(error).__name__,
                "enabled" if self._history_writable else "disabled")

    def save_cmd_history(self):
        """Atomically persist UTF-8 history without replacing an unrecoverable original."""
        with self._lock:
            if not self._history_writable:
                return
            self._history_file.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._history_file.parent,
                                    prefix=".command-history-", delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    json.dump(self.history, stream, ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                    stream.close()
                    temporary.replace(self._history_file)
                finally:
                    temporary.unlink(missing_ok=True)

    def queue_output(self, text):
        """Order UI notices and runtime output in the same persistent display queue."""
        if text:
            with self._lock:
                self._messages.append(text)

    def drain_output(self, max_chars=None, *, max_lines=None):
        """Consume each buffered chunk once, independently of the active frontend."""
        with self._lock:
            text = self._messages.read(max_chars, max_lines=max_lines)
        return text

    def queue_message(self, text):
        """Retain model output independently from whichever view is attached."""
        with self._lock:
            self._model_messages.append(text)

    def drain_messages(self):
        """Transfer pending model text, including incomplete lines, into a view."""
        with self._lock:
            text = self._model_messages.read()
        return text

    def get_running_commands(self, rows=None):
        """Display all runtime work even when another frontend submitted it."""
        return [row["input_line"] or row["command"] for row in (
            self.host.views.activity()["operations"] if rows is None else rows)
                if row["state"] not in TERMINAL_STATES and row["command"] != "initial_commands"]

    def get_background_commands(self, rows=None):
        """List this session's background work using executor-owned identity and timestamps."""
        return [{**row, "line": row["input_line"] or row["command"]}
                for row in (self.host.views.activity()["operations"] if rows is None else rows)
                if row["session_id"] == self.session.id and not row["foreground"]
                and row["state"] not in TERMINAL_STATES]

    def format_completions(self, rows):
        notices = []
        for row in rows:
            if (row["result_kind"] == "command" and row["state"] == "succeeded"
                    and row["result"] is not None and not row.get("display_omitted")):
                result = CommandResult(row["command"], row["result"])
                notices.append(f"[{row['id']}] {row['input_line']}: succeeded\n" + self.format_result(result))
            else:
                notices.append(self._operation_formatter(row, row["input_line"]))
        return "\n".join(notices) + ("\n" if notices else "")


    def execute_line(self, line, *, foreground=True, confirmed=False):
        """Submit via the shared runtime policy and commit only changed session preferences."""
        with self._lock:
            request = replace(self.session, confirmed=confirmed, foreground=foreground)
            request.cwd = self.session.cwd
            previous = {key: getattr(request, key) for key in ("cwd", "repeat", "shell_timeout")}
        result = self.registry.submit(line, request)
        if result is None:
            return None
        with self._lock:
            for key, value in previous.items():
                if getattr(request, key) != value:
                    setattr(self.session, key, getattr(request, key))
            self.session.last_command = request.last_command
            self.record_cmd_history(request.last_command)
        return result


class RuntimeSession(TerminalState):
    """Keep input preferences and display state without owning execution or terminal I/O."""

    def __init__(self, host, *, result_formatter, operation_formatter, session=None):
        """Subscribe to the runtime's output without changing shared command or signal handlers."""
        self.host = host
        super().__init__(result_formatter=result_formatter, operation_formatter=operation_formatter)
        self.agent = host.agent
        self.controller = host.controller
        self.registry = host.registry
        self.session = session or CommandSession(Path(self.agent.workspace))
        self.load_cmd_history(Path(self.agent.workspace) / ".ucagent" / "command_history.json")
        self.host.output.subscribe(self.queue_output, replay=True)
        self.host.messages.subscribe(self.queue_message, replay=True)
        self.host.events.subscribe_commands(self._receive_command)
        self.host.add_cleanup(self.close)

    def release_startup(self):
        """Release the startup barrier when the first local display becomes ready."""
        self.host.startup.release()

    def _receive_command(self, row):
        """Local submissions render inline, other sessions publish a shared receipt."""
        if row["session_id"] != self.session.id and not row.get("sub_id"):
            self.queue_output(row["text"])

    def close(self):
        """Release only this session's subscriptions, leaving tasks and services untouched."""
        self.host.events.unsubscribe_commands(self._receive_command)
        self.host.output.unsubscribe(self.queue_output)
        self.host.messages.unsubscribe(self.queue_message)

    @property
    def foreground_id(self):
        """Select the latest live foreground operation, including continuation children."""
        rows = [row for row in self.host.operations.list(session_id=self.session.id, details=False)
                if row["foreground"]]
        active = [row for row in rows if row["state"] not in TERMINAL_STATES]
        return (active or rows)[-1]["id"] if rows else None

    def cancel_foreground(self):
        """Request cancellation of the newest live operation from this session only."""
        if self.host.operations.cancel_foreground(self.session.id):
            return True
        sessions = getattr(self.host, "agent_sessions", None)
        if sessions is None:
            return False
        active = sessions.views.inbox_state()["active_operation"]
        return bool(active and sessions.cancel_turn(active, session_id=self.session.id))

    def completed_output(self):
        """Report each terminal result once, including operations created by approval commands."""
        self._completion_cursor, rows = self.host.operations.completed_since(
            self._completion_cursor, session_id=self.session.id, limit=8, max_payload_bytes=DISPLAY_CHARS)
        return self.format_completions(rows)

    def format_result(self, result):
        """Render the same command result for either local display."""
        return self._result_formatter(result, use_skills=skills_enabled(self.agent.cfg))
