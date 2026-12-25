"""Messages panel widget for UCAgent TUI."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from typing import Any, ClassVar

from rich.cells import cell_len, chop_cells
from rich.segment import Segment
from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.cache import LRUCache
from textual.geometry import Size
from textual.scroll_view import ScrollView
from textual.strip import Strip

from ucagent.interfaces.terminal.tui.mixins.auto_scroll import AutoScrollMixin
from ucagent.util.text_buffer import DISPLAY_CHARS, LINE_CHARS, TextBuffer, text_tail


@dataclass
class MessagesPanelState:
    """Serializable-in-memory state for rebuilding the messages panel."""

    render_history: list[Text]
    current_line_buffer: str = ""
    pending_text: str = ""


class MessagesPanel(AutoScrollMixin, ScrollView, can_focus=True):
    """Scrollable panel for displaying agent messages with inline append support."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape", "cancel_scroll", "Cancel scroll", show=False),
        Binding("up", "scroll_messages_up", "Scroll messages up", show=False),
        Binding("down", "scroll_messages_down", "Scroll messages down", show=False),
    ]

    auto_scroll: bool = True  # Required by AutoScrollMixin
    max_messages: int = 1000
    max_batch_chars_per_flush = 8192
    max_batch_lines_per_flush = 128
    max_history_chars = DISPLAY_CHARS
    max_line_chars = LINE_CHARS

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.border_title = "Message"

        # Rendering state
        self._lines: list[Strip] = []  # Finalized rendered lines
        self._line_cache: LRUCache = LRUCache(1024)
        self._render_history: deque[Text] = deque()
        # Track how many Strip lines each history entry produces (for pruning)
        self._lines_per_entry: deque[int] = deque()

        # Batch queue (thread-safe)
        self._batch_queue = TextBuffer()
        self._history_chars = 0

        # Inline append state
        self._current_line_buffer: str = ""  # Raw string accumulator
        self._pending_strips: list[Strip] = []  # Strips for current incomplete line

        # Layout state
        self._last_wrap_width: int = 0
        self._widest_line_width: int = 0
        self._start_line: int = 0  # For cache key stability

        # Deferred rendering
        self._size_known: bool = False

    def render_line(self, y: int) -> Strip:
        scroll_x, scroll_y = self.scroll_offset
        content_y = scroll_y + y

        total_finalized = len(self._lines)
        total_pending = len(self._pending_strips)
        total_lines = total_finalized + total_pending

        if content_y >= total_lines:
            width = self.scrollable_content_region.width
            return Strip.blank(width, self.rich_style)

        width = self.scrollable_content_region.width

        if content_y >= total_finalized:
            pending_index = content_y - total_finalized
            line = self._pending_strips[pending_index]
            return line.crop_extend(
                scroll_x, scroll_x + width, self.rich_style
            ).apply_style(self.rich_style)

        cache_key = (
            content_y + self._start_line,
            scroll_x,
            width,
            self._widest_line_width,
        )
        if cache_key in self._line_cache:
            return self._line_cache[cache_key].apply_style(self.rich_style)

        line = self._lines[content_y]
        cropped = line.crop_extend(scroll_x, scroll_x + width, self.rich_style)
        self._line_cache[cache_key] = cropped
        return cropped.apply_style(self.rich_style)

    def _render_text_to_strips(self, text: Text) -> list[Strip]:
        """Convert Rich Text to Strip objects."""
        if not self.app or not self.app.console:
            return [Strip.blank(1)]

        width = max(1, self.scrollable_content_region.width or 80)
        render_options = self.app.console.options.update(
            overflow="ignore",
            no_wrap=True,
            width=width,
        )

        segments = self.app.console.render(text, render_options)
        lines = list(Segment.split_lines(segments))
        strips = Strip.from_lines(lines)

        return strips if strips else [Strip.blank(width)]

    def _get_scrollable(self) -> Any:
        return self

    def _on_manual_scroll_changed(self, manual: bool) -> None:
        self._update_title()

    def on_mount(self) -> None:
        """Initialize periodic batch flushing."""
        self.set_interval(0.1, self._flush_batch)
        self._size_known = True

    def on_resize(self, event: events.Resize) -> None:
        """Handle resize and reflow."""
        new_width = max(1, self.scrollable_content_region.width or 80)
        if new_width == self._last_wrap_width:
            return
        self._last_wrap_width = new_width

        self._size_known = True

        self._reflow_history()

    def append_message(self, msg: str) -> None:
        """Thread-safe message append."""
        if not msg:
            return
        self._batch_queue.append(msg)

    def remove_message(self, msg: str) -> None:
        """Remove one rendered message while retaining the rest of the transcript."""
        self._flush_batch()
        target = msg.rstrip("\n")
        state = self.export_state()
        for index, text in enumerate(state.render_history):
            if text.plain != target:
                continue
            self.restore_state(MessagesPanelState(
                render_history=state.render_history[:index] + state.render_history[index + 1:],
                current_line_buffer=state.current_line_buffer,
                pending_text=state.pending_text,
            ))
            return

    def export_state(self) -> MessagesPanelState:
        """Flush one bounded slice and preserve unread text for reattachment."""
        self._flush_batch()
        return MessagesPanelState(
            render_history=[text.copy() for text in self._render_history],
            current_line_buffer=self._current_line_buffer,
            pending_text=self._batch_queue.snapshot(),
        )

    def restore_state(self, state: MessagesPanelState | None) -> None:
        """Restore panel state captured from a previous TUI instance."""
        self.clear()
        if state is None:
            return

        self._render_history.extend(text.copy() for text in state.render_history)
        self._history_chars = sum(len(text) for text in self._render_history)
        self._update_title()
        self._current_line_buffer = state.current_line_buffer
        self._batch_queue.append(state.pending_text)
        self._reflow_history()

        total_lines = len(self._lines) + len(self._pending_strips)
        self.virtual_size = Size(self._widest_line_width, total_lines)

        if self.auto_scroll:
            self.scroll_end(animate=False)

        self.refresh()

    def _flush_batch(self) -> None:
        """Render one bounded slice; producer bursts must leave room for UI timers."""
        if not self._size_known:
            return
        payload = self._batch_queue.read(self.max_batch_chars_per_flush,
                                         max_lines=self.max_batch_lines_per_flush)
        if payload:
            self._process_payload(payload)

    def _process_payload(self, payload: str) -> None:
        """Process payload with inline append logic.

        Adapted from verify_ui.py:288-301 algorithm:
        - Split by newline
        - First segment appends to current buffer
        - Subsequent segments finalize current line and start new
        """
        segments = payload.split("\n")
        for i, segment in enumerate(segments):
            if i == 0:
                # First segment: append to current incomplete line
                self._current_line_buffer = text_tail(
                    self._current_line_buffer + segment, self.max_line_chars)
            else:
                # Newline encountered: finalize current line, start new
                self._finalize_current_line()
                self._current_line_buffer = text_tail(segment, self.max_line_chars)

        # Re-render the current incomplete line
        self._update_pending_line()

        # Update virtual size
        total_lines = len(self._lines) + len(self._pending_strips)
        self.virtual_size = Size(self._widest_line_width, total_lines)

        if self.auto_scroll:
            self.scroll_end(animate=False)

        self.refresh()

    def _finalize_current_line(self) -> None:
        """Finalize one bounded line and evict text before its rendering objects grow."""
        if not self._current_line_buffer:
            self._render_history.append(Text(""))
            width = max(1, self.scrollable_content_region.width or 80)
            self._lines.append(Strip.blank(width))
            self._lines_per_entry.append(1)
        else:
            text = self._message_text(self._current_line_buffer)
            self._render_history.append(text.copy())

            wrap_width = max(1, self.scrollable_content_region.width or 80)
            wrapped = self._soft_wrap_text(text, wrap_width)

            line_count = 0
            for wrapped_text in wrapped:
                strips = self._render_text_to_strips(wrapped_text)
                self._lines.extend(strips)
                line_count += len(strips)
                for strip in strips:
                    self._widest_line_width = max(
                        self._widest_line_width, strip.cell_length
                    )
            self._lines_per_entry.append(line_count)

        self._history_chars += len(self._render_history[-1])
        while (len(self._render_history) > self.max_messages
               or self._history_chars > self.max_history_chars):
            self._history_chars -= len(self._render_history.popleft())
            evicted = self._lines_per_entry.popleft()
            del self._lines[:evicted]
            self._start_line += evicted
            self._line_cache.clear()
        self._update_title()

        self._current_line_buffer = ""
        self._pending_strips = []

    def _update_pending_line(self) -> None:
        if not self._current_line_buffer:
            self._pending_strips = []
            return

        text = self._message_text(self._current_line_buffer)
        wrap_width = max(1, self.scrollable_content_region.width or 80)
        wrapped = self._soft_wrap_text(text, wrap_width)

        self._pending_strips = []
        for wrapped_text in wrapped:
            strips = self._render_text_to_strips(wrapped_text)
            self._pending_strips.extend(strips)

    @staticmethod
    def _message_text(line: str) -> Text:
        """Compact model banners and distinguish the Global, Super and Sub visually."""
        text = Text.from_ansi(line)
        header = re.fullmatch(r"=+\s*(AI|Human|Tool|System) Message(?: · (.+?))?\s*=+", text.plain)
        if header:
            kind, sender = header.groups()
            text = Text(f"[{sender or 'Agent'}] {kind}")
        for match in re.finditer(r"(?:Global|Super:[^\] |]+|Sub:[^\] |]+)", text.plain):
            name = match.group()
            color = "cyan" if name == "Global" else "magenta" if name.startswith("Super:") else "green"
            text.stylize(f"bold {color}", match.start(), match.end())
        if text.plain.startswith(("[Check]", "[Complete]")):
            colors = {"PASS": "bold green", "FAIL": "bold red", "PROGRESS": "bold cyan"}
            for match in re.finditer(r"\b(PASS|FAIL|PROGRESS)\b", text.plain):
                text.stylize(colors[match.group()], match.start(), match.end())
        return text

    def _update_title(self) -> None:
        """Keep the panel title stable across scrolling, eviction and reattachment."""
        self.border_title = "Message"

    def _enter_manual_scroll_with_focus(self) -> None:
        if not self._manual_scroll:
            self._enter_manual_scroll()

    def _exit_manual_scroll(self) -> None:
        if self._manual_scroll:
            self._manual_scroll = False
            self.auto_scroll = True
            self.scroll_end()
            self._on_manual_scroll_changed(False)

    def move_focus(self, delta: int) -> None:
        total = len(self._lines) + len(self._pending_strips)
        if total == 0:
            return

        if not self._manual_scroll:
            self._enter_manual_scroll_with_focus()

        self.scroll_relative(y=delta, animate=True)

        if delta > 0:
            self._check_and_restore_auto_scroll()

    def action_scroll_messages_up(self) -> None:
        self.move_focus(-1)

    def action_scroll_messages_down(self) -> None:
        self.move_focus(1)

    def action_cancel_scroll(self) -> None:
        self._exit_manual_scroll()

    def on_mouse_scroll_up(self, event) -> None:
        self._enter_manual_scroll_with_focus()
        self._update_title()
        self.scroll_up()

    def on_mouse_scroll_down(self, event) -> None:
        self._enter_manual_scroll_with_focus()
        self._update_title()
        self.scroll_down()
        self._check_and_restore_auto_scroll()

    def _reflow_history(self) -> None:
        """Rewrap the bounded display history and unfinished line after a resize."""

        was_manual = self._manual_scroll
        self._lines.clear()
        self._lines_per_entry.clear()
        self._line_cache.clear()
        self._widest_line_width = 0

        wrap_width = max(1, self.scrollable_content_region.width or 80)
        for text in self._render_history:
            wrapped = self._soft_wrap_text(text, wrap_width)
            line_count = 0
            for wrapped_text in wrapped:
                strips = self._render_text_to_strips(wrapped_text)
                self._lines.extend(strips)
                line_count += len(strips)
                for strip in strips:
                    self._widest_line_width = max(
                        self._widest_line_width, strip.cell_length
                    )
            self._lines_per_entry.append(line_count)

        self._update_pending_line()
        total_lines = len(self._lines) + len(self._pending_strips)
        self.virtual_size = Size(self._widest_line_width, total_lines)

        if not was_manual:
            self.scroll_end(animate=False)

        self.refresh()

    def clear(self) -> None:
        """Clear rendered and queued display text without touching runtime evidence."""
        self._batch_queue.clear()
        self._history_chars = 0
        self._update_title()
        self._lines.clear()
        self._line_cache.clear()
        self._lines_per_entry.clear()
        self._current_line_buffer = ""
        self._pending_strips = []
        self._start_line = 0
        self._widest_line_width = 0
        self._render_history.clear()
        self.virtual_size = Size(0, 0)
        self.refresh()

    @staticmethod
    def _soft_wrap_text(text: Text, width: int) -> list[Text]:
        if width <= 1:
            return [text]

        wrapped: list[Text] = []
        for source_line in text.split(allow_blank=True):
            plain = source_line.plain
            if not plain or cell_len(plain) <= width:
                wrapped.append(source_line)
                continue

            chunks = chop_cells(plain, width)
            if len(chunks) <= 1:
                wrapped.append(source_line)
                continue

            offsets: list[int] = []
            pos = 0
            for chunk in chunks[:-1]:
                pos += len(chunk)
                offsets.append(pos)

            wrapped.extend(source_line.divide(offsets))
        return wrapped
