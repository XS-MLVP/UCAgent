"""Verify exit summaries, durable workflow reports and execution-scoped navigation."""
import copy
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from textual.widgets import Input, Static, Tree

from test_global_agent import runtime, start
from test_global_tui import global_session, saved_output, wait_for_agent_messages
from test_master_managed import managed, prepare
from test_multi_launch import process_fixture
from ucagent.core.task.notices import WorkflowOutbox
from ucagent.interfaces.terminal.presentation import management_exit_text, task_exit_text
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
from ucagent.interfaces.terminal.tui.global_app import GlobalApp, AttachApp
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.global_session.events import GlobalInbox
from ucagent.runtime.global_session.sessions import GlobalSession
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.runtime.task_store import TaskStore


def test_management_exit_is_scoped_paginated_and_failure_aware(tmp_path):
    """Only authorized, executing top-level rows survive the exit filter."""
    def row(number, state="running", **fields):
        """Construct independent process and execution facts."""
        return {"task_id": f"task-{number}", "process_status": "running", "agent_role": "single",
                "execution": state, "dut_name": "DUT", "client_id": str(number), **fields}

    pages = {"": [row(10), row(1, "paused"), row(3, process_status="stopped"), row(4, "waiting_human"),
                  row(5, agent_role="sub"), row(6, process_status="failed"), row(7, awaiting_finalization=True)],
             "next": [row(2, agent_role="super"), row(10), row(9), row(8, "idle"), row(11, process_status="waiting")]}

    def page(*, after, limit):
        """Include duplicate membership across two pages."""
        return {"tasks": pages[after], "cursor": "next", "has_more": not after, "watermark": 6 if after else 4}

    client = SimpleNamespace(task_page=page, changes=lambda after: {"changes": [], "has_more": False})
    text = management_exit_text(client, tmp_path, visible=lambda item: item["task_id"] != "task-9")
    assert [line.strip() for line in text.splitlines() if line.startswith("  ")] == [
        "task-2  Super  DUT", "task-10  Single  DUT"]
    assert "1 task needs input" in text and "offline" in text
    assert "task-9 " in management_exit_text(client, tmp_path)
    def changes(after):
        """One task stopped during enumeration and another left the operator's scope."""
        assert after == 4
        return {"changes": [{"task_id": "task-2", "deleted": True},
                            {"task_id": "task-10", "deleted": False, "task": row(10, process_status="stopped")},
                            {"task_id": "task-9", "deleted": False, "task": row(9)}], "has_more": False}

    client.changes = changes
    assert "No verification tasks are running." in management_exit_text(
        client, tmp_path, visible=lambda item: item["task_id"] != "task-9")
    client.changes = lambda after: {"changes": [], "has_more": False}
    pages.update({"": [], "next": []})
    assert "No verification tasks are running." in management_exit_text(client, tmp_path)

    def unavailable(**kwargs):
        """Fail the private query without starting a replacement service."""
        raise TaskUnavailable("offline")

    client.task_page = unavailable
    text = management_exit_text(client, tmp_path)
    assert "incomplete" in text and "No verification" not in text


@pytest.mark.parametrize("fields,expected", [
    ({}, "running in the background"), ({"execution": "idle"}, "idle in the background"),
    ({"execution": "waiting_human"}, "waiting for input"), ({"execution": "paused"}, "paused"),
    ({"awaiting_finalization": True}, "awaiting finalization"), ({"instance": "closed"}, "stopping"),
    ({"process_status": "stopped", "evidence_status": "reported"}, "stopped. Verification is pending"),
    ({"process_status": "failed"}, "stopped. Verification failed"),
    ({"client_id": "replaced"}, "execution changed")])
def test_exit_uses_exact_execution_and_quotes_root(fields, expected):
    """An old heartbeat cannot override the process or receipt discriminator."""
    row = {"client_id": "current", "process_status": "running", "execution": "running", **fields}
    text = task_exit_text("task-2", "current", row, "a b")
    assert expected in text
    if not fields:
        assert "ucagent attach task-2 --root 'a b'" in text
    else:
        assert "is running" not in text


def test_notices_survive_worker_crash_relaunch_and_inbox_pressure(runtime, tmp_path):
    """Recover a local outbox before any heartbeat and replay across two independent restarts."""
    ref = start(runtime)
    key = ref["task_id"]
    original = runtime.client.rows[key]
    original.update(process_status="running", launch_mode="process")
    root = tmp_path / "master_db"
    store = TaskStore(root)
    store.tasks[key] = original
    client_id = original["client_id"]
    outbox = WorkflowOutbox(root / "task_history" / key / client_id, client_id)
    for event, kind in (("stage_issue", "checker"), ("requested", "budget"), ("resolved", "budget"),
                        ("review", "review"), ("workflow_failed", "failure")):
        outbox.publish(event, kind, kind, "api_key=private-value", stage_index=2)
    page = list(outbox.pending().values())
    store.receive_notices(original, page[:2])
    store.flush()
    store.receive_notices(original, page[:2])
    store.tasks[key].update(process_status="failed", evidence_status="missing", task_outcome="failed")
    store.flush()
    assert not outbox.pending()
    store.db.close()
    store = TaskStore(root)
    assert not store.notice_page(0, "another-owner")["items"]
    facts = store.notice_page(0, str(runtime.root))["items"]
    assert len(facts) == 7 and "private-value" not in json.dumps(facts)
    original.update(client_id="another-run", process_status="running", execution="running")
    runtime.client.notices = store.notice_page
    runtime.close()

    def reopen():
        """Use real session and inbox persistence without running a model."""
        host = SimpleNamespace(events=EventBuffer(), _wake=SimpleNamespace(set=lambda: None), exit_on_completion=False)
        session = GlobalSession(runtime.workspace, settings=runtime.settings, catalog=runtime.catalog,
                                client=runtime.client, host=host)
        session.inbox.tick = lambda: None
        return session

    session = reopen()
    session.inbox.MAX_PENDING = 2
    session.tick()
    assert len(session.inbox.items) == 2 and session.progress.get("notice_cursor", 0) == 0
    session.close()
    session = reopen()
    session.tick()
    session.tick()
    assert len(session.inbox.items) == len(facts)
    assert session.progress["notice_cursor"] == facts[-1]["sequence"]
    for item in session.inbox.items:
        record = json.loads(item["text"].split("\n")[1])
        assert record["historical"] and record["current_client_id"] == "another-run"
        assert record["client_id"] == client_id
        with session.delivering(item):
            for action in ("start_workflow", "resume_workflow", "continue_workflow", "cancel_workflow"):
                assert not session.dispatch(action)["accepted"]
    session.close()
    store.delete_task_records(key)
    assert not store.notice_page(0, str(runtime.root))["items"]
    store.db.close()


def test_queued_state_change_loses_authority_after_execution_replacement(runtime, monkeypatch):
    """Recheck an admitted notification when a downstream action is actually requested."""
    task_id = start(runtime)["task_id"]
    row = runtime.client.rows[task_id]
    row.update(process_status="stopped", evidence_status="accepted", task_outcome="succeeded")
    event_id = runtime._notification_key(runtime.agent_status(task_id, live=False), runtime.references[task_id])
    monkeypatch.setattr(runtime, "start_workflow", lambda **kwargs: kwargs)
    with runtime.delivering({"id": "message-1", "request_id": "batch", "event_id": event_id}):
        assert runtime.dispatch("start_workflow")["allow_continue"] is False
        row["client_id"] = "replacement"
        assert runtime.dispatch("start_workflow")["error_code"] == "USER_INSTRUCTION_REQUIRED"


def test_notice_endpoint_requires_matching_worker_and_commits_before_ack(managed, tmp_path):
    """A rejected page cannot publish any prefix and repeated POSTs have one durable identity."""
    server, request = managed
    task = prepare(server, request)
    current = server.store.tasks[task["task_id"]]
    current.update(process_status="running", child_access_key="worker-test")
    server.store.flush()
    outbox = WorkflowOutbox(tmp_path / "report", task["client_id"])
    outbox.publish("requested", "issue", "budget", "Limit reached")
    body = {"id": task["client_id"], "items": list(outbox.pending().values())}
    path = "/api/workflow-notices"
    headers = {"X-Access-Key": "worker-test"}
    with TestClient(server._app) as client:
        assert client.post(path, headers={"X-Access-Key": "report-test"}, json=body).status_code == 403
        assert client.post(path, headers=headers, json=dict(body, id="other")).status_code == 403
        invalid = copy.deepcopy(body)
        invalid["items"].append(dict(body["items"][0], client_id="stale"))
        assert client.post(path, headers=headers, json=invalid).status_code == 400
        assert not server.store.notice_page(0, "default")["items"]
        for _ in range(2):
            response = client.post(path, headers=headers, json=body)
            assert response.json() == {"received": 1}, response.text
            assert len(server.store.notice_page(0, "default")["items"]) == 1


@pytest.mark.asyncio
async def test_same_sub_and_logical_parent_from_four_paths(global_session):
    """Every origin displays the same child and returns to exactly one parent."""
    frontend, runtime, _ = global_session
    task = start(runtime)["task_id"]
    runtime.tick()
    child = saved_output(runtime, task)
    signatures = []
    for global_root, direct in ((True, True), (True, False), (False, True), (False, False)):
        parent = SuperAgentView(runtime.task_views, task, snapshot=runtime.client.status(task))
        view = SubAgentView(parent, child, client_id=parent.last_snapshot["client_id"])
        app = GlobalApp(frontend) if global_root else AttachApp(view if direct else parent)
        async with app.run_test(size=(120, 38)) as pilot:
            if global_root and direct:
                await app.refresh_global()
                tree = app.query_one("#agent-tree", Tree)
                node = next(row for row in tree.root.children if row.data == task)
                node.expand()
                await app.refresh_global()
                target = next(row for row in node.children if row.data == (task, parent.last_snapshot["client_id"], child))
                tree.select_node(target)
            elif global_root:
                app.open_agent(task)
            if not direct:
                await wait_for_agent_messages(pilot, task, "SUPER DETAILS")
                app.open_view(view)
            await wait_for_agent_messages(pilot, child, "SUB DETAILS")
            page = app.screen
            signatures.append((str(page.query_one("#agent-title", Static).render()), page.input_panel.prompt,
                               str(page.query_one("#agent-back").label), page.command_names(),
                               [(type(w).__name__, w.id) for w in page.query("*") if w.id]))
            field = page.query_one("#console-input", Input)
            for text in ("stop", "/stop", "global", "/global"):
                field.value = text
                await pilot.press("enter")
                assert app.screen is page
            field.value = "back"
            await pilot.press("enter")
            await wait_for_agent_messages(pilot, task, "SUPER DETAILS")
            assert app.screen.is_task_root != global_root
            await pilot.press("ctrl+q")
            assert app.is_running == global_root
    assert all(signature == signatures[0] for signature in signatures)


def test_attached_global_console_leaves_controller_ready(global_session):
    """Closing a scoped attachment must not close its controller or require a history file."""
    import io
    from ucagent.interfaces.terminal.console import Console
    from ucagent.interfaces.terminal.remote import GlobalConnection

    frontend, runtime, _ = global_session
    client = SimpleNamespace(workspace=runtime.workspace, session_id="attached", views=runtime.views,
                             snapshot=frontend.host.snapshot, state=frontend.host.snapshot())
    connection = GlobalConnection(client)
    output = io.StringIO()
    try:
        Console(connection, session=connection, input_stream=io.StringIO("/agents\nq\n"), output_stream=output).run()
        assert "(Global)" in output.getvalue()
        assert frontend.host.snapshot()["instance"] == "ready"
        assert not runtime.inbox.items
    finally:
        connection.output.close()


def test_review_notices_have_one_request_and_paired_resolution(tmp_path):
    """A human decision can be reconciled without copying the private review message."""
    from test_runtime_host import make_host, wait_state

    host, runtime = make_host(tmp_path)
    host.notice_outbox = WorkflowOutbox(tmp_path / "receipts", "selected")
    host.attach_control("operator")
    host.start()
    try:
        operation = host.registry.execute("continue", runtime.session).data
        host.operations.wait(operation["id"], 2)
        wait_state(host, "waiting_human")
        state = runtime.control.stage_state()
        runtime.control.review_stage(0, state["control_revision"], True, "Private review text")
    finally:
        host.request_shutdown()
        host.wait(3)
    records = list(host.notice_outbox.pending().values())
    assert [item["event"] for item in records] == ["requested", "review", "resolved"]
    assert records[0]["source_id"] == records[-1]["source_id"]
    assert "Private review text" not in json.dumps(records)


def test_heartbeat_continues_until_notice_is_acknowledged(monkeypatch, tmp_path):
    """A failed delivery must not prevent fresh task state from reaching Master."""
    import requests
    from ucagent.interfaces.server.api_master.client import MasterClient

    client = MasterClient("http://fixture", payload=dict, workspace=str(tmp_path), cfg=None,
                          interval=0, agent_id="selected")
    client.notice_outbox = WorkflowOutbox(tmp_path, "selected")
    client.notice_outbox.publish("stage_issue", "issue-1", "checker", "Error with api_key=private-value")
    calls = []

    def send(url, **kwargs):
        calls.append(url.rsplit("/", 1)[1])
        if len(calls) > 4:
            client._stop_event.set()
            raise AssertionError("delivery did not converge")
        if len(calls) == 2:
            assert client.notice_outbox.pending()
            raise requests.Timeout()
        if len(calls) == 4:
            assert "private-value" not in json.dumps(kwargs["json"])
            client._stop_event.set()
        return SimpleNamespace(ok=True, raise_for_status=lambda: None, json=lambda: {"received": 1})

    monkeypatch.setattr(requests, "post", send)
    client._heartbeat_loop()
    assert calls == ["register", "workflow-notices"] * 2
    assert not client.notice_outbox.pending()
