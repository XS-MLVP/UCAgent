"""Console widget for UCAgent TUI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

from rich.box import SQUARE
from rich.panel import Panel
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Input, RichLog

from ucagent.interfaces.terminal.tui.widgets.console_input import ConsoleInput
from ucagent.interfaces.terminal.tui.mixins.auto_scroll import AutoScrollMixin
from ucagent.runtime.session import ConsoleEntry, append_console_entry
from ucagent.util.text_buffer import DISPLAY_CHARS, TextBuffer, text_tail


@dataclass
class ConsoleWidgetState:
    """Retain bounded replay entries across view lifetimes."""

    entries: list[ConsoleEntry]
    pending_text: str = ""


class ConsoleEventLog(RichLog):
    """Keep the original Console renderer and delegate wheel handling once."""

    def _on_mouse_scroll_up(self, event) -> None:
        """Enter the owning Console's page mode without a second native scroll."""
        event.stop()
        event.prevent_default()
        self.parent.on_mouse_scroll_up(event)

    def _on_mouse_scroll_down(self, event) -> None:
        """Use the owning Console's follow-mode handling when scrolling down."""
        event.stop()
        event.prevent_default()
        self.parent.on_mouse_scroll_down(event)


class ConsoleWidget(AutoScrollMixin, Vertical):
    """Console widget with output display and input area."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape", "exit_page_mode", "Exit page mode", show=False),
        Binding("pageup", "console_page_prev", "Console page prev", show=False),
        Binding("pagedown", "console_page_next", "Console page next", show=False),
        Binding("shift+right", "clear_console", "Clear console", show=False),
    ]

    def __init__(self, prompt: str = "(UnityChip) ", *, owner=None, event_output: bool = False, **kwargs) -> None:
        """Show one Console stream, with task-page wheel handling when requested."""
        super().__init__(**kwargs)
        self._owner = owner
        self.border_title = "Console"
        self._prompt = prompt
        self._extra_height: int = 0
        self._batch_queue = TextBuffer()
        self._event_output = event_output
        self._entries: list[ConsoleEntry] = []

    @property
    def owner(self):
        """Use the page owning this console, or the standalone application."""
        return self._owner if self._owner is not None else self.app

    def compose(self) -> ComposeResult:
        """Mount one output log and its command input without a category bar."""
        log_type = ConsoleEventLog if self._event_output else RichLog
        yield log_type(id="console-output", classes="console-output", max_lines=1000, auto_scroll=True,
                       wrap=True, markup=False, highlight=False)
        yield ConsoleInput(prompt=self._prompt, owner=self._owner)

    def _output_log(self) -> RichLog:
        """Return the single Console output renderer."""
        return self.query_one("#console-output", RichLog)

    def _get_scrollable(self) -> Any:
        """Apply scrolling controls to the Console output."""
        return self._output_log()

    def _on_manual_scroll_changed(self, manual: bool) -> None:
        """Keep the selected log and command input in the same scrolling mode."""
        self.query_one(ConsoleInput).set_page_mode(manual)

    def on_mount(self) -> None:
        """Start refreshing only while the Console's children remain attached."""
        self._input = self.query_one(ConsoleInput)
        self._refresh_children = (self._input.query_one(Input), self._output_log())
        self.watch(self.owner, "console_height", self._apply_console_height)
        self._apply_console_height(self.owner.console_height)
        self._tick()
        self._refresh_timer = self.set_interval(0.2, self._tick)

    def on_unmount(self) -> None:
        """Stop polling before releasing the Console page."""
        self._refresh_timer.stop()

    def _tick(self) -> None:
        """Avoid rendering during child teardown, before the parent's unmount event."""
        if not self.display or not all(child.is_attached and child.display for child in self._refresh_children):
            return
        self._flush_batch()
        self._auto_update()

    def _auto_update(self) -> None:
        flush = getattr(self.owner, "flush_console_output", None)
        if flush is not None:
            flush()
        self.refresh_prompt()

    def _apply_console_height(self, value: int) -> None:
        if not self.is_mounted:
            return
        self.styles.height = value + self._extra_height

    def set_extra_height(self, extra_lines: int) -> None:
        self._extra_height = max(0, extra_lines)
        if not self.is_mounted:
            return
        self.styles.height = self.owner.console_height + self._extra_height

    def queue_output(self, text: str) -> None:
        if not text:
            return
        self._batch_queue.append(text)

    def export_state(self) -> ConsoleWidgetState:
        """Export replay and pending text without rendering into potentially unmounted children."""
        return ConsoleWidgetState(
            entries=[ConsoleEntry(entry.kind, entry.payload) for entry in self._entries],
            pending_text=self._batch_queue.snapshot(),
        )

    def restore_state(self, state: ConsoleWidgetState | None) -> None:
        self.clear_output(sync_to_console=False)
        if state is None:
            return

        entries = []
        for entry in state.entries:
            append_console_entry(entries, entry)
        self._batch_queue.append(state.pending_text)
        for entry in entries:
            if entry.kind == "command":
                self._write_command(entry.payload, record=True, sync_to_console=False)
            elif entry.kind == "output":
                self._write_output(entry.payload, record=True, sync_to_console=False)

    def _flush_batch(self) -> None:
        """Process a bounded output slice without starving input and stage timers."""
        text = self._batch_queue.read(8192, max_lines=128)
        if text:
            self.append_output(text)

    def append_output(self, text: str, *, sync_to_console: bool = True) -> None:
        """Append a bounded slice to the Console output."""
        self._write_output(text_tail(text, 8192, lines=128), record=True,
                           sync_to_console=sync_to_console)

    def _write_output(
            self,
            text: str,
            *,
            record: bool,
            sync_to_console: bool,
    ) -> None:
        """Render Console output and retain its bounded replay state."""
        if not text:
            return
        text = text_tail(text, DISPLAY_CHARS, lines=1000)
        output_log = self._output_log()
        entries = self._entries
        if record:
            append_console_entry(entries, ConsoleEntry("output", text))
        if sync_to_console:
            console = getattr(self.owner, "frontend", None)
            if console is not None and hasattr(console, "record_console_output"):
                console.record_console_output(text)

        processed = text.replace("\t", "    ")
        processed = processed.replace("\r\n", "\n").replace("\r", "\n")

        lines = processed.split("\n")
        for i, line in enumerate(lines):
            if i == len(lines) - 1 and not line:
                continue
            output_log.write(Text.from_ansi(line))

    def echo_command(self, cmd: str, *, sync_to_console: bool = True) -> None:
        self._write_command(cmd, record=True, sync_to_console=sync_to_console)

    def _write_command(
            self,
            cmd: str,
            *,
            record: bool,
            sync_to_console: bool,
    ) -> None:
        cmd = text_tail(cmd, 4096)
        if record:
            append_console_entry(self._entries, ConsoleEntry("command", cmd))
        if sync_to_console:
            console = getattr(self.owner, "frontend", None)
            if console is not None and hasattr(console, "record_console_command"):
                console.record_console_command(cmd)
        output_log = self._output_log()
        t = Text(f"> {cmd}", style="bold")
        output_log.write(
            Panel(
                t,
                box=SQUARE,
                border_style="dim",
                padding=(0, 1),
                expand=True,
            )
        )

    def clear_output(self, *, sync_to_console: bool = True) -> None:
        """Clear this display without deleting runtime buffers or log files."""
        output_log = self._output_log()
        output_log.clear()
        self._entries.clear()
        self._batch_queue.clear()
        output_log.auto_scroll = True
        self._exit_manual_scroll()
        if sync_to_console:
            console = getattr(self.owner, "frontend", None)
            if console is not None and hasattr(console, "clear_console_state"):
                console.clear_console_state()

    def action_clear_console(self) -> None:
        self.clear_output()

    def page_scroll(self, delta: int, auto_enter: bool = False) -> bool:
        if not self._manual_scroll:
            if not auto_enter:
                return False
            self._enter_manual_scroll()

        output_log = self._output_log()
        output_log.scroll_relative(y=delta, animate=False)

        if delta > 0:
            self._check_and_restore_auto_scroll()

        return True

    def action_console_page_prev(self) -> None:
        delta = -self.owner.console_height
        self.page_scroll(delta, auto_enter=True)

    def action_console_page_next(self) -> None:
        delta = self.owner.console_height
        self.page_scroll(delta, auto_enter=True)

    def action_exit_page_mode(self) -> None:
        self._exit_manual_scroll()

    def output_line_count(self) -> int:
        output_log = self._output_log()
        return len(output_log.lines)

    def set_busy(self, busy: bool) -> None:
        self.query_one(ConsoleInput).set_busy(busy)

    def refresh_prompt(self) -> None:
        self.query_one(ConsoleInput).refresh_prompt()
