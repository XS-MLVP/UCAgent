"""Interactive Global layout, persistent Agent pages and message identity routing."""
import asyncio
import json
import logging
from pathlib import Path
import pytest
from textual.widgets import Input, Tree, Static, RichLog
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.runtime.views.tasks import TaskViews
from ucagent.interfaces.terminal.tui.global_app import GlobalApp, AttachApp, AgentScreen
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
from ucagent.interfaces.terminal.tui.widgets.messages_panel import MessagesPanel
from ucagent.interfaces.terminal.presentation import format_result, format_operation
from ucagent.runtime.session import RuntimeSession
from ucagent.runtime.global_session.events import GlobalInbox, atomic_json
from test_runtime_host import make_host
from test_global_agent import runtime, start

@pytest.fixture
def global_session(runtime, tmp_path):
    host, _ = make_host(tmp_path / "global-host", mode="console", global_service=runtime)
    host.agent_sessions = runtime
    runtime.host = host
    runtime.events = host.events
    runtime.inbox = GlobalInbox(host, runtime.root, delivering=runtime.delivering)
    seen = []
    host.agent.one_loop = lambda text=None: seen.append(text)
    frontend = RuntimeSession(host, result_formatter=format_result, operation_formatter=format_operation)
    host.start()
    yield frontend, runtime, seen
    host.request_shutdown(); host.wait(3)

def test_global_shutdown_before_mount(global_session):
    """Shutdown can close a Global view before its refresh timer exists."""
    session, _, _ = global_session
    app = GlobalApp(session)
    app.on_unmount()


def panel_text(panel):
    """Read rendered Messages or original Console lines without changing either renderer."""
    if isinstance(panel, RichLog):
        return "".join(row.text + "\n" for row in panel.lines)
    state = panel.export_state()
    return "\n".join(row.plain for row in state.render_history) + state.current_line_buffer


def test_page_state_cleanup_can_run_after_release_on_another_thread(monkeypatch):
    """Releasing the last UI cache reference on another thread still closes its temporary database."""
    import sqlite3
    import sys
    import threading
    import weakref
    from ucagent.interfaces.terminal.tui.page_state import PageStateStore
    errors = []
    monkeypatch.setattr(sys, "unraisablehook", errors.append)
    store = PageStateStore()
    store.save("task/run/sub", {"draft": "Keep this draft", "messages": ["retained"]})
    assert store.load("task/run/sub") == {"draft": "Keep this draft", "messages": ["retained"]}
    connection, reference = store.connection, weakref.ref(store)
    pending = [store]
    del store
    thread = threading.Thread(target=pending.clear)
    try:
        thread.start()
        thread.join(2)
        assert not thread.is_alive() and reference() is None
        assert not errors
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")
    finally:
        connection.close()


@pytest.mark.asyncio
async def test_global_displays_backend_failure_and_accepts_next_message(global_session):
    """A failed background turn reports its cause once and leaves input usable."""
    frontend, runtime, seen = global_session
    message = "CLI configuration validation failed; no model was started"

    def fail_turn(text=None):
        """Represent failure before the backend can start a model."""
        raise RuntimeError(message)

    frontend.host.agent.one_loop = fail_turn
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        field = app.query_one("#global-input", Input)
        field.value = "hello"
        await pilot.press("enter")
        runtime.tick()
        deadline = asyncio.get_running_loop().time() + 3
        while message not in str(app.query_one("#global-attention", Static).render()):
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.to_thread(runtime.tick)
            await pilot.pause(.02)
        assert runtime.inbox.failed()
        assert message not in panel_text(app.query_one("#global-conversation", MessagesPanel))
        assert "global_message" not in panel_text(app.query_one("#global-conversation", MessagesPanel))
        frontend.host.agent.one_loop = lambda text=None: seen.append(text)
        field.value = "try again"
        await pilot.press("enter")
        runtime.tick()
        deadline = asyncio.get_running_loop().time() + 3
        while runtime.inbox.pending():
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.to_thread(runtime.tick)
            await pilot.pause(.02)
        await app.refresh_global()
        text = panel_text(app.query_one("#global-conversation", MessagesPanel))
        assert len(seen) == 1 and seen[0].endswith("try again")
        assert message not in text and "global_message" not in text
        assert message not in str(app.query_one("#global-attention", Static).render())
        assert any(message in row["text"] for row in runtime.events.read("activity", after=0)["data"])


async def wait_for_agent_messages(pilot, agent_id, expected):
    """Wait for asynchronous page delivery instead of assuming a fixed render latency."""
    deadline = asyncio.get_running_loop().time() + 3
    observed = ""
    while asyncio.get_running_loop().time() < deadline:
        await pilot.pause(.02)
        page = pilot.app.screen
        if not isinstance(page, AgentScreen) or (getattr(page.view, "sub_id", None) or page.view.task_id) != agent_id:
            continue
        panels = list(page.query(MessagesPanel))
        if panels:
            observed = panel_text(panels[0])
            if expected in observed:
                return
    pytest.fail(f"Agent {agent_id} did not display {expected!r}; observed {observed!r}")


def saved_output(runtime, agent_id):
    run = runtime.client.rows[agent_id]
    child = "stage-001-prepare-sub-001"
    run["children"] = [{"sub_id": child, "parent_id": agent_id, "profile": "default", "task_id": agent_id, "status": "running", "instruction": "Produce the verified task artifact"}]
    run["stages"] = [{"name": "prepare", "completed": False}]
    run["mission"] = {"mission_name": "Full workflow", "current_index": 0, "stages": [
        {"index": 0, "name": "prepare", "title": "prepare", "is_current": True},
        {"index": 1, "name": "later", "title": "later"}]}
    run["statistics"] = {"LLM": "super-model", "Tool Calls": 100}
    run["tools"] = [{"name": "SubAgentTool", "call_count": 4, "is_hot": False}]
    run["children"][0].update(sub_attempt=1,
        mission={"mission_name": "Full workflow", "current_index": 0,
                 "stages": [run["mission"]["stages"][0]]},
        statistics={"LLM": "sub-model", "Tool Calls": 3},
        tools=[{"name": "ReadTextFile", "call_count": 3, "is_hot": False}],
        changed_files=[{"path": "out/sub.txt"}], backend="codex")
    run.update(process_status="running", workflow="p:produce", cmd_api={"status": "running"})
    rows = [dict(id=1, task_id=agent_id, kind="message", view="activity", text="SUPER DETAILS\n"),
            dict(id=2, task_id=agent_id, sub_id=child, kind="message", view="activity", text="SUB DETAILS\n"),
            dict(id=3, task_id=agent_id, kind="log", view="system", text="SERVICE READY\n"),
            dict(id=4, task_id=agent_id, sub_id=child, kind="log", view="system", text="SUB EXECUTION LOG\n", sub_attempt=1),
            dict(id=5, task_id=agent_id, sub_id=child, kind="tool_detail", view="activity", text="Tool Result: ReadTextFile\nFILE BODY\n", sub_attempt=1),
            dict(id=6, task_id=agent_id, sub_id="plan/sibling", kind="log", view="system", text="SIBLING LOG\n", sub_attempt=1),
            dict(id=7, task_id=agent_id, kind="output", view="raw", text="RAW MODEL OUTPUT\n"),
            dict(id=8, task_id=agent_id, sub_id=child, kind="output", view="raw", text="SUB RAW OUTPUT\n", sub_attempt=1),
             dict(id=9, task_id=agent_id, kind="attention", view="activity", text="REVIEW REQUIRED\n"),
             dict(id=10, task_id=agent_id, kind="result", view="activity", text="CHECK COMPLETE\n"),
             dict(id=11, task_id=agent_id, sub_id=child, kind="call", view="activity", text="SUB TOOL STARTED\n", sub_attempt=1)]
    for row in rows:
        if row["view"] == "activity":
            row["source"] = "tool" if row["kind"] in {"tool_detail", "call", "result"} else "model"
        elif row["view"] == "system":
            row.update(source="runtime", level="INFO")
        if row.get("sub_id"):
            row.setdefault("sub_attempt", 1)
    previous = getattr(runtime.client, "cmd", None)
    def cmd(task_id, endpoint, *, params):
        """Serve bounded live events only from the requested running execution."""
        if task_id == agent_id and endpoint == "events":
            from ucagent.runtime.transcript import event_channel
            views = {"message", "console"} if params["view"] == "combined" else {params["view"]}
            selected = [row for row in rows if event_channel(row) in views and row["id"] > params["after"]
                        and row.get("sub_id", "") == params["sub_id"]
                        and row.get("sub_attempt") == params.get("sub_attempt")]
            return {"client_id": run["client_id"], "data": selected, "cursor": selected[-1]["id"] if selected else params["after"], "gap": False}
        assert previous is not None
        return previous(task_id, endpoint, params=params)
    runtime.client.cmd = cmd
    return child

@pytest.mark.asyncio
async def test_global_is_idle_and_accepts_natural_language(global_session):
    frontend, runtime, seen = global_session
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        await pilot.pause(.25)
        assert seen == [] and runtime.client.rows == {}
        assert frontend.host.agent.suppress_tool_result_messages is True
        field = app.query_one("#global-input", Input)
        field.value = "Use the producer workflow"
        await pilot.press("enter")
        runtime.tick()
        deadline = asyncio.get_running_loop().time() + 3
        while "Use the producer workflow" not in panel_text(app.query_one("#global-conversation", MessagesPanel)):
            assert asyncio.get_running_loop().time() < deadline
            await pilot.pause(.02)
        assert len(seen) == 1 and seen[0].endswith("Current request:\nUse the producer workflow")
        assert panel_text(app.query_one("#global-conversation", MessagesPanel)).count("Use the producer workflow") == 1
        assert frontend.host.snapshot()["instance"] == "ready"
    assert frontend.host.snapshot()["instance"] == "ready"
    assert frontend.host.agent.suppress_tool_result_messages is False
    assert frontend.host.agent.suppress_human_message_echo is False

@pytest.mark.asyncio
async def test_independent_super_sub_pages_and_draft(global_session):
    frontend, runtime, _ = global_session
    a = start(runtime, request_id="a")["task_id"]; b = start(runtime, independent=True, request_id="b")["task_id"]
    runtime.tick()
    child = saved_output(runtime, a); saved_output(runtime, b)
    runtime.events.append("GLOBAL CHAT\n", source="model", kind="message")
    runtime.events.append("CHILD NOISE\n", source="agent", kind="message", scope="task")
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        await asyncio.wait_for(app.refresh_global(), timeout=5)
        text = panel_text(app.query_one("#global-conversation", MessagesPanel))
        assert "GLOBAL CHAT" in text and "CHILD NOISE" not in text
        node = app.query_one("#agent-tree", Tree).root.children[0]
        assert "Running" in node.label.plain and "produce" in node.label.plain
        assert "\n" not in node.label.plain
        assert node.children[0].label.plain == "Running · 1-prepare-1"
        app.open_agent(a)
        await wait_for_agent_messages(pilot, a, "SUPER DETAILS")
        assert isinstance(app.screen, AgentScreen)
        assert "SUPER DETAILS" in panel_text(app.screen.query_one("#messages-panel", MessagesPanel))
        from xml.etree import ElementTree
        ElementTree.fromstring(app.export_screenshot())  # ANSI logs cannot leak invalid control bytes.
        app.screen.query_one("#console-input", Input).value = "saved draft"
        app.screen.action_back()
        await pilot.pause(.1)
        app.open_agent(b)
        await wait_for_agent_messages(pilot, b, "SUPER DETAILS")
        assert app.screen.query_one("#console-input", Input).value == ""
        app.screen.action_back()
        app.open_agent(a)
        await wait_for_agent_messages(pilot, a, "SUPER DETAILS")
        assert app.screen.query_one("#console-input", Input).value == "saved draft"
        app.open_view(SubAgentView(SuperAgentView(runtime.task_views, a), child))
        await wait_for_agent_messages(pilot, child, "SUB DETAILS")
        text = panel_text(app.screen.query_one("#messages-panel", MessagesPanel))
        assert "SUB DETAILS" in text and "SUPER DETAILS" not in text
        assert "Produce the verified task artifact" not in str(app.screen.query_one("#task-detail", Static).render())
        assert len(runtime.client.rows) == 2

@pytest.mark.asyncio
@pytest.mark.parametrize("navigation", ["keyboard", "mouse"])
@pytest.mark.parametrize("completed", [False, True])
@pytest.mark.parametrize("size", [(80, 24), (120, 38)])
async def test_agent_footer_returns_to_previous_screen(global_session, navigation, completed, size):
    """Visible footer clicks and Escape preserve nested navigation and input drafts."""
    from textual.widgets import Footer

    frontend, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]
    runtime.tick()
    child = saved_output(runtime, agent_id)
    if completed:
        runtime.client.rows[agent_id].update(process_status="stopped", task_outcome="succeeded")
        runtime.client.rows[agent_id]["children"][0]["status"] = "verified"
    app = GlobalApp(frontend)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        global_page = app.screen
        app.query_one("#global-input", Input).value = "global draft"
        app.open_agent(agent_id)
        await wait_for_agent_messages(pilot, agent_id, "SUPER DETAILS")
        super_page = app.screen
        super_page.query_one("#console-input", Input).value = "super draft"
        app.open_view(SubAgentView(super_page.view, child))
        await wait_for_agent_messages(pilot, child, "SUB DETAILS")
        for previous in (super_page, global_page):
            deadline = asyncio.get_running_loop().time() + 3
            back = None
            while back is None or not back.region.width:
                footer = app.screen.query_one("#agent-footer", Footer)
                back = next((key for key in footer.query("FooterKey") if key.key == "escape"), None)
                if back is None or not back.region.width:
                    assert asyncio.get_running_loop().time() < deadline, "Agent footer did not lay out its Back binding"
                    await pilot.pause(.01)
            assert back.key == "escape" and back.key_display == "ESC"
            assert back.description == "Back"
            assert back.region.x < size[0] // 2 and back.region.y == size[1] - 1
            if navigation == "keyboard":
                await pilot.press("escape")
            else:
                assert await pilot.click(back)
            await pilot.pause()
            assert app.screen is previous
        assert super_page.query_one("#console-input", Input).value == "super draft"
        assert app.query_one("#global-input", Input).value == "global draft"


@pytest.mark.asyncio
@pytest.mark.parametrize("navigation", ["keyboard", "mouse"])
@pytest.mark.parametrize("role", ["super", "sub"])
async def test_attach_only_opens_an_existing_view(global_session, navigation, role):
    """Returning from an attached Super/Sub closes its UI without stopping the task."""
    _, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]
    runtime.tick()
    child = saved_output(runtime, agent_id)
    view = SuperAgentView(runtime.task_views, agent_id)
    if role == "sub":
        view = SubAgentView(view, child)
    app = AttachApp(view)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_agent_messages(pilot, child if role == "sub" else agent_id,
                                      "SUB DETAILS" if role == "sub" else "SUPER DETAILS")
        await pilot.pause()
        assert len(runtime.client.rows) == 1
        if role == "sub":
            if navigation == "keyboard":
                await pilot.press("escape")
            else:
                assert await pilot.click("#agent-back")
            await wait_for_agent_messages(pilot, agent_id, "SUPER DETAILS")
        await pilot.press("escape")
        assert app.is_running and app.screen.is_task_root
        assert not app.screen.query("#agent-tree")
        if navigation == "keyboard":
            await pilot.press("ctrl+q")
        else:
            assert await pilot.click("#agent-back")
        await pilot.pause()
        assert not app.is_running
    assert runtime.agent_status(agent_id)["status"] == "running"


@pytest.mark.asyncio
async def test_interrupt_targets_the_visible_agent(global_session):
    """Ctrl-C from a Super page never interrupts Global's separate conversation."""
    frontend, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]; runtime.tick(); saved_output(runtime, agent_id)
    calls = []
    class View(SuperAgentView):
        def cancel_operation(self):
            calls.append(self.task_id)
            return {"cancelled": True}
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.open_view(View(runtime.task_views, agent_id))
        page = app.screen
        assert page.view.task_id == agent_id
        async with asyncio.timeout(5):
            while app.screen is not page or not page.snapshot_data or page.snapshot_data.get("readonly"):
                await pilot.pause(.02)
        await pilot.press("ctrl+c")
        async with asyncio.timeout(5):
            while not calls:
                await pilot.pause(.02)
        assert calls == [agent_id]
        assert frontend.host.snapshot()["instance"] == "ready"
        assert runtime.agent_status(agent_id)["status"] == "running"


def test_global_input_echo_does_not_change_model_history():
    """The TUI echoes input on admission; model history still retains the real Human message."""
    from types import SimpleNamespace
    from langchain_core.messages import HumanMessage, AIMessage
    from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
    backend = UCAgentLangChainBackend.__new__(UCAgentLangChainBackend)
    backend.vagent = SimpleNamespace(suppress_human_message_echo=True)
    human = HumanMessage(content="one user request")
    assert backend.format_message(human) == "" and human.content == "one user request"
    assert "model reply" in backend.format_message(AIMessage(content="model reply"))
    backend.vagent.suppress_human_message_echo = False
    assert "one user request" in backend.format_message(human)


@pytest.mark.asyncio
async def test_inflight_refresh_can_finish_after_view_detaches(global_session, monkeypatch):
    """A transport response racing with TUI removal cannot query a destroyed screen."""
    import asyncio
    import threading
    frontend, runtime, _ = global_session
    app = GlobalApp(frontend)
    entered, release = threading.Event(), threading.Event()
    original = runtime.list_agents
    def slow_snapshot(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return original()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause(.3)
        app.global_timer.stop()
        monkeypatch.setattr(runtime, "list_agents", slow_snapshot)
        app.change_cursor = None
        refresh = asyncio.create_task(app.refresh_global())
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            await app.conversation_panel.remove()
        finally:
            release.set()
        await refresh
        assert frontend.host.snapshot()["instance"] == "ready"


@pytest.mark.asyncio
async def test_execution_layout_splitters_and_global_remain_independent(global_session):
    """Both execution pages retain the established layout, with page-local resizing."""
    from ucagent.interfaces.terminal.tui.widgets import TaskPanel, ConsoleWidget, StatusBar
    frontend, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]; runtime.tick(); child = saved_output(runtime, agent_id)
    app = GlobalApp(frontend)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(.3)
        await pilot.press("ctrl+left", "ctrl+h")
        assert app.query_one("#agent-tree", Tree).region.width == 42
        global_regions = {key: app.query_one(key).region for key in
                          ("#global-conversation", "#agent-tree", "#global-input")}
        app.open_agent(agent_id)
        await wait_for_agent_messages(pilot, agent_id, "SUPER DETAILS")
        parent = app.screen
        for selector, widget_type in (("#task-panel", TaskPanel), ("#messages-panel", MessagesPanel),
                                      ("#console", ConsoleWidget), ("#status-bar", StatusBar)):
            assert isinstance(parent.query_one(selector), widget_type)
        mission = parent.query_one(TaskPanel)
        messages = parent.query_one(MessagesPanel)
        console = parent.query_one(ConsoleWidget)
        assert mission.border_title == "Mission" and console.border_title == "Console"
        assert mission.region.width == 84
        assert messages.region.x > mission.region.right
        assert console.region.y > mission.region.bottom and console.region.width == 160
        assert parent.query_one(StatusBar).region.y == 46
        assert parent.query_one("#agent-footer").region.y == 47
        await pilot.press("ctrl+left", "ctrl+up")
        await pilot.pause()
        assert parent.task_width == 82 and parent.console_height == 26
        splitter = parent.query_one("#split-task").region
        await pilot.mouse_down(offset=(splitter.x, splitter.y + 2))
        await pilot.hover(offset=(splitter.x - 6, splitter.y + 2))
        await pilot.mouse_up(offset=(splitter.x - 6, splitter.y + 2))
        horizontal = parent.query_one("#split-console").region
        await pilot.mouse_down(offset=(10, horizontal.y))
        await pilot.hover(offset=(10, horizontal.y + 3))
        await pilot.mouse_up(offset=(10, horizontal.y + 3))
        await pilot.pause()
        assert mission.region.width == 76 and parent.console_height == 23
        app.open_view(SubAgentView(parent.view, child))
        await pilot.pause(.3)
        assert app.screen.task_width == 84 and app.screen.console_height == 24
        assert isinstance(app.screen.query_one(TaskPanel), TaskPanel)
        assert isinstance(app.screen.query_one(ConsoleWidget), ConsoleWidget)
        assert app.screen.query_one(StatusBar).region.y == 46
        assert app.screen.query_one("#agent-footer").region.y == 47
        await pilot.press("ctrl+right", "ctrl+down", "escape")
        assert app.screen is parent and parent.task_width == 76 and parent.console_height == 23
        await pilot.press("escape")
        assert all(app.query_one(key).region == region for key, region in global_regions.items())
        assert not app.screen.query("#task-panel")
        app.open_agent(agent_id)
        await pilot.pause()
        assert app.screen is parent and mission.region.width == 76


@pytest.mark.asyncio
async def test_execution_history_completion_and_console_are_page_local(global_session):
    """Commands target Super, Sub instructions route through it, and Global stays separate."""
    from ucagent.interfaces.terminal.tui.widgets import ConsoleWidget
    frontend, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]; runtime.tick(); child = saved_output(runtime, agent_id)
    import shlex
    calls = []
    events = runtime.client.cmd

    def cmd(task, endpoint, *, params, method="GET", body=None):
        """Observe real command routing, including the execution and Sub attempt guards."""
        if endpoint == "events":
            return events(task, endpoint, params=params)
        assert task == agent_id and endpoint == "cmd" and method == "POST"
        calls.append((shlex.split(body["cmd"]), params, body["session_id"]))
        return {"state": "queued"}

    runtime.client.cmd = cmd
    class View(SuperAgentView):
        def snapshot(self):
            return {**super().snapshot(), "readonly": False,
                    "commands": [{"name": "status", "aliases": ["st"]}]}
    app = GlobalApp(frontend)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(.3)
        app.open_view(View(runtime.task_views, agent_id))
        await wait_for_agent_messages(pilot, agent_id, "SUPER DETAILS")
        parent = app.screen
        field = parent.query_one("#console-input", Input)
        deadline = asyncio.get_running_loop().time() + 3
        while "status" not in parent.command_names():
            assert asyncio.get_running_loop().time() < deadline, "Live command list did not publish 'status'"
            await pilot.pause(.02)
        assert app.focused is field
        field.value = "stat"
        await pilot.press("tab")
        assert field.value == "status"
        await pilot.press("enter")
        field.value = "consider the timing constraint"
        await pilot.press("enter", "up")
        assert field.value == "consider the timing constraint"
        await pilot.press("up")
        assert field.value == "status"
        await pilot.press("down", "down")
        assert field.value == ""
        assert [row[0] for row in calls] == [["status"], ["workflow_message", "consider the timing constraint"]]
        assert calls[0][2] == calls[1][2] == parent.view.session_id
        assert calls[0][1] == {"expected_client_id": parent.snapshot_data["client_id"]}
        app.open_view(SubAgentView(parent.view, child))
        await wait_for_agent_messages(pilot, child, "FILE BODY")
        sub = app.screen
        sub_field = sub.query_one("#console-input", Input)
        await pilot.press("up")
        assert sub_field.value == ""
        sub_field.value = "add boundary cases"
        await pilot.press("enter", "up")
        assert sub_field.value == "add boundary cases"
        assert calls[-1] == (["workflow_message", f"Regarding Sub {child}: add boundary cases"],
                              {"expected_client_id": parent.snapshot_data["client_id"], "guide_sub": child, "attempt": 1},
                              sub.view.session_id)
        assert parent.view.session_id != sub.view.session_id
        assert sub.history == ["add boundary cases"]
        assert parent.history == ["status", "consider the timing constraint"]
        assert "SERVICE READY" in "".join(x.payload for x in parent.query_one(ConsoleWidget).export_state().entries)
        assert "SERVICE READY" not in "".join(x.payload for x in sub.query_one(ConsoleWidget).export_state().entries)
        assert "consider the timing constraint" not in frontend.render_console_entries_since()
        await pilot.press("escape", "escape")
        assert not app.history
        assert "add boundary cases" not in panel_text(app.query_one("#global-conversation", MessagesPanel))


@pytest.mark.asyncio
async def test_execution_help_and_theme_preserve_the_page_and_draft(global_session):
    """The old help/theme controls remain usable on an attached Agent screen."""
    from ucagent.interfaces.terminal.tui.screens import ThemePickerScreen
    _, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]; runtime.tick(); saved_output(runtime, agent_id)
    app = AttachApp(SuperAgentView(runtime.task_views, agent_id))
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(.3)
        page = app.screen
        field = page.query_one("#console-input", Input)
        field.value = "unfinished instruction"
        await pilot.press("f1")
        assert page.query("#help-overlay")
        await pilot.press("escape")
        assert not page.query("#help-overlay") and app.screen is page
        assert field.value == "unfinished instruction"
        original_theme = app.theme
        await pilot.press("ctrl+t")
        assert isinstance(app.screen, ThemePickerScreen)
        modal = app.screen.query_one("#theme-picker")
        assert modal.region.width == 34 and modal.region.x == 63
        assert app.screen.styles.background.a == 0
        await pilot.press("down", "escape")
        assert app.theme == original_theme and app.screen is page
        assert field.value == "unfinished instruction"


@pytest.mark.asyncio
async def test_super_and_sub_missions_console_and_details_are_scoped(global_session):
    """Execution pages retain the familiar sections and route telemetry by owner."""
    from ucagent.interfaces.terminal.tui.widgets import ConsoleWidget
    frontend, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]
    runtime.tick()
    child = saved_output(runtime, agent_id)
    app = GlobalApp(frontend)
    def rendered(page, selector):
        return str(page.query_one(selector, Static).render())
    def console(page):
        return "".join(row.payload for row in page.query_one(ConsoleWidget).export_state().entries)
    async def wait_for_stage(pilot, page, name):
        """Stage snapshots and message pages arrive independently; await both projections."""
        deadline = asyncio.get_running_loop().time() + 3
        while name not in rendered(page, "#task-list"):
            assert asyncio.get_running_loop().time() < deadline, rendered(page, "#task-list")
            await pilot.pause(.02)

    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(.2)
        app.open_agent(agent_id)
        await wait_for_agent_messages(pilot, agent_id, "SUPER DETAILS")
        parent = app.screen
        await wait_for_stage(pilot, parent, "later")
        assert "later" in rendered(parent, "#task-list")
        assert not parent.query("#daemon-cmds")
        assert "Produce the verified task artifact" not in rendered(parent, "#task-detail")
        assert "SubAgentTool(4)" in rendered(parent, "#tool-status")
        assert "super-model" in rendered(parent, "#status-summary")
        messages = panel_text(parent.query_one(MessagesPanel))
        assert "SUPER DETAILS" in messages and "SUB DETAILS" not in messages
        assert "FILE BODY" not in messages
        assert "SERVICE READY" in console(parent)
        assert "SUB EXECUTION LOG" not in console(parent) and "SIBLING LOG" not in console(parent)
        app.open_view(SubAgentView(parent.view, child))
        await wait_for_agent_messages(pilot, child, "FILE BODY")
        sub = app.screen
        await wait_for_stage(pilot, sub, "prepare")
        assert "prepare" in rendered(sub, "#task-list") and "later" not in rendered(sub, "#task-list")
        assert not sub.query("#daemon-cmds")
        assert "Produce the verified task artifact" not in rendered(sub, "#task-detail")
        assert "ReadTextFile(3)" in rendered(sub, "#tool-status")
        assert "SubAgentTool" not in rendered(sub, "#tool-status")
        assert "sub-model" in rendered(sub, "#status-summary")
        assert "super-model" not in rendered(sub, "#status-summary")
        assert "out/sub.txt" in rendered(sub, "#changed-files")
        assert "FILE BODY" in panel_text(sub.query_one(MessagesPanel))
        assert "SUB EXECUTION LOG" in console(sub)
        assert "SERVICE READY" not in console(sub) and "SIBLING LOG" not in console(sub)


def test_sub_retry_changes_stream_and_filters_previous_attempt():
    """Retrying a logical task starts a clean display and does not replay prior logs."""
    from types import SimpleNamespace
    child = {"sub_id": "stage-001-prepare-sub-001", "sub_attempt": 1, "statistics": {"Tool Calls": 2}}
    events = [{"sub_id": child["sub_id"], "sub_attempt": i, "kind": "console"} for i in (1, 2)]
    child["client_id"] = "client-1"
    def task(task_id):
        """Expose the current attempt with distinct parent telemetry."""
        return {"task_id": task_id, "client_id": "client-1", "cmd_api": {"status": "running"},
                "children": [child], "statistics": {"Tool Calls": 999}}
    def read_events(task_id, **params):
        """Apply the requested attempt before pagination, just like EventBuffer."""
        return {"client_id": "client-1", "cursor": 2,
                "data": [row for row in events if row["sub_attempt"] == params["sub_attempt"]]}
    client = SimpleNamespace(task=task, sub_status=lambda key, *_: task(key), events_page=read_events)
    parent = SuperAgentView(TaskViews(client), "super")
    view = SubAgentView(parent, child["sub_id"])
    first = view.snapshot()
    assert len(view.events_since()["data"]) == 1
    child.update(sub_attempt=2, statistics={"Tool Calls": 0})
    second = view.snapshot()
    assert first["stream_id"] != second["stream_id"]
    assert second["statistics"]["Tool Calls"] == 0
    assert view.events_since()["data"] == [events[1]]


@pytest.mark.asyncio
async def test_global_shows_preparation_without_changing_execution_layout(global_session):
    """Display DUT/workflow/progress before a Super process exists."""
    frontend, runtime, _ = global_session
    agent_id = start(runtime)["task_id"]
    name = Path(runtime.client.rows[agent_id]["workspace_dir"]).name
    runtime.client.rows[agent_id].update(process_status="preparing", preparation_progress="Exporting simulator interface")
    runtime.events.append("Exporting simulator interface", source="global", kind="preparation")
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        tree = app.query_one("#agent-tree", Tree)
        deadline = asyncio.get_running_loop().time() + 3
        while not tree.root.children:
            if asyncio.get_running_loop().time() >= deadline:
                pytest.fail(f"Agent {agent_id} did not appear in the Global tree")
            await pilot.pause(.02)
        node = tree.root.children[0]
        assert "Preparing" in node.label.plain and name in node.label.plain
        assert node.data == agent_id
        assert node.children[0].label.plain == "Exporting simulator interface"
        assert "Exporting simulator interface" not in panel_text(app.query_one("#global-conversation", MessagesPanel))


@pytest.mark.asyncio
async def test_global_user_messages_end_before_streamed_reply(global_session):
    """Complete input events delimit turns without splitting model chunks into lines."""
    frontend, runtime, _ = global_session
    runtime.events.append("old incomplete reply", kind="message")
    runtime.inbox.submit("verify Adder")
    runtime.events.append("[Global] checking ", kind="message")
    runtime.events.append("Adder", kind="message")
    runtime.events.append(" now\n", kind="message")
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        panel = app.query_one("#global-conversation", MessagesPanel)
        expected = "old incomplete reply\n[You] verify Adder\n[Global] checking Adder now"
        deadline = asyncio.get_running_loop().time() + 3
        # Event polling and message rendering finish on separate asynchronous ticks.
        while expected not in (text := panel_text(panel)):
            if asyncio.get_running_loop().time() >= deadline:
                break
            await pilot.pause(.02)
        assert expected in text


@pytest.mark.asyncio
async def test_console_preserves_draft_scroll_and_clear_without_tabs(global_session):
    """The single system Console retains scrolling and drafts without an HTTP category."""
    from textual.widgets import Tabs
    from ucagent.interfaces.terminal.tui.widgets.console import ConsoleWidget
    _, runtime, _ = global_session
    task = start(runtime)["task_id"]
    saved_output(runtime, task)
    app = AttachApp(SuperAgentView(runtime.task_views, task))
    async with app.run_test(size=(140, 44)) as pilot:
        await wait_for_agent_messages(pilot, task, "SUPER DETAILS")
        page, console = app.screen, app.screen.query_one(ConsoleWidget)
        field = page.query_one("#console-input", Input)
        assert not list(console.query(Tabs))
        assert "SERVICE READY" in panel_text(console._output_log())
        assert "SUPER DETAILS" not in panel_text(console._output_log())
        field.value = "unfinished guidance"
        console.append_output("".join(f"line {i}\n" for i in range(100)), sync_to_console=False)
        await pilot.pause()
        console.page_scroll(-50, auto_enter=True)
        await pilot.pause()
        position = console._get_scrollable().scroll_y
        assert console._manual_scroll
        console.append_output("new system line\n", sync_to_console=False)
        await pilot.pause()
        assert console._get_scrollable().scroll_y == position
        assert field.value == "unfinished guidance"
        log = console._output_log()
        console.action_exit_page_mode()
        await pilot.pause()
        assert not console._manual_scroll and log.auto_scroll
        console.action_console_page_prev()
        assert console._manual_scroll and not log.auto_scroll
        from textual.events import MouseScrollUp
        console.action_exit_page_mode()
        await pilot.pause(0.2)
        position = log.scroll_target_y
        log.post_message(MouseScrollUp(log, 0, 0, 0, 0, 0, False, False, False))
        await pilot.pause(0.2)
        assert console._manual_scroll and not log.auto_scroll
        assert log.scroll_target_y == position - 1
        console.clear_output(sync_to_console=False)
        await page.refresh_view()
        assert panel_text(console._output_log()) == ""
        assert not list(console.query(Tabs))


def test_super_live_events_keep_generation_per_view():
    """Reading one live view cannot overwrite another view's restart cursor."""
    calls = []
    def cmd(task_id, endpoint, *, params):
        """Return distinct generation markers to expose cross-view coupling."""
        calls.append(dict(params))
        return {"client_id": "client-1", "data": [], "cursor": params["after"], "generation": params["view"] + "-generation"}
    client = MasterTaskClient("http://unused.invalid")
    client.cmd = cmd
    client.task = lambda task: {"task_id": task, "client_id": "client-1", "cmd_api": {"status": "running"}}
    provider = TaskViews(client)
    view = SuperAgentView(provider, "task-1")
    view.events_since(0, view="activity")
    view.events_since(0, view="raw")
    view.events_since(7, view="activity")
    assert calls[-1] == {"view": "activity", "after": 7, "sub_id": "", "generation": "activity-generation",
                         "expected_client_id": "client-1"}


@pytest.mark.asyncio
@pytest.mark.parametrize("sub", [False, True])
async def test_messages_and_console_route_each_event_once(global_session, sub):
    """Each Agent owns its transcript; diagnostics cannot contain its tools or model body."""
    from ucagent.interfaces.terminal.tui.widgets import ConsoleWidget
    _, runtime, _ = global_session
    task = start(runtime)["task_id"]
    child = saved_output(runtime, task)
    parent = SuperAgentView(runtime.task_views, task)
    app = AttachApp(SubAgentView(parent, child) if sub else parent)
    async with app.run_test(size=(140, 44)) as pilot:
        await wait_for_agent_messages(pilot, child if sub else task, "SUB DETAILS" if sub else "SUPER DETAILS")
        page, console = app.screen, app.screen.query_one(ConsoleWidget)
        messages = panel_text(page.query_one("#messages-panel", MessagesPanel))
        logs = panel_text(console._output_log())
        assert "SUB DETAILS" not in logs and "SUPER DETAILS" not in logs
        assert "SUB TOOL STARTED" not in logs and "FILE BODY" not in logs
        if sub:
            assert messages.count("SUB DETAILS") == 1 and messages.count("FILE BODY") == 1
            assert "SUB TOOL STARTED" in messages
            assert "SUPER DETAILS" not in messages and "CHECK COMPLETE" not in messages
            assert "REVIEW REQUIRED" not in messages + logs
        else:
            assert messages.count("SUPER DETAILS") == 1 and "SUB DETAILS" not in messages
            assert "REVIEW REQUIRED" not in messages and "REVIEW REQUIRED" in logs
            assert "CHECK COMPLETE" in messages and "FILE BODY" not in messages
        await page.refresh_view()
        assert panel_text(page.query_one("#messages-panel", MessagesPanel)) == messages
        assert panel_text(console._output_log()) == logs


@pytest.mark.asyncio
async def test_global_split_drag_keys_and_viewport_bounds(global_session):
    """Global columns resize with mouse or keys and remain usable in a small viewport."""
    frontend, runtime, _ = global_session
    task_id = start(runtime)["task_id"]
    runtime.tick()
    saved_output(runtime, task_id)
    sub_id = "stage-003-build-dut-sub-002"
    runtime.client.rows[task_id]["children"][0].update(sub_id=sub_id, stage_index=2)
    runtime.client.rows[task_id]["children"][0]["mission"]["stages"] = [
        {"index": 2, "name": "build-dut", "title": "Build DUT"}]
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        await app.refresh_global()
        await pilot.pause()
        tree = app.query_one("#agent-tree", Tree)
        assert tree.root.children[0].children[0].label.plain == "Running · 3-build-dut-2"
        assert tree.root.children[0].children[0].data[-1] == sub_id
        messages = app.query_one("#global-conversation", MessagesPanel)
        assert tree.region.width == 38
        divider = app.query_one("#global-split").region
        await pilot.mouse_down(offset=(divider.x, divider.y + 2))
        await pilot.hover(offset=(divider.x - 8, divider.y + 2))
        await pilot.mouse_up(offset=(divider.x - 8, divider.y + 2))
        await pilot.pause()
        assert tree.region.width == 46
        await pilot.press("ctrl+right", "ctrl+l")
        assert tree.region.width == 42
        await pilot.press("ctrl+left", "ctrl+h")
        assert tree.region.width == 46
        app.tree_width = 10000
        await pilot.pause()
        assert messages.region.width >= 30 and tree.region.right <= 120
        app.tree_width = -10000
        await pilot.pause()
        assert tree.region.width == 20
        await pilot.resize_terminal(45, 24)
        app.tree_width = 10000
        await pilot.pause()
        assert messages.region.width >= 20 and tree.region.width >= 20
        assert tree.region.right <= 45
        await pilot.resize_terminal(18, 20)
        await pilot.pause()
        assert messages.region.width > 0 and tree.region.width > 0
        assert tree.region.right <= 18
        await pilot.resize_terminal(120, 38)
        app.query_one("#global-input", Input).value = "/help"
        await pilot.press("enter")
        assert "resize" in panel_text(messages)
        width = tree.region.width
        app.open_agent(task_id)
        await wait_for_agent_messages(pilot, task_id, "SUPER DETAILS")
        assert app.screen.query_one("#sub-tree", Tree).root.children[0].label.plain == "Running · 3-build-dut-2"
        assert app.screen.query_one("#sub-tree", Tree).root.children[0].data[-1] == sub_id
        await pilot.press("escape")
        assert tree.region.width == width


@pytest.mark.asyncio
async def test_global_messages_only_include_conversation_and_published_thinking(global_session):
    """Filter by producer semantics, preserving model text that happens to mention log labels."""
    from ucagent.util.log import info
    from ucagent.util.output import output_context
    frontend, runtime, _ = global_session
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.global_timer.stop()
        runtime.inbox.submit("Verify the module")
        with output_context(source="tool"):
            info("TOOL DIAGNOSTIC")
        with output_context(source="backend", kind="log"):
            info("BACKEND DIAGNOSTIC")
        with frontend.host.capture_output():
            logging.getLogger("uvicorn.error").warning("SERVICE DIAGNOSTIC")
        with output_context(source="backend", kind="reasoning"):
            frontend.host.message_echo("[Thinking] inspect the requirements", end="")
        with output_context(source="backend", kind="message"):
            frontend.host.message_echo("\n[Global] The literal [INFO] and global_message are in the design. ", end="")
            frontend.host.message_echo("Checking now.")
        runtime.events.append("TOOL RESULT", source="tool", kind="result")
        runtime.events.append("global_message: succeeded", source="command", kind="result", level="INFO")
        runtime.events.append("AUTOMATIC NOTICE", source="global", kind="turn_finished")
        runtime.events.append("PREPARATION LOG", source="global", kind="preparation")
        runtime.events.append("OTHER INSTANCE", source="model", kind="message", scope="process")
        runtime.events.append("PRIVATE SYSTEM INPUT", source="model", kind="message", message_role="system")
        runtime.events.append("CLI INPUT COPY", source="backend", kind="message", message_role="user")
        await app.refresh_global()
        await pilot.pause()
        text = panel_text(app.query_one("#global-conversation", MessagesPanel))
        assert "[You] Verify the module\n[Thinking] inspect the requirements" in text
        assert "[Global] The literal [INFO] and global_message are in the design. Checking now." in text
        for hidden in ("TOOL DIAGNOSTIC", "BACKEND DIAGNOSTIC", "SERVICE DIAGNOSTIC", "TOOL RESULT",
                       "global_message: succeeded", "AUTOMATIC NOTICE", "PREPARATION LOG", "OTHER INSTANCE",
                       "PRIVATE SYSTEM INPUT", "CLI INPUT COPY"):
            assert hidden not in text
        activity = "".join(row["text"] for row in runtime.events.read("activity", after=0)["data"])
        assert "TOOL DIAGNOSTIC" not in activity and "global_message: succeeded" in activity
        assert any("TOOL DIAGNOSTIC" in row["text"] for row in runtime.events.read("system")["data"])
        system = "".join(row["text"] for row in runtime.events.read("system", after=0)["data"])
        assert "SERVICE DIAGNOSTIC" in system
        await app.refresh_global()
        await pilot.pause()
        assert panel_text(app.query_one("#global-conversation", MessagesPanel)) == text


@pytest.mark.asyncio
async def test_historical_sub_selection_is_readonly_and_keeps_original_client(global_session):
    """Identical sub IDs from two executions open separate pages and never mix their logs."""
    import copy
    frontend, runtime, _ = global_session
    task_id = start(runtime)["task_id"]
    runtime.tick()
    sub_id = saved_output(runtime, task_id)
    task = runtime.client.rows[task_id]
    old = copy.deepcopy(task["children"][0])
    old.update(client_id="client-1", historical=True, readonly=True, connected=False,
               status="verified", state="verified", summary="Original result")
    task.update(client_id="client-2")
    prior = runtime.client.request
    event_reads = []

    def request(method, path, *, body=None, params=None):
        """Use the archived transcript for exactly the selected historical execution."""
        if path.endswith("/subs"):
            return {"subs": [{key: old[key] for key in ("sub_id", "client_id", "status", "sub_attempt")}], "cursor": "old", "has_more": False}
        if path.endswith("/execution/client-1"):
            return {"task": {**task, "client_id": "client-1", "process_status": "stopped",
                             "children": [old], "cmd_api": {}}}
        if "/sub/client-1/" in path:
            return {"sub": old}
        if path.endswith("/events"):
            if not params.get("sub_id"):
                return {"available": True, "data": [], "cursor": 0, "has_more": False}
            event_reads.append(dict(params))
            text = "Message from client-1" if params["view"] == "message" else "Saved command from client-1"
            return {"available": True, "data": [{"id": 1, "text": text}], "cursor": 1, "has_more": False}
        return prior(method, path, body=body, params=params)

    def cmd(task_id, endpoint, *, params):
        """Only the current execution supplies live events."""
        row = {"id": 1, "sub_id": sub_id, "sub_attempt": 1, "client_id": "client-2",
               "view": "activity", "kind": "message", "source": "model", "text": "Message from client-2\n"}
        selected = params["sub_id"] == sub_id and params["view"] == "message" and params["after"] == 0
        return {"data": [row] if selected else [], "cursor": 1, "has_more": False, "client_id": "client-2"}

    runtime.client.request = request
    runtime.client.cmd = cmd
    app = GlobalApp(frontend)
    async with app.run_test(size=(140, 46)) as pilot:
        await app.refresh_global()
        app.open_agent(task_id)
        await pilot.pause(.2)
        parent_page = app.screen
        await parent_page.refresh_snapshot()
        tree = parent_page.query_one("#sub-tree", Tree)
        old_node = next(node for node in tree.root.children if node.data == ("client-1", sub_id))
        assert any(node.data == ("client-2", sub_id) for node in tree.root.children)
        assert "Verified" in old_node.label.plain
        await parent_page.on_tree_node_selected(Tree.NodeSelected(old_node))
        await wait_for_agent_messages(pilot, sub_id, "Original result")
        old_page = app.screen
        assert old_page.snapshot_data["readonly"] and not old_page.snapshot_data["connected"]
        text = panel_text(old_page.messages_panel)
        assert text.count("Message from client-1") == 1 and "Message from client-2" not in text
        assert len(event_reads) == 2
        assert {row["view"] for row in event_reads} == {"message", "console"}
        assert all(row["client_id"] == "client-1" and row["sub_id"] == sub_id
                   and row["sub_attempt"] == 1 for row in event_reads)
        console = panel_text(old_page.console_panel._output_log())
        assert "Saved command from client-1" in console and "Message from client-1" not in console
        await pilot.pause(1.1)
        assert sum(row["client_id"] == "client-1" for row in event_reads) == 2
        with pytest.raises(ValueError, match="read-only"):
            old_page.view.submit_input("do not send to replacement")
        await pilot.press("escape")
        await pilot.pause(.2)
        assert app.screen.snapshot_data["client_id"] == "client-1"
        assert app.screen.snapshot_data["readonly"]
        with pytest.raises(ValueError, match="read-only"):
            app.screen.view.submit_input("stop", command=True)
        archived = app.screen
        saved_node = next(node for node in archived.query_one("#sub-tree", Tree).root.children
                          if node.data == ("client-1", sub_id))
        await archived.on_tree_node_selected(Tree.NodeSelected(saved_node))
        await pilot.pause(.2)
        assert app.screen is old_page
        assert panel_text(old_page.messages_panel).count("Original result") == 1
        assert sum(row["client_id"] == "client-1" for row in event_reads) == 2
        await pilot.press("escape")
        assert app.screen is archived
        await pilot.press("escape")
        assert len(app.screen_stack) == 1
        app.open_agent(task_id)
        await pilot.pause(.2)
        current = app.screen
        await current.refresh_snapshot()
        assert current.snapshot_data["client_id"] == "client-2"
        new_node = next(node for node in current.query_one("#sub-tree", Tree).root.children
                        if node.data == ("client-2", sub_id))
        await current.on_tree_node_selected(Tree.NodeSelected(new_node))
        await wait_for_agent_messages(pilot, sub_id, "Message from client-2")
        assert app.screen is not old_page
        assert "Message from client-1" not in panel_text(app.screen.messages_panel)


@pytest.mark.parametrize("empty", [False, True])
def test_sub_relaunch_between_snapshot_and_event_query_uses_original_cursor(empty):
    """A proxy switch cannot feed new-client messages or cursors into a pinned Sub page."""
    old_row = {"sub_id": "same-id", "sub_attempt": 1, "client_id": "old", "id": 8}
    new_row = {**old_row, "client_id": "new", "id": 500}
    requests = []

    def unavailable(method, path, *, params):
        """Report the original live stream as ended without serving replacement events."""
        if path.endswith("/subs"):
            return {"subs": [], "cursor": "", "has_more": False}
        requests.append(params)
        return {"available": False, "data": [], "cursor": params["after"]}

    client = MasterTaskClient("http://unused.invalid")
    client.request = unavailable
    client.cmd = lambda task, path, **kwargs: {"data": [] if empty else [new_row], "cursor": 500, "client_id": "new"}
    client.task = lambda task: {"task_id": task, "client_id": "old", "cmd_api": {"status": "running"},
                                "children": [{"sub_id": "same-id", "client_id": "old", "sub_attempt": 1}]}
    client.sub_status = lambda task, *_: client.task(task)
    provider = TaskViews(client)
    parent = SuperAgentView(provider, "task")
    sub = SubAgentView(parent, "same-id")
    sub.snapshot()
    page = sub.events_since(7)
    assert page == {"available": False, "data": [], "cursor": 7}
    assert requests == [{"client_id": "old", "after": 7, "view": "combined",
                         "sub_id": "same-id", "sub_attempt": 1}]


@pytest.mark.asyncio
async def test_navigation_uses_tree_snapshot_and_hidden_page_stops_polling(global_session, monkeypatch):
    """Opening an Agent never performs status I/O on the UI thread; retained hidden pages are idle."""
    import threading
    from ucagent.interfaces.terminal.tui.widgets.console_input import ConsoleInput

    frontend, runtime, _ = global_session
    task_id = start(runtime)["task_id"]
    runtime.tick()
    saved_output(runtime, task_id)
    app = GlobalApp(frontend)
    calls = []
    original = runtime.agent_status
    ui_thread = threading.get_ident()

    def status(*args, **kwargs):
        """Assert the expensive provider runs outside the UI thread, preserving real projection."""
        assert threading.get_ident() != ui_thread
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    async with app.run_test(size=(120, 38)) as pilot:
        await app.refresh_global()
        deadline = asyncio.get_running_loop().time() + 3
        while task_id not in app.agent_rows:
            assert asyncio.get_running_loop().time() < deadline
            await pilot.pause(.01)
        monkeypatch.setattr(runtime, "agent_status", status)
        app.open_agent(task_id)
        await wait_for_agent_messages(pilot, task_id, "SUPER DETAILS")
        page = app.screen
        deadline = asyncio.get_running_loop().time() + 3
        while "mission" not in page.snapshot_data:
            assert asyncio.get_running_loop().time() < deadline
            await pilot.pause(.01)
        assert page.snapshot_data["mission"]["mission_name"] == "Full workflow"
        deadline = asyncio.get_running_loop().time() + 1.5
        while not calls:
            assert asyncio.get_running_loop().time() < deadline
            await pilot.pause(.01)
        assert all(kwargs.get("live", True) for _, kwargs in calls)
        page.query_one(ConsoleInput).value = "keep my draft"
        page.action_back()
        await pilot.pause(.1)
        while page.refreshing or page.events_refreshing:
            await pilot.pause(.01)
        before = len(calls)
        event_calls = []
        original_events = page.view.events_since

        def events(*args, **kwargs):
            """Count new requests after the page is covered, without changing event delivery."""
            event_calls.append(1)
            return original_events(*args, **kwargs)

        monkeypatch.setattr(page.view, "events_since", events)
        await page.refresh_view()
        await page.refresh_events()
        await pilot.pause(1.1)
        assert len(calls) == before and event_calls == []
        app.open_agent(task_id)
        await pilot.pause(.2)
        assert app.screen is page and page.query_one(ConsoleInput).value == "keep my draft"
        assert event_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("sub", [False, True])
async def test_offline_agent_without_transcript_keeps_result_and_explains_history(global_session, sub):
    """Ended Super/Sub pages never imply an empty transcript when a transcript is unavailable."""
    from textual.widgets import Tabs
    _, runtime, _ = global_session
    task_id = start(runtime)["task_id"]
    sub_id = saved_output(runtime, task_id)
    task = runtime.client.rows[task_id]
    task.update(process_status="stopped", cmd_api={"status": "stopped"})
    task["children"][0].update(status="verified", summary="Verified result")
    prior = runtime.client.request
    def request(method, path, *, body=None, params=None):
        """Return the actual offline availability contract for both output channels."""
        if path.endswith("/events"):
            return {"available": False, "data": [], "cursor": 0, "has_more": False,
                    "message": "No transcript was saved for this execution."}
        return prior(method, path, body=body, params=params)
    runtime.client.request = request
    parent = SuperAgentView(runtime.task_views, task_id)
    app = AttachApp(SubAgentView(parent, sub_id) if sub else parent)
    async with app.run_test(size=(120, 38)) as pilot:
        await wait_for_agent_messages(pilot, sub_id if sub else task_id, "No transcript was saved")
        assert not list(app.screen.console_panel.query(Tabs))
        assert "No transcript was saved" in panel_text(app.screen.console_panel._output_log())
        if sub:
            assert "Verified result" in panel_text(app.screen.messages_panel)


@pytest.mark.asyncio
async def test_preparing_page_displays_diagnostics_then_follows_live_events(global_session):
    """Absence of events before startup must not permanently freeze the same client's page."""
    _, runtime, _ = global_session
    task_id = start(runtime)["task_id"]
    saved_output(runtime, task_id)
    task = runtime.client.rows[task_id]
    task.update(process_status="preparing", cmd_api={"status": "stopped"})
    previous = runtime.client.request
    preparation = ["Exporting simulator interface"]
    def request(method, path, *, body=None, params=None):
        if path.endswith("/events"):
            return {"available": False, "data": [], "cursor": 0, "has_more": False,
                    "message": preparation[0] if params["view"] == "console" else "No transcript was saved"}
        return previous(method, path, body=body, params=params)
    runtime.client.request = request
    app = AttachApp(SuperAgentView(runtime.task_views, task_id))
    async with app.run_test(size=(120, 38)) as pilot:
        await wait_for_agent_messages(pilot, task_id, "No transcript was saved")
        assert "Exporting simulator interface" in panel_text(app.screen.console_panel._output_log())
        assert app.screen.history_loaded_stream is None
        preparation[0] = "Validating simulator interface"
        await app.screen.refresh_events()
        assert "Validating simulator interface" in panel_text(app.screen.console_panel._output_log())
        task.update(process_status="running", cmd_api={"status": "running"})
        await app.screen.refresh_view()
        await wait_for_agent_messages(pilot, task_id, "SUPER DETAILS")
        assert "SERVICE READY" in panel_text(app.screen.console_panel._output_log())
        assert "No transcript was saved" not in panel_text(app.screen.messages_panel)
        # An unavailable CMD stream must preserve output already delivered to this page.
        task.update(cmd_api={"status": "stopped"})
        await app.screen.refresh_view()
        await app.screen.refresh_events()
        assert panel_text(app.screen.messages_panel).count("SUPER DETAILS") == 1
        assert "SERVICE READY" in panel_text(app.screen.console_panel._output_log())
        task.update(cmd_api={"status": "running"})
        await app.screen.refresh_view()
        await app.screen.refresh_events()
        assert panel_text(app.screen.messages_panel).count("SUPER DETAILS") == 1
        assert "SERVICE READY" in panel_text(app.screen.console_panel._output_log())


@pytest.mark.asyncio
async def test_global_resume_command_reports_pending_then_running(global_session):
    """The user continues by task ID; the UI does not claim a queued process is running."""
    frontend, runtime, _ = global_session
    task_id = start(runtime)["task_id"]
    row = runtime.client.rows[task_id]
    row.update(process_status="stopped", execution="waiting_human",
               recovery={"issue": {"id": "pause", "kind": "environment"}})
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.query_one("#global-input", Input).value = f"/continue {task_id}"
        await pilot.press("enter")
        assert "Super has exited" in panel_text(app.query_one("#global-conversation", MessagesPanel))
        assert not any(c[1] == "/api/relaunch" for c in runtime.client.calls)
        app.query_one("#global-input", Input).value = f"/resume {task_id} --max-subs 2"
        await pilot.press("enter")
        text = panel_text(app.query_one("#global-conversation", MessagesPanel))
        assert "pending (starting)" in text
        assert next(c[2] for c in runtime.client.calls if c[1] == "/api/relaunch")["max_subs"] == 2
        assert len([c for c in runtime.client.calls if c[1] == "/api/relaunch"]) == 1
        row.update(process_status="running", cmd_api={"status": "running"})
        await asyncio.to_thread(runtime.tick)
        assert runtime.agent_status(task_id)["continuation"]["status"] == "succeeded"
        assert row["execution"] == "running"


@pytest.mark.asyncio
async def test_global_tree_preserves_expansion_across_snapshot_changes(global_session, monkeypatch):
    """Refresh labels and membership without changing existing nodes' expansion choices."""
    from copy import deepcopy
    frontend, runtime, _ = global_session
    a = start(runtime, request_id="a")["task_id"]
    b = start(runtime, independent=True, request_id="b")["task_id"]
    runtime.tick()
    saved_output(runtime, a)
    saved_output(runtime, b)
    state = runtime.list_agents()
    for row in state["agents"]:
        row.update(runtime.agent_status(row["task_id"]))
    monkeypatch.setattr(runtime, "list_agents", lambda *args, **kwargs: state)
    observed = set(row["task_id"] for row in state["agents"])
    def changes(after):
        """Emulate indexed display changes and explicit removals."""
        current = {row["task_id"] for row in state["agents"]}
        events = [{"task_id": row["task_id"], "task": row, "deleted": False} for row in state["agents"]]
        events.extend({"task_id": key, "deleted": True} for key in observed - current)
        observed.clear(); observed.update(current)
        return {"changes": events, "cursor": after + 1, "has_more": False}
    monkeypatch.setattr(runtime.client, "changes", changes)
    request = runtime.client.request
    def children(method, path, **kwargs):
        """Serve detached child rows from the same mutable scenario as task changes."""
        if path.endswith("/children"):
            row = next(row for row in state["agents"] if row["task_id"] == path.split("/")[3])
            return {"children": deepcopy(row["children"]), "cursor": "", "has_more": False}
        return request(method, path, **kwargs)
    monkeypatch.setattr(runtime.client, "request", children)
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.global_timer.stop()
        await app.refresh_global()
        tree = app.query_one("#agent-tree", Tree)
        assert tree.root.is_expanded
        assert all(node.is_expanded for node in tree.root.children)
        for node in tree.root.children:
            node.collapse()
        await app.refresh_global()
        assert not any(node.is_expanded for node in tree.root.children)
        tree.root.children[0].expand()
        await app.refresh_global()
        assert [node.is_expanded for node in tree.root.children] == [True, False]

        state["agents"][0]["children"][0]["status"] = "succeeded"
        await app.refresh_global()
        assert [node.is_expanded for node in tree.root.children] == [True, False]
        assert "Succeeded" in tree.root.children[0].children[0].label.plain
        tree.root.children[0].collapse()
        state["agents"][1]["stage_index"] = 1
        await app.refresh_global()
        assert not any(node.is_expanded for node in tree.root.children)

        tree.root.children[0].expand()
        state["agents"].reverse()
        added = deepcopy(state["agents"][0])
        added["task_id"] = "task-new"
        state["agents"].append(added)
        await app.refresh_global()
        assert {node.data: node.is_expanded for node in tree.root.children} == {
            a: True, b: False, "task-new": True}

        tree.root.collapse()
        state["agents"] = [row for row in state["agents"] if row["task_id"] != b]
        state["agents"][0]["status"] = "succeeded"
        await app.refresh_global()
        assert not tree.root.is_expanded
        assert {node.data: node.is_expanded for node in tree.root.children} == {
            a: True, "task-new": True}
        tree.root.expand()
        state["agents"][0]["client_id"] = "client-new"
        await app.refresh_global()
        assert tree.root.is_expanded


@pytest.mark.asyncio
async def test_agent_sub_tree_preserves_root_expansion_on_refresh(global_session):
    """Child status and membership changes preserve the Super page's collapsed root."""
    _, runtime, _ = global_session
    task_id = start(runtime)["task_id"]
    runtime.tick()
    saved_output(runtime, task_id)
    app = AttachApp(SuperAgentView(runtime.task_views, task_id))
    async with app.run_test(size=(120, 38)) as pilot:
        await wait_for_agent_messages(pilot, task_id, "SUPER DETAILS")
        screen = app.screen
        screen.snapshot_timer.stop()
        tree = screen.query_one("#sub-tree", Tree)
        assert tree.root.is_expanded
        tree.root.collapse()
        runtime.client.rows[task_id]["children"][0]["status"] = "succeeded"
        await screen.refresh_snapshot()
        assert not tree.root.is_expanded
        assert "Succeeded" in tree.root.children[0].label.plain
        runtime.client.rows[task_id]["children"] = []
        await screen.refresh_snapshot()
        assert tree.display
        assert not screen.query_one("#subs-notice", Static).display
        runtime.client.rows[task_id]["children"] = [
            {"sub_id": "next-child", "status": "running"}]
        await screen.refresh_snapshot()
        assert tree.display and not tree.root.is_expanded
        tree.root.expand()
        runtime.client.rows[task_id]["children"][0]["status"] = "succeeded"
        await screen.refresh_snapshot()
        assert tree.root.is_expanded


@pytest.mark.asyncio
async def test_older_hidden_pages_release_their_widgets(global_session):
    """Visiting many tasks retains only two hidden screens and their recent drafts."""
    frontend, runtime, _ = global_session
    tasks = [start(runtime, independent=True, request_id=f'page-{i}')["task_id"] for i in range(5)]
    for task_id in tasks:
        saved_output(runtime, task_id)
    app = GlobalApp(frontend)
    async with app.run_test(size=(100, 30)) as pilot:
        for task_id in tasks:
            app.open_agent(task_id)
            await wait_for_agent_messages(pilot, task_id, 'SUPER DETAILS')
            app.screen.action_back()
            await pilot.pause(.05)
            await app.release_hidden_pages()
        assert [page.view.task_id for page in app.pages.values()] == tasks[-2:]
        assert all(not app.is_screen_installed(task_id) for task_id in tasks[:-2])


@pytest.mark.asyncio
async def test_evicted_page_restores_draft_and_messages(global_session):
    """Releasing widgets preserves execution-scoped interaction state on disk."""
    frontend, runtime, _ = global_session
    tasks = [start(runtime, independent=True, request_id=f'restore-{i}')["task_id"] for i in range(4)]
    for task in tasks:
        saved_output(runtime, task)
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.open_agent(tasks[0])
        await wait_for_agent_messages(pilot, tasks[0], 'SUPER DETAILS')
        app.screen.query_one('#console-input', Input).value = 'Keep this unfinished guidance'
        app.screen.task_width = 45
        app.screen.action_back()
        for task in tasks[1:]:
            app.open_agent(task)
            await wait_for_agent_messages(pilot, task, 'SUPER DETAILS')
            app.screen.action_back()
            await pilot.pause(.05)
            await app.release_hidden_pages()
        assert tasks[0] not in [page.view.task_id for page in app.pages.values()]
        app.open_agent(tasks[0])
        await wait_for_agent_messages(pilot, tasks[0], 'SUPER DETAILS')
        assert app.screen.query_one('#console-input', Input).value == 'Keep this unfinished guidance'
        assert app.screen.task_width == 45
        assert panel_text(app.screen.messages_panel).count('SUPER DETAILS') == 1


@pytest.mark.asyncio
async def test_sub_tree_remains_keyboard_accessible_below_long_mission(global_session):
    """Ordinary focus and scrolling reach children without extra navigation buttons."""
    frontend, runtime, _ = global_session
    task = start(runtime)['task_id']
    saved_output(runtime, task)
    mission = runtime.client.rows[task]['mission']
    mission['stages'] = [{"index": i, "name": f'stage-{i}', "title": f'Stage {i}'} for i in range(80)]
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.open_agent(task)
        await wait_for_agent_messages(pilot, task, 'SUPER DETAILS')
        assert not app.screen.query('#task-navigation, #sub-pages')
        tree = app.screen.query_one('#sub-tree', Tree)
        for _ in range(12):
            await pilot.press('shift+tab')
            if tree.has_focus:
                break
        await pilot.pause(.1)
        assert tree.has_focus
        assert tree.region.overlaps(app.screen.task_panel.region)
        tree.move_cursor(tree.root.children[0])
        await pilot.press('enter')
        await wait_for_agent_messages(pilot, 'stage-001-prepare-sub-001', 'SUB DETAILS')
        assert not app.screen.query_one('#subs-notice').display
        assert not app.screen.query_one('#sub-tree').display
        assert not app.screen.complete_command('/subs-')


@pytest.mark.asyncio
async def test_super_completion_keeps_all_display_sections(global_session):
    """Successful teardown changes state and controls, preserving the same rendered details."""
    import copy
    frontend, runtime, _ = global_session
    task = start(runtime)['task_id']
    saved_output(runtime, task)
    row = runtime.client.rows[task]
    row['mission']['stages'][0].update(title='Prepare inputs', fail_count=2, time_cost='02m 08s')
    app = GlobalApp(frontend)
    async with app.run_test(size=(140, 46)) as pilot:
        app.open_agent(task)
        await wait_for_agent_messages(pilot, task, 'SUPER DETAILS')
        page = app.screen
        fields = ('#task-list', '#tool-status', '#changed-files')
        before = {field: str(page.query_one(field, Static).render()) for field in fields}
        saved = {field: copy.deepcopy(row[field]) for field in ('mission', 'statistics', 'backend', 'tools', 'changed_files') if field in row}
        saved.update(task_id=task, client_id=row['client_id'], revision=1, final=True)
        for field in saved:
            if field not in ('task_id', 'client_id', 'revision', 'final'):
                row.pop(field, None)
        row.update(display_snapshot=saved, process_status='stopped', task_outcome='succeeded',
                   cmd_api={'status': 'stopped'}, stages=[{'name': 'prepare', 'completed': True}])
        await page.refresh_snapshot()
        assert page.snapshot_data['readonly']
        assert {field: str(page.query_one(field, Static).render()) for field in fields} == before
        assert 'super-model' in str(page.query_one('#status-summary', Static).render())
        assert '02m 08s' in str(page.query_one('#task-list', Static).render())
        assert '2 fails' in str(page.query_one('#task-list', Static).render())
        assert not page.query('#task-navigation, #sub-pages')
        page.query_one('#sub-tree', Tree).focus()
        await pilot.pause()
        assert page.query_one('#sub-tree', Tree).has_focus


@pytest.mark.asyncio
@pytest.mark.parametrize('poll,refresh,hide', [
    ('initial_snapshot', 'refresh_snapshot', False),
    ('snapshot', 'refresh_snapshot', False),
    ('snapshot', 'refresh_view', False),
    ('snapshot', 'refresh_snapshot', True),
])
async def test_explicit_refresh_after_inflight_poll(global_session, monkeypatch, poll, refresh, hide):
    """A queued refresh observes teardown if still visible, and never fetches for a hidden page."""
    import threading

    frontend, runtime, _ = global_session
    task = start(runtime)['task_id']
    saved_output(runtime, task)
    app = GlobalApp(frontend)
    view = SuperAgentView(runtime.task_views, task)
    original = getattr(view, poll)
    captured, release = threading.Event(), threading.Event()
    reads = []

    def hold_first_result():
        """Hold exactly the first response after it has read the old process state."""
        result = original()
        reads.append(result['readonly'])
        if len(reads) == 1:
            captured.set()
            assert release.wait(5)
        return result

    monkeypatch.setattr(view, poll, hold_first_result)
    async with app.run_test(size=(120, 38)) as pilot:
        app.open_view(view)
        try:
            assert await asyncio.to_thread(captured.wait, 3)
            page = app.screen
            page.snapshot_timer.stop()
            page.start_refresh()  # A redundant timer tick must not queue an extra read.
            runtime.client.rows[task].update(process_status='stopped', task_outcome='succeeded',
                                             cmd_api={'status': 'stopped'})
            requested = asyncio.create_task(getattr(page, refresh)())
            await asyncio.sleep(0)  # Dispatch the request while the first response is held.
            assert not requested.done()
            if hide:
                page.action_back()
                await pilot.pause()
                assert app.screen is not page
        finally:
            release.set()
        await requested
        assert reads == ([False] if hide or poll == 'initial_snapshot' else [False, True])
        assert page.snapshot_data['readonly'] is not hide
        assert page.snapshot_data['connected'] is hide


@pytest.mark.asyncio
async def test_global_pagination_lives_under_tree_and_only_when_needed(global_session):
    """Pagination uses only the tree column and works by mouse and keyboard in both directions."""
    from copy import deepcopy
    frontend, runtime, _ = global_session
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        await pilot.pause(.2)
        app.global_timer.stop()
        assert not app.query_one('#global-pages').display
        task = start(runtime)['task_id']
        await app.refresh_global()
        assert not app.query_one('#global-pages').display
        for i in range(2, 51):
            row = deepcopy(runtime.client.rows[task])
            row['task_id'] = f'task-{i:03d}'
            runtime.client.rows[row['task_id']] = row
        await app.refresh_global()
        assert len(app.agent_rows) == 50
        assert not app.query_one('#global-pages').display
        row = deepcopy(runtime.client.rows[task])
        row['task_id'] = 'task-51'
        runtime.client.rows[row['task_id']] = row
        await app.refresh_global()
        await pilot.pause()
        controls = app.query_one('#global-pages')
        tree = app.query_one('#agent-tree', Tree)
        conversation = app.query_one('#global-conversation')
        assert controls.display
        assert controls.region.x == tree.region.x
        assert controls.region.width == tree.region.width
        assert controls.region.y == tree.region.bottom
        assert conversation.region.bottom == controls.region.bottom
        await pilot.click('#tasks-next')
        await pilot.pause()
        assert list(app.agent_rows) == ['task-51']
        assert app.query_one('#tasks-next').disabled
        app.query_one('#tasks-previous').focus()
        await pilot.press('enter')
        await pilot.pause()
        assert len(app.agent_rows) == 50 and 'task-1' in app.agent_rows
        assert app.query_one('#tasks-previous').disabled
        assert controls.display
        await pilot.click('#tasks-next')
        await pilot.pause()
        await pilot.click('#tasks-first')
        await pilot.pause()
        assert len(app.agent_rows) == 50 and 'task-1' in app.agent_rows
        assert not app.task_cursor and not app.task_before


@pytest.mark.asyncio
async def test_super_sub_pagination_uses_tree_entries(global_session):
    """History remains reachable without adding button rows to the Mission panel."""
    frontend, runtime, _ = global_session
    task = start(runtime)['task_id']
    saved_output(runtime, task)
    original = runtime.client.request
    requests = []

    def request(method, path, *, params=None, **kwargs):
        """Serve two bounded history pages while recording forward and reverse cursors."""
        if path.endswith('/subs'):
            requests.append(dict(params))
            later = bool(params.get('after'))
            return {'subs': [], 'cursor': 'last' if later else 'middle', 'first': 'middle' if later else 'start',
                    'has_more': not later, 'has_previous': later}
        return original(method, path, params=params, **kwargs)

    runtime.client.request = request
    app = AttachApp(SuperAgentView(runtime.task_views, task))
    async with app.run_test(size=(120, 38)) as pilot:
        await wait_for_agent_messages(pilot, task, 'SUPER DETAILS')
        screen = app.screen
        screen.snapshot_timer.stop()
        tree = screen.query_one('#sub-tree', Tree)
        assert not screen.query('#task-navigation, #sub-pages')
        assert tree.root.children[-1].data == 'next'
        tree.focus()
        tree.move_cursor(tree.root.children[-1])
        await pilot.press('enter')
        await pilot.pause()
        assert requests[-1]['after'] == 'middle'
        assert [node.data for node in tree.root.children[-2:]] == ['first', 'previous']
        tree.move_cursor(tree.root.children[-1])
        await pilot.press('enter')
        await pilot.pause()
        assert requests[-1]['before'] == 'middle'
        assert tree.root.children[-1].data == 'next'


@pytest.mark.asyncio
@pytest.mark.parametrize('open_before_stop', [False, True])
async def test_cancelled_sub_keeps_sections_on_first_open_and_refresh(global_session, open_before_stop):
    """Stopping changes status and controls while retaining the Sub's Mission, files and tools."""
    import copy
    from ucagent.runtime.agent_view import project_sub_status
    frontend, runtime, _ = global_session
    task_id = start(runtime)['task_id']
    sub_id = saved_output(runtime, task_id)
    task = runtime.client.rows[task_id]
    sub = task['children'][0]
    sub['mission']['stages'][0].update(title='Prepare inputs', fail_count=2, time_cost='02m 08s')
    sub.update(client_id=task['client_id'], final=True)
    previous_request = runtime.client.request

    def request(method, path, *, body=None, params=None):
        """Serve the archived detail independently of any previously opened TUI page."""
        if '/sub/' in path:
            return {'sub': project_sub_status(sub, task)}
        if path.endswith('/events'):
            return {'available': False, 'message': 'No transcript was saved', 'data': [], 'cursor': 0, 'has_more': False}
        return previous_request(method, path, body=body, params=params)

    runtime.client.request = request
    app = GlobalApp(frontend)
    async with app.run_test(size=(140, 46)) as pilot:
        fields = ('#task-list', '#tool-status', '#changed-files')
        if open_before_stop:
            app.open_view(SubAgentView(SuperAgentView(runtime.task_views, task_id), sub_id, client_id=task['client_id']))
            await wait_for_agent_messages(pilot, sub_id, 'SUB DETAILS')
            before = {field: str(app.screen.query_one(field, Static).render()) for field in fields}
        saved = {key: copy.deepcopy(task[key]) for key in ('mission', 'statistics', 'backend', 'tools', 'changed_files', 'children') if key in task}
        saved.update(task_id=task_id, client_id=task['client_id'], revision=1, final=True)
        task.update(display_snapshot=saved, process_status='stopped', task_outcome='cancelled', cmd_api={'status': 'stopped'})
        if not open_before_stop:
            app.open_view(SubAgentView(SuperAgentView(runtime.task_views, task_id), sub_id, client_id=task['client_id']))
        await pilot.pause(.2)
        await app.screen.refresh_view()
        page = app.screen
        assert page.snapshot_data['status'] == 'cancelled'
        assert page.snapshot_data['readonly'] and not page.snapshot_data['connected']
        assert 'Prepare inputs' in str(page.query_one('#task-list', Static).render())
        assert '02m 08s' in str(page.query_one('#task-list', Static).render())
        assert 'ReadTextFile(3)' in str(page.query_one('#tool-status', Static).render())
        assert 'out/sub.txt' in str(page.query_one('#changed-files', Static).render())
        assert 'sub-model' in str(page.query_one('#status-summary', Static).render())
        if open_before_stop:
            assert {field: str(page.query_one(field, Static).render()) for field in fields} == before


@pytest.mark.asyncio
async def test_global_pause_continue_and_end_have_distinct_states(global_session):
    """The Global command and an independently opened Super show the same pause without exit."""
    frontend, runtime, _ = global_session
    task_id = start(runtime)['task_id']
    saved_output(runtime, task_id)
    task = runtime.client.rows[task_id]
    task['execution'] = 'running'
    original_client = task['client_id']
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        field = app.query_one('#global-input', Input)
        field.value = '/pause ' + task_id
        await pilot.press('enter')
        assert task['execution'] == 'paused' and task['process_status'] == 'running'
        await app.refresh_global()
        node = app.query_one('#agent-tree', Tree).root.children[0]
        assert node.label.plain.startswith('Paused')
        view = SuperAgentView(runtime.task_views, task_id)
        assert view.snapshot()['status'] == 'paused' and not view.last_snapshot['readonly']
        app.open_view(view)
        await pilot.pause(.1)
        assert str(app.screen.query_one('#recovery-title', Static).render()).startswith('Paused')
        assert 'Process: running' in str(app.screen.query_one('#status-summary', Static).render())
        await pilot.press('escape')
        field.value = '/continue ' + task_id
        await pilot.press('enter')
        assert task['execution'] == 'running' and task['client_id'] == original_client
        field.value = '/stop ' + task_id
        await pilot.press('enter')
        assert task['process_status'] == 'stopping'
        await app.refresh_global()
        assert app.query_one('#agent-tree', Tree).root.children[0].label.plain.startswith('Ending execution')
        assert not any(call[1] == '/api/relaunch' for call in runtime.client.calls)
