"""History growth must not turn bounded polling or single-task commits into full scans."""
import gc
import sqlite3
import tracemalloc

import pytest

from ucagent.runtime.task_store import TaskStore
from ucagent.util.record_store import RecordDatabase


def test_history_scales_on_disk_with_bounded_polling_and_incremental_writes(tmp_path):
    """Grow history through 100/1k/10k entries; cache and indexed polling remain bounded."""
    store = TaskStore(tmp_path)
    tracemalloc.start()
    memory = []
    previous = 0
    try:
        for count in (100, 1000, 10000):
            for number in range(previous + 1, count + 1):
                key = f"task-{number}"
                store.tasks[key] = {"task_id": key, "client_id": "client", "process_status": "stopped",
                                    "runtime_snapshot": {"detail": "x" * 2048}}
                if number % 50 == 49:
                    store.flush()
            store.tasks["live"] = {"task_id": "live", "process_status": "running"}
            store.flush()
            previous = count
            gc.collect()
            memory.append(tracemalloc.get_traced_memory()[0])
            assert len(store.tasks.cache) <= store.tasks.CACHE_RECORDS
            assert sum(store.tasks.sizes.values()) <= store.tasks.CACHE_BYTES
            steps = []
            store.db.connection.set_progress_handler(lambda: steps.append(1) or 0, 100)
            assert list(store.tasks.keys_where(status="running", limit=50)) == ["live"]
            assert store.count("tasks") == count + 1
            assert len(steps) < 10  # Historical rows must not enter either polling query.
            store.db.connection.set_progress_handler(None, 0)
        assert memory[-1] - memory[0] < 3 * 1024 * 1024
        cursor = store.watermark()
        statements = []
        store.db.connection.set_trace_callback(statements.append)
        store.tasks["live"]["execution"] = "paused"
        store.flush()
        store.db.connection.set_trace_callback(None)
        assert store.changes(cursor)["changes"][0]["task_id"] == "live"
        # Trigger traces can repeat the same SQL; only the changed identity is written.
        writes = [sql for sql in statements if sql.startswith("INSERT INTO records")]
        assert writes and all("'live'" in sql for sql in writes)
        assert len(store.changes(0, limit=100)["changes"]) == 100
        store.db.close()
        reopened = TaskStore(tmp_path)
        assert len(reopened.tasks.cache) == 0
        assert reopened.tasks["task-1"]["process_status"] == "stopped"
        assert reopened.tasks["live"]["execution"] == "paused"
        reopened.db.close()
    finally:
        tracemalloc.stop()


def test_index_queries_never_publish_incomplete_mutations(tmp_path):
    """Reads see pending state locally while another connection sees only committed state."""
    db = RecordDatabase(tmp_path / "records.db")
    tasks = db.collection("tasks", index=lambda row: {"status": row["status"]})
    tasks["one"] = {"status": "waiting"}
    db.flush()
    tasks["one"]["status"] = "running"
    tasks["two"] = {"status": "waiting"}
    assert len(tasks) == 2
    assert list(tasks.keys_where(status="waiting")) == ["two"]
    other = sqlite3.connect(db.path)
    assert other.execute("SELECT key,status FROM records").fetchall() == [("one", "waiting")]
    db.flush()
    assert other.execute("SELECT key,status FROM records ORDER BY key").fetchall() == [("one", "running"), ("two", "waiting")]
    other.close()
    db.close()


def test_owned_live_queries_and_queue_windows_skip_history(tmp_path):
    """Owned activity checks use a composite index; reorder never changes neighboring pages."""
    store = TaskStore(tmp_path)
    for number in range(1000):
        key = f'task-{number}'
        store.tasks[key] = {'task_id': key, 'owner_session_id': 'session',
                            'process_status': 'waiting' if number < 250 else 'stopped', 'queue_seq': number}
        if number % 50 == 49:
            store.flush()
    steps = []
    store.db.connection.set_progress_handler(lambda: steps.append(1) or 0, 100)
    assert list(store.tasks.keys_where(owner='session', status='running', limit=1)) == []
    assert len(steps) < 5
    store.db.connection.set_progress_handler(None, 0)
    first = store.waiting()
    second = store.waiting(after=(first[-1]['queue_seq'], first[-1]['task_id']))
    assert len(first) == len(second) == 100
    ids = [row['task_id'] for row in second]
    store.reorder_window(list(reversed(ids)))
    store.flush()
    assert [row['task_id'] for row in store.waiting(after=(99, 'task-99'))] == list(reversed(ids))
    assert store.tasks['task-200']['queue_seq'] == 200
    with pytest.raises(ValueError, match='contiguous'):
        store.reorder_window(['task-1', 'task-3'])
    store.db.close()


def test_dashboard_workspace_associations_do_not_scan_unrelated_history(tmp_path):
    """An ordinary dashboard row resolves its workspace through indexes at historical scale."""
    store = TaskStore(tmp_path)
    for number in range(1000):
        key = f'ws-{number:06d}'
        store.workspaces[key] = {'workspace_id': key, 'workspace_dir': str(tmp_path / key),
                                'task_id': 'task-' + str(number), 'last_launch_client_id': 'client-' + str(number)}
        if number % 50 == 49:
            store.flush()
    steps = []
    store.db.connection.set_progress_handler(lambda: steps.append(1) or 0, 100)
    assert [row['workspace_id'] for row in store.workspaces_for_agent('client-500')] == ['ws-000500']
    assert len(steps) < 5
    store.db.connection.set_progress_handler(None, 0)
    store.workspaces['ws-000500']['last_sync_back'] = {'agent_id': 'pending-client'}
    assert [row['workspace_id'] for row in store.workspaces_for_agent('pending-client')] == ['ws-000500']
    store.db.close()


def test_capacity_blocked_first_page_does_not_starve_later_waiters(tmp_path, monkeypatch):
    """A resource-blocked hundred-task page advances to eligible work on the next tick."""
    from ucagent.interfaces.server.api_master.server import MasterApiServer
    from ucagent.util.config import Config
    cfg = Config({'launch': {'file_browser_roots': []}, 'management': {'max_task_count': 1}}).freeze()
    server = MasterApiServer(workspace=str(tmp_path), cfg=cfg)
    try:
        for number in range(101):
            key = f'task-{number}'
            server._tasks[key] = {'task_id': key, 'process_status': 'waiting', 'queue_seq': number,
                                  'waiting_request': {'task_id': key, 'eligible': number == 100}}
        server._save_db()
        monkeypatch.setattr(server.management, 'capacity', lambda request: request['eligible'])
        monkeypatch.setattr(server, '_normalized_launch_request', lambda request: request)
        monkeypatch.setattr(server, '_validated_launch_context', lambda request: ({}, {}))
        started = []
        def launch(request, *args):
            """Replace process creation, preserving authoritative queue state transitions."""
            started.append(request['task_id'])
            server._tasks[request['task_id']]['process_status'] = 'running'
        monkeypatch.setattr(server, '_launch_validated_task', launch)
        server._dispatch_waiting_tasks()
        assert started == []
        server._dispatch_waiting_tasks()
        assert started == ['task-100']
    finally:
        server.stop()


def test_task_summaries_preserve_navigation_without_credentials_or_history():
    """A summary still supports connection badges and terminal links without heavyweight state."""
    from ucagent.runtime.agent_view import task_summary
    row = task_summary({'task_id': 'task', 'client_id': 'run', 'process_status': 'running',
        'registered_to_master': True, 'registered_agent_id': 'run',
        'web_console': {'enabled': True, 'status': 'running', 'host': 'localhost', 'port': 8800, 'password': 'fixture-only'},
        'runtime_snapshot': {'children': [{'sub_id': 'sub', 'mission': 'large detail'}]},
        'cli_args_structured': {'env': {'PRIVATE': 'fixture-only'}}})
    assert row['registered_to_master'] and row['registered_agent_id'] == 'run'
    assert row['web_console']['port'] == 8800 and row['child_count'] == 1
    assert 'password' not in row['web_console'] and 'cli_args_structured' not in row and 'children' not in row


def test_display_history_cache_and_summary_reads_stay_bounded(tmp_path):
    """Opening history grows disk records while list reads avoid full presentation hydration."""
    from test_display_lifecycle import display
    store = TaskStore(tmp_path)
    try:
        for count in (100, 1000, 10000):
            start = len(store.displays)
            for number in range(start, count):
                task = {'task_id': f'task-{number:05d}', 'client_id': 'run'}
                row = display(task, final=True)
                row['mission']['stages'][0]['title'] += 'x' * 2048
                store.save_display(task, row)
                store.save_sub('parent', 'run', {'sub_id': f'sub-{number:05d}', 'status': 'verified',
                    'mission': row['mission'], 'statistics': {'LLM': 'fixture'}})
                if number % 50 == 49:
                    store.flush()
            store.flush()
            store.db.close()
            store = TaskStore(tmp_path)
            assert not store.displays.cache and not store.subs.cache
            page = store.sub_page('parent', summary=True)
            assert len(page['subs']) == 50
            assert not store.subs.cache  # SQL projection must not hydrate 50 mission/statistics blobs.
            assert all('mission' not in row for row in page['subs'])
            for number in range(count - 100, count):
                assert store.displays[f'task-{number:05d}/run']['final']
            assert len(store.displays.cache) <= 64
            assert sum(store.displays.sizes.values()) <= 2 * 1024 * 1024
    finally:
        store.db.close()


def test_incompatible_store_read_check_preserves_bytes_permissions_and_backup(tmp_path):
    """A rejected startup cannot upgrade a database, change its permissions or consume a backup."""
    from contextlib import closing
    import sqlite3
    import shutil
    db = tmp_path / "management.sqlite3"
    store = TaskStore(tmp_path)
    store.tasks["task-1"] = {"task_id": "task-1", "client_id": "one", "process_status": "stopped"}
    store.flush()
    store.db.close()
    backup = tmp_path.parent / (tmp_path.name + "-snapshot")
    shutil.copytree(tmp_path, backup)
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("PRAGMA user_version=999")
        connection.commit()
    db.chmod(0o640)
    before = db.read_bytes(), db.stat().st_mode
    with pytest.raises(ValueError, match="Unsupported record database version"):
        TaskStore(tmp_path)
    assert (db.read_bytes(), db.stat().st_mode) == before
    restored = tmp_path / "restored"
    shutil.copytree(backup, restored)
    reopened = TaskStore(restored)
    try:
        assert reopened.tasks["task-1"]["client_id"] == "one"
    finally:
        reopened.db.close()
