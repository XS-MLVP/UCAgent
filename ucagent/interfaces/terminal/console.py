"""Ordinary terminal view over a persistent runtime session."""

from ucagent.interfaces.terminal.presentation import format_result, format_operation
import codecs
import io
import os
import select
import shlex
import sys
from time import monotonic
from uuid import uuid4

from rich.cells import cell_len, chop_cells, set_cell_size
from rich.spinner import Spinner
from rich.text import Text

from ucagent.runtime.control.commands import CommandResult, completion_base
from ucagent.runtime.control.controller import ControlError
from ucagent.runtime.output import StreamBridge
from ucagent.runtime.session import RuntimeSession
from ucagent.runtime.task_contracts import TaskUnavailable


class Console:
    """Read and render terminal input without owning tasks, services or startup execution."""

    def __init__(self, host, *, session=None, input_stream=None, output_stream=None, tui_factory=None):
        """Attach a supplied operator session or create one for this terminal."""
        self.host = host
        self.frontend = session if session is not None else RuntimeSession(host, result_formatter=format_result, operation_formatter=format_operation)
        self.input = input_stream if input_stream is not None else sys.stdin
        self.output = output_stream if output_stream is not None else sys.stdout
        while isinstance(self.output, StreamBridge):
            self.output = self.output._original
        self.prompt = self.frontend.prompt
        self.has_operations = hasattr(self.frontend, "completed_output")
        self.tui_factory = tui_factory
        self.detached = False
        self._control_id = "console:" + uuid4().hex

    def execute_line(self, line, *, confirmed=False):
        """Handle local display actions, forwarding task and instance commands to the session."""
        line = line.strip()
        sessions = getattr(self.host, "agent_sessions", None)
        if sessions is not None:
            if not line:
                return None
            if line in {"/help", "help"}:
                return CommandResult("navigation", "tui · q · /agents · /pause TASK · /stop TASK · /continue TASK · /resume TASK [options]")
            if line == "/agents":
                from ucagent.core.orchestration.display import session_summary
                try:
                    return CommandResult("agents", session_summary(sessions.views.tasks()))
                except (TaskUnavailable, ValueError) as error:
                    raise ControlError("global", str(error)) from error
            head = line.removeprefix("/").split(maxsplit=1)[0]
            if head == "loop" or (not line.startswith("/") and head in {"continue", "c", "cont"}):
                raise ControlError("unsupported_mode", "Open a Single or Super task to run loop. Enter a message for Global.")
            if line.startswith("/resume"):
                import shlex
                from ucagent.interfaces.cli.resume import resume_arguments
                words = shlex.split(line)
                if len(words) < 2:
                    raise ControlError("invalid_argument", "Use /resume TASK_ID [options] to resume a stopped task.")
                try:
                    options = resume_arguments(words[1:], global_session=True)
                    task_id = options.pop("task")
                    task = sessions.agent_status(task_id, live=False)
                    return CommandResult("resume_workflow", sessions.resume_workflow(
                        task_id, expected_client_id=task["client_id"], options=options))
                except (TaskUnavailable, ValueError) as error:
                    raise ControlError("invalid_target", str(error)) from error
            if head in {"stop", "pause", "continue"} and (line.startswith("/") or head == "stop"):
                words = line.split()
                if len(words) != 2 or not line.startswith("/"):
                    raise ControlError("invalid_argument", f"Use /{head} TASK_ID to {head} one task.")
                try:
                    task = sessions.agent_status(words[1], live=False)
                    controls = {
                        "pause": ("pause_workflow", sessions.pause_workflow),
                        "stop": ("cancel_workflow", sessions.cancel_workflow),
                        "continue": ("continue_workflow", sessions.continue_workflow),
                    }
                    result_name, handler = controls[head]
                    return CommandResult(result_name, handler(words[1], expected_client_id=task["client_id"]))
                except (TaskUnavailable, ValueError) as error:
                    raise ControlError("invalid_target", str(error)) from error
            if line.startswith("/"):
                line = line[1:]
            elif line.split(maxsplit=1)[0] not in {"q", "quit", "exit", "stop_tasks", "tui", "clear", "help"}:
                return CommandResult("message", sessions.submit_input(line, session_id=self.frontend.session.id))
        name, *tail = line.strip().split(maxsplit=1) or [""]
        if name.lower().removeprefix("/") in {"q", "quit", "exit"}:
            if tail:
                raise ControlError("invalid_argument", "Use q without arguments to leave this console.")
            self.detached = True
            if sessions is not None:
                self.host.request_shutdown("operator_exit")
            elif not self.has_operations and hasattr(self.host, "shutdown"):
                self.host.shutdown()
            return None
        if name in {"tui", "clear"}:
            if tail:
                raise ControlError("invalid_argument", f"{name} takes no arguments.")
            if name == "tui":
                if self.tui_factory is None:
                    raise ControlError("unavailable", "No TUI frontend is configured.")
                transcript = self.tui_factory(self.frontend)
                if transcript:
                    self.output.write(transcript)
                return CommandResult("tui", {"attached": False})
            self.frontend.clear_console_state()
            if self.input.isatty():
                self.output.write("\x1b[2J\x1b[H")
            return None
        return self.frontend.execute_line(line, confirmed=confirmed)

    def display_result(self, result):
        """Display and retain a human-readable command result for terminal users."""
        if result is not None:
            text = self.frontend.format_result(result) + "\n"
            self.frontend.record_console_output(text)
            self.output.write(text)
            self.output.flush()

    def _render_input(self, prompt, text, cursor, columns):
        """Keep the editable input on one terminal row and preserve its cursor."""
        available = max(1, columns - cell_len(prompt) - 1)
        before = text[:cursor]
        if cell_len(before) > available:
            before = chop_cells(before, available)[-1]
            if cell_len(before) > available:
                before = set_cell_size(before, available)
        after = Text(text[cursor:])
        after.truncate(max(0, available - cell_len(before)), overflow="crop")
        self.output.write("\r\x1b[K" + prompt + before + after.plain)
        remaining = after.cell_len
        if remaining:
            self.output.write(f"\x1b[{remaining}D")
        self.output.flush()

    def flush_output(self, *, clear_input=None):
        """Display streamed output and operation results between input keystrokes."""
        drain = getattr(self.frontend, "drain_console", self.frontend.drain_output)
        text = drain() + (self.frontend.completed_output() if self.has_operations else "")
        if not text:
            return False
        self.frontend.record_console_output(text)
        if clear_input is not None:
            clear_input()
            if not text.endswith("\n"):
                text += "\n"
        self.output.write(text)
        self.output.flush()
        return True

    def _readline(self, prompt=""):
        """Display readiness after configuring input, then read with editing and streaming."""
        try:
            fd = self.input.fileno()
        except (OSError, io.UnsupportedOperation):
            self.output.write(prompt)
            self.output.flush()
            return self.input.readline()
        if not self.input.isatty() or os.name != "posix":
            self.output.write(prompt)
            self.output.flush()
            while self.host.snapshot()["instance"] in {"ready", "closing"}:
                self.flush_output()
                if select.select([fd], [], [], 0.1)[0]:
                    return self.input.readline()
            return ""
        import termios
        import tty

        spinner = None
        if prompt == self.frontend.prompt and self.output.isatty():
            spinner = Spinner("dots")
            try:
                spinner.frames[0].encode(self.output.encoding or "utf-8")
            except UnicodeEncodeError:
                spinner = Spinner("line")

        try:
            size = os.get_terminal_size(fd)
            columns, rows = size.columns or 80, size.lines or 24
        except OSError:
            columns, rows = 80, 24
        # Reserve a cell to prevent terminal auto-wrap while editing.
        prompt_width = max(0, columns - 2)
        if cell_len(prompt) > prompt_width:
            prompt = set_cell_size(prompt, prompt_width)

        def running_status():
            if not self.has_operations or spinner is None or not (commands := self.frontend.get_running_commands()):
                return ()
            frame = spinner.render(monotonic()).plain
            capacity = max(1, rows - 2)
            if len(commands) > capacity:
                remaining = len(commands) - capacity + 1
                commands = [*commands[:capacity - 1], f"+{remaining} more running commands"]
            status = []
            for command in commands:
                label = "".join(char if char.isprintable() else " " for char in command)
                row = Text(f"{frame} {label}")
                row.truncate(max(1, columns - 1), overflow="crop")
                status.append(row.plain)
            return tuple(status)

        def clear_input():
            self.output.write("\r\x1b[K")
            if displayed_status:
                self.output.write("\x1b[1A\x1b[K" * len(displayed_status))

        def show_status():
            if displayed_status:
                self.output.write("\n".join(displayed_status) + "\n")

        saved = termios.tcgetattr(fd)
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text, draft, cursor = "", "", 0
        displayed_status = ()
        history_index = history_length = len(self.frontend.history)
        try:
            tty.setcbreak(fd, termios.TCSANOW)
            # Read the key in this terminal, independently of process-group signal delivery.
            settings = termios.tcgetattr(fd)
            settings[6][termios.VINTR] = os.fpathconf(fd, "PC_VDISABLE")
            termios.tcsetattr(fd, termios.TCSANOW, settings)
            # A visible prompt promises that control keys will reach our reader.
            displayed_status = running_status()
            show_status()
            self.output.write(prompt)
            self.output.flush()
            while self.host.snapshot()["instance"] in {"ready", "closing"}:
                had_output = self.flush_output(clear_input=clear_input)
                status = running_status()
                if had_output or status != displayed_status:
                    if not had_output:
                        clear_input()
                    displayed_status = status
                    show_status()
                    self._render_input(prompt, text, cursor, columns)
                poll_interval = spinner.interval / 1000 if displayed_status else 0.1
                if not select.select([fd], [], [], poll_interval)[0]:
                    continue
                value = os.read(fd, 1)
                if not value or (value == b"\x04" and not text):
                    return ""
                if value in (b"\r", b"\n"):
                    if displayed_status or cell_len(prompt + text) >= columns:
                        clear_input()
                        displayed_status = ()
                        self.output.write(prompt + text)
                    self.output.write("\n")
                    return text + "\n"
                if value == b"\x03":
                    if not hasattr(self.frontend, "cancel_foreground") or not self.frontend.cancel_foreground():
                        text, cursor = "", 0
                        decoder.reset()
                elif value in (b"\x7f", b"\x08"):
                    if cursor:
                        text = text[:cursor - 1] + text[cursor:]
                        cursor -= 1
                elif value == b"\x04":
                    text = text[:cursor] + text[cursor + 1:]
                elif value == b"\x01":
                    cursor = 0
                elif value == b"\x05":
                    cursor = len(text)
                elif value == b"\x15":
                    text, cursor = text[cursor:], 0
                elif value == b"\x0b":
                    text = text[:cursor]
                elif value == b"\x17":
                    start = cursor
                    while start and text[start - 1].isspace():
                        start -= 1
                    while start and not text[start - 1].isspace():
                        start -= 1
                    text, cursor = text[:start] + text[cursor:], start
                elif value == b"\t":
                    matches = self.frontend.registry.complete(text[:cursor], self.frontend.session)
                    if matches:
                        base = completion_base(text[:cursor])
                        common = os.path.commonprefix(matches)
                        if len(matches) == 1:
                            replacement = base + (shlex.quote(matches[0]) if base else matches[0])
                        else:
                            clear_input()
                            self.output.write("  ".join(matches) + "\n")
                            show_status()
                            replacement = base + (shlex.quote(common) if base else common)
                        text, cursor = replacement + text[cursor:], len(replacement)
                elif value == b"\x1b":
                    sequence = b""
                    while len(sequence) < 12 and select.select([fd], [], [], 0.03)[0]:
                        sequence += os.read(fd, 1)
                        if len(sequence) >= 2 and (sequence[-1:].isalpha() or sequence.endswith(b"~")):
                            break
                    if sequence in (b"[A", b"[B"):
                        if len(self.frontend.history) != history_length:
                            history_index = history_length = len(self.frontend.history)
                        if history_index == len(self.frontend.history):
                            draft = text
                        history_index = max(0, min(len(self.frontend.history), history_index + (-1 if sequence == b"[A" else 1)))
                        text = self.frontend.history[history_index] if history_index < len(self.frontend.history) else draft
                        cursor = len(text)
                    elif sequence == b"[D":
                        cursor = max(0, cursor - 1)
                    elif sequence == b"[C":
                        cursor = min(len(text), cursor + 1)
                    elif sequence in (b"[H", b"OH", b"[1~", b"[7~"):
                        cursor = 0
                    elif sequence in (b"[F", b"OF", b"[4~", b"[8~"):
                        cursor = len(text)
                    elif sequence == b"[3~":
                        text = text[:cursor] + text[cursor + 1:]
                elif value >= b" " and value != b"\x7f":
                    decoded = decoder.decode(value)
                    text, cursor = text[:cursor] + decoded + text[cursor:], cursor + len(decoded)
                self._render_input(prompt, text, cursor, columns)
            return ""
        finally:
            try:
                if displayed_status:
                    clear_input()
                    self.output.flush()
            finally:
                # Cbreak only changes input settings, so restoration can be immediate.
                termios.tcsetattr(fd, termios.TCSANOW, saved)

    def run(self):
        """Read a TTY or pipe until EOF or host shutdown; UI never installs process signals."""
        if self.host.snapshot()["instance"] not in {"ready", "closing"}:
            return
        if self.has_operations and self.host.snapshot()["instance"] == "ready":
            self.host.attach_control(self._control_id, interrupt=self.frontend.cancel_foreground)
        self.detached = False
        self.host.output.install()
        self.host.output.terminal_attached = True
        if self.has_operations:
            self.frontend.release_startup()
        try:
            while self.host.snapshot()["instance"] in {"ready", "closing"}:
                prompt = "(closing: stop for status, q to leave) " if self.host.snapshot()["instance"] == "closing" else self.frontend.prompt
                self.prompt = prompt
                line = self._readline(prompt)
                if not line:
                    self.detached = True
                    return
                self.frontend.record_console_command(line.strip())
                try:
                    result = self.execute_line(line)
                except ControlError as error:
                    if error.code == "confirmation_required":
                        if self._readline("Confirm this command? [y/N] ").strip().lower() not in {"y", "yes"}:
                            continue
                        result = self.execute_line(line, confirmed=True)
                    else:
                        self.output.write(f"{error.code}: {error}\n")
                        continue
                if self.detached:
                    return
                self.display_result(result)
                self.output.flush()
        finally:
            self.flush_output()
            self.host.output.terminal_attached = False
            self.frontend.save_cmd_history()
            if self.has_operations:
                self.host.detach_control(self._control_id)
