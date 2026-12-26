"""Exercise Global delivery across restart, operation boundaries and slow Master reads."""
import json
from types import SimpleNamespace
import threading

import pytest

from test_global_agent import runtime, start
from test_global_tui import global_session
from test_multi_persistence import inbox_host
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.global_session.events import GlobalInbox, InboxFull
from ucagent.runtime.global_session.sessions import GlobalSession
from ucagent.runtime.output import OutputBuffer
from ucagent.runtime.task_store import TaskStore


def test_user_priority_survives_restart_and_preserves_turn_context(tmp_path):
    host = inbox_host()
    inbox = GlobalInbox(host, tmp_path)
    for number in range(3):
        inbox.submit(f"result {number}", request_id="original", event_id=f"task-{number}:client:done")
    inbox = GlobalInbox(host, tmp_path)
    prompts = []
    actions = []
    host.agent = SimpleNamespace(one_loop=prompts.append)
    host.snapshot = lambda: {"instance": "ready"}
    host.startup = SimpleNamespace(_ready=threading.Event())
    host.startup._ready.set()
    host.operations = SimpleNamespace(
        submit=lambda name, action, **kwargs: actions.append(action) or {"id": str(len(actions))},
        get=lambda key: {"state": "succeeded"})
    inbox.submit("first instruction")
    inbox.submit("second instruction")
    for expected in ("first instruction", "second instruction", "result 0", "result 1", "result 2"):
        inbox.tick()
        actions[-1](SimpleNamespace(checkpoint=lambda: None))
        assert prompts[-1].endswith(expected)
    assert "result 0" not in prompts[0] and "second instruction" not in prompts[0]
    assert "first instruction" in prompts[1]
    assert "second instruction" not in prompts[2]
    inbox.tick()
    assert not inbox.pending()


def test_full_notification_backlog_leaves_room_for_operator(tmp_path):
    inbox = GlobalInbox(inbox_host(), tmp_path)
    inbox.MAX_PENDING = 2
    inbox.submit("first", event_id="one")
    inbox.submit("second", event_id="two")
    with pytest.raises(InboxFull):
        inbox.submit("third", event_id="three")
    inbox.submit("operator")
    with pytest.raises(InboxFull):
        inbox.submit("overflow")


def test_operator_does_not_wait_for_master_or_another_notification(global_session, monkeypatch):
    frontend, session, _ = global_session
    entered, release = threading.Event(), threading.Event()
    running, finish = threading.Event(), threading.Event()
    user, last = threading.Event(), threading.Event()
    calls = []

    def changes(after):
        entered.set()
        assert release.wait(8)
        return {"changes": [], "cursor": after, "has_more": False}

    def model(prompt):
        calls.append(prompt.splitlines()[-1])
        if calls[-1] == "first":
            running.set()
            assert finish.wait(8)
        elif calls[-1] == "question":
            user.set()
        else:
            last.set()

    frontend.host.agent.one_loop = model
    frontend.host.startup.release()
    session.inbox.submit("first", event_id="first")
    session.inbox.submit("second", event_id="second")
    session.tick()
    assert running.wait(2)
    monkeypatch.setattr(session.client, "changes", changes)
    session.start()
    try:
        assert entered.wait(3)
        session.submit_input("question")
        assert calls == ["first"]
        finish.set()
        assert user.wait(2)
        assert calls[:2] == ["first", "question"]
        release.set()
        assert last.wait(3)
        assert calls == ["first", "question", "second"]
    finally:
        finish.set()
        release.set()


def reopen(session):
    host = SimpleNamespace(events=EventBuffer(), output=OutputBuffer(), _wake=threading.Event(), exit_on_completion=False,
                           snapshot=lambda: {"instance": "idle"})
    return GlobalSession(session.workspace, settings=session.settings, catalog=session.catalog,
                         client=session.client, host=host)


@pytest.mark.parametrize("split", [False, True])
def test_offline_stops_are_reported_without_model_turns(runtime, tmp_path, split):
    store = TaskStore(tmp_path / "master")
    runtime.client.notices = store.notice_page
    for mode in ("single", "multi"):
        key = start(runtime, independent=True, mode=mode)["task_id"]
        row = runtime.client.rows[key]
        row.update(process_status="stopped")
        store.tasks[key] = row.copy()
    store.flush()
    runtime.close()
    session = reopen(runtime)
    try:
        if split:
            session.tick()
        for key, row in session.client.rows.items():
            row.update(task_outcome="cancelled", evidence_status="missing", error="No final receipt")
            store.tasks[key].update(row)
        store.flush()
        session.tick()
        assert not session.inbox.pending()
        assert all(session.references[key]["settled"] for key in session.client.rows)
        assert session.progress["notice_cursor"] == store.notice_page(0, str(session.root))["cursor"]
        output = "".join(row["text"] for row in session.events.read("system")["data"])
        assert "cancelled" in output and all(key in output for key in session.client.rows)
        assert session.host.output.get_lines() == ["Global · cancelled (2) · task-1, task-2"]
        session.close()
        session = reopen(runtime)
        session.tick()
        assert not session.inbox.pending() and not session.events.read("system")["data"]
    finally:
        session.close()
        store.db.close()


def test_pause_and_important_statuses_remain_distinct(runtime):
    rows = []
    for i in range(6):
        key = start(runtime, independent=True, request_id=str(i))["task_id"]
        row = runtime.client.rows[key]
        row.update(process_status="running", execution="paused", cmd_api={"status": "running"})
        rows.append(row)
    rows[1].update(recovery={"issue": {"kind": "operator", "id": "stop"}})
    rows[2].update(recovery={"issue": {"kind": "budget", "id": "budget"}}, execution="waiting_human")
    rows[3].update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    rows[4].update(process_status="failed", task_outcome="failed", evidence_status="missing")
    rows[5].update(stage_issues=[{"id": "real-issue"}])
    runtime.close()
    session = reopen(runtime)
    try:
        session.tick()
        session.tick()
        assert {item["request_id"] for item in session.inbox.items} == {"2", "3", "4", "5"}
        assert all(item["event_id"] for item in session.inbox.items)
    finally:
        session.close()


def test_saved_stops_are_reported_once_without_consuming_user_or_failure(runtime):
    runtime.close()
    inbox = GlobalInbox(inbox_host(), runtime.root)
    stopped = {"task_id": "task-1", "client_id": "run", "process_status": "stopped",
               "task_outcome": "cancelled", "evidence_status": "rejected"}
    text = "Task state changed.\n" + json.dumps(stopped)
    key = "task-1:run:cancelled:rejected:None::request:None:None"
    inbox.submit(text, event_id=key)
    inbox.submit(text)
    inbox.submit("Task state changed.\n" + json.dumps(dict(stopped, task_outcome="failed")),
                 event_id="task-1:run:failed:rejected:None::request:None:None")
    inbox.submit("Historical update.\n" + json.dumps(dict(stopped, historical=True, event="exited")),
                 event_id="notice:task-1:run:exited:stopped")
    for attempt in range(2):
        session = reopen(runtime)
        try:
            assert [item["state"] for item in session.inbox.items] == ["delivered", "queued", "queued", "delivered"]
            assert session.inbox.submit(text, event_id=key)["deliveries"] == 0
            assert len(session.events.read("system")["data"]) == (2 if attempt == 0 else 0)
        finally:
            session.close()


def test_checker_stall_and_cancelled_task_with_unresolved_issue_need_attention(runtime):
    key = start(runtime)["task_id"]
    row = runtime.client.rows[key]
    row.update(process_status="running", execution="paused", cmd_api={"status": "running"},
               stop_reason="checker_stall")
    runtime.close()
    session = reopen(runtime)
    try:
        session.tick()
        assert session.inbox.state()["queued"] == 1
        row.update(process_status="stopped", task_outcome="cancelled", evidence_status="missing",
                   recovery={"issue": {"kind": "input", "id": "new-input"}})
        session.tick()
        assert session.inbox.state()["queued"] == 2
    finally:
        session.close()


def test_exit_after_cancellation_needs_no_model_turn(runtime):
    key = start(runtime)["task_id"]
    row = runtime.client.rows[key]
    row.update(process_status="running", execution="running", cmd_api={"status": "running"})
    runtime.continue_workflow(key, control_id="resume")
    runtime.cancel_workflow(key)
    assert row["process_status"] == "stopping"
    runtime.close()
    session = reopen(runtime)
    shutdowns = []
    session.host.exit_on_completion = True
    session.host.operations = SimpleNamespace(_model_id=None)
    session.host.request_shutdown = lambda reason, exit_code: shutdowns.append((reason, exit_code))
    try:
        session.tick()
        assert not shutdowns and not session.inbox.pending()
        assert session.host.output.get_lines() == ["Global · stopping (1) · task-1"]
        row.update(process_status="stopped", task_outcome="cancelled")
        session.tick()
        assert not shutdowns and not session.inbox.pending()
        row.update(evidence_status="missing")
        session.tick()
        assert shutdowns == [("global_request_finished", 0)]
        assert not session.inbox.pending()
    finally:
        session.close()


def test_single_pause_observations_survive_batch_projection_and_reconnect(runtime, tmp_path):
    from ucagent.runtime.task_queue import TaskQueue
    from ucagent.runtime.views.management import ManagementViews

    key = start(runtime, mode="single")["task_id"]
    row = runtime.client.rows[key]
    runtime.close()
    store = TaskStore(tmp_path / "master")
    views = ManagementViews(store, TaskQueue())
    session = reopen(runtime)
    session.client.status_batch = lambda ids: {r["task_id"]: r for r in views.status_batch(ids)["tasks"]}

    def observe(execution, reason=None, operation=None, cmd="running"):
        row.update(process_status="running", cmd_api={"status": cmd}, runtime_snapshot={
            "execution": execution, "stop_reason": reason, "pause_operation_id": operation})
        store.tasks[key] = row.copy()
        store.flush()
        session.tick()

    try:
        observe("paused")
        observe("running")
        observe("paused", "checker_stall", "a")
        assert session.inbox.state()["queued"] == 1
        first = session.inbox.items[0]["event_id"]
        assert session._current_notification(first)
        observe("paused", "checker_stall", "a")
        observe("paused", "checker_stall", "b")
        assert not session._current_notification(first)
        assert session.inbox.state()["queued"] == 2
        observe("running")
        observe("paused", cmd="pending")
        observe("paused", "checker_stall", "c")
        observe("paused", "checker_stall", "c")
        assert session.inbox.state()["queued"] == 3
        assert all("checker_stall" in item["text"] for item in session.inbox.items)
        assert len(session.host.output.get_lines()) == 1
    finally:
        session.close()
        store.db.close()
