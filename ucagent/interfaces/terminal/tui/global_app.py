"""Persistent Global conversation and independent Super/Sub execution pages."""
from __future__ import annotations
import asyncio
import time
import copy
from contextlib import asynccontextmanager
from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.reactive import reactive
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, Static, Tree, Footer, Button
from ucagent.interfaces.terminal.tui.widgets.splitter import VerticalSplitter
from ucagent.interfaces.terminal.tui.widgets.messages_panel import MessagesPanel
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.runtime.agent_view import task_status
from ucagent.core.orchestration.display import session_summary
from ucagent.interfaces.terminal.tui.agent_screen import AgentScreen
from ucagent.interfaces.terminal.tui.widgets.recovery import reason_label, status_label

SESSION_CSS = """
Screen { background: $background; }
#global-body { height: 1fr; }
#global-conversation { width: 1fr; height: 1fr; border: solid $primary; }
#global-split { width: 1; height: 1fr; background: $surface; }
#global-split:hover { background: $accent; }
#agent-browser { width: 38; height: 1fr; }
#agent-tree { width: 1fr; height: 1fr; border: solid $secondary; }
#global-pages { display: none; height: 3; }
#global-pages Button { width: 1fr; min-width: 0; }
#global-input { height: 3; margin: 0 1; }
#session-status { width: 1fr; padding: 0 1; }
#global-header, #global-close, #agent-back { height: 1; border: none; }
#global-attention { height: auto; max-height: 2; padding: 0 1; color: $warning; }
"""

class SessionApp(App):
    CSS = SESSION_CSS
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.pages = {}
        from ucagent.interfaces.terminal.tui.page_state import PageStateStore
        self.page_states = PageStateStore()
    task_root = False

    def open_view(self, view):
        """Cache widgets by execution, actor and explicit attempt, independent of navigation origin."""
        child = isinstance(view, SubAgentView)
        parent = view.parent if child else view
        archived_client = parent.archived_client if isinstance(parent, SuperAgentView) else None
        client = archived_client or (parent.last_snapshot or {}).get("client_id")
        key = f"{view.task_id}/{view.client_id or client}/{view.sub_id}/{view.attempt}" if child else f"{view.task_id}/{client}"

        if not child and archived_client:
            key += "/saved"
        if key not in self.pages:
            page = AgentScreen(view, root=self.task_root and not child)
            self.pages[key] = page
            self.install_screen(page, key)
        self.pages[key] = self.pages.pop(key)
        if self.pages[key] in self.screen_stack:
            return
        self.push_screen(key)
        self.call_after_refresh(self.release_hidden_pages)

    def close_agent_page(self):
        """A direct child selection has a logical parent even before that page is mounted."""
        page = self.screen
        if page.is_task_root:
            page.save_ui_state()
            self.exit()
            return
        self.pop_screen()
        if isinstance(page.view, SubAgentView):
            parent = page.view.parent
            selected = page.view.client_id
            target = self.screen.view if isinstance(self.screen, AgentScreen) else parent
            if selected and selected != (target.last_snapshot or {}).get("client_id"):
                # A tree may group several executions. Never expose another run's controls on Back.
                if isinstance(self.screen, AgentScreen):
                    self.pop_screen()
                self.open_view(SuperAgentView(parent.views, parent.task_id, archived_client=selected))
            elif not isinstance(self.screen, AgentScreen):
                self.open_view(parent)
        self.call_after_refresh(self.release_hidden_pages)

    async def release_hidden_pages(self):
        """Keep two recent hidden pages for drafts; release every older page and its buffers."""
        hidden = [(key, page) for key, page in self.pages.items() if page not in self.screen_stack]
        for key, page in hidden[:-2]:
            if page not in self.screen_stack:
                page.save_ui_state()
                self.uninstall_screen(key)
                self.pages.pop(key)
                await page.remove()

    def get_css_variables(self):
        variables = super().get_css_variables()
        key = "surface" if self.current_theme.name == "textual-light" else "surface-active"
        variables["console-input-focus"] = variables.get(key, variables.get("surface", "ansi_default"))
        return variables

class GlobalApp(SessionApp):
    TITLE = "UCAgent · Global"
    BINDINGS = [Binding("ctrl+c", "interrupt", "Cancel foreground operation", priority=True),
                Binding("ctrl+q", "detach", "Close TUI", priority=True)]
    BINDINGS += [Binding(key, "split_" + direction, show=False, priority=True)
                 for key, direction in (("ctrl+left", "left"), ("ctrl+right", "right"),
                                        ("ctrl+h", "left"), ("ctrl+l", "right"))]
    tree_width = reactive(38)

    def __init__(self, session=None, *, remote=None):
        super().__init__()
        self.session = session
        self.host = session.host if session else None
        self.runtime = remote if remote else self.host.agent_sessions
        self.views = self.runtime.views
        self.task_views = remote if remote else self.runtime.task_views
        self.readonly = bool(remote and remote.state["readonly"])
        self.cursor = 0
        self.event_generation = None
        self.tree_state = None
        self.task_cursor = ""
        self.task_before = ""
        self.first_task_cursor = ""
        self.has_previous_tasks = False
        self.page_generation = 0
        self.next_task_cursor = ""
        self.change_cursor = None
        self.has_more_tasks = False
        self.agent_rows = {}
        self.child_pages = {}
        self.child_cursors = {}
        self.counts = {"active": 0, "waiting_human": 0}
        self.counts_at = 0.0
        self.history = []
        self.history_index = 0
        self._refresh_lock = asyncio.Lock()
        self.capture = None
        self.global_timer = None
        self.session_output = ""

    def compose(self):
        with Horizontal(id="global-header"):
            yield Static(f"Global | {self.runtime.workspace} | /help", id="session-status")
            yield Button("Close TUI", id="global-close")
        with Horizontal(id="global-body"):
            yield MessagesPanel(id="global-conversation")
            yield VerticalSplitter("tree_width", invert=True, owner=self, id="global-split")
            with Vertical(id="agent-browser"):
                yield Tree("Agents", id="agent-tree")
                with Horizontal(id="global-pages"):
                    yield Button("First", id="tasks-first", tooltip="First page of Super tasks")
                    yield Button("Prev", id="tasks-previous", tooltip="Previous page of Super tasks")
                    yield Button("Next", id="tasks-next", tooltip="Next page of Super tasks")
        yield Static(id="global-attention", markup=False)
        yield Input(placeholder="Describe a task or ask about a running Agent...", id="global-input")
        yield Footer()

    def on_mount(self):
        self.conversation_panel = self.query_one("#global-conversation", MessagesPanel)
        self.agents_tree = self.query_one("#agent-tree", Tree)
        self.watch_tree_width(self.tree_width)
        self.status_panel = self.query_one("#session-status", Static)
        self.attention_panel = self.query_one("#global-attention", Static)
        if self.host:
            self.host.attach_control("global-tui", interrupt=self.action_interrupt, messages=True)
            self.capture = self.host.output.capture()
            self.capture.__enter__()
        self.query_one("#global-input", Input).focus()
        if self.readonly:
            self.query_one("#global-input", Input).placeholder = "Read-only history · /open TASK_ID · /quit"
        self.global_timer = self.set_interval(1.0, self._poll_global)
        self.call_after_refresh(self.refresh_global)
        if self.host:
            self.host.startup.release()

    def validate_tree_width(self, value):
        """Keep both Global columns visible, including on narrow terminals."""
        width = self.size.width
        for body in self.query("#global-body"):
            width = min(width, body.content_size.width or width)
        available = max(2, width - 1)
        minimum = min(20, available // 2)
        maximum = available - min(30, available // 2)
        return max(minimum, min(int(value), maximum))

    def watch_tree_width(self, value):
        """Apply the Global split without altering saved Agent page layouts."""
        for browser in self.query("#agent-browser"):
            browser.styles.width = value

    def on_resize(self):
        """Clamp the split again when the terminal viewport changes."""
        self.call_after_refresh(lambda: setattr(self, "tree_width", self.tree_width))

    def check_action(self, action, parameters):
        """Leave task-page bindings and shortcuts entirely to the selected task screen."""
        if action in {"detach", "interrupt", "split_left", "split_right"} and isinstance(self.screen, AgentScreen):
            return False
        return super().check_action(action, parameters)

    def action_split_left(self):
        """Move the visible divider left on the active page."""
        if isinstance(self.screen, AgentScreen):
            self.screen.action_split_left()
        else:
            self.tree_width += 2

    def action_split_right(self):
        """Move the visible divider right on the active page."""
        if isinstance(self.screen, AgentScreen):
            self.screen.action_split_right()
        else:
            self.tree_width -= 2

    async def _poll_global(self):
        """Coalesce timer reads while preserving explicit post-command refreshes."""
        if self._refresh_lock.locked():
            return
        state = getattr(self.runtime, "connection_state", "connected")
        if self.host and state != "connected" and self.host.snapshot()["instance"] == "ready":
            last = self.runtime.last_synced
            age = f"Last sync {int(time.monotonic() - last)}s ago." if last else "Waiting for first sync."
            retry = max(0, int(self.runtime.retry_at - time.monotonic()))
            self.attention_panel.update(Text(f"Master {state} · {age} Retrying in {retry}s."))
            return
        await self.refresh_global()

    async def refresh_global(self):
        """Refresh the visible tree without depending on a live Master during shutdown."""
        # A caller awaiting a command refresh must see changes made after an
        # earlier snapshot started. Serialize reads instead of losing that request.
        async with self._refresh_lock:
            await self._refresh_tree()

    async def _refresh_tree(self):
        if not self.is_mounted or not self.screen_stack:
            return
        if self.host and self.host.snapshot()["instance"] in {"closed", "failed"}:
            self.exit()
            return
        if isinstance(self.screen, AgentScreen):
            return
        generation = self.page_generation
        try:
            if not self.host and not self.readonly:
                self.runtime.state = await asyncio.to_thread(self.runtime.snapshot)
            reload_page = self.change_cursor is None
            if not reload_page:
                changes = await asyncio.to_thread(self.views.changes, self.change_cursor, set(self.agent_rows))
                if generation != self.page_generation or not self.is_mounted or not self.screen_stack:
                    return
                reload_page = changes["reload_page"]
                if changes["removed"]:
                    # Revoke removed rows even if the replacement page fails to load.
                    for key in changes["removed"]:
                        self.agent_rows.pop(key)
                        self.child_pages.pop(key, None)
                        self.child_cursors.pop(key, None)
                    for node in list(self.agents_tree.root.children):
                        if node.data in changes["removed"]:
                            node.remove()
                    self.change_cursor = None
                    if self.tree_state:
                        self.tree_state = [item for item in self.tree_state if item[0] not in changes["removed"]]
                if not reload_page:
                    self.agent_rows.update((row["task_id"], row) for row in changes["updated"])
                    self.change_cursor = changes["cursor"]
            if reload_page:
                state = await asyncio.to_thread(self.views.tasks, self.task_cursor, before=self.task_before)
                if generation != self.page_generation or not self.is_mounted or not self.screen_stack:
                    return
                self.agent_rows = {row["task_id"]: row for row in state["agents"]}
                self.next_task_cursor = state["cursor"]
                self.has_more_tasks = state["has_more"]
                self.first_task_cursor = state.get("first", "")
                self.has_previous_tasks = state.get("has_previous", False)
                self.change_cursor = state["watermark"]
            else:
                state = {"agents": list(self.agent_rows.values())}
            self.query_one("#global-pages").display = bool(
                self.has_more_tasks or self.has_previous_tasks or self.task_cursor or self.task_before)
            self.query_one("#tasks-next", Button).disabled = not self.has_more_tasks
            self.query_one("#tasks-previous", Button).disabled = not self.has_previous_tasks
            self.query_one("#tasks-first", Button).disabled = not (self.task_cursor or self.task_before)
            state = copy.deepcopy(state)
            if time.monotonic() - self.counts_at >= 5:
                self.counts = await asyncio.to_thread(self.views.counts)
                self.counts_at = time.monotonic()
            nodes = {node.data: node for node in self.agents_tree.root.children}
            visible = {row["task_id"] for row in state["agents"]}
            replaced = {key for key, cached in self.child_pages.items()
                        if key in visible and cached["client_id"] != self.agent_rows[key]["client_id"]}
            retained = visible - replaced
            self.child_pages = {key: value for key, value in self.child_pages.items() if key in retained}
            self.child_cursors = {key: value for key, value in self.child_cursors.items() if key in retained}
            semaphore = asyncio.Semaphore(4)
            async def load_children(row, index):
                """Bound child reads to expanded branches and keep failures local to their node."""
                key = row["task_id"]
                node = nodes.get(key)
                if row.get("agent_role") == "single" or (node is not None and not node.is_expanded):
                    row["children"] = []
                    return
                tree = self.agents_tree
                top, bottom = tree.scroll_y, tree.scroll_y + tree.content_size.height
                end = node.line + len(node.children) + 3 if node is not None else index + 1
                offscreen = (node.line >= bottom or end <= top) if node is not None and node.line >= 0 else index >= bottom
                if (self.tree_state is not None and not tree.root.is_expanded) or offscreen:
                    cached = self.child_pages.get(key, {})
                    row["children"] = cached.get("children", [])
                    row["children_more"] = cached.get("has_more", False)
                    row["children_previous"] = cached.get("has_previous", False)
                    return
                async with semaphore:
                    try:
                        cached = self.child_pages.get(key)
                        if (cached is None
                                or cached.get("process_status") != row.get("process_status")
                                or row.get("process_status") not in {"stopped", "failed"}
                                or (not cached.get("complete") and time.monotonic() - cached["loaded_at"] >= 5)):
                            data = await asyncio.to_thread(self.views.children, row, **self.child_cursors.get(key, {}))
                            cached = {**data, "client_id": row["client_id"], "process_status": row.get("process_status"),
                                      "loaded_at": time.monotonic()}
                            if generation == self.page_generation:
                                self.child_pages[key] = cached
                        row["children"] = cached["children"]
                        row["children_more"] = cached["has_more"]
                        row["children_previous"] = cached.get("has_previous", False)
                        row["children_error"] = ""
                    except (ValueError, TaskUnavailable) as error:
                        row["children"] = self.child_pages.get(key, {}).get("children", [])
                        row["children_error"] = str(error)
            await asyncio.gather(*(load_children(row, index) for index, row in enumerate(state["agents"])))
            if generation != self.page_generation:
                return
            page = await asyncio.to_thread(self.views.conversation, self.cursor, self.event_generation)
            if not self.conversation_panel.is_attached or generation != self.page_generation:
                return
            self.cursor, self.event_generation = page["cursor"], page["generation"]
            panel = self.conversation_panel
            for event in page["data"]:
                # User inputs are complete messages; model events may be partial chunks.
                text = event["text"]
                if event["kind"] == "user_input":
                    text = "\n[You] " + text.rstrip("\n") + "\n"
                panel.append_message(text)
            self.agent_rows = {row["task_id"]: row for row in state["agents"]}
            signature = [(a["task_id"], a["status"], a["client_id"], a.get("stage_index"), a.get("preparation_progress"), (a.get("recovery", {}).get("issue") or {}).get("id"),
                          a.get("children_more"), a.get("children_error"), self.child_cursors.get(a["task_id"], ""),
                          [(c.get("client_id"), c["sub_id"], c.get("display_name"), c.get("status")) for c in a.get("children", [])]) for a in state["agents"]]
            if signature != self.tree_state:
                tree = self.agents_tree
                selected = tree.cursor_node.data if tree.cursor_node else None
                scroll_y = tree.scroll_y
                # Labels and ordering may change; expansion belongs to the task identity.
                expanded = {node.data: node.is_expanded for node in tree.root.children}
                tree.clear()
                for agent in state["agents"]:
                    stage_count = agent.get("stage_count", len(agent.get("stages", [])))
                    progress = f" {min(agent.get('stage_index', 0) + 1, stage_count)}/{stage_count}" if stage_count else ""
                    issue = agent.get("recovery", {}).get("issue")
                    label = status_label(agent["status"])
                    if agent.get("warnings"):
                        label += f" · {len(agent['warnings'])} warning(s)"
                    if issue:
                        label += " · " + reason_label(issue)
                    name = agent.get("display_name") or agent.get("task_name") or agent.get("dut_name", "")
                    workflow = (agent.get("workflow") or "").rsplit(":", 1)[-1]
                    role = agent.get("agent_role", "super").capitalize()
                    title = f"{label}{progress} · {role} · {name}"
                    if not agent.get("display_name"):
                        title += (f" / {workflow}" if workflow else "") + f" · {agent['task_id']}"
                    node = tree.root.add(Text(title), data=agent["task_id"],
                                         allow_expand=role != "Single", expand=expanded.get(agent["task_id"], True))
                    if agent["status"] == "preparing" and agent.get("preparation_progress"):
                        node.add_leaf(Text(agent["preparation_progress"]))
                    if agent["task_id"] == selected: tree.move_cursor(node)
                    for child in agent.get("children", []):
                        history = " · previous run" if child.get("client_id") not in {None, agent["client_id"]} else ""
                        if child.get("warnings"):
                            history += f" · {len(child['warnings'])} warning(s)"
                        leaf = node.add_leaf(Text(f"{status_label(child.get('status', 'unknown'))} · {child.get('display_name', child['sub_id'])}{history}"),
                                             data=(agent["task_id"], child.get("client_id"), child["sub_id"]))
                        if leaf.data == selected: tree.move_cursor(leaf)
                    if agent.get("children_error"):
                        node.add_leaf(Text("Sub list unavailable · select Super for details"))
                    if agent.get("children_more"):
                        node.add_leaf(Text("Next Sub page →"), data=(agent["task_id"], "next"))
                    if agent.get("children_previous"):
                        node.add_leaf(Text("← Previous Sub page"), data=(agent["task_id"], "previous"))
                    if self.child_cursors.get(agent["task_id"]):
                        node.add_leaf(Text("← First Sub page"), data=(agent["task_id"], "first"))
                # clear() preserves the root state; only the initial view defaults to open.
                if self.tree_state is None: tree.root.expand()
                self.tree_state = signature
                tree.scroll_to(y=scroll_y, animate=False)
            inbox = self.views.inbox_state()
            pending = inbox["queued"]
            active = self.counts["active"]
            waiting = [a for a in state["agents"] if a["status"] == "waiting_human"]
            self.status_panel.update(Text(f"Global · {status_label(task_status(self.host.snapshot() if self.host else self.runtime.state))} | {active} active · {self.counts['waiting_human']} need attention | {pending} queued messages | /next: more tasks · /first · /help"))
            notice = "Earlier output is no longer in memory; saved text logs are available only when logging was enabled." if page.get("gap") else ""
            if inbox.get("historical"):
                notice = f"{inbox['historical']} historical update(s) pending. Check current task status before acting."
            if inbox.get("interrupted"):
                notice = f"{inbox['interrupted']} interrupted turn(s). Verify task status before issuing new instructions."
            if waiting:
                selected = waiting[0]
                notice = f"⏸ {selected.get('dut_name', '')} · {reason_label(selected.get('recovery', {}).get('issue'))}   /open {selected['task_id']} for details and recovery"
            latest = inbox["latest"]
            if latest and latest["state"] in {"failed", "interrupted"}:
                error = latest.get("error")
                detail = error.get("message") if isinstance(error, dict) else error
                notice = "Global request failed: " + (detail or latest["state"])
            if self.readonly:
                self.status_panel.update(Text(f"Global · Read-only history | {self.runtime.client_id} | /open TASK_ID · /quit"))
                notice = "Partial snapshot" if self.runtime.state.get("partial") else ""
            self.attention_panel.update(Text(notice))
        except (TaskUnavailable, ValueError) as error:
            if generation == self.page_generation and self.attention_panel.is_attached:
                self.attention_panel.update(Text(f"Task refresh failed: {error}"))

    async def on_input_submitted(self, event: Input.Submitted):
        if event.input.id != "global-input": return
        text = event.value.strip()
        if not text: return
        event.input.value = ""
        self.history.append(text)
        self.history[:] = self.history[-100:]
        self.history_index = len(self.history)
        panel = self.query_one("#global-conversation", MessagesPanel)
        try:
            if self.readonly and text == "/help":
                panel.append_message("/agents · /next · /previous · /first · /open TASK_ID · /quit\n")
            elif text == "/help":
                panel.append_message("/agents · /next · /previous · /first · /open TASK_ID · /pause TASK_ID · /stop TASK_ID · /continue TASK_ID · /resume TASK_ID [options] · q or Ctrl-Q: close TUI · Drag divider / Ctrl-Left/Right: resize\n")
            elif text == "/agents":
                panel.append_message(str(self.runtime.root) + "\n" + session_summary(await asyncio.to_thread(self.views.tasks)) + "\n")
            elif text in {"/next", "/previous", "/first"}:
                await self.navigate_tasks(text[1:])
            elif text.startswith("/open "):
                self.open_agent(text.split(maxsplit=1)[1])
            elif text.removeprefix("/") in {"q", "quit", "exit"}:
                self.action_detach()
            elif self.readonly:
                panel.append_message("This execution is read-only. Use /help for navigation.\n")
            elif text.startswith("/resume "):
                import shlex
                from ucagent.interfaces.cli.resume import resume_arguments
                options = resume_arguments(shlex.split(text)[1:], global_session=True)
                task_id = options.pop("task")
                row = self.agent_rows.get(task_id) or await asyncio.to_thread(self.task_views.initial_snapshot, task_id)
                if self.host:
                    result = await asyncio.to_thread(self.runtime.resume_workflow, task_id,
                                                     expected_client_id=row["client_id"], options=options)
                else:
                    result = await asyncio.to_thread(self.runtime.control, "resume", task_id, row["client_id"], options=options)
                panel.append_message(session_summary(result) + "\n")
            elif text.startswith(("/pause ", "/stop ", "/continue ")):
                action, task_id = text[1:].split(maxsplit=1)
                row = self.agent_rows.get(task_id) or await asyncio.to_thread(self.task_views.initial_snapshot, task_id)
                if self.host:
                    controls = {"pause": self.runtime.pause_workflow, "stop": self.runtime.cancel_workflow,
                                "continue": self.runtime.continue_workflow}
                    result = await asyncio.to_thread(controls[action], task_id, expected_client_id=row["client_id"])
                else:
                    result = await asyncio.to_thread(self.runtime.control, action, task_id, row["client_id"])
                panel.append_message(session_summary(result) + "\n")
            elif text.removeprefix("/") == "stop":
                panel.append_message("Select a task with /stop TASK_ID.\n")
            elif text.startswith("/"): panel.append_message("Unknown interface command. Use /help.\n")
            else:
                if text.split(maxsplit=1)[0] == "loop":
                    panel.append_message("Open a Single or Super task to run loop. Enter a message for Global.\n")
                    return
                if self.session:
                    await asyncio.to_thread(self.runtime.submit_input, text, session_id=self.session.session.id)
                else:
                    await asyncio.to_thread(self.runtime.submit_input, text)
        except Exception as error: panel.append_message(f"Error: {error}\n")

    async def navigate_tasks(self, direction):
        """Navigate bounded task pages without retaining earlier page data."""
        if direction == "first":
            self.task_cursor = self.task_before = ""
        elif direction == "previous" and self.has_previous_tasks:
            self.task_cursor, self.task_before = "", self.first_task_cursor
        elif direction == "next" and self.has_more_tasks:
            self.task_cursor, self.task_before = self.next_task_cursor, ""
        else:
            return
        self.page_generation += 1
        self.change_cursor = None
        await self.refresh_global()

    async def on_button_pressed(self, event: Button.Pressed):
        """Expose page navigation to both mouse and keyboard users."""
        if event.button.id == "global-close":
            event.stop()
            self.action_detach()
        elif (event.button.id or "").startswith("tasks-"):
            await self.navigate_tasks(event.button.id.removeprefix("tasks-"))
            event.stop()

    def open_agent(self, task_id):
        """Open immediately from the latest tree snapshot; fetch missing facts off the UI thread."""
        self.open_view(SuperAgentView(self.task_views, task_id, snapshot=self.agent_rows.get(task_id)))

    def on_tree_node_selected(self, event: Tree.NodeSelected):
        if event.control.id != "agent-tree" or not event.node.data: return
        value = event.node.data
        if isinstance(value, tuple) and len(value) == 2:
            key, action = value
            self.child_cursors[key] = ({} if action == "first" else {"before": self.child_pages[key]["first"]}
                                       if action == "previous" else {"after": self.child_pages[key]["cursor"]})
            self.child_pages.pop(key, None)
            self.call_later(self.refresh_global)
        elif isinstance(value, tuple):
            parent, client, child = value
            self.open_view(SubAgentView(SuperAgentView(self.task_views, parent,
                snapshot=self.agent_rows.get(parent)), child, client_id=client))
        else: self.open_agent(value)

    def on_key(self, event):
        if len(self.screen_stack) != 1: return
        field = self.query_one("#global-input", Input)
        if field.has_focus and event.key in {"up", "down"}:
            self.history_index = max(0, min(len(self.history), self.history_index + (-1 if event.key == "up" else 1)))
            field.value = self.history[self.history_index] if self.history_index < len(self.history) else ""
            event.prevent_default(); event.stop()

    def action_interrupt(self):
        if isinstance(self.screen, AgentScreen):
            self.call_later(self.screen.action_interrupt)
            return
        if self.readonly:
            return
        if self.session:
            self.session.cancel_foreground()
            return
        operation_id = self.views.inbox_state()["active_operation"]
        if operation_id:
            self.runtime.cancel_turn(operation_id)

    def action_detach(self):
        if isinstance(self.screen, AgentScreen):
            self.screen.action_leave()
        elif len(self.screen_stack) == 1:
            self.exit()

    def on_unmount(self):
        # A shutdown request can arrive before the first mount finishes.
        if self.global_timer is not None:
            self.global_timer.stop()
        if not self.host or self.capture is None:
            return
        self.host.detach_control("global-tui")

    def _release_capture(self):
        if self.capture is not None:
            self.capture.__exit__(None, None, None)
            self.capture = None
        if self.host and self.host.snapshot()["instance"] in {"closed", "failed"}:
            self.host.output.close()

    async def run_async(self, **kwargs):
        try: return await super().run_async(**kwargs)
        finally: self._release_capture()

    @asynccontextmanager
    async def run_test(self, **kwargs):
        try:
            async with super().run_test(**kwargs) as pilot: yield pilot
        finally: self._release_capture()

class AttachApp(SessionApp):
    """Own a task navigation stack with no Global page or controller."""

    task_root = True

    def __init__(self, view, *, terminal=None):
        """Share the execution connection across all live presentations."""
        super().__init__()
        self.view = view
        self.terminal = terminal

    def _check_connection(self):
        """Return control to the launcher when the selected worker stops."""
        if self.terminal.snapshot()["instance"] in {"closing", "closed", "failed"}:
            self.exit()

    def on_mount(self):
        """Release initial execution once the selected task UI is ready."""
        self.open_view(self.view)
        if self.terminal:
            self.terminal.release_startup()
            self.set_interval(.2, self._check_connection)
