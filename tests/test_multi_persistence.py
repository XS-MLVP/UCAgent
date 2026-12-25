"""Crash recovery, bounded hot conversations and independent queue-owner regressions."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ucagent.runtime.agent_events import GlobalInbox
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.task_store import TaskStore
from ucagent.runtime.task_queue import TaskQueue
from ucagent.util.persistence import atomic_json


def inbox_host():
    """Keep delivery paused while testing durable inbox admission and recovery."""
    return SimpleNamespace(events=EventBuffer(), _wake=SimpleNamespace(set=lambda: None),
                           snapshot=lambda: {"instance": "idle"})


def test_inbox_archive_preserves_pending_turns_ids_dedup_and_failures(tmp_path):
    """Old turns leave hot state without replaying archived notifications or losing exit failures."""
    host = inbox_host()
    inbox = GlobalInbox(host, tmp_path)
    pending = inbox.submit("pending user request")
    first = None
    for number in range(45):
        item = inbox.submit(f"notice {number}", event_id=f"task:client:{number}")
        if first is None:
            first = item
        inbox.active = inbox.items[-1]
        inbox.active.update(state="running", operation_id=f"op-{number}", deliveries=2)
        host.operations = SimpleNamespace(get=lambda _: {"state": "failed" if number == 0 else "succeeded"})
        inbox.tick()
    assert inbox.failed() and inbox.pending()
    assert len(inbox.items) == 21 and inbox.items[0]["id"] == pending["id"]
    archived = tmp_path / "inbox_history/messages" / (first["id"] + ".json")
    assert json.loads(archived.read_text())["state"] == "failed"
    restored = GlobalInbox(host, tmp_path)
    assert len(restored.items) == 21 and not restored.failed()
    assert restored.submit("duplicate notice", event_id="task:client:0")["id"] == first["id"]
    assert restored.submit("new request")["id"] == "message-000047"
    assert len(json.loads(restored.path.read_text())) == 22


@pytest.mark.parametrize("last", [None, 0])
def test_inbox_rejects_missing_or_stale_sequence(tmp_path, last):
    """An incomplete restore must never reuse message IDs or rewrite the inbox."""
    inbox = GlobalInbox(inbox_host(), tmp_path)
    inbox.submit("pending")
    original = inbox.path.read_bytes()
    if last is None:
        inbox.sequence_path.unlink()
    else:
        atomic_json(inbox.sequence_path, {"last": last})
    with pytest.raises(ValueError, match="inbox_sequence.json"):
        GlobalInbox(inbox_host(), tmp_path)
    assert inbox.path.read_bytes() == original
    assert inbox.sequence_path.exists() == (last is not None)


def test_inbox_overflow_never_drops_pending(tmp_path, monkeypatch):
    """Backlog pressure rejects new work explicitly."""
    inbox = GlobalInbox(inbox_host(), tmp_path)
    monkeypatch.setattr(inbox, "MAX_PENDING", 1)
    assert inbox.submit("pending")["id"] == "message-000001"
    with pytest.raises(ValueError, match="full"):
        inbox.submit("overflow")
    assert [item["text"] for item in inbox.items if item["state"] == "queued"] == ["pending"]


@pytest.mark.parametrize("collection", ["agents", "workspaces", "tasks"])
def test_master_commit_recovers_one_complete_generation(tmp_path, collection):
    """A failed indexed write rolls back every public record while retaining private input integrity."""
    import sqlite3
    store = TaskStore(tmp_path)
    identity = {"task_id": "task-1", "workspace_id": "task-1", "agent_role": "super"}
    store.agents["run"] = {"id": "run", "version": 1}
    store.workspaces["task-1"] = {**identity, "version": 1}
    store.tasks["task-1"] = {**identity, "client_id": "run", "version": 1}
    keys = {"agents": "run", "workspaces": "task-1", "tasks": "task-1"}
    store.flush()
    store.db.connection.execute(f"CREATE TRIGGER fail_commit BEFORE UPDATE ON records WHEN new.collection='{collection}' BEGIN SELECT RAISE(ABORT,'injected'); END")
    for name, key in keys.items():
        getattr(store, name)[key]["version"] = 2
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        store.flush()
    reopened = TaskStore(tmp_path)
    assert [getattr(reopened, name)[key]["version"] for name, key in keys.items()] == [1, 1, 1]
    reopened.db.close()
    store.db.connection.execute("DROP TRIGGER fail_commit")
    store.flush()
    store.db.close()
    reopened = TaskStore(tmp_path)
    assert [getattr(reopened, name)[key]["version"] for name, key in keys.items()] == [2, 2, 2]
    reopened.db.close()


@pytest.mark.parametrize("task_id,role", [("task-2", "super"), ("task-1", "global"), ("task-1", None)])
def test_master_rejects_incompatible_workspace_without_rewriting_it(tmp_path, task_id, role):
    """Reopening must preserve a mismatched task or unsupported workspace for inspection."""
    from ucagent.util.record_store import RecordDatabase

    store = TaskStore(tmp_path)
    workspace = {"workspace_id": "task-1", "task_id": task_id}
    if role is not None:
        workspace["agent_role"] = role
    store.workspaces["task-1"] = workspace
    store.flush()
    store.db.close()
    with pytest.raises(ValueError, match="Incompatible workspace records"):
        TaskStore(tmp_path)
    database = RecordDatabase(tmp_path / "management.sqlite3")
    try:
        assert database.collection("workspaces")["task-1"] == workspace
    finally:
        database.close()


@pytest.mark.parametrize("filename", [
    "tasks.json", "agents.json", "workspaces.json", "pending_commit.json", "request_budgets.json",
])
def test_master_rejects_json_without_creating_empty_database(tmp_path, filename):
    """Opening an incompatible management directory preserves every source file."""
    path = tmp_path / filename
    atomic_json(path, {"version": 1, "documents": {}})
    original = path.read_bytes()
    with pytest.raises(ValueError, match="new management root"):
        TaskStore(tmp_path)
    assert path.read_bytes() == original
    assert not (tmp_path / "management.sqlite3").exists()


def test_master_rejects_waiting_tasks_without_a_persisted_position(tmp_path):
    """Creation time must never replace missing queue ordering data."""
    from ucagent.util.record_store import RecordDatabase
    database = RecordDatabase(tmp_path / "management.sqlite3")
    tasks = database.collection("tasks", index=lambda row: {"status": row["process_status"]})
    tasks["task-1"] = {"task_id": "task-1", "created_at": 900, "process_status": "waiting"}
    database.close()
    with pytest.raises(ValueError, match="queue_seq"):
        TaskStore(tmp_path)
    database = RecordDatabase(tmp_path / "management.sqlite3")
    try:
        assert "queue_seq" not in database.collection("tasks")["task-1"]
    finally:
        database.close()


def test_queue_reopen_reserves_positions_after_saved_future_sequence(monkeypatch):
    """Clock rollback cannot move a newly submitted task ahead of persisted waiting work."""
    saved = {"task_id": "old", "process_status": "waiting", "queue_seq": 1000}
    monkeypatch.setattr("ucagent.runtime.task_queue.time.time", lambda: 10)
    queue = TaskQueue([saved])
    new = {"task_id": "new"}
    queue.enqueue(new)
    assert [row["task_id"] for row in queue.waiting([new, saved])] == ["old", "new"]


def test_replies_restore_without_logs_and_old_input_bodies_are_not_archived(tmp_path):
    """A bounded final reply survives restart independently from logs and expires with its turn."""
    from ucagent.core.multi_agent.global_agent.service import CURRENT_REQUEST
    host = inbox_host()
    inbox = GlobalInbox(host, tmp_path)
    item = inbox.submit("request body", event_id="task:client:done")
    inbox.active = inbox.items[-1]
    inbox.active.update(state="running", operation_id="op")
    token = CURRENT_REQUEST.set(item["request_id"])
    try:
        host.events.append("planning", message_role="assistant", message_id="first", content="planning")
        host.events.append("header", message_role="assistant", message_id="final", content="")
        host.events.append("part", message_role="assistant", message_id="final", content="hello ")
        host.events.append("tail", message_role="assistant", message_id="final", content="world")
        host.events.append("tool reply", message_role="tool", kind="result", content="private tool body")
        for number in range(11000):
            host.events.append(str(number), view="system", source="http")
    finally:
        CURRENT_REQUEST.reset(token)
    host.operations = SimpleNamespace(get=lambda _: {"state": "succeeded"})
    inbox.tick()
    restored = GlobalInbox(inbox_host(), tmp_path)
    assert restored.items[-1]["assistant_reply"] == "hello world"
    assert not restored.items[-1]["reply_truncated"]
    for index in range(21):
        restored.submit(f"later {index}")
        restored.items[-1]["state"] = "delivered"
        restored._save()
    receipt = json.loads((tmp_path / "inbox_history/messages" / (item["id"] + ".json")).read_text())
    assert set(receipt) == {"id", "event_id", "request_id", "state"}
    assert restored.submit("repeat", event_id="task:client:done")["id"] == item["id"]
    assert not list(tmp_path.rglob("events.jsonl*"))


def test_reply_window_marks_truncation_and_preserves_pending_inputs(tmp_path):
    """Only a finished response is bounded; accepted undelivered instructions remain intact."""
    from ucagent.core.multi_agent.global_agent.service import CURRENT_REQUEST
    host = inbox_host()
    inbox = GlobalInbox(host, tmp_path)
    item = inbox.submit("x" * 64000)
    token = CURRENT_REQUEST.set(item["request_id"])
    try:
        for index in range(100):
            host.events.append("a" * 100, message_role="assistant", message_id="reply", content="a" * 100)
    finally:
        CURRENT_REQUEST.reset(token)
    assert len(inbox._reply["text"]) == 2000 and inbox._reply["truncated"]
    restored = GlobalInbox(inbox_host(), tmp_path)
    assert len(restored.items[0]["text"]) == 64000
