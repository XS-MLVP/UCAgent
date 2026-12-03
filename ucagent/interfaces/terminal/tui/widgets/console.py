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
from textual.widgets import RichLog, Tab, Tabs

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

    def __init__(self, prompt: str = "(UnityChip) ", *, owner=None, event_views: bool = False, **kwargs) -> None:
        """Optionally show disjoint system and HTTP diagnostics for task pages."""
        super().__init__(**kwargs)
        self._owner = owner
        self.border_title = "Console"
        self._prompt = prompt
        self._extra_height: int = 0
        self._batch_queue = TextBuffer()
        self.views = ("system", "http") if event_views else ("console",)
        self.active_view = self.views[0]
        self._entries: list[ConsoleEntry] = []
        self._view_entries = {view: [] for view in self.views}
        self._view_entries[self.active_view] = self._entries

    @property
    def owner(self):
        """Use the page owning this console, or the standalone application."""
        return self._owner if self._owner is not None else self.app

    def compose(self) -> ComposeResult:
        """Mount independent logs and one shared command input."""
        if len(self.views) > 1:
            yield Tabs(*(Tab(label, id="view-" + view) for view, label in
                         (("system", "System logs"), ("http", "HTTP"))),
                       id="console-views", active="view-system")
        for view in self.views:
            log_id = "console-output" if view == self.views[0] else f"console-{view}-output"
            log_type = RichLog if view == "console" else ConsoleEventLog
            log = log_type(id=log_id, classes="console-output", max_lines=1000, auto_scroll=True,
                           wrap=True, markup=False, highlight=False)
            log.display = view == self.active_view
            yield log
        yield ConsoleInput(prompt=self._prompt, owner=self._owner)

    def _output_log(self, view: str | None = None) -> RichLog:
        """Resolve the selected or explicitly targeted category without switching tabs."""
        view = view or self.active_view
        if view not in self.views:
            raise ValueError(f"Unknown console view: {view}")
        return self.query_one("#console-output" if view == self.views[0] else f"#console-{view}-output")

    def _get_scrollable(self) -> Any:
        """Apply scrolling controls to the visible category only."""
        return self._output_log()

    def show_view(self, view: str) -> None:
        """Switch categories while retaining each log's position and follow mode."""
        log = self._output_log(view)
        if view == self.active_view:
            return
        self._flush_batch()
        self._output_log().display = False
        self.active_view = view
        log.display = True
        self._manual_scroll = not log.auto_scroll
        self._on_manual_scroll_changed(self._manual_scroll)
        self.query_one("#console-views", Tabs).active = "view-" + view

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        """Use the same category selection for mouse and keyboard tab navigation."""
        event.stop()
        self.show_view(event.tab.id.removeprefix("view-"))

    def _on_manual_scroll_changed(self, manual: bool) -> None:
        """Keep the selected log and command input in the same scrolling mode."""
        self.query_one(ConsoleInput).set_page_mode(manual)

    def on_mount(self) -> None:
        self.watch(self.owner, "console_height", self._apply_console_height)
        self._apply_console_height(self.owner.console_height)
        self._tick()
        self.set_interval(0.2, self._tick)

    def _tick(self) -> None:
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

    def export_state(self, *, view: str | None = None) -> ConsoleWidgetState:
        """Export one category without merging unrelated event streams."""
        self._flush_batch()
        return ConsoleWidgetState(
            entries=[ConsoleEntry(entry.kind, entry.payload) for entry in self._view_entries[view or self.active_view]],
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

    def append_output(self, text: str, *, sync_to_console: bool = True, view: str | None = None) -> None:
        """Append to one category, including a category that is currently hidden."""
        self._write_output(text_tail(text, 8192, lines=128), record=True,
                           sync_to_console=sync_to_console, view=view)

    def _write_output(
            self,
            text: str,
            *,
            record: bool,
            sync_to_console: bool,
            view: str | None = None,
    ) -> None:
        """Render output in its owning category and retain its replay state."""
        if not text:
            return
        text = text_tail(text, DISPLAY_CHARS, lines=1000)
        output_log = self._output_log(view)
        entries = self._view_entries[view or self.active_view]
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
            append_console_entry(self._view_entries[self.active_view], ConsoleEntry("command", cmd))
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

    def clear_output(self, *, sync_to_console: bool = True, view: str | None = None) -> None:
        """Clear only the selected display; runtime event archives are untouched."""
        view = view or self.active_view
        output_log = self._output_log(view)
        output_log.clear()
        self._view_entries[view].clear()
        self._batch_queue.clear()
        output_log.auto_scroll = True
        if view == self.active_view:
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
