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


def test_inbox_legacy_list_migrates_and_overflow_never_drops_pending(tmp_path, monkeypatch):
    """Migration preserves old IDs, and backlog pressure rejects new work explicitly."""
    legacy = [dict(id=f"message-{index:06d}", request_id="request", text="old", event_id=None,
                   state="delivered", operation_id=None, deliveries=1) for index in range(1, 42)]
    atomic_json(tmp_path / "inbox.json", legacy)
    inbox = GlobalInbox(inbox_host(), tmp_path)
    assert len(inbox.items) == 20
    monkeypatch.setattr(inbox, "MAX_PENDING", 1)
    assert inbox.submit("pending")["id"] == "message-000042"
    with pytest.raises(ValueError, match="full"):
        inbox.submit("overflow")
    assert [item["text"] for item in inbox.items if item["state"] == "queued"] == ["pending"]


@pytest.mark.parametrize("failed_write", [0, 1, 2, 3, 4])
def test_master_commit_recovers_one_complete_generation(tmp_path, monkeypatch, failed_write):
    """Interrupt each write boundary and reopen either the old or the fully committed snapshot."""
    import ucagent.runtime.task_store as module
    store = TaskStore(tmp_path)
    def generation(version):
        """Include a real managed launch so private material participates in crash recovery."""
        return dict(agents={"version": version}, workspaces={"version": version},
                    tasks={"version": version, "tasks": {"task-000001": {
                        "task_id": "task-000001", "role": "super",
                        "cli_args_structured": {"launch_config": {"layers": [], "overrides": [
                            {"common.agent.connection.api_key": f"fixture-private-generation-{version}"}]}}}}})
    old, new = generation(1), generation(2)
    store.save(**old)
    writes = []
    def broken(path, data, **kwargs):
        """Inject an I/O failure before a single real atomic publication."""
        writes.append(Path(path).name)
        if len(writes) == failed_write + 1:
            raise OSError("simulated disk failure")
        return atomic_json(path, data, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(module, "atomic_json", broken)
        with pytest.raises(OSError, match="disk failure"):
            store.save(**new)
    reopened = TaskStore(tmp_path)
    reopened.recover()
    # Private material is published before the redo record; neither pre-commit failure replaces state.
    expected = old if failed_write < 2 else new
    assert {name: reopened.read(name + ".json", None) for name in expected} == expected
    assert not reopened.pending.exists()
    public_tasks = (tmp_path / "tasks.json").read_text()
    assert "fixture-private-generation-" not in public_tasks
    persisted = json.loads(public_tasks)["tasks"]["task-000001"]
    material = tmp_path / "private_launch" / (persisted["launch_material"] + ".json")
    assert material.stat().st_mode & 0o777 == 0o600


def test_corrupt_master_commit_is_preserved(tmp_path):
    """A malformed redo record cannot silently publish an empty management database."""
    store = TaskStore(tmp_path)
    store.pending.write_text('{"version": 1, "documents": {}}')
    with pytest.raises(ValueError, match="Invalid pending Master commit"):
        store.recover()
    assert store.pending.exists() and not (tmp_path / "tasks.json").exists()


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
