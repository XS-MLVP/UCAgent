"""Task pages keep model exchanges, original Console output and HTTP disjoint."""

import asyncio

import pytest
from textual.widgets import RichLog, Tabs
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.transcript import event_channel
from ucagent.interfaces.terminal.tui.global_app import AttachApp
from ucagent.interfaces.terminal.tui.widgets.console import ConsoleWidget
from ucagent.interfaces.terminal.tui.widgets.messages_panel import MessagesPanel


def displayed(panel):
    """Read the original widget's rendered lines, including its pending stream tail."""
    if isinstance(panel, RichLog):
        return "".join(row.text + "\n" for row in panel.lines)
    state = panel.export_state()
    return "\n".join([*(row.plain for row in state.render_history), state.current_line_buffer])


def test_classification_uses_provenance_not_text_or_severity():
    """A warning returned to a model is a tool reply; transport failures stay HTTP."""
    assert event_channel(dict(view="activity", source="model", kind="message", text="[INFO] GET /mcp")) == "message"
    assert event_channel(dict(view="activity", source="tool", kind="result", level="ERROR")) == "message"
    assert event_channel(dict(view="system", source="http", level="ERROR")) is None
    assert event_channel(dict(view="activity", source="stage", kind="log", level="INFO")) == "console"
    assert event_channel(dict(view="raw", source="console", level="ERROR")) is None
    assert event_channel(dict(view="activity", source="command", kind="result", level="INFO")) == "console"
    assert event_channel(dict(view="system", source="tool", kind="log", level="INFO")) == "console"
    assert event_channel(dict(view="system", source="tool", kind="log", level="WARNING")) == "console"
    assert event_channel(dict(view="system", source="console", kind="output")) == "console"
    assert event_channel(dict(view="system", source="runtime", kind="log", level="DEBUG")) == "console"
    assert event_channel(dict(view="activity", source="command", kind="output")) == "console"
    assert event_channel(dict(view="system", source="backend", kind="output", message_role="assistant")) == "console"


class View:
    """Serve a persistent event stream without a model or external network."""

    task_id = "task-1"

    def __init__(self, events, *, sub=None):
        """Retain the same task stream across retries and page recreation."""
        self.events = events
        self.sub = sub
        if sub:
            self.sub_id = sub
        self.generation = None
        self.client = "client-1"
        self.fail = False

    last_snapshot = None

    def initial_snapshot(self):
        """Supply the first detached page before live polling."""
        return self.snapshot()

    def snapshot(self):
        """Expose enough current task identity to exercise the real detail page."""
        if self.fail:
            raise ConnectionError("temporarily offline")
        return {"agent_role": "sub" if self.sub else "super", "task_id": self.task_id,
                "stream_id": self.client, "connected": True, "status": "running", "children": [],
                "backend": "codex" if self.sub else "langchain"}

    def events_since(self, cursor=0, *, view="combined"):
        """Preserve stream cursors even when all rows belong to other subs."""
        result = self.events.read(view, after=cursor, generation=self.generation)
        self.generation = result["generation"]
        if self.sub:
            result["data"] = [row for row in result["data"] if row.get("sub_id") == self.sub
                              and row.get("sub_attempt") == 1]
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize("sub", [False, True])
async def test_real_page_routes_once_and_preserves_original_format(tmp_path, sub):
    """Routing preserves banners, newlines, colors and full bodies with no new presentation."""
    from ucagent.util.output import AGENT_ACTOR
    events = EventBuffer()
    expected = {}
    for sub_id in (None, "sub-1", "sub-2"):
        token = AGENT_ACTOR.set({"sub_id": sub_id, "sub_attempt": 1, "agent_role": "sub"} if sub_id else None)
        who = sub_id or "super"
        sender = "Sub:" + who if sub_id else "Super:" + who
        texts = ["\n" + f" Human Message · {sender} ".center(80, "=") + "\n\nshort display\n",
                 "\n" + f" AI Message · {sender} ".center(80, "=") + "\n\n" + who + " ANSWER ",
                 "TAIL\n", "\nTool Calls:\n  ReadTextFile (call-1)\n    Args:\n      path: file.txt\n",
                 "\n" + f" Tool Message · {sender} ".center(80, "=") + "\n\nName: ReadTextFile\n\n"
                 + "long tool body\n" * 20 + "END OF TOOL\n"]
        events.append(texts[0], source="model", message_id=who + "-input", message_role="user",
                      content=who + " UNFORMATTED INPUT")
        events.append(texts[1], source="model", message_id=who + "-answer", message_role="assistant")
        events.append(texts[2], source="model", message_id=who + "-answer", message_role="assistant")
        events.append(texts[3], source="tool", kind="call", message_id=who + "-call", tool_call_id=who + "-tool",
                      message_role="tool_call", content="unformatted call body")
        events.append(texts[4], source="tool", kind="result", message_id=who + "-result", tool_call_id=who + "-tool",
                      message_role="tool", content="unformatted result body")
        system = "[2026-12-02 12:34:56 INFO] " + who + " READY\n  details remain indented\n"
        http = '127.0.0.1:1234 - "POST /mcp HTTP/1.1" 200 OK\n'
        events.append(system, view="system", source="runtime", kind="log", level="INFO")
        for _ in range(2):
            events.append(http, view="system", source="http", kind="log", level="INFO",
                          http={"method": "POST", "path": "/mcp", "status": 200})
        events.append(who + " raw answer copy", view="raw", source="console")
        expected[who] = ("\n".join(MessagesPanel._message_text(line).plain for line in "".join(texts).split("\n")),
                         system, http * 2)
        AGENT_ACTOR.reset(token)
    view = View(events, sub="sub-1" if sub else None)
    app = AttachApp(view)
    async with app.run_test(size=(140, 46)) as pilot:
        await pilot.pause(.2)
        page = app.screen
        await page.refresh_view()
        messages = page.query_one("#messages-panel", MessagesPanel)
        console = page.query_one(ConsoleWidget)
        who = "sub-1" if sub else "super"
        assert type(messages) is MessagesPanel
        assert displayed(messages) == expected[who][0]
        assert displayed(messages).count("END OF TOOL") == 1
        assert displayed(messages).count("Tool Calls:") == 1
        assert not list(console.query(Tabs))
        assert not list(console.query("#console-views"))
        assert displayed(console._output_log()) == expected[who][1]
        assert isinstance(console._output_log(), RichLog)
        assert "POST /mcp" not in displayed(console._output_log())
        assert any(span.style == "bold green" if sub else span.style == "bold magenta"
                   for line in messages.export_state().render_history for span in line.spans)
        before = [displayed(panel) for panel in (messages, console._output_log())]
        await page.refresh_view()
        view.fail = True
        await page.refresh_view()
        view.fail = False
        await page.refresh_view()
        assert [displayed(panel) for panel in (messages, console._output_log())] == before
        if not sub:
            events.append("HTTP connection failed\n", view="system", source="http", level="ERROR")
            await page.refresh_view()
            assert "HTTP connection failed" not in displayed(console._output_log())
            assert not list(console.query(Tabs))
        # New executions can repeat the same response under a new event identity.
        replacement = EventBuffer()
        if sub:
            token = AGENT_ACTOR.set({"sub_id": "sub-1", "sub_attempt": 1, "agent_role": "sub"})
        replacement.append(who + " ANSWER TAIL\n", source="model", message_role="assistant", message_id="new-answer")
        if sub:
            AGENT_ACTOR.reset(token)
        view.events, view.client = replacement, "client-2"
        await page.refresh_view()
        deadline = asyncio.get_running_loop().time() + 1
        while displayed(messages) != who + " ANSWER TAIL\n":
            assert asyncio.get_running_loop().time() < deadline
            await pilot.pause(.01)
        assert displayed(messages) == who + " ANSWER TAIL\n"
        assert displayed(console._output_log()) == ""
        if not sub:
            (tmp_path / "super-tui.svg").write_text(app.export_screenshot())


@pytest.mark.asyncio
@pytest.mark.parametrize("sub", [False, True])
async def test_real_tool_console_logs_survive_capture_and_page_routing(tmp_path, sub):
    """Actual MCP tool INFO and plain prints reach only their owner's original Console renderer."""
    from contextlib import redirect_stdout
    from io import StringIO
    from ucagent.core.tools.fileops import ReadTextFile
    from ucagent.core.tools.uctool import to_mcp_tool
    from ucagent.runtime.output import OutputBuffer, StreamBridge
    from ucagent.util.log import debug, echo, info
    from ucagent.util.output import AGENT_ACTOR, OUTPUT_SINK, output_context

    events = EventBuffer()
    output = OutputBuffer(events=events)
    (tmp_path / "input.txt").write_text("UNIQUE FILE BODY\n")
    sink = OUTPUT_SINK.set(events.append)
    try:
        for sub in (None, "sub-1", "sub-2"):
            actor = AGENT_ACTOR.set({"sub_id": sub, "sub_attempt": 1, "agent_role": "sub"} if sub else None)
            who = sub or "super"
            try:
                with redirect_stdout(StreamBridge(StringIO(), owner=output, echo=False)):
                    result = await to_mcp_tool(ReadTextFile(workspace=str(tmp_path))).fn(path="input.txt")
                    assert "UNIQUE FILE BODY" in str(result)
                    with output_context(source="tool", kind="call", message_role="tool_call"):
                        debug(who + " DEBUG detail")
                        echo(who + " ordinary print\n\tindented detail\rnext line")
                        info(who + " ToolCheck:\nexplicit result body")
                        print(who + " plain print")
                    with output_context(source="command", kind="output"):
                        output.write(who + " command stdout\n")
                    events.append(who + " HTTP REQUEST\n", view="system", source="http", kind="log")
            finally:
                AGENT_ACTOR.reset(actor)
    finally:
        OUTPUT_SINK.reset(sink)

    app = AttachApp(View(events, sub="sub-1" if sub else None))
    async with app.run_test(size=(160, 46)) as pilot:
        await pilot.pause(.2)
        page = app.screen
        await page.refresh_view()
        console = page.query_one(ConsoleWidget)
        system = displayed(console._output_log())
        messages = displayed(page.query_one(MessagesPanel))
        who = "sub-1" if sub else "super"
        assert system.count("Reading text file") == 1
        assert system.count(who + " DEBUG detail") == 1
        assert system.count(who + " ordinary print") == 1
        assert "    indented detail\nnext line" in system
        assert system.count(who + " ToolCheck:\nexplicit result body") == 1
        assert system.count(who + " plain print") == 1
        assert system.count(who + " command stdout") == 1
        for other in {"super", "sub-1", "sub-2"} - {who}:
            assert other + " ordinary print" not in system
        assert "HTTP REQUEST" not in system
        assert "UNIQUE FILE BODY" not in system
        assert "Reading text file" not in messages and "DEBUG detail" not in messages
        assert messages.count("UNIQUE FILE BODY") == 1
        assert messages.count("ReadTextFile: started") == 1
        assert any(segment.style and segment.style.color and segment.style.color.number == 2
                   for row in console._output_log().lines for segment in row)
        assert not list(console.query(Tabs))
        await page.refresh_view()
        assert displayed(console._output_log()) == system
        assert displayed(page.query_one(MessagesPanel)) == messages


@pytest.mark.asyncio
async def test_mcp_control_result_uses_original_projection_in_messages():
    """The task page renders the MCP tool's readable text, retaining full context only in event metadata."""
    from types import SimpleNamespace
    from ucagent.core.tools.delegation import SupervisorTool, NoArgs
    from ucagent.core.tools.uctool import to_mcp_tool
    from ucagent.util.output import OUTPUT_SINK

    payload = {"stage": "mission: example\ncurrent_stage:\n  task: write report",
               "planning_token": "coordination-marker", "profiles": {"sub": {}}, "max_parallel_subs": 2}
    service = SimpleNamespace(charge_planning_tool=lambda action: None,
                              observe_supervisor_success=lambda *args: None,
                              planning_context=lambda: payload)
    tool = SupervisorTool(name="CurrentTips", description="Read stage", args_schema=NoArgs,
                          service=service, action="tips")
    events = EventBuffer()
    token = OUTPUT_SINK.set(events.append)
    try:
        assert await to_mcp_tool(tool).run({}, context=None) == payload
    finally:
        OUTPUT_SINK.reset(token)
    assert "coordination-marker" in events.read("activity")["data"][-1]["content"]
    app = AttachApp(View(events))
    async with app.run_test(size=(140, 46)) as pilot:
        await pilot.pause()
        page = app.screen
        messages = page.query_one(MessagesPanel)
        expected = "CurrentTips: started\nCurrentTips: " + payload["stage"] + "\n"
        # The page fetches events in a background sub. Wait for delivery before checking rendering.
        async with asyncio.timeout(5):
            while not displayed(messages):
                await pilot.pause(.02)
        assert displayed(messages) == expected
        assert "coordination-marker" not in displayed(messages)
        console = page.query_one(ConsoleWidget)
        assert console.export_state().entries == []
        await page.refresh_view()
        assert displayed(messages) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("daemon", [False, True])
async def test_explicit_command_keeps_inline_result_format(daemon):
    """Operator command responses use the existing console renderer without a modal."""
    from ucagent.interfaces.terminal.presentation import format_data
    from ucagent.interfaces.terminal.tui.widgets.console_input import ConsoleInput
    result = {"status": "ready", "details": ["first line", "second line"]}
    view = View(EventBuffer())
    def submit_input(line, *, command, foreground):
        """Publish the shared receipt separately from the HTTP acknowledgement."""
        assert command and line == "status" and foreground is (not daemon)
        view.events.command("status", "/" + line, result)
        return {"status": "accepted"}

    view.submit_input = submit_input
    app = AttachApp(view)
    async with app.run_test(size=(140, 46)) as pilot:
        await pilot.pause(.2)
        page = app.screen
        await page.on_console_input_command_submitted(ConsoleInput.CommandSubmitted("/status", daemon=daemon))
        console = page.query_one(ConsoleWidget)
        deadline = asyncio.get_running_loop().time() + 2
        while not console._output_log().lines:
            assert asyncio.get_running_loop().time() < deadline, "Console did not receive the command receipt"
            await pilot.pause(.01)
        lines = console._output_log().lines
        assert lines[0].text.startswith("┌") and lines[0].text.endswith("┐")
        assert lines[1].text.startswith("│ > /status") and lines[1].text.endswith("│")
        assert lines[2].text.startswith("└") and lines[2].text.endswith("┘")
        assert any(segment.style and segment.style.bold and "> /status" in segment.text for segment in lines[1])
        assert "".join(row.text + "\n" for row in lines[3:]) == format_data(result) + "\n"
        assert displayed(page.query_one("#messages-panel", MessagesPanel)) == ""
        assert app.screen is page


def test_langchain_records_actual_inputs_once_and_associates_tools():
    """Input metadata retains the original body while display text uses the established formatter."""
    from types import SimpleNamespace
    from langchain_core.messages import HumanMessage, AIMessage, ToolMessage, SystemMessage
    from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
    from ucagent.util.output import OUTPUT_METADATA, OUTPUT_SINK
    events = EventBuffer()
    human = HumanMessage(content='actual task and context', response_metadata={'ucagent_display_text': 'brief preview'})
    reply = AIMessage(content='Hello world', id='answer', tool_calls=[{'name': 'Read', 'id': 'call-1', 'args': {'path': 'a'}}])
    result = ToolMessage(content='exact tool reply\n', id='result', tool_call_id='call-1')

    def frames(instructions, *args, **kwargs):
        """Model the graph assigning/copying input IDs and streaming changing chunk IDs."""
        copied = instructions['messages'][0].model_copy()
        yield 'values', {'messages': [backend.message_manage_node.system_message, copied]}
        yield 'messages', (AIMessage(content='Hello ', id='chunk-1'), {})
        yield 'messages', (AIMessage(content='world', id='chunk-2'), {})
        yield 'values', {'messages': [copied, reply]}
        yield 'values', {'messages': [copied, reply, result]}

    def echo(text, end='\n'):
        """Use the real event contract, including actual bodies distinct from printed text."""
        events.append(text + end, **OUTPUT_METADATA.get())

    backend = UCAgentLangChainBackend.__new__(UCAgentLangChainBackend)
    backend.vagent = SimpleNamespace(message_echo=echo, is_break=lambda: False)
    backend.message_manage_node = SimpleNamespace(system_message=SystemMessage(content='system instructions'))
    backend.agent = SimpleNamespace(stream=frames)
    backend.prepare = lambda: None
    backend.state_record_mesg = lambda msg: None
    sink = OUTPUT_SINK.set(events.append)
    try:
        backend.do_work_stream({'messages': [human]}, {})
        rows = events.read('activity', after=0)['data']
        inputs = [row for row in rows if row.get('message_role') == 'user']
        assert len(inputs) == 1 and inputs[0]['content'] == human.content
        assert 'brief preview' in inputs[0]['text']
        assert len([row for row in rows if row.get('message_role') == 'system']) == 1
        answer = [row for row in rows if row.get('message_role') == 'assistant' and row.get('content')]
        assert ''.join(row['content'] for row in answer) == 'Hello world'
        assert len({row['message_id'] for row in answer}) == 1
        calls = [row for row in rows if row.get('message_role') == 'tool_call']
        replies = [row for row in rows if row.get('message_role') == 'tool']
        assert len(calls) == len(replies) == 1
        assert calls[0]['tool_call_id'] == replies[0]['tool_call_id'] == 'call-1'
        assert replies[0]['content'] == 'exact tool reply\n'
        assert ''.join(row['text'] for row in rows).count('Tool Calls:') == 1
        from ucagent.core.backends.langchain.content import format_message
        system_row = next(row for row in rows if row.get('message_role') == 'system')
        assert system_row['text'] == format_message(backend.message_manage_node.system_message) + '\n'
        before = events.read('activity')['cursor']
        backend.echo_message(reply)
        value_rows = events.read('activity', after=before)['data']
        assert len(value_rows) == 1
        assert value_rows[0]['text'] == format_message(reply) + '\n'
        backend.agent.stream = lambda *args, **kwargs: iter(())
        backend.do_work_values({'messages': [HumanMessage(content=human.content)]}, {})
        repeated = [row for row in events.read('activity')['data'] if row.get('message_role') == 'user']
        assert len(repeated) == 2 and repeated[0]['message_id'] != repeated[1]['message_id']
    finally:
        OUTPUT_SINK.reset(sink)


def test_large_context_retains_a_visible_truncation_marker():
    """A full body and a readable preview share a budget without evicting the only event."""
    events = EventBuffer(max_bytes=64)
    events.append('preview', content='x' * 200, message_role='user', message_id='input')
    row = events.read('activity')['data'][0]
    assert row['content'] == 'x' * 64 and row['truncated'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("sub", [False, True])
async def test_cli_task_context_uses_preview_in_actual_message_panel(tmp_path, sub):
    """Super/Sub CLI prompts keep coordination dictionaries out of the actual task page."""
    import json
    import sys
    from types import SimpleNamespace
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.core.multi_agent.super_agent.display import planning_message
    from ucagent.util.config import Config
    from ucagent.util.output import AGENT_ACTOR, OUTPUT_SINK

    owner = SimpleNamespace(workspace=str(tmp_path), is_break=lambda: False, test_tools=[],
                            message_echo=lambda text: None,
                            services=SimpleNamespace(require_endpoint=lambda name: {"port": 5678, "token": "test"}))
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable, "-c",
        "import sys; from pathlib import Path; Path('received.txt').write_text(sys.stdin.read())"])
    backend.init()
    context = {"stage": "Inspect the DUT and write the report.", "planning_token": "coordination-only",
               "step_token": "sub-only", "budget": {"turns": 20}, "scope_root": "internal-scope"}
    raw = json.dumps(context)
    instruction = "Verify the assigned module."
    full = instruction + "\n" + raw if sub else raw
    preview = instruction if sub else planning_message(context)
    events = EventBuffer()
    sink = OUTPUT_SINK.set(events.append)
    actor = AGENT_ACTOR.set({"sub_id": "sub-1", "sub_attempt": 1, "agent_role": "sub"} if sub else None)
    try:
        await asyncio.to_thread(backend.run_turn, {"messages": [backend.get_human_message(full, display_text=preview)]})
    finally:
        AGENT_ACTOR.reset(actor)
        OUTPUT_SINK.reset(sink)
        backend.close()
    assert (tmp_path / "received.txt").read_text() == "[Human]: " + full
    app = AttachApp(View(events, sub="sub-1" if sub else None))
    async with app.run_test(size=(140, 46)) as pilot:
        await pilot.pause(.2)
        await app.screen.refresh_view()
        panel = app.screen.query_one(MessagesPanel)
        assert displayed(panel) == "[Human]: " + preview + "\n"
        assert all(key not in displayed(panel) for key in ("planning_token", "step_token", "budget", "scope_root"))
        assert panel.border_title == "Message"
        assert app.screen.query_one(ConsoleWidget).border_title == "Console"


@pytest.mark.asyncio
async def test_sub_result_follows_backlog_once_and_survives_reopening():
    """Terminal summaries follow all replayed messages and reset only with their event stream."""
    import threading
    from textual.widgets import Static
    events = EventBuffer()
    for index in range(205):
        events.append(f"Message {index}\n", source="model", message_role="assistant")
    view = View(events)
    view.snapshot = lambda: {"agent_role": "sub", "task_id": view.task_id, "stream_id": view.client,
        "connected": True, "status": "verified", "state": "verified", "summary": "Final verification result",
        "display_name": "2-check_interfaces", "children": [], "error": "Check detail",
        "artifacts": {"out/evidence.txt": "digest"}}
    app = AttachApp(view)
    async with app.run_test(size=(140, 46)) as pilot:
        page = app.screen
        page.view_timer.stop()
        page.snapshot_timer.stop()
        while page.refreshing or page.events_refreshing:
            await pilot.pause(.01)
        # Hold the second page to prove Result cannot overtake unread messages.
        second_requested, release = threading.Event(), threading.Event()
        original_events = view.events_since

        def blocked_events(cursor=None, **kwargs):
            """Pause one continuation while the UI remains interactive."""
            if cursor == 200:
                second_requested.set()
                assert release.wait(5)
            return original_events(cursor, **kwargs)

        view.events_since = blocked_events
        page.cursors = {"message": 0, "console": 0}
        page.result_displayed = None
        page.messages_panel.clear()
        await page.refresh_view()
        try:
            deadline = asyncio.get_running_loop().time() + 1
            while not second_requested.is_set():
                assert asyncio.get_running_loop().time() < deadline
                await pilot.pause(.01)
            assert "Final verification result" not in displayed(page.messages_panel)
        finally:
            release.set()
        assert "Result" not in str(page.query_one("#task-detail", Static).render())
        assert "Check detail" in str(page.query_one("#task-detail", Static).render())
        assert "out/evidence.txt" in str(page.query_one("#task-detail", Static).render())
        deadline = asyncio.get_running_loop().time() + 1
        while "Final verification result" not in displayed(page.messages_panel):
            assert asyncio.get_running_loop().time() < deadline
            await pilot.pause(.01)
        text = displayed(page.messages_panel)
        assert text.endswith("Message 204\n\nResult\nFinal verification result\n")
        assert "Sub · 2-check_interfaces" in str(page.query_one("#agent-title", Static).render())
        await page.refresh_view()
        await pilot.pause(.1)
        assert displayed(page.messages_panel) == text
        replacement = EventBuffer()
        replacement.append("New attempt\n", source="model", message_role="assistant")
        view.events, view.client = replacement, "client-2"
        await page.refresh_view()
        await pilot.pause(.2)
        assert displayed(page.messages_panel) == "New attempt\n\nResult\nFinal verification result\n"
    async with AttachApp(view).run_test(size=(140, 46)) as pilot:
        await pilot.pause(.3)
        text = displayed(pilot.app.screen.messages_panel)
        assert text.endswith("\nResult\nFinal verification result\n")
        assert text.count("Final verification result") == 1


@pytest.mark.asyncio
async def test_event_pair_is_discarded_when_preparation_becomes_live(monkeypatch):
    """A late preparation diagnostic must not be painted next to a live message."""
    import threading

    view = View(EventBuffer())
    app = AttachApp(view)
    async with app.run_test(size=(120, 38)) as pilot:
        await pilot.pause()
        page = app.screen
        page.view_timer.pause()
        page.snapshot_timer.pause()
        deadline = asyncio.get_running_loop().time() + 3
        while not page.snapshot_data or page.events_refreshing or page.refreshing:
            assert asyncio.get_running_loop().time() < deadline
            await pilot.pause(.01)
        initial = {**page.snapshot_data, "live_events": False, "connected": False}
        view.last_snapshot = initial
        page.apply_snapshot(initial)
        reading, release = threading.Event(), threading.Event()
        scheduled = []

        def events(cursor=None, *, view):
            if view == "console":
                reading.set()
                assert release.wait(3)
                return {"available": False, "message": "old preparation", "data": [], "cursor": 0}
            return {"data": [{"id": 5, "text": "new message\n", "kind": "message",
                              "view": "activity", "source": "model"}], "cursor": 5}

        monkeypatch.setattr(view, "events_since", events)
        monkeypatch.setattr(page, "start_event_refresh", lambda: scheduled.append(True))
        pending = asyncio.create_task(page.refresh_events())
        try:
            assert await asyncio.to_thread(reading.wait, 2)
            view.last_snapshot = {**initial, "live_events": True, "connected": True}
            page.apply_snapshot(view.last_snapshot)
        finally:
            release.set()
            await pending
        await pilot.pause()
        assert "old preparation" not in displayed(page.console_panel._output_log())
        assert "new message" not in displayed(page.messages_panel)
        assert not any(page.cursors.values())
        assert scheduled
