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


@pytest.mark.parametrize("failed_write", [0, 1, 2, 3])
def test_master_commit_recovers_one_complete_generation(tmp_path, monkeypatch, failed_write):
    """Interrupt each write boundary and reopen either the old or the fully committed snapshot."""
    import ucagent.runtime.task_store as module
    store = TaskStore(tmp_path)
    old = dict(agents={"version": 1}, tasks={"version": 1}, workspaces={"version": 1})
    new = dict(agents={"version": 2}, tasks={"version": 2}, workspaces={"version": 2})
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
    expected = old if failed_write == 0 else new
    assert {name: reopened.read(name + ".json", None) for name in expected} == expected
    assert not reopened.pending.exists()


def test_corrupt_master_commit_is_preserved(tmp_path):
    """A malformed redo record cannot silently publish an empty management database."""
    store = TaskStore(tmp_path)
    store.pending.write_text('{"version": 1, "documents": {}}')
    with pytest.raises(ValueError, match="Invalid pending Master commit"):
        store.recover()
    assert store.pending.exists() and not (tmp_path / "tasks.json").exists()


def test_event_restore_uses_checkpoint_and_bounded_tail(tmp_path, monkeypatch):
    """Reopen restores independently retained views without parsing the full historic JSONL."""
    path = tmp_path / "events.jsonl"
    events = EventBuffer(max_records=3)
    events.archive(path, session_id="default")
    events.append("retained assistant message")
    for index in range(600):
        events.append(f"system {index}", view="system")
    checkpoint = json.loads(path.with_suffix(".jsonl.checkpoint.json").read_text())
    assert checkpoint["sequence"] == 512
    parsed = []
    loads = json.loads
    def counted(data, *args, **kwargs):
        """Count log rows while allowing the single bounded checkpoint document."""
        if isinstance(data, bytes):
            parsed.append(data)
        return loads(data, *args, **kwargs)
    monkeypatch.setattr(json, "loads", counted)
    reopened = EventBuffer(max_records=3)
    reopened.archive(path, session_id="default")
    assert len(parsed) == 89
    assert reopened.read("activity")["data"][0]["text"] == "retained assistant message"
    assert reopened.read("system")["cursor"] == 601
    reopened.append("new message")
    assert reopened.read("activity")["cursor"] == 602


def test_event_truncated_tail_is_preserved_and_recovers_once(tmp_path):
    """Only the unfinished final write is removed, with an explicit durable recovery warning."""
    path = tmp_path / "events.jsonl"
    events = EventBuffer()
    events.archive(path, session_id="default")
    events.append("complete")
    tail = b'{"id": 2, "text": "unfinished'
    with path.open("ab") as stream:
        stream.write(tail)
    restored = EventBuffer()
    restored.archive(path, session_id="default")
    assert next(tmp_path.glob("events.jsonl.damaged-*")).read_bytes() == tail
    assert restored.read("activity")["data"][0]["text"] == "complete"
    notices = restored.read("system")["data"]
    assert len(notices) == 1 and notices[0]["kind"] == "archive_recovery"
    restored.append("continued")
    again = EventBuffer()
    again.archive(path, session_id="default")
    assert len(again.read("system")["data"]) == 1
    assert again.read("activity")["cursor"] == 3


def test_event_middle_corruption_is_not_discarded(tmp_path):
    """A newline-terminated corrupt row requires operator recovery, preserving all bytes."""
    path = tmp_path / "events.jsonl"
    events = EventBuffer()
    events.archive(path)
    events.append("valid before corruption")
    with path.open("ab") as stream:
        stream.write(b'broken\n{"id": 3, "view": "activity", "text": "later"}\n')
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Corrupt event archive"):
        EventBuffer().archive(path)
    assert path.read_bytes() == original


def test_queue_reopen_reserves_positions_after_saved_future_sequence(monkeypatch):
    """Clock rollback cannot move a newly submitted task ahead of persisted waiting work."""
    saved = {"task_id": "old", "process_status": "waiting", "queue_seq": 1000}
    monkeypatch.setattr("ucagent.runtime.task_queue.time.time", lambda: 10)
    queue = TaskQueue([saved])
    new = {"task_id": "new"}
    queue.enqueue(new)
    assert [row["task_id"] for row in queue.waiting([new, saved])] == ["old", "new"]



def test_historical_reader_reports_incomplete_tail_without_mutating_writer(tmp_path):
    """Historical pagination retains IDs and flags a lost tail without competing with its owner."""
    from ucagent.runtime.events import read_event_archive
    path = tmp_path / "events.jsonl"
    events = EventBuffer()
    events.archive(path)
    events.append("assistant")
    events.append("service", view="system")
    events.append("raw", view="raw")
    with path.open("ab") as stream:
        stream.write(b'{"id": 4')
    before = path.read_bytes()
    page = read_event_archive(path, view="combined", after=0, limit=1)
    assert page["has_more"] and page["cursor"] == 1
    page = read_event_archive(path, view="combined", after=1)
    assert page["gap"] and "archive_warning" in page and page["cursor"] == 2
    assert [row["text"] for row in page["data"]] == ["service"]
    assert path.read_bytes() == before


def test_historical_tail_reader_uses_checkpoint_cursor(tmp_path, monkeypatch):
    """Polling an exited task at its latest cursor does not reparse all earlier events."""
    from ucagent.runtime.events import read_event_archive
    path = tmp_path / "events.jsonl"
    events = EventBuffer()
    events.archive(path)
    for index in range(260):
        events.append(str(index))
    parsed, loads = [], json.loads
    def count(data, *args, **kwargs):
        """Count only JSONL parsing, excluding the bounded checkpoint document."""
        if isinstance(data, bytes):
            parsed.append(data)
        return loads(data, *args, **kwargs)
    monkeypatch.setattr(json, "loads", count)
    page = read_event_archive(path, after=259)
    assert len(parsed) == 4 and page["cursor"] == 260
    assert [row["text"] for row in page["data"]] == ["259"]
