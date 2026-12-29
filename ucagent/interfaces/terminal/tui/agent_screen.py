"""Super/Sub pages using the established verification TUI widgets and stylesheet."""
from __future__ import annotations

import asyncio
import time
from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.reactive import reactive
from textual.screen import Screen
from textual.widgets import Static, Tree, HelpPanel, Button, Input, Footer
from ucagent.interfaces.terminal.tui.widgets.recovery import RecoveryPanel, RecoveryDialog, status_label

from ucagent.interfaces.terminal.presentation import format_mission, format_status, format_data
from ucagent.interfaces.terminal.tui.agent_view import SubAgentView, SuperAgentView
from ucagent.interfaces.terminal.tui.screens.theme_picker import ThemePickerScreen
from ucagent.interfaces.terminal.tui.widgets.task_panel import (
    TaskPanel,
)
from ucagent.interfaces.terminal.tui.widgets.messages_panel import (
    MessagesPanel,
)
from ucagent.interfaces.terminal.tui.widgets.console import (
    ConsoleWidget,
)
from ucagent.interfaces.terminal.tui.widgets.console_input import (
    ConsoleInput,
)
from ucagent.interfaces.terminal.tui.widgets.status_bar import (
    StatusBar,
)
from ucagent.interfaces.terminal.tui.widgets.splitter import (
    VerticalSplitter,
    HorizontalSplitter,
)
from ucagent.interfaces.terminal.tui.widgets.splitter import _clamp_split_value


class AgentTaskPanel(TaskPanel):
    """Render the familiar Mission sections from detached session data."""

    def compose(self):
        yield Static(id="agent-title", classes="section-title", markup=False)
        yield Static(id="mission-title", classes="section-title", markup=False)
        yield Static(id="task-list", markup=False)
        yield Static(id="task-detail", markup=False)
        yield Static(id="subs-notice", markup=False)
        yield Tree("Sub agents", id="sub-tree")
        yield Static("Changed Files", classes="section-title")
        yield Static(id="changed-files", markup=False)
        yield Static("Tools Call", classes="section-title")
        yield Static(id="tool-status", markup=False)
        yield Static("Status", classes="section-title")
        yield Static(id="status-summary", markup=False)

    def on_mount(self, event):
        event.prevent_default()
        self.watch(self.screen, "task_width", self._apply_task_width)
        self._apply_task_width(self.screen.task_width)
        self.child_rows = None
        self._clock_label = self.query_one("#task-list", Static)
        self._clock_snapshot = {}
        self._clock_received = time.monotonic()
        self._clock_timer = None
        self.call_after_refresh(self.start_clock)

    def start_clock(self):
        """Start ticking after the composed mission widgets have mounted."""
        self._clock_timer = self.set_interval(1.0, self.update_clock)

    def on_unmount(self):
        """Stop the clock with the panel so no tick targets a detached widget tree."""
        if self._clock_timer is not None:
            self._clock_timer.stop()

    def update_clock(self):
        """Advance a connected stage clock without waiting for remote file or event queries."""
        snapshot = self._clock_snapshot
        mission = snapshot.get("mission")
        if mission and self._clock_label.is_attached:
            live = snapshot.get("connected") and snapshot.get("status") in {"running", "validating", "cancelling"}
            delta = max(0, time.monotonic() - self._clock_received) if live else 0
            self._clock_label.update(Text.from_ansi("\n".join(format_mission(
                mission, use_skills=snapshot.get("use_skills", False), elapsed_delta=delta))))

    def update_snapshot(self, snapshot):
        """Keep stage colors, file timestamps, tool counts and task identity visible."""
        self._clock_snapshot = snapshot
        self._clock_received = time.monotonic()
        sub = snapshot.get("agent_role") == "sub"
        mission = snapshot.get("mission")
        if mission:
            self.query_one("#mission-title", Static).update(mission["mission_name"])
            stages = Text.from_ansi("\n".join(format_mission(mission, use_skills=snapshot.get("use_skills", False))))
        else:
            self.query_one("#mission-title", Static).update(snapshot.get("workflow", ""))
            stages = Text()
            for i, stage in enumerate(snapshot.get("stages", [])):
                completed = stage.get("is_completed", stage.get("completed", False))
                skipped = stage.get("is_skipped", False)
                current = i == snapshot.get("stage_index", 0)
                label = stage.get("title", stage.get("name", ""))
                stages.append(f"{i:2d} {label}" + (" (skipped)" if skipped else "") + "\n",
                              style="yellow" if skipped else "green" if completed else "red" if current else "")
        self.query_one("#task-list", Static).update(stages)
        detail = []
        for field, label in (("summary", "Result"), ("error", "Error")):
            if snapshot.get(field) and not (sub and field == "summary"):
                detail.extend(["", label, str(snapshot[field])])
        if snapshot.get("artifacts"): detail.extend(["", "Artifacts", *snapshot["artifacts"].keys()])
        self.query_one("#task-detail", Static).update("\n".join(detail))
        tree = self.query_one("#sub-tree", Tree)
        tree.display = not sub
        notice = self.query_one("#subs-notice", Static)
        notice.display = not sub and bool(snapshot.get("subs_error"))
        notice.update(snapshot.get("subs_error", ""))
        rows = [((x.get("client_id"), x["sub_id"]), x.get("display_name", x["sub_id"])
                 + (" · previous run" if x.get("client_id") not in {None, snapshot.get("client_id")} else "")
                 + (f" · {len(x['warnings'])} warning(s)" if x.get("warnings") else ""), status_label(x.get("status", "unknown")))
                for x in snapshot.get("children", [])]
        if not sub:
            if snapshot.get("subs_has_previous"):
                rows.extend([("first", "First Sub page", ""), ("previous", "Previous Sub page", "")])
            if snapshot.get("subs_has_more"):
                rows.append(("next", "Next Sub page", ""))
        if rows != self.child_rows:
            selected = tree.cursor_node.data if tree.cursor_node else None
            tree.clear()
            for key, name, state in rows:
                node = tree.root.add_leaf(Text(f"{state} · {name}" if state else name), data=key)
                if selected == key: tree.move_cursor(node)
            # Preserve the root state across refreshes, including child removal/reappearance.
            if self.child_rows is None: tree.root.expand()
            self.child_rows = rows
        from ucagent.util.functions import fmt_time_stamp, fmt_time_deta
        changed = Text()
        for row in snapshot.get("changed_files", [])[:5]:
            age = row.get("age_seconds")
            if age is None and row.get("mtime"):
                observed_at = snapshot.get("captured_at", time.time()) if snapshot.get("final") else time.time()
                age = max(0, observed_at - row["mtime"])
            when = fmt_time_stamp(row["mtime"]) if row.get("mtime") else ""
            if age is not None and age < 180: when += f" ({fmt_time_deta(age)})"
            path = row["path"] + (" (deleted)" if row.get("deleted") else "")
            changed.append(f"{when}: {path}\n" if when else path + "\n",
                           style="green" if age is not None and age < 180 else "")
        self.query_one("#changed-files", Static).update(changed)
        tools = Text()
        for tool in snapshot.get("tools", []):
            tools.append(f"{tool['name']}({tool['call_count']}) ", style="yellow" if tool["is_hot"] else "")
        self.query_one("#tool-status", Static).update(tools)
        state = f"{status_label(snapshot.get('status', 'unknown'))} | {snapshot.get('task_id', '')}"
        if snapshot.get("process_status"):
            state += f" | Process: {snapshot['process_status']}"
        if snapshot.get("evidence_status"):
            state += f" | Evidence: {snapshot['evidence_status']}"
        if snapshot.get("readonly"): state += " | read-only"
        if snapshot.get("connected") is False and not snapshot.get("final"): state += " | disconnected"
        if snapshot.get("partial"): state += " | last saved state; final snapshot unavailable"
        elif snapshot.get("final"): state += " | saved final state"
        if snapshot.get("statistics"): state += "\n" + format_status(snapshot["statistics"])
        self.query_one("#status-summary", Static).update(Text(state))


class AgentStatusBar(StatusBar):
    """Use the original bottom bar without reaching into another Agent's objects."""

    def on_mount(self, event):
        event.prevent_default()
        self.query_one("#status-hint", Static).update("F1 shortcuts")

    def update_snapshot(self, snapshot):
        stats = snapshot.get("statistics", {})
        parts = [f"{label}: {self._format_value(stats.get(key, '—'))}" for label, key in
                 (("Run Time", "Run Time"), ("Model", "LLM"), ("Speed", "Token Speed"), ("Idle", "Idle"))]
        parts.extend([f"Backend: {snapshot.get('backend', '—')}",
                      f"Stream: {stats.get('Stream', '—')}",
                      f"Mode: {stats.get('Interaction Mode', '—')}"])
        if snapshot.get("agent_role") == "sub": parts.insert(0, f"Sub: {status_label(snapshot.get('status', 'unknown'))}")
        self._raw_text = " | ".join(parts)
        self.query_one("#status-left", Static).update(Text(self._truncate_left(self._raw_text)))


class AgentScreen(Screen):
    """A persistent execution page with the same layout and controls as VerifyApp."""

    CSS_PATH = "styles/default.tcss"
    CSS = """
    #sub-tree { height: auto; max-height: 12; }
    #task-detail, #subs-notice { height: auto; }
    """
    # Recovery controls must not take the initial command input focus.
    AUTO_FOCUS = "#console-input"

    BINDINGS = [Binding("escape", "back", "Back", priority=True, key_display="ESC",
                        tooltip="Return to the previous screen"),
                Binding("ctrl+c", "interrupt", "Cancel foreground operation", priority=True),
                Binding("ctrl+q", "leave", "Back / Close TUI", priority=True),
                Binding("f1", "toggle_help", "Help"),
                Binding("ctrl+t", "choose_theme", "Theme")]
    BINDINGS += [Binding(key, "split_" + direction, show=False, priority=True)
                 for key, direction in (("ctrl+left", "left"), ("ctrl+right", "right"),
                     ("ctrl+up", "up"), ("ctrl+down", "down"), ("ctrl+h", "left"),
                     ("ctrl+l", "right"), ("ctrl+k", "up"), ("ctrl+j", "down"))]
    task_width = reactive(84)
    console_height = reactive(13)

    def __init__(self, view, *, title=None, root=False):
        super().__init__()
        self.is_task_root = root
        self.view = view
        self.title_text = title or (getattr(view, "sub_id", None) or view.task_id)
        self.cursors = {"message": None, "console": None}
        self.stream_id = None
        self._restored_identity = None
        self.result_displayed = None
        self.history = view.terminal.history if getattr(view, "terminal", None) else []
        self.history_index = len(self.history)
        self.refreshing = False
        self._snapshot_lock = asyncio.Lock()
        self.events_refreshing = False
        self.history_loaded_stream = None
        self.unavailable = {}
        self._suppress_unavailable_message = False
        self.snapshot_data = {}
        self.key_handler = self

    def compose(self):
        yield Button("Close TUI" if self.is_task_root else "← Back", id="agent-back")
        with Vertical(id="app-container"):
            with Horizontal(id="main-container"):
                yield AgentTaskPanel(id="task-panel")
                yield VerticalSplitter("task_width", owner=self, id="split-task", classes="splitter vertical")
                with Vertical(id="right-container"):
                    yield RecoveryPanel(id="recovery-panel")
                    yield MessagesPanel(id="messages-panel")
            yield HorizontalSplitter("console_height", invert=True, owner=self,
                                     id="split-console", classes="splitter horizontal")
            with Vertical(id="console-container"):
                yield ConsoleWidget(id="console", prompt="(UnityChip) ", owner=self, event_output=True)
                yield AgentStatusBar(id="status-bar")
        yield Footer(id="agent-footer", show_command_palette=False)

    def on_mount(self):
        self.messages_panel = self.query_one(MessagesPanel)
        self.console_panel = self.query_one(ConsoleWidget)
        self.title_panel = self.query_one("#agent-title", Static)
        self.task_panel = self.query_one(AgentTaskPanel)
        self.input_panel = self.query_one(ConsoleInput)
        self.status_bar = self.query_one(AgentStatusBar)
        self.task_width = min(self.task_width, max(26, self.app.size.width - 60))
        self.console_height = self.app.size.height // 2
        self.title_panel.update(Text(self.title_text))
        self.input_panel.focus_input()
        cached = self.view.last_snapshot
        if cached:
            self.apply_snapshot(cached)
        self.view_timer = self.set_interval(.25, self.refresh_events)
        self.snapshot_timer = self.set_interval(1.0, self.start_refresh)
        self.call_after_refresh(self.start_refresh)

    def on_screen_suspend(self):
        """Pause inactive page timers; in-flight results remain guarded by page identity."""
        if self.is_mounted:
            self.view_timer.pause()
            self.snapshot_timer.pause()

    def on_screen_resume(self):
        """Refresh a reopened page immediately while retaining its draft, scroll and content."""
        if self.is_mounted:
            self.view_timer.resume()
            self.snapshot_timer.resume()
            self.call_after_refresh(self.start_refresh)

    def save_ui_state(self):
        """Detach execution-scoped drafts and view state before releasing widgets."""
        if not self.stream_id or not self.is_mounted:
            return
        tree = self.query_one("#sub-tree", Tree)
        self.app.page_states.save(self.stream_id, {
            "draft": self.query_one("#console-input", Input).value,
            "messages": self.messages_panel.export_state(), "console": self.console_panel.export_state(),
            "messages_auto_scroll": self.messages_panel.auto_scroll,
            "cursors": self.cursors, "history": self.history, "result_displayed": self.result_displayed,
            "task_width": self.task_width, "console_height": self.console_height,
            "expanded": tree.root.is_expanded, "selected": tree.cursor_node.data if tree.cursor_node else None,
            "scroll": [(name, self.query_one(name).scroll_x, self.query_one(name).scroll_y)
                       for name in ("#task-panel", "#messages-panel", "#console-output")],
            "sub_cursor": getattr(self.view, "sub_cursor", ""),
            "sub_before": getattr(self.view, "sub_before", "")})

    def restore_ui_state(self):
        """Restore a bounded page from session storage without replaying already displayed events."""
        if self._restored_identity == self.stream_id:
            return
        self._restored_identity = self.stream_id
        state = self.app.page_states.load(self.stream_id)
        if state is None:
            return
        self.query_one("#console-input", Input).value = state["draft"]
        if not getattr(self.view, "terminal", None):
            self.history = state["history"]
        self.history_index = len(self.history)
        self.cursors = state["cursors"]
        self.result_displayed = state["result_displayed"]
        self.messages_panel.restore_state(state["messages"])
        self.messages_panel.auto_scroll = state["messages_auto_scroll"]
        self.messages_panel._manual_scroll = not state["messages_auto_scroll"]
        self.messages_panel._on_manual_scroll_changed(not state["messages_auto_scroll"])
        self.console_panel.restore_state(state["console"])
        self.task_width, self.console_height = state["task_width"], state["console_height"]
        if isinstance(self.view, SuperAgentView):
            self.view.sub_cursor, self.view.sub_before = state["sub_cursor"], state["sub_before"]
        tree = self.query_one("#sub-tree", Tree)
        tree.root.expand() if state["expanded"] else tree.root.collapse()
        self._restore_selection = state["selected"]
        for name, x, y in state["scroll"]:
            widget = self.query_one(name)
            if name == "#messages-panel" and state["messages_auto_scroll"]:
                self.call_after_refresh(widget.scroll_end, animate=False)
            else:
                self.call_after_refresh(widget.scroll_to, x=x, y=y, animate=False)

    def start_refresh(self):
        """Keep periodic status I/O out of the Screen message pump."""
        self.run_worker(self.refresh_view(poll=True), group="view-refresh")

    def start_event_refresh(self):
        """Continue a backlog after painting, without awaiting I/O inside a Screen callback."""
        self.run_worker(self.refresh_events(), group="event-refresh")

    def apply_snapshot(self, snapshot):
        """Paint available facts immediately, resetting cursors only for a different execution."""
        stream_id = snapshot.get("stream_id")
        if self.stream_id is not None and self.stream_id != stream_id:
            self.save_ui_state()
            self.query_one("#console-input", Input).value = ""
            self.history = []
            self.cursors = dict.fromkeys(self.cursors)
            self.messages_panel.clear()
            self.result_displayed = None
            self.history_loaded_stream = None
            self.unavailable = {}
            self.console_panel.clear_output(sync_to_console=False)
            # The concurrent event read may already have finished for the previous run.
            self.call_after_refresh(self.start_event_refresh)
        if snapshot.get("connected") and not self.snapshot_data.get("connected"):
            self.history_loaded_stream = None
            if self.unavailable.get("message"):
                self.messages_panel.remove_message(self.unavailable["message"])
            # The first event read may have been issued while the task was
            # still preparing.  Drop both unavailable markers so the next
            # read is allowed to query the live channels again.  The console
            # diagnostic remains painted in its panel and is preserved below.
            self.unavailable = {}
            self._suppress_unavailable_message = True
        self.stream_id = stream_id
        self.snapshot_data = snapshot
        role = snapshot.get("agent_role", "super").capitalize()
        self.title_text = snapshot.get("display_name") or self.title_text
        suffix = (f" · {self.view.task_id} · Attempt {snapshot.get('sub_attempt') or 1}" if role == "Sub" else "")
        self.title_panel.update(Text(f"{role} · {self.title_text}{suffix}"))
        self.task_panel.update_snapshot(snapshot)
        self.query_one(RecoveryPanel).update_snapshot(snapshot)
        self.status_bar.update_snapshot(snapshot)
        self.input_panel.prompt = "(To Super) " if role == "Sub" else "(Guidance · /chat) "
        if snapshot.get("readonly"):
            self.input_panel.prompt = "(Read-only, q exits) " if self.is_task_root else "(Read-only, Esc back) "
        self.input_panel.refresh_prompt()
        running = [r["command"] for r in snapshot.get("operations", [])
                   if r["state"] not in {"succeeded", "failed", "cancelled"}] if role != "Sub" else []
        self.input_panel.set_busy(bool(running) and not snapshot.get("readonly"))
        self.input_panel.update_running_commands(running)
        self.restore_ui_state()
        selected = getattr(self, "_restore_selection", None)
        if selected is not None:
            tree = self.query_one("#sub-tree", Tree)
            for child in tree.root.children:
                if child.data == selected:
                    tree.move_cursor(child)
                    self._restore_selection = None
                    break
        if (snapshot.get("final") and snapshot.get("history_complete") and snapshot.get("readonly") and not snapshot.get("subs_error")
                and hasattr(self, "snapshot_timer")):
            self.snapshot_timer.pause()

    def show_refresh_error(self, error):
        """Keep the last content visible and freeze its clock when a request fails."""
        if self.title_panel.is_attached:
            if self.snapshot_data:
                self.apply_snapshot({**self.snapshot_data, "connected": False, "readonly": True,
                                     "connection_error": str(error)})
            self.title_panel.update(Text(f"{self.title_text} | disconnected: {error}"))

    def _is_current_page(self):
        """Only the visible, attached page may fetch or paint a snapshot."""
        return (self.is_mounted and self.app.is_running and self.messages_panel.is_attached
                and bool(self.app.screen_stack)
                and self.app.screen_stack[-1] is self)

    async def refresh_view(self, *, poll=False):
        """Load saved facts first, then let live status and event delivery proceed independently."""
        if not self._is_current_page():
            return
        # Mount and resume can both schedule workers before either one starts.
        if poll and (self.refreshing or self._snapshot_lock.locked()):
            return
        if self.refreshing:
            # Paging or recovery may have changed the view since the active poll started.
            await self.refresh_snapshot()
            return
        self.refreshing = True
        try:
            if not self.snapshot_data:
                async with self._snapshot_lock:
                    snapshot = await asyncio.to_thread(self.view.initial_snapshot)
                    if not self._is_current_page():
                        return
                    self.apply_snapshot(snapshot)
            await asyncio.gather(self.refresh_snapshot(), self.refresh_events())
        except Exception as error:
            if self._is_current_page():
                self.show_refresh_error(error)
        finally:
            self.refreshing = False

    async def refresh_snapshot(self):
        """Read after any older poll finishes, independently of message delivery."""
        async with self._snapshot_lock:
            if not self._is_current_page() or not self.snapshot_data:
                return
            try:
                snapshot = await asyncio.to_thread(self.view.snapshot)
                if self._is_current_page():
                    self.apply_snapshot(snapshot)
            except Exception as error:
                if self._is_current_page():
                    self.show_refresh_error(error)

    async def refresh_events(self):
        """Load recent actor-scoped events and drain subsequent pages without a status-query barrier."""
        if (self.events_refreshing or not self._is_current_page() or not self.snapshot_data
                or self.snapshot_data.get("connection_error")
                or (self.history_loaded_stream is not None and self.history_loaded_stream == self.stream_id)):
            return
        terminal = getattr(self.view, "terminal", None)
        if terminal:
            messages = terminal.drain_messages()
            if messages:
                self.messages_panel.append_message(messages)
            text = terminal.drain_output() + terminal.completed_output()
            if text:
                terminal.record_console_output(text)
                self.console_panel.append_output(text, sync_to_console=False)
            return
        self.events_refreshing = True
        stream_id = self.stream_id
        live_events = self.snapshot_data.get("live_events")
        cursors = dict(self.cursors)
        try:
            pages = dict(zip(cursors, await asyncio.gather(*(
                asyncio.to_thread(self.view.events_since, cursor, view=view)
                for view, cursor in cursors.items()))))
            latest = self.view.last_snapshot
            if not self._is_current_page() or self.snapshot_data.get("connection_error"):
                return
            # Preparation and live output can share one client ID. If the source
            # changed between the two channel reads, retry both before advancing
            # either cursor or showing one channel alongside stale diagnostics.
            if (stream_id != self.stream_id or self.snapshot_data.get("live_events") != live_events
                    or (latest and (latest.get("stream_id") != stream_id
                                    or latest.get("live_events") != live_events))):
                if self.messages_panel.is_attached:
                    self.call_next(self.start_event_refresh)
                return
            snapshot = self.snapshot_data
            role = snapshot.get("agent_role", "super").capitalize()
            unavailable = {view: page["message"] for view, page in pages.items() if page.get("available") is False}
            suppressed = set()
            if self._suppress_unavailable_message and snapshot.get("connected"):
                if "message" in unavailable:
                    unavailable.pop("message")
                    suppressed.add("message")
                if pages.get("message", {}).get("available", True):
                    self._suppress_unavailable_message = False
            if unavailable != self.unavailable:
                if not any(self.cursors.values()):
                    self.messages_panel.clear()
                    self.result_displayed = None
                    self.console_panel.clear_output(sync_to_console=False)
                if "message" in unavailable:
                    if not any(self.cursors.values()):
                        self.messages_panel.append_message(unavailable["message"] + "\n")
                if "console" in unavailable:
                    self.console_panel.append_output(unavailable["console"] + "\n", sync_to_console=False)
                self.unavailable = unavailable
            pages = {view: page for view, page in pages.items()
                     if view not in unavailable and view not in suppressed}
            if any(page.get("reset") for page in pages.values()):
                self.messages_panel.clear()
                self.result_displayed = None
                self.console_panel.clear_output(sync_to_console=False)
                cursors = dict.fromkeys(cursors)
            console_text = []
            for view, page in pages.items():
                after = cursors[view] or 0
                for event in page["data"]:
                    if event["id"] <= after or (role != "Sub" and event.get("sub_id")):
                        continue
                    if view == "message":
                        self.messages_panel.append_message(event.get("text", ""))
                    elif "receipt" in event:
                        if console_text:
                            self.console_panel.append_output("".join(console_text), sync_to_console=False)
                            console_text.clear()
                        receipt = event["receipt"]
                        self.console_panel.echo_command(receipt["line"], sync_to_console=False)
                        console_text.append(format_data(receipt["result"]) + "\n")
                    else:
                        console_text.append(event["text"])
                self.cursors[view] = page["cursor"]
                if page.get("gap"):
                    self.title_panel.update(Text(f"{role} · {self.title_text} · earlier output is no longer in memory"))
            if console_text:
                self.console_panel.append_output("".join(console_text), sync_to_console=False)
            has_more = any(page.get("has_more") for page in pages.values())
            if (role == "Sub" and snapshot.get("summary") and self.result_displayed != stream_id
                    and snapshot.get("status") in {"verified", "failed", "cancelled", "needs_attention",
                                                   "waiting_dependency", "interrupted"} and not has_more):
                self.messages_panel.append_message("\nResult\n" + str(snapshot["summary"]) + "\n")
                self.result_displayed = stream_id
            if has_more:
                self.call_after_refresh(self.start_event_refresh)
            elif snapshot.get("historical") or (snapshot.get("history_complete") and snapshot.get("final")):
                self.history_loaded_stream = stream_id
        except Exception as error:
            if self._is_current_page() and stream_id == self.stream_id:
                self.show_refresh_error(error)
        finally:
            self.events_refreshing = False

    def on_resize(self, event):
        """Keep the state card and messages usable on narrow terminals."""
        if self.is_mounted:
            self.task_width = min(self.task_width, max(26, event.size.width - 60))

    def on_unmount(self):
        self.view_timer.stop()
        self.snapshot_timer.stop()

    def command_names(self):
        if self.snapshot_data.get("readonly") or self.snapshot_data.get("agent_role") == "sub":
            return set()
        return {name for row in self.snapshot_data.get("commands", []) for name in (row["name"], *row["aliases"])}

    def complete_command(self, text):
        if getattr(self.view, "terminal", None) and " " in text:
            terminal = self.view.terminal
            return terminal.complete(text.removeprefix("/"), terminal.session)
        if " " in text: return []
        prefix = "/" if text.startswith("/") else ""
        names = self.command_names() | {"back", "help", "clear", "quit"}
        if isinstance(self.view, SuperAgentView):
            names.update({"subs-next", "subs-previous", "subs-first"})
        return sorted(prefix + name for name in names if (prefix + name).startswith(text))

    def get_history_item(self, direction):
        self.history_index = max(0, min(len(self.history), self.history_index + direction))
        return self.history[self.history_index] if self.history_index < len(self.history) else ""

    async def on_console_input_command_submitted(self, event):
        event.stop()
        text = event.command.strip()
        if not text: return
        sub = isinstance(self.view, SubAgentView)
        if sub and event.daemon:
            text += " &"
        if not getattr(self.view, "terminal", None):
            self.history.append(text)
            self.history[:] = self.history[-100:]
        self.history_index = len(self.history)
        command = text.removeprefix("/")
        if command == "back":
            self.action_back()
            return
        if command in {"q", "quit", "exit"}:
            self.action_leave()
            return
        if command in {"global", "tui"}:
            self.console_panel.append_output("Use Back or Close TUI to leave this page.\n", sync_to_console=False)
            return
        if command == "clear": self.console_panel.clear_output(sync_to_console=False); return
        if command in {"subs-next", "subs-previous", "subs-first"} and isinstance(self.view, SuperAgentView):
            self.view.next_subs(first=command == "subs-first", previous=command == "subs-previous")
            await self.refresh_view()
            return
        if command == "help":
            self.console_panel.echo_command(text, sync_to_console=False)
            history_help = ("/subs-next · /subs-previous · /subs-first: Sub history pages\n"
                            if isinstance(self.view, SuperAgentView) else "")
            navigation = "Esc, back, q or Ctrl+Q returns to the parent."
            if self.is_task_root:
                navigation = ("q or Ctrl+Q exits." if self.snapshot_data.get("readonly")
                              else "q or Ctrl+Q returns to Console.")
            if self.snapshot_data.get("readonly"):
                actions = "This execution is read-only."
            elif isinstance(self.view, SubAgentView):
                actions = "Guidance goes to the Super for this attempt. Use the Super page for controls."
            else:
                actions = "Enter a command or supplemental instruction. Ctrl+C cancels foreground work.\n" + ", ".join(sorted(self.command_names()))
            self.console_panel.append_output(f"{navigation} Ctrl+arrows resize panes. F1 shows shortcuts.\n"
                                             f"{history_help}{actions}\n", sync_to_console=False)
            return
        try:
            if not self.snapshot_data or self.snapshot_data.get("readonly"):
                raise ValueError("This task view is read-only; reconnect or relaunch the task to control it")
            if command.split() and command.split()[0] == "stop":
                if isinstance(self.view, SubAgentView) or command != "stop":
                    raise ValueError("Use stop without arguments on the selected Single or Super page.")
            if issue := self.snapshot_data.get("recovery", {}).get("issue"):
                verb, _, message = command.partition(" ")
                if text.startswith("/") and verb in {"resume", "reply", "budget"}:
                    if verb == "budget":
                        await self.on_button_pressed(Button.Pressed(self.query_one("#recovery-grant", Button)))
                        return
                    await asyncio.to_thread(self.view.recover, self.snapshot_data,
                                            {"issue_id": issue["id"], "action": verb, "message": message})
                    self.console_panel.append_output("Action accepted.\n", sync_to_console=False)
                    return
            result = await asyncio.to_thread(self.view.submit_input, command if text.startswith("/") else text,
                                             command=text.startswith("/") or text.split()[0] in self.command_names() | {"stop"},
                                             **({} if sub else {"foreground": not event.daemon}))
            if getattr(self.view, "terminal", None) and result:
                self.console_panel.echo_command(text, sync_to_console=False)
                self.console_panel.append_output(self.view.terminal.format_result(result) + "\n", sync_to_console=False)
            await self.refresh_events()
        except Exception as error:
            if self.console_panel.is_attached: self.console_panel.append_output(str(error) + "\n", sync_to_console=False)

    async def on_button_pressed(self, event: Button.Pressed):
        """Open the action-specific form without changing the task on selection."""
        if event.button.id == "agent-back":
            event.stop()
            self.action_leave()
            return
        if not (event.button.id or "").startswith("recovery-"):
            return
        event.stop()
        action = event.button.id.removeprefix("recovery-")
        if action == "parent":
            self.action_leave()
            return
        snapshot = self.snapshot_data
        recovery = snapshot.get("recovery") or snapshot.get("parent_recovery") or {}
        if not recovery.get("issue") and snapshot.get("issue"):
            recovery = {"issue": snapshot["issue"]}
        if not recovery.get("issue"):
            return
        async def apply(request):
            """Submit the reviewed action off the UI thread and refresh its result."""
            if not request:
                return
            try:
                await asyncio.to_thread(self.view.recover, snapshot, request)
                self.console_panel.append_output("Action accepted.\n", sync_to_console=False)
            except Exception as error:
                self.console_panel.append_output(str(error) + "\n", sync_to_console=False)
            await self.refresh_view()
        self.app.push_screen(RecoveryDialog(recovery, action), apply)

    async def on_tree_node_selected(self, event: Tree.NodeSelected):
        """Open the selected Sub or request one bounded history page from its tree entry."""
        if event.control.id == "sub-tree" and event.node.data:
            event.stop()
            if isinstance(event.node.data, str):
                self.view.next_subs(first=event.node.data == "first", previous=event.node.data == "previous")
                await self.refresh_view()
                return
            client, sub_id = event.node.data
            self.app.open_view(SubAgentView(self.view, sub_id, client_id=client))

    def check_action(self, action, parameters):
        """Hide the parent shortcut when navigation has reached the selected root."""
        if action == "back" and self.is_task_root:
            return bool(self.query("#help-overlay") or (hasattr(self, "input_panel") and (
                self.input_panel.has_suggestions or self.console_panel._manual_scroll or self.messages_panel._manual_scroll)))
        return True

    def action_back(self):
        """Escape dismisses local UI before navigating and stays put at the root."""
        self.action_leave(escape=True)

    def action_leave(self, *, escape=False):
        """Perform at most one transition per input gesture."""
        if self.query("#help-overlay"):
            self.query("#help-overlay").remove()
        elif self.messages_panel._manual_scroll:
            self.messages_panel.action_cancel_scroll()
        elif self.console_panel._manual_scroll:
            self.console_panel.action_exit_page_mode()
        elif self.input_panel.has_suggestions:
            self.input_panel.clear_suggestions()
        elif not escape or not self.is_task_root:
            self.app.close_agent_page()

    async def action_interrupt(self):
        """Limit interruption to the displayed, controllable execution."""
        if not self.snapshot_data or self.snapshot_data.get("readonly"):
            return
        try:
            result = await asyncio.to_thread(self.view.cancel_operation)
            if self.console_panel.is_attached: self.console_panel.append_output(format_data(result) + "\n", sync_to_console=False)
        except Exception as error:
            if self.console_panel.is_attached: self.console_panel.append_output(str(error) + "\n", sync_to_console=False)

    def action_toggle_help(self):
        if self.query("#help-overlay"): self.query("#help-overlay").remove()
        else:
            help_panel = HelpPanel(id="help-overlay")
            help_panel.border_title = "Keys"
            self.mount(help_panel)

    def action_choose_theme(self):
        def apply(theme):
            if theme: self.app.theme = theme
        self.app.push_screen(ThemePickerScreen(sorted(self.app.available_themes), current=self.app.theme), apply)

    def watch_task_width(self, value):
        if self.is_mounted: self.query_one(AgentTaskPanel).styles.width = value

    def action_split_left(self): self.task_width = _clamp_split_value("task_width", self.task_width - 2)
    def action_split_right(self): self.task_width = _clamp_split_value("task_width", self.task_width + 2)
    def action_split_up(self): self.console_height = _clamp_split_value("console_height", self.console_height + 2)
    def action_split_down(self): self.console_height = _clamp_split_value("console_height", self.console_height - 2)
