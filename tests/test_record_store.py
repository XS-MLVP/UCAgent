"""Bounded persistent records, indexed history and atomic failure recovery."""
import copy
import sqlite3

import pytest
from ucagent.util.record_store import RecordDatabase


def test_nested_mutations_identity_and_reopen(tmp_path):
    """Cache eviction must not detach externally held mutable identities."""
    database = RecordDatabase(tmp_path / 'records.db')
    records = database.collection('tasks', index=lambda row: {'status': row['status']})
    records['one'] = {'status': 'running', 'nested': {'items': [1]}}
    held = records['one']
    database.flush()
    for index in range(200):
        records[str(index)] = {'status': 'stopped', 'payload': 'x' * 20000}
        database.flush()
    assert len(records.cache) <= records.CACHE_RECORDS
    assert sum(records.sizes.values()) <= records.CACHE_BYTES
    assert records['one'] is held
    held['nested']['items'].append({'value': 2})
    held['nested']['items'][1]['value'] = 3
    database.flush()
    reopened = RecordDatabase(tmp_path / 'records.db')
    assert reopened.collection('tasks')['one']['nested']['items'] == [1, {'value': 3}]
    assert list(records.keys_where(status='running')) == ['one']
    detached = copy.deepcopy(held)
    detached['nested']['items'].append(9)
    assert held['nested']['items'] != detached['nested']['items']
    reopened.close()
    database.close()


def test_atomic_commit_failure_preserves_old_generation(tmp_path):
    """Failure after a first row write rolls back all collections and retains dirty state."""
    database = RecordDatabase(tmp_path / 'records.db')
    one, two = database.collection('one'), database.collection('two')
    one['a'], two['b'] = {'value': 1}, {'value': 1}
    database.flush()
    database.connection.execute("CREATE TRIGGER fail_second BEFORE UPDATE ON records WHEN new.collection='two' BEGIN SELECT RAISE(ABORT, 'injected'); END")
    one['a']['value'] = two['b']['value'] = 2
    with pytest.raises(sqlite3.IntegrityError, match='injected'):
        database.flush()
    other = RecordDatabase(tmp_path / 'records.db')
    assert other.collection('one')['a']['value'] == other.collection('two')['b']['value'] == 1
    assert one.dirty and two.dirty
    database.connection.execute('DROP TRIGGER fail_second')
    database.flush()
    other.close()
    database.close()


def test_replaced_identity_cannot_resurrect_deleted_record(tmp_path):
    """A stale handle must never silently write over a new execution."""
    database = RecordDatabase(tmp_path / 'records.db')
    rows = database.collection('rows')
    rows['a'] = {'value': 1}
    original = rows['a']
    rows['a'] = {'value': 2}
    with pytest.raises(RuntimeError, match='replaced'):
        original['value'] = 3
    assert rows['a']['value'] == 2
    database.close()


def test_nested_handle_keeps_its_owner_after_eviction(tmp_path):
    """A caller holding only a child container must still persist its later mutation."""
    import gc
    database = RecordDatabase(tmp_path / 'records.db')
    rows = database.collection('rows')
    rows['root'] = {'child': {'value': 1}}
    child = rows['root']['child']
    database.flush()
    for index in range(100):
        rows[str(index)] = {'value': index}
        database.flush()
    gc.collect()
    child['value'] = 2
    database.flush()
    reopened = RecordDatabase(database.path)
    assert reopened.collection('rows')['root']['child']['value'] == 2
    reopened.close()
    database.close()


@pytest.mark.parametrize("interrupted", [False, True])
def test_offline_management_reads_preserve_every_file(tmp_path, interrupted):
    """Read the last committed execution, including a pending WAL, without creating SQLite sidecars."""
    import hashlib
    import shutil
    from ucagent.runtime.task_store import TaskStore
    from ucagent.runtime.views.saved_task import SavedTaskViews

    root = tmp_path / "project"
    directory = root / ".ucagent/master_db"
    original = tmp_path / "writer"
    client_id = "a" * 32
    store = TaskStore(original)
    try:
        store.tasks["task-1"] = {
            "task_id": "task-1", "workspace_id": "task-1", "client_id": client_id, "agent_role": "single",
            "workspace_dir": str(root / "task-1@DUT@owner@flow"), "process_status": "stopped",
            "runtime_snapshot": {"task_id": "task-1", "client_id": client_id, "stages": []},
            "cli_args_structured": {"workflow": "owner:flow"},
        }
        store.db.flush()
        if interrupted:
            shutil.copytree(original, directory, ignore=shutil.ignore_patterns("*-shm"))
            assert (directory / "management.sqlite3-wal").stat().st_size > 0
    finally:
        store.db.close()
    if not interrupted:
        shutil.copytree(original, directory)
    (directory / "writer.lock").touch()

    def files():
        return {p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest()) for p in root.rglob("*") if p.is_file()}

    before = files()
    row, _ = TaskStore.continuation_snapshot(root, "task-1")
    assert row["cli_args_structured"]["workflow"] == "owner:flow"
    assert files() == before
    view = SavedTaskViews(root, "task-1")
    assert view.row["client_id"] == client_id
    TaskStore.validate_directory(directory)
    assert files() == before
