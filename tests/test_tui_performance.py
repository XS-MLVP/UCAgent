"""Behavioral bounds for display polling, backlog retention and full result access."""

import sqlite3
import threading

import pytest
from textual.app import App
from rich.text import Text

from test_runtime_operations import runtime
from test_runtime_stage_control import build_runtime
from test_console_runtime import console
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.runtime.views.tasks import TaskViews
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
from ucagent.interfaces.terminal.tui.widgets.messages_panel import MessagesPanel
from ucagent.runtime.control.commands import COMMAND_ORIGIN
from ucagent.runtime.control.controller import ControlError
from ucagent.runtime.output import OutputBuffer
from ucagent.util.text_buffer import DISPLAY_CHARS, OMITTED, TextBuffer


def test_mission_clock_never_reads_history_or_renders_task_prompts(tmp_path, monkeypatch):
    """The active second stage advances every second without touching workspace evidence."""
    runtime = build_runtime(tmp_path)
    runtime.manager.stage_index = 1
    stage = runtime.manager.stages[1]
    stage.time_start = 1000
    for row in runtime.manager.stages:
        monkeypatch.setattr(row, "get_stage_outcome", lambda: pytest.fail("Display read history"))
        monkeypatch.setattr(row, "task_info", lambda: pytest.fail("Display rendered task prompt"))
    try:
        for now, expected in ((1001, "01s"), (1002, "02s"), (1003, "03s")):
            monkeypatch.setattr("ucagent.core.stage.vstage.time.time", lambda: now)
            data = runtime.control.mission_info(include_outcomes=False)
            assert data["stages"][1]["time_cost"] == expected
            assert all("outcome" not in row for row in data["stages"])
        monkeypatch.setattr(stage, "get_stage_outcome", lambda: {"files": ["out/evidence.txt"]})
        monkeypatch.setattr(runtime.manager.stages[0], "get_stage_outcome", lambda: {})
        assert runtime.control.mission_info()["stages"][1]["outcome"] == {"files": ["out/evidence.txt"]}
    finally:
        runtime.owner.close()


def test_text_buffer_preserves_order_across_small_budgets_and_marks_overflow():
    """Readers consume bounded prefixes; producer overflow explicitly preserves the tail."""
    buffer = TextBuffer(max_chars=128, max_chunks=100)
    text = "alpha\nβeta\n" * 5
    for char in text:
        buffer.append(char)
    chunks = []
    while not buffer.empty():
        chunk = buffer.read(7, max_lines=1)
        assert len(chunk) <= 7 and chunk.count("\n") <= 1
        chunks.append(chunk)
    assert "".join(chunks) == text
    buffer.append("x" * 1000 + "LATEST")
    assert buffer.snapshot().startswith(OMITTED)
    assert buffer.snapshot().endswith("LATEST")
    assert len(buffer.snapshot()) <= 128 + len(OMITTED)
    assert buffer.read(3) == OMITTED[:3]
    buffer.clear()
    assert buffer.empty() and buffer.read() == ""


def test_runtime_transcript_is_bounded_without_truncating_subscriber_output():
    """History has a character limit even when one write contains no newline."""
    buffer = OutputBuffer()
    received = []
    buffer.subscribe(received.append)
    payload = "x" * (DISPLAY_CHARS * 4) + "LATEST"
    buffer.write(payload)
    assert received == [payload]
    assert sum(map(len, buffer.get_lines(0))) <= DISPLAY_CHARS
    assert buffer.get_lines(0)[-1].endswith("LATEST")
    assert "omitted" in buffer.get_lines(0)[0]


@pytest.mark.asyncio
async def test_message_budget_retains_backlog_ansi_and_survives_clear_and_resize():
    """Detach saves unrendered text; redraw and queue budgets cannot duplicate or lose it."""
    class Display(App):
        """Mount the production display without an agent or a model."""

        def compose(self):
            """Provide one message panel for backlog and resize checks."""
            yield MessagesPanel()

    app = Display()
    async with app.run_test(size=(80, 30)) as pilot:
        panel = app.query_one(MessagesPanel)
        panel.max_batch_chars_per_flush = 11
        panel.max_batch_lines_per_flush = 2
        text = "\x1b[31mred\x1b[0m\n" + "one\ntwo\n" * 10 + "tail"
        panel.append_message(text)
        panel._flush_batch()
        assert not panel._batch_queue.empty()
        state = panel.export_state()
        assert state.pending_text
        panel.restore_state(state)
        while not panel._batch_queue.empty():
            panel._flush_batch()
        rendered = "\n".join([*(row.plain for row in panel._render_history), panel._current_line_buffer])
        assert rendered == Text.from_ansi(text).plain
        assert panel._render_history[0].spans
        await pilot.resize_terminal(40, 30)
        assert panel._current_line_buffer == "tail"
        panel.append_message("SHOULD BE CLEARED")
        panel.clear()
        panel._flush_batch()
        assert not panel._render_history and panel._current_line_buffer == ""


def test_console_replay_cursor_survives_history_eviction(console):
    """A long TUI session cannot replay old terminal text after the prefix is evicted."""
    console.record_console_output("old text\n")
    cursor = console.console_position
    console.record_console_output("x" * DISPLAY_CHARS * 2 + "latest\n")
    replay = console.render_console_since(cursor)
    assert "old text" not in replay
    assert replay.endswith("latest\n") and "omitted" in replay
    assert sum(len(row.payload) for row in console.tui_console_state.entries) <= DISPLAY_CHARS
    cursor = console.console_position
    console.record_console_command("status")
    console.record_console_output("ready\n")
    assert console.render_console_since(cursor) == "> status\nready\n"


def test_completed_payload_spills_but_explicit_queries_remain_complete(runtime):
    """Metadata polling and bounded notices never load archived multi-megabyte payloads."""
    _, owner, session = runtime
    payload = {"evidence": "x" * (5 * 1024 * 1024), "last": "intact"}
    accepted = owner.record_result("evidence", payload, session_id=session.id)
    assert accepted["id"] not in owner._records

    def metadata_only(action, table, column, database, source):
        """Reject payload reads while exercising metadata-only polling."""
        if action == sqlite3.SQLITE_READ and table == "completed" and column == "payload":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    owner._archive.set_authorizer(metadata_only)
    try:
        assert owner.list(active=True, details=False) == []
        assert [row["id"] for row in owner.list(details=False)] == [accepted["id"]]
        cursor, rows = owner.completed_since(session_id=session.id, max_payload_bytes=65536)
        assert rows[0]["result"]["operation_id"] == accepted["id"]
        assert rows[0]["display_omitted"] is True
        assert owner.completed_since(cursor, session_id=session.id) == (cursor, [])
    finally:
        owner._archive.set_authorizer(None)
    assert owner.get(accepted["id"])["result"] == payload
    assert owner.wait(accepted["id"], 0)["result"] == payload


def test_archive_failure_retains_real_result(runtime, caplog):
    """Storage failure retains evidence, reports failure and stops further admission."""
    _, owner, _ = runtime
    owner._archive.execute("CREATE TRIGGER fail_history BEFORE INSERT ON completed "
                           "BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    row = owner.record_result("evidence", {"proof": "intact"})
    assert owner.get(row["id"])["result"] == {"proof": "intact"}
    assert row["state"] == "failed" and row["error"]["code"] == "history_write_failed"
    assert "admission stopped" in caplog.text
    assert not owner._accepting
    with pytest.raises(ControlError, match="history is unavailable"):
        owner.record_result("next", {})


def test_completion_cursor_tracks_finish_order(runtime):
    """A later submitted short task cannot hide an earlier task that finishes afterwards."""
    _, owner, _ = runtime
    release = threading.Event()
    first = owner.submit("slow", lambda context: release.wait(3))
    second = owner.submit("fast", lambda context: "ready")
    try:
        owner.wait(second["id"], 2)
        cursor, rows = owner.completed_since(limit=1)
        assert [row["id"] for row in rows] == [second["id"]]
        release.set()
        owner.wait(first["id"], 2)
        cursor, rows = owner.completed_since(cursor, limit=1)
        assert [row["id"] for row in rows] == [first["id"]]
        assert owner.completed_since(cursor) == (cursor, [])
    finally:
        release.set()


def test_remote_events_reuse_snapshot_and_pin_selected_execution():
    """Each refresh fetches status once. A replacement requires opening a fresh page."""
    statuses = []
    requests = []
    client_id = "one"

    def status(task_id):
        """Count expensive snapshots while allowing the execution to be replaced."""
        statuses.append(task_id)
        return {"task_id": task_id, "client_id": client_id, "cmd_api": {"status": "running"}}

    def cmd(task_id, path, **kwargs):
        """Return an empty event page from the standard live endpoint."""
        requests.append(path)
        return {"client_id": client_id, "data": [], "cursor": 0, "generation": client_id}

    history_requests = []

    def request(method, path, *, params):
        """Serve bounded sub history without querying live execution status."""
        assert (method, path, params) == ("GET", "/api/task/task/subs", {"after": "", "before": "", "limit": 50})
        history_requests.append(path)
        return {"subs": [], "cursor": "", "has_more": False}

    client = MasterTaskClient("http://unused.invalid")
    client.status, client.cmd, client.request = status, cmd, request
    view = SuperAgentView(TaskViews(client), "task")
    assert view.snapshot()["stream_id"].endswith("/one")
    view.events_since(view="combined")
    view.events_since(view="system")
    assert len(statuses) == len(history_requests) == 1 and requests == ["events", "events"]
    client_id = "two"
    with pytest.raises(ValueError, match="Execution changed"):
        view.snapshot()
    assert view.last_snapshot["stream_id"].endswith("/one")
    assert len(statuses) == len(history_requests) == 2
    assert requests == ["events", "events"]
    replacement = SuperAgentView(TaskViews(client), "task")
    assert replacement.snapshot()["stream_id"].endswith("/two")
    replacement.events_since()
    assert len(statuses) == len(history_requests) == 3
    assert requests == ["events"] * 3


@pytest.mark.asyncio
async def test_remote_stage_clock_advances_without_new_snapshot_and_stops_when_disconnected():
    """A slow remote request must not freeze the visible clock or advance completed stages."""
    from test_tui_event_routing import AttachApp, View
    from ucagent.runtime.events import EventBuffer
    from textual.widgets import Static

    app = AttachApp(View(EventBuffer()))
    async with app.run_test(size=(140, 46)):
        panel = app.screen.task_panel
        snapshot = {"connected": True, "status": "running", "mission": {"mission_name": "Clock", "current_index": 1,
            "stages": [
                {"index": 0, "title": "done", "fail_count": 0, "time_cost": "01s", "time_cost_seconds": 1, "time_running": False},
                {"index": 1, "title": "running", "fail_count": 0, "time_cost": "01s", "time_cost_seconds": 1, "time_running": True}]}}
        panel.update_snapshot(snapshot)
        panel._clock_received -= 2.1
        panel.update_clock()
        rendered = str(panel.query_one("#task-list", Static).render())
        assert "done (0 fails, 01s)" in rendered and "running (0 fails, 03s)" in rendered
        panel.update_snapshot({**snapshot, "agent_role": "sub", "status": "failed"})
        panel._clock_received -= 10
        panel.update_clock()
        assert "running (0 fails, 01s)" in str(panel.query_one("#task-list", Static).render())
        panel.update_snapshot({**snapshot, "connected": False})
        panel._clock_received -= 10
        panel.update_clock()
        assert "running (0 fails, 01s)" in str(panel.query_one("#task-list", Static).render())


@pytest.mark.asyncio
async def test_console_reattach_preserves_all_retained_text(console):
    """Reattachment must not apply the smaller incoming-output budget to saved history."""
    from ucagent.interfaces.terminal.tui.app import VerifyApp
    from ucagent.interfaces.terminal.tui.widgets.console import ConsoleWidget

    expected = "".join(f"line-{index:04d} " + "x" * 40 + "\n" for index in range(500))
    console.record_console_output(expected)
    app = VerifyApp(console)
    async with app.run_test():
        widget = app.query_one(ConsoleWidget)
        assert "".join(entry.payload for entry in widget.export_state().entries) == expected
    assert console.render_console_entries_since() == expected


@pytest.mark.parametrize(("seconds", "expected"), [(0, ""), (.9, ""), (1, "01s"),
    (60, "01m"), (61, "01m 01s"), (3600, "1h"), (3661, "1h 01m 01s"), (90000, "25h")])
def test_stage_time_format_preserves_existing_display(seconds, expected):
    """Local and remote clocks retain the established duration spelling at boundaries."""
    from ucagent.util.functions import format_stage_elapsed

    assert format_stage_elapsed(seconds) == expected


def test_large_completion_notice_keeps_mission_formatter_out_of_bounded_placeholder(console):
    """A large mission result still produces a readable notice rather than a shape error."""
    token = COMMAND_ORIGIN.set((console.session.id, "mission_info", False))
    try:
        row = console.host.operations.submit("mission_info", lambda ctx: {"mission_name": "test", "current_index": 0,
            "stages": [{"title": "x" * 70000, "index": 0}]}, result_kind="command")
    finally:
        COMMAND_ORIGIN.reset(token)
    console.host.operations.wait(row["id"], 2)
    notice = console.completed_output()
    assert "Read the operation by ID for its full result." in notice and row["id"] in notice
    assert console.host.operations.get(row["id"])["result"]["stages"][0]["title"] == "x" * 70000
    assert len(notice) < 1000


def test_archiving_preserves_command_error_mappings(runtime):
    """An error mapping without optional display keys must still finish and remain queryable."""
    _, owner, _ = runtime
    error = {"reason": "evidence missing"}
    row = owner.record_result("evidence", None, error=error)
    assert row["state"] == "failed" and row["error"] == error
    assert row["id"] not in owner._records
    assert owner.get(row["id"])["error"] == error
    assert owner.wait(row["id"], 0)["error"] == error
    cursor, completed = owner.completed_since()
    assert len(completed) == 1 and completed[0]["error"] == error
    assert owner.completed_since(cursor) == (cursor, [])


@pytest.mark.asyncio
async def test_console_title_stays_fixed_when_continuous_output_is_evicted(console):
    """Retained output stays bounded without adding history notices to the Console title."""
    from ucagent.interfaces.terminal.tui.app import VerifyApp
    from ucagent.interfaces.terminal.tui.widgets.console import ConsoleWidget

    app = VerifyApp(console)
    async with app.run_test():
        widget = app.query_one(ConsoleWidget)
        for _ in range(9):
            widget.append_output("x" * 8192)
        assert widget.border_title == "Console"
        assert sum(len(entry.payload) for entry in widget.export_state().entries) <= DISPLAY_CHARS
        widget.clear_output()
        assert widget.border_title == "Console"


@pytest.mark.asyncio
@pytest.mark.parametrize("sub", [False, True])
@pytest.mark.parametrize("seeded", [False, True])
async def test_initial_state_messages_and_input_do_not_wait_for_live_status(sub, seeded, monkeypatch):
    """A blocked live query cannot hold the Screen pump, first messages or later streaming."""
    import asyncio
    from textual.widgets import Input, Static
    from ucagent.interfaces.terminal.tui.global_app import AttachApp
    from ucagent.runtime.events import EventBuffer
    from ucagent.util.output import AGENT_ACTOR
    from test_tui_event_routing import displayed

    events = EventBuffer()
    mission = {"mission_name": "Saved mission", "current_index": 0,
               "stages": [{"index": 0, "title": "1-check_interface", "is_current": True}]}
    events.identity = {"client_id": "client"}
    child = {"sub_id": "target", "client_id": "client", "sub_attempt": 1, "status": "running", "display_name": "1-check_interface",
             "mission": mission}
    state = {"task_id": "task", "client_id": "client", "cmd_api": {"status": "running"},
             "mission": mission, "children": [child], "status": "running"}
    entered, release = threading.Event(), threading.Event()
    reads = []

    def status(task_id, *, live=True):
        """Represent a fast saved snapshot and a slow filesystem/status projection."""
        reads.append(live)
        if live:
            entered.set()
            assert release.wait(5)
        return state

    def cmd(task_id, path, *, params):
        """Exercise production filtering and cursors without network timing noise."""
        return events.read(params["view"], after=None if params.get("recent") else params["after"],
            generation=params.get("generation"), sub_id=params["sub_id"],
            sub_attempt=params.get("sub_attempt"))

    def request(method, path, *, params):
        """Serve the sub history page after the blocked live refresh finishes."""
        assert (method, path, params) == ("GET", "/api/task/task/subs", {"after": "", "before": "", "limit": 50})
        return {"subs": [], "cursor": "", "has_more": False}

    client = MasterTaskClient("http://unused.invalid")
    client.task = lambda key: status(key, live=False)
    client.status, client.cmd, client.request = status, cmd, request
    client.sub_status = lambda key, *_: status(key)
    parent = SuperAgentView(TaskViews(client), "task", snapshot=state if seeded else None)
    view = SubAgentView(parent, "target") if sub else parent
    token = AGENT_ACTOR.set({"sub_id": "target", "sub_attempt": 1} if sub else None)
    try:
        events.append("First message\n")
    finally:
        AGENT_ACTOR.reset(token)
    try:
        async with AttachApp(view).run_test(size=(140, 46)) as pilot:
            screen = pilot.app.screen
            deadline = asyncio.get_running_loop().time() + 1.5
            while "First message" not in displayed(screen.messages_panel):
                assert asyncio.get_running_loop().time() < deadline
                await pilot.pause(.01)
            assert entered.is_set() and not release.is_set()
            assert "Saved mission" in str(screen.query_one("#mission-title", Static).render())
            assert reads.count(False) == (0 if seeded else 1)
            await pilot.press("a", "b")
            assert screen.query_one(Input).value == "ab"
            token = AGENT_ACTOR.set({"sub_id": "target", "sub_attempt": 1} if sub else None)
            try:
                events.append("Continued streaming\n")
            finally:
                AGENT_ACTOR.reset(token)
            deadline = asyncio.get_running_loop().time() + 1.5
            while "Continued streaming" not in displayed(screen.messages_panel):
                assert asyncio.get_running_loop().time() < deadline
                await pilot.pause(.01)
            assert not release.is_set()
            # A pending poll can finish after shutdown starts, while the screen is still attached.
            assert screen._is_current_page()
            with monkeypatch.context() as patch:
                patch.setattr(type(pilot.app), "is_running", property(lambda app: False))
                assert not screen._is_current_page()
            release.set()
    finally:
        release.set()


@pytest.mark.parametrize("listed", [False, True])
def test_sub_initial_snapshot_preserves_pinned_history_without_live_query(listed):
    """First paint loads the exact historical sub even when the parent has relaunched."""
    historical = {"sub_id": "same-id", "client_id": "old", "sub_attempt": 2,
                  "historical": True, "status": "verified", "state": "verified", "summary": "Original evidence"}
    current = {"sub_id": "same-id", "client_id": "new", "sub_attempt": 1, "status": "running"}
    reads, requests = [], []

    def status(task_id, *, live=True):
        """Allow saved parent state only, without borrowing the new sub's identity."""
        assert task_id == "task" and not live
        reads.append(live)
        return {"task_id": task_id, "client_id": "new", "cmd_api": {"status": "running"},
                "children": [historical, current] if listed else [current]}

    def request(method, path):
        """Retrieve the pinned archive record instead of querying the replacement sub."""
        assert (method, path) == ("GET", "/api/task/task/sub/old/same-id")
        requests.append(path)
        return {"sub": historical}

    client = MasterTaskClient("http://unused.invalid")
    client.task = lambda key: status(key, live=False)
    client.request = request
    parent = SuperAgentView(TaskViews(client), "task")
    view = SubAgentView(parent, "same-id", client_id="old")
    snapshot = view.initial_snapshot()
    assert snapshot["stream_id"] == "task/old/same-id/2"
    assert snapshot["summary"] == "Original evidence"
    assert snapshot["historical"] and snapshot["readonly"] and not snapshot["connected"]
    assert view.initial_snapshot() == snapshot
    assert reads == [False] and len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("removed", ["#console-input", "#console-output"])
async def test_console_timer_stops_rendering_when_descendants_unmount(console, removed):
    """A queued timer must not consume output after either rendering child disappears."""
    from ucagent.interfaces.terminal.tui.app import VerifyApp
    from ucagent.interfaces.terminal.tui.widgets.console import ConsoleWidget

    app = VerifyApp(console)
    async with app.run_test():
        widget = app.query_one(ConsoleWidget)
        await widget.query_one(removed).remove()
        assert widget._input.is_attached
        widget.queue_output("Retain pending output\n")
        widget._tick()
        assert widget._batch_queue.snapshot() == "Retain pending output\n"
    assert console.tui_console_state.pending_text == "Retain pending output\n"
