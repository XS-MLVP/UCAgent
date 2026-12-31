"""Runtime read contracts across local controls, Global scope and archived executions."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from textual.widgets import Static

from test_console_runtime import console
from test_control_api_runtime import api
from test_global_agent import runtime, start
from test_runtime_stage_control import build_runtime
from ucagent.interfaces.server.api_cmd import ControlApiServer
from ucagent.interfaces.terminal.tui.app import VerifyApp
from ucagent.interfaces.terminal.tui.widgets.status_bar import StatusBar
from ucagent.runtime.global_session.events import GlobalInbox
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.task_contracts import TaskNotFound, TaskUnavailable
from ucagent.runtime.task_queue import TaskQueue
from ucagent.runtime.task_store import TaskStore
from ucagent.runtime.views.contracts import Stream
from ucagent.runtime.views.management import ManagementViews
from ucagent.runtime.views.tasks import TaskViews


@pytest.mark.asyncio
async def test_single_tick_shares_statistics_and_keeps_http_cursors_independent(console, monkeypatch):
    """Render both widgets from one sample while Web reads the same runtime independently."""
    host = console.host
    host.agent.cfg.set_value("services.cmd", {"xpra": {}})
    server = ControlApiServer(host.controller, host_control=host, operations=host.operations, registry=host.registry)
    try:
        with TestClient(server._app) as http:
            app = VerifyApp(console)
            async with app.run_test():
                sample = Mock(return_value={"LLM": "same-sample"})
                monkeypatch.setattr(host.agent, "status_info", sample)
                app.refresh_panel()
                app.refresh_runtime_state()
                sample.assert_called_once_with()
                assert "same-sample" in app.query_one(StatusBar)._raw_text
                assert "same-sample" in str(app.query_one("#status-summary", Static).content)
                host.message_echo("independent-window")
                params = {"after": 0, "view": "activity"}
                first = http.get("/api/events", params=params).json()
                app.flush_console_output()
                second = http.get("/api/events", params=params).json()
                for page in (first, second):
                    assert sum("independent-window" in row["text"] for row in page["data"]) == 1
                messages = app._messages_widget.export_state()
                assert "independent-window" in messages.current_line_buffer or any(
                    "independent-window" in row.plain for row in messages.render_history)
    finally:
        server.stop()


def test_panel_and_activity_cost_and_http_parity(api, monkeypatch):
    """Lightweight reads skip history, tools schemas, model work and file scans."""
    client, host, state = api
    for stage in state.manager.stages:
        monkeypatch.setattr(stage, "get_time_cost", lambda: 12.5)
    state.manager.stages[0].fail_count = 4
    host.agent.test_tools = [SimpleNamespace(name="example", call_count=2, is_hot=lambda: True)]
    with monkeypatch.context() as patch:
        patch.setattr(host.controller, "changed_files", lambda *a, **k: pytest.fail("unexpected scan"))
        for stage in state.manager.stages:
            patch.setattr(stage, "get_stage_outcome", lambda: pytest.fail("unexpected history"))
        panel = host.views.panel()
        assert host.views.activity()["operations"] == []
        assert panel["tools"] == [{"name": "example", "call_count": 2, "is_hot": True}]
        assert panel["mission"]["stages"][0]["fail_count"] == 4
        assert "outcome" not in panel["mission"]["stages"][0]
        panel["mission"]["stages"].clear()
        assert len(host.views.panel()["mission"]["stages"]) == 3
    web = client.get("/api/runtime/status?details=false").json()["data"]
    current = host.views.panel()
    assert {key: web[key] for key in current} == current
    assert state.agent.invoke_round == state.gate.calls == 0


def test_standalone_cmd_and_saved_workspace_query_contract(tmp_path):
    """Use the existing executor and buffer with no Host or borrowed saved-workspace data."""
    state = build_runtime(tmp_path)
    state.agent.cfg.set_value("services.cmd", {"xpra": {}})
    server = ControlApiServer(state.control)
    try:
        child = tmp_path / "child"
        (child / ".ucagent").mkdir(parents=True)
        (child / ".ucagent/ucagent_info.json").write_text(json.dumps({
            "seed": 17, "mission_name": "Saved run", "time_begin": 100, "time_end": 112,
        }))
        selected = state.control.workspace_access.select("child")
        server._console_capture.events.append("live")
        with TestClient(server._app) as client:
            assert server.views.operations is state.owner
            assert client.get("/api/events").json()["data"][-1]["text"] == "live"
            assert not server.views.events(selected, "activity")["available"]
            assert server.views.tools(selected) == []
            for workspace in ("", "child"):
                invalid = client.get("/api/changed_files", params={"count": -1, "sub_workspace": workspace})
                assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "invalid_argument"
            stats = server.views.statistics(selected)
            assert stats["Seed"] == 17 and stats["Run Time"] == "00:00:12"
            assert server.views.mission(selected)["mission_name"] == "Saved run"
            assert client.get("/api/status?sub_workspace=child").json()["data"] == "\n".join(
                f"{key}: {value}" for key, value in stats.items())
            assert client.get("/api/runtime/status").json()["data"]["operations"] == []
            assert client.get("/api/runtime/sub/missing").status_code == 404
    finally:
        server.stop()
        state.owner.close()


def test_global_delta_checks_scope_before_membership_and_keeps_source_cursor(runtime, monkeypatch):
    """An empty visible page still advances, and scope exits remove a previously shown task."""
    first = start(runtime)["task_id"]
    second = start(runtime, independent=True, request_id="second")["task_id"]
    private = runtime.client.rows[first]
    private.update(source_workspace="/outside", task_name="hidden")
    page = runtime.views.tasks(limit=1)
    assert page["agents"] == [] and page["has_more"] and page["cursor"] == first
    assert [row["task_id"] for row in runtime.views.tasks(page["cursor"])["agents"]] == [second]
    delta = runtime.views.changes(20, {first, second})
    assert delta["removed"] == [first] and delta["reload_page"]
    assert [row["task_id"] for row in delta["updated"]] == [second]
    assert "hidden" not in json.dumps(delta)
    monkeypatch.setattr(runtime.client, "changes", lambda _: {
        "changes": [{"task_id": first, "deleted": False, "task": private}], "cursor": 71, "has_more": True})
    assert runtime.views.changes(21, set()) == {
        "updated": [], "removed": [], "reload_page": False, "cursor": 71, "has_more": True}
    with pytest.raises(ValueError, match="outside"):
        runtime.views.children(private)
    with pytest.raises(ValueError, match="outside"):
        runtime.task_views.events(Stream(first, private["client_id"]), private, view="message", after=0, generation=None)
    with pytest.raises(ValueError, match="outside"):
        runtime.task_views.initial_snapshot(first)


def test_inbox_snapshots_and_interrupt_are_turn_specific(runtime):
    """A delayed Ctrl-C must neither interrupt the next turn nor expose prompts."""
    host = SimpleNamespace(events=EventBuffer(), operations=Mock(), _wake=Mock())
    runtime.inbox = GlobalInbox(host, runtime.root)
    runtime.inbox.submit("first prompt", session_id="one")
    runtime.inbox.submit("second prompt", session_id="two")
    runtime.inbox.active = runtime.inbox.items[0]
    runtime.inbox.active.update(state="running", operation_id="first")
    observed = runtime.views.inbox_state()
    assert observed == {"queued": 1, "historical": 0, "interrupted": 0, "active_operation": "first",
                        "latest": {"state": "queued", "error": None}}
    runtime.inbox.active = runtime.inbox.items[1]
    runtime.inbox.active.update(state="running", operation_id="second")
    assert not runtime.cancel_turn(observed["active_operation"], session_id="one")
    assert not runtime.cancel_turn("second", session_id="one")
    host.operations.cancel.assert_not_called()
    assert runtime.cancel_turn("second", session_id="two")
    host.operations.cancel.assert_called_once_with("second")


def test_disconnection_freezes_matching_execution_only():
    """Retry transient failures without converting permission or removal into a cached success."""
    row = {"task_id": "a", "client_id": "one", "cmd_api": {"status": "running"},
           "mission": {"stages": [{"time_running": True}]}, "tools": [{"is_hot": True}],
           "env": {"internal": "never show"}, "resolved_command": ["private"]}
    client = Mock()
    client.status.return_value = row
    client.history.return_value = {"subs": [], "has_more": False, "cursor": ""}
    views = TaskViews(client)
    previous, cache = views.super_snapshot("a")
    assert "env" not in previous and "resolved_command" not in previous and "cmd_api" not in previous
    client.status.side_effect = TaskUnavailable("offline")
    frozen, _ = views.super_snapshot("a", previous=previous, cache=cache)
    assert frozen["readonly"] and not frozen["connected"] and frozen["connection_error"] == "offline"
    assert not frozen["tools"][0]["is_hot"] and not frozen["mission"]["stages"][0]["time_running"]
    assert previous["tools"][0]["is_hot"] and row["mission"]["stages"][0]["time_running"]
    with pytest.raises(TaskUnavailable):
        views.super_snapshot("b", previous=previous)
    for failure in (TaskNotFound("removed"), ValueError("denied")):
        client.status.side_effect = failure
        with pytest.raises(type(failure), match=str(failure)):
            views.super_snapshot("a", previous=previous, cache=cache)
    client.status.side_effect = None
    client.status.return_value = {"task_id": "a", "client_id": "two", "cmd_api": {"status": "running"}}
    replaced, _ = views.super_snapshot("a", previous=previous, cache=cache)
    assert replaced["stream_id"] == "a/two" and "mission" not in replaced and "tools" not in replaced
    assert client.history.call_count == 2


def test_management_views_keep_stores_and_presentation_authority_separate(tmp_path):
    """Identical IDs in two management roots cannot share task data or override accepted facts."""
    stores = [TaskStore(tmp_path / name) for name in ("left", "right")]
    try:
        for store, name in zip(stores, ("left", "right")):
            store.tasks["t"] = {"task_id": "t", "client_id": "run", "task_name": name,
                                "process_status": "stopped", "task_outcome": "failed"}
            store.displays["t/run"] = {"task_id": "t", "client_id": "run", "task_outcome": "succeeded",
                                       "statistics": {"LLM": name}, "env": {"internal": "never show"}}
            store.flush()
        for store, name in zip(stores, ("left", "right")):
            views = ManagementViews(store, TaskQueue([]))
            page = views.tasks()
            assert page["tasks"][0]["task_name"] == name
            display = views.presentation(store.tasks["t"])
            assert display["statistics"] == {"LLM": name}
            assert "task_outcome" not in display and "env" not in display
            display["statistics"].clear()
            assert store.displays["t/run"]["statistics"]["LLM"] == name
            store.displays["t/run"]["client_id"] = "foreign"
            assert views.presentation(store.tasks["t"]) is None
    finally:
        for store in stores:
            store.db.close()


def test_saved_final_sub_follows_retry_until_execution_ends(tmp_path):
    """A final Sub attempt can be retried while its Super is still running."""
    store = TaskStore(tmp_path / "master")
    try:
        management = ManagementViews(store, TaskQueue([]))
        task = {"task_id": "t", "client_id": "run", "process_status": "running", "cmd_api": {"status": "running"}}
        store.tasks["t"] = task
        store.save_sub("t", "run", {"sub_id": "s", "sub_attempt": 1, "status": "needs_attention",
                                    "final": True, "statistics": {"Tool Calls": 5}})
        client = Mock()
        client.history.return_value = {"sub": management.sub_detail("t", "run", "s")}
        views = TaskViews(client)
        parent = views.initial_snapshot("t", task)
        saved = views.sub_snapshot(parent, "s", "run", live=False)
        assert saved["historical"] and saved["final"] and saved["stream_id"] == "t/run/s/1"
        store.save_sub("t", "run", {"sub_id": "s", "sub_attempt": 2, "status": "running", "final": False})
        client.sub_status.return_value = {**task, "children": [store.subs["t/run/s"]]}
        retry = views.sub_snapshot(parent, "s", "run", live=True, previous=saved)
        assert retry["connected"] and retry["stream_id"] == "t/run/s/2" and "statistics" not in retry
        client.sub_status.return_value = {**task, "process_status": "stopped", "history_complete": True,
                                          "children": [{**retry, "final": True, "historical": True, "status": "verified"}]}
        ended = views.sub_snapshot(parent, "s", "run", live=True, previous=retry)
        assert ended["readonly"] and ended["status"] == "verified"
        client.sub_status.reset_mock()
        assert views.sub_snapshot(parent, "s", "run", live=True, previous=ended) == ended
        client.sub_status.assert_not_called()
    finally:
        store.db.close()


def test_mixed_attempt_event_page_cannot_advance_cursor():
    """Discard the complete response if an event belongs to another retry."""
    stream = Stream("task", "run", "sub", 2)
    client = Mock()
    wrong = {"task_id": "task", "client_id": "run", "sub_id": "sub", "sub_attempt": 3}
    client.events_page.side_effect = [
        {"client_id": "run", "data": [{**wrong, "sub_attempt": 2}, wrong], "cursor": 300, "generation": "other"},
        {"available": False, "data": [], "cursor": 4, "has_more": False},
    ]
    snapshot = {"stream_id": stream.id, "live_events": True}
    page = TaskViews(client).events(stream, snapshot, view="activity", after=4, generation="original")
    assert page == {"available": False, "data": [], "cursor": 4, "has_more": False}
    live, archive = client.events_page.call_args_list
    assert live.kwargs["live"] and not archive.kwargs["live"]
    assert archive.kwargs["after"] == 4 and archive.kwargs["sub_attempt"] == 2


def test_filtered_task_pages_keep_the_same_predicate_in_both_directions(tmp_path):
    store = TaskStore(tmp_path / "filtered")
    try:
        views = ManagementViews(store, TaskQueue([]))
        for key, role, state in [("a", "single", "running"), ("b", "super", "running"),
                                 ("c", "single", "stopped"), ("d", "single", "running")]:
            store.tasks[key] = dict(task_id=key, client_id="run", agent_role=role, process_status=state,
                                    workflow="fixture:UT", dut_name="Adder", task_name="Test " + key)
        store.flush()
        options = dict(search=":ut", filter_by="active", limit=1)
        first = views.tasks(**options)
        second = views.tasks(after=first["cursor"], **options)
        last = views.tasks(after=second["cursor"], **options)
        assert [page["tasks"][0]["task_id"] for page in (first, second, last)] == ["a", "b", "d"]
        assert not first["has_previous"] and not last["has_more"]
        assert views.tasks(before=last["first"], **options) == second
        for choice, ids in [("single", "acd"), ("super", "b"), ("ended", "c"), ("waiting_human", "")]:
            assert [row["task_id"] for row in views.tasks(search="ADDER", filter_by=choice)["tasks"]] == list(ids)
        assert not views.tasks(search="absent")["tasks"]
        with pytest.raises(ValueError):
            views.tasks(filter_by="invalid")
    finally:
        store.db.close()
