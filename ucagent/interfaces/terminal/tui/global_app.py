"""Persistent Global conversation and independent Super/Sub execution pages."""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.reactive import reactive
from textual.containers import Horizontal
from textual.widgets import Input, Static, Tree, Footer
from ucagent.interfaces.terminal.tui.widgets.splitter import VerticalSplitter
from ucagent.interfaces.terminal.tui.widgets.messages_panel import MessagesPanel
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
from ucagent.core.multi_agent.global_agent.display import session_summary
from ucagent.interfaces.terminal.tui.agent_screen import AgentScreen
from ucagent.interfaces.terminal.tui.widgets.recovery import reason_label

SESSION_CSS = """
Screen { background: $background; }
#global-body { height: 1fr; }
#global-conversation { width: 1fr; height: 1fr; border: solid $primary; }
#global-split { width: 1; height: 1fr; background: $surface; }
#global-split:hover { background: $accent; }
#agent-tree { width: 38; border: solid $secondary; }
#global-input { height: 3; margin: 0 1; }
#session-status { height: auto; padding: 0 1; }
#global-attention { height: auto; max-height: 2; padding: 0 1; color: $warning; }
"""

class SessionApp(App):
    CSS = SESSION_CSS
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.pages = {}
    def open_view(self, view):
        key = view.task_id + (f"/{view.client_id}/{view.worker_id}" if isinstance(view, SubAgentView)
                              else "/" + view.worker_id if hasattr(view, "worker_id") else "")
        if key not in self.pages:
            page = AgentScreen(view)
            self.pages[key] = page
            self.install_screen(page, key)
        self.pages[key] = self.pages.pop(key)
        self.push_screen(key)
        self.call_after_refresh(self.release_hidden_pages)

    def close_agent_page(self):
        if isinstance(self, AttachApp) and len(self.screen_stack) <= 2: self.exit()
        elif len(self.screen_stack) > 1:
            self.pop_screen()
            self.call_after_refresh(self.release_hidden_pages)
        else: self.exit()

    async def release_hidden_pages(self):
        """Keep two recent hidden pages for drafts; release every older page and its buffers."""
        hidden = [(key, page) for key, page in self.pages.items() if page not in self.screen_stack]
        for key, page in hidden[:-2]:
            if page not in self.screen_stack:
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
    BINDINGS = [Binding("ctrl+c", "interrupt", "Interrupt Global", priority=True),
                Binding("ctrl+q", "detach", "Return to console", priority=True)]
    BINDINGS += [Binding(key, "split_" + direction, show=False, priority=True)
                 for key, direction in (("ctrl+left", "left"), ("ctrl+right", "right"),
                                        ("ctrl+h", "left"), ("ctrl+l", "right"))]
    tree_width = reactive(38)

    def __init__(self, session):
        super().__init__()
        self.frontend, self.host = session, session.host
        self.runtime = self.host.agent_sessions
        self.cursor = 0
        self.tree_state = None
        self.task_cursor = ""
        self.page_generation = 0
        self.next_task_cursor = ""
        self.change_cursor = None
        self.has_more_tasks = False
        self.agent_rows = {}
        self.history = []
        self.history_index = 0
        self.refreshing = False
        self.capture = None
        self.session_output = ""
        self.previous_tool_suppression = False
        self.previous_human_suppression = False

    def compose(self):
        yield Static(f"Global | {self.runtime.workspace} | /help", id="session-status")
        with Horizontal(id="global-body"):
            yield MessagesPanel(id="global-conversation")
            yield VerticalSplitter("tree_width", invert=True, owner=self, id="global-split")
            yield Tree("Agents", id="agent-tree")
        yield Static(id="global-attention", markup=False)
        yield Input(placeholder="Describe a task or ask about a running Agent...", id="global-input")
        yield Footer()

    def on_mount(self):
        self.conversation_panel = self.query_one("#global-conversation", MessagesPanel)
        self.agents_tree = self.query_one("#agent-tree", Tree)
        self.watch_tree_width(self.tree_width)
        self.status_panel = self.query_one("#session-status", Static)
        self.attention_panel = self.query_one("#global-attention", Static)
        self.previous_tool_suppression = getattr(self.host.agent, "suppress_tool_result_messages", False)
        self.host.agent.suppress_tool_result_messages = True
        self.previous_human_suppression = getattr(self.host.agent, "suppress_human_message_echo", False)
        self.host.agent.suppress_human_message_echo = True
        self.host.attach_control("global-tui", interrupt=self.action_interrupt, messages=True)
        self.capture = self.host.output.capture()
        self.capture.__enter__()
        self.query_one("#global-input", Input).focus()
        self.global_timer = self.set_interval(1.0, self.refresh_global)
        self.call_after_refresh(self.refresh_global)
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
        for tree in self.query("#agent-tree"):
            tree.styles.width = value

    def on_resize(self):
        """Clamp the split again when the terminal viewport changes."""
        self.call_after_refresh(lambda: setattr(self, "tree_width", self.tree_width))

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

    async def refresh_global(self):
        if self.refreshing or not self.is_mounted or isinstance(self.screen, AgentScreen): return
        self.refreshing = True
        generation = self.page_generation
        try:
            if self.change_cursor is None:
                state = await asyncio.to_thread(self.runtime.list_agents, self.task_cursor)
                if generation != self.page_generation or not self.is_mounted:
                    return
                self.agent_rows = {row["task_id"]: row for row in state["agents"]}
                self.next_task_cursor = state["cursor"]
                self.has_more_tasks = state["has_more"]
                self.change_cursor = state["watermark"]
            else:
                changes = await asyncio.to_thread(self.runtime.client.changes, self.change_cursor)
                if generation != self.page_generation or not self.is_mounted:
                    return
                self.change_cursor = changes["cursor"]
                for change in changes["changes"]:
                    key = change["task_id"]
                    if change["deleted"]:
                        self.agent_rows.pop(key, None)
                    elif key in self.agent_rows:
                        self.agent_rows[key] = self.runtime._status(change["task"])
                    elif not self.task_cursor and len(self.agent_rows) < 50 and self.runtime._visible(change["task"]):
                        self.agent_rows[key] = self.runtime._status(change["task"])
                state = {"agents": list(self.agent_rows.values())}
            page = await asyncio.to_thread(self.runtime.events.read, "activity", after=self.cursor)
            if not self.conversation_panel.is_attached: return
            self.cursor = page["cursor"]
            panel = self.conversation_panel
            for event in page["data"]:
                if event.get("task_id") or event.get("worker_id") or event.get("scope", "instance") != "instance":
                    continue
                conversational = ((event["source"] == "user" and event["kind"] == "user_input")
                                  or (event["source"] in {"model", "backend"}
                                      and event["kind"] in {"message", "reasoning"}
                                      and event.get("message_role") not in {"user", "system", "tool", "tool_call"}))
                if not conversational:
                    continue  # Activity also contains tool logs and operation results, not just conversation.
                # User inputs are complete messages; model events may be partial chunks.
                text = event["text"]
                if event["kind"] == "user_input":
                    text = "\n[You] " + text.rstrip("\n") + "\n"
                panel.append_message(text)
            self.agent_rows = {row["task_id"]: row for row in state["agents"]}
            signature = [(a["task_id"], a["status"], a["client_id"], a.get("stage_index"), a.get("preparation_progress"), (a.get("recovery", {}).get("issue") or {}).get("id"),
                          [(c.get("client_id"), c["worker_id"], c.get("display_name"), c.get("status")) for c in a.get("children", [])]) for a in state["agents"]]
            if signature != self.tree_state:
                tree = self.agents_tree
                selected = tree.cursor_node.data if tree.cursor_node else None
                # Labels and ordering may change; expansion belongs to the task identity.
                expanded = {node.data: node.is_expanded for node in tree.root.children}
                tree.clear()
                for agent in state["agents"]:
                    stage_count = agent.get("stage_count", len(agent.get("stages", [])))
                    progress = f" {min(agent.get('stage_index', 0) + 1, stage_count)}/{stage_count}" if stage_count else ""
                    issue = agent.get("recovery", {}).get("issue")
                    label = "⏸ " + reason_label(issue) if issue else agent["status"]
                    node = tree.root.add(Text(f"{label}{progress} · {agent.get('dut_name', '')} / {agent['workflow'].rsplit(':', 1)[-1]} · {agent['task_id']}"), data=agent["task_id"], expand=expanded.get(agent["task_id"], True))
                    if agent["status"] == "preparing" and agent.get("preparation_progress"):
                        node.add_leaf(Text(agent["preparation_progress"]))
                    if agent["task_id"] == selected: tree.move_cursor(node)
                    for child in agent.get("children", []):
                        leaf = node.add_leaf(Text(f"{child.get('status', '')} · {child.get('display_name', child['worker_id'])}"),
                                             data=(agent["task_id"], child.get("client_id"), child["worker_id"]))
                        if leaf.data == selected: tree.move_cursor(leaf)
                # clear() preserves the root state; only the initial view defaults to open.
                if self.tree_state is None: tree.root.expand()
                self.tree_state = signature
            pending = sum(x["state"] == "queued" for x in self.runtime.inbox.items)
            active = sum(a["status"] not in {"succeeded", "failed", "cancelled"} for a in state["agents"])
            waiting = [a for a in state["agents"] if a["status"] == "waiting_input"]
            self.status_panel.update(Text(f"Global | {active - len(waiting)} running · {len(waiting)} need attention | {pending} queued messages | /next: more tasks · /first · /help"))
            notice = "Earlier output is no longer in memory; saved text logs are available only when logging was enabled." if page.get("gap") else ""
            if waiting:
                selected = waiting[0]
                notice = f"⏸ {selected.get('dut_name', '')} · {reason_label(selected.get('recovery', {}).get('issue'))}   /open {selected['task_id']} for details and recovery"
            latest = self.runtime.inbox.items[-1] if self.runtime.inbox.items else None
            if latest and latest["state"] in {"failed", "interrupted"}:
                error = latest.get("error")
                detail = error.get("message") if isinstance(error, dict) else error
                notice = "Global request failed: " + (detail or latest["state"])
            self.attention_panel.update(Text(notice))
            if self.host.snapshot()["instance"] in {"closed", "failed"}: self.exit()
        finally: self.refreshing = False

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
            if text == "/help":
                panel.append_message("/agents · /next · /first · /open TASK_ID · /cancel TASK_ID · /continue TASK_ID · /quit · Ctrl-Q: console · Drag divider / Ctrl-Left/Right: resize\n")
            elif text == "/agents":
                panel.append_message(str(self.runtime.root) + "\n" + session_summary(await asyncio.to_thread(self.runtime.list_agents)) + "\n")
            elif text in {"/next", "/first"}:
                if text == "/first" or self.has_more_tasks:
                    self.page_generation += 1
                    self.task_cursor = "" if text == "/first" else self.next_task_cursor
                    self.change_cursor = None
                    await self.refresh_global()
            elif text.startswith("/open "):
                self.open_agent(text.split(maxsplit=1)[1])
            elif text.startswith("/cancel "):
                result = await asyncio.to_thread(self.runtime.cancel_super, text.split(maxsplit=1)[1])
                panel.append_message(f"{result['task_id']}: {result['status']}\n")
            elif text.startswith("/continue "):
                task_id = text.split(maxsplit=1)[1]
                result = await asyncio.to_thread(self.runtime.continue_super, task_id)
                panel.append_message(session_summary(result) + "\n")
            elif text == "/quit": self.host.request_shutdown("operator_exit")
            elif text.startswith("/"): panel.append_message("Unknown interface command. Use /help.\n")
            else:
                await asyncio.to_thread(self.runtime.submit_input, text)
        except Exception as error: panel.append_message(f"Error: {error}\n")

    def open_agent(self, task_id):
        """Open immediately from the latest tree snapshot; fetch missing facts off the UI thread."""
        self.open_view(SuperAgentView(self.runtime, task_id, snapshot=self.agent_rows.get(task_id)))

    def on_tree_node_selected(self, event: Tree.NodeSelected):
        if event.control.id != "agent-tree" or not event.node.data: return
        value = event.node.data
        if isinstance(value, tuple):
            parent, client, child = value
            self.open_view(SubAgentView(SuperAgentView(self.runtime, parent,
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
        item = self.runtime.inbox.active
        if item: self.host.operations.cancel(item["operation_id"])

    def action_detach(self):
        if isinstance(self.screen, AgentScreen): self.screen.action_back()
        else: self.exit()

    def on_unmount(self):
        self.global_timer.stop()
        self.host.detach_control("global-tui")
        self.host.agent.suppress_tool_result_messages = self.previous_tool_suppression
        self.host.agent.suppress_human_message_echo = self.previous_human_suppression

    def _release_capture(self):
        if self.capture is not None:
            self.capture.__exit__(None, None, None)
            self.capture = None
        if self.host.snapshot()["instance"] in {"closed", "failed"}:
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
    def __init__(self, view):
        super().__init__()
        self.view = view
    def on_mount(self): self.open_view(self.view)
