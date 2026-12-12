"""History growth must not turn bounded polling or single-task commits into full scans."""
import gc
import json
import sqlite3
import tracemalloc

import pytest

from ucagent.runtime.task_store import TaskStore, import_json, import_session
from ucagent.util.persistence import DirectoryLease, atomic_json
from ucagent.util.record_store import RecordDatabase


def test_history_scales_on_disk_with_bounded_polling_and_incremental_writes(tmp_path):
    """Grow history through 100/1k/10k entries; cache and indexed polling remain bounded."""
    store = TaskStore(tmp_path)
    tracemalloc.start()
    memory = []
    previous = 0
    try:
        for count in (100, 1000, 10000):
            for number in range(previous, count):
                key = f"task-{number:06d}"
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
        assert reopened.tasks["task-000000"]["process_status"] == "stopped"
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


def test_offline_master_import_preserves_private_material_and_lease(tmp_path):
    """Import keeps execution identities and budgets, rejects live writers and retains originals."""
    root = tmp_path / "master"
    root.mkdir()
    legacy = {"tasks": {"old": {"task_id": "old", "client_id": "run", "process_status": "stopped"}}}
    atomic_json(root / "tasks.json", legacy)
    lease = DirectoryLease(root / "writer.lock")
    with pytest.raises(RuntimeError, match="active controller"):
        import_json(root)
    lease.close()
    import_json(root)
    store = TaskStore(root)
    assert store.tasks["old"] == legacy["tasks"]["old"]
    assert json.loads((root / "tasks.json").read_text()) == legacy
    assert store.count("tasks") == 1
    with pytest.raises(ValueError, match="already exists"):
        import_json(root)
    store.db.close()


def test_session_import_recovers_interrupted_manifest_publication(tmp_path, monkeypatch):
    """A crash between DB publication and manifest replacement is explicitly resumable."""
    import ucagent.runtime.task_store as module
    state = {"version": 1, "workspace_dir": str(tmp_path), "tasks": {"task": {"request_id": "request"}},
             "requests": {"submission": "task"}, "notifications": {"task:client:accepted": True}, "startup_sequence": 7}
    atomic_json(tmp_path / "session.json", state)
    lease = DirectoryLease(tmp_path / "controller.lock")
    with pytest.raises(RuntimeError, match="active controller"):
        import_session(tmp_path)
    lease.close()
    def fail_manifest(path, data, **kwargs):
        """Fail only the final publication, leaving the prepared DB intact."""
        if path.name == "session.json":
            raise OSError("publication failed")
        atomic_json(path, data, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(module, "atomic_json", fail_manifest)
        with pytest.raises(OSError, match="publication failed"):
            import_session(tmp_path)
    assert json.loads((tmp_path / "session.json").read_text()) == state
    import_session(tmp_path)
    assert json.loads((tmp_path / "session.json").read_text())["version"] == 2
    database = RecordDatabase(tmp_path / "session.sqlite3")
    assert database.collection("metadata")["progress"]["startup_sequence"] == 7
    assert database.collection("requests")["submission"]["task_id"] == "task"
    assert list(database.collection("references").keys_where(owner="request")) == ["task"]
    database.close()


def test_offline_super_import_preserves_stage_evidence_and_budget(tmp_path):
    """Explicit checkpoint conversion changes identity format without refunding consumption."""
    from ucagent.runtime.task_store import import_super
    path = tmp_path / 'progress.json'
    budget = {'attempts': 3, 'calls': 19, 'deadline': 12.5}
    state = {'sub_budgets': {'sub': 0}, 'budgets': [{'stage': 2, 'target': ['out/a'], 'budget': budget}],
             'scope_revisions': {'2': 4}, 'sub_sequences': {'2': 7}, 'issue': {'id': 'pending'},
             'previous_result': {'error': 'Interrupted'}, 'pending_submission': None, 'resume_required': True}
    document = {'multi_agent': state, 'stages': [{'completed': True, 'journal': 'checked'}]}
    atomic_json(path, document)
    import_super(path)
    restored = json.loads(path.read_text())
    assert restored['stages'] == document['stages']
    assert restored['multi_agent']['budgets'] == state['budgets']
    assert restored['multi_agent']['issue'] == state['issue']
    for key in ('previous_result', 'pending_submission', 'resume_required'):
        assert restored['multi_agent'][key] == state[key]
    assert restored['multi_agent']['sub_budgets'] == {'sub': [2, ['out/a']]}
    assert restored['multi_agent']['totals'] == {'plans': 4, 'tasks': 7, 'sub_attempt_starts': 3}
    assert json.loads(path.with_name('progress.json.pre-import.json').read_text()) == document
    with pytest.raises(ValueError, match='unversioned'):
        import_super(path)


def test_owned_live_queries_and_queue_windows_skip_history(tmp_path):
    """Owned activity checks use a composite index; reorder never changes neighboring pages."""
    store = TaskStore(tmp_path)
    for number in range(1000):
        key = f'task-{number:06d}'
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
    assert [row['task_id'] for row in store.waiting(after=(99, 'task-000099'))] == list(reversed(ids))
    assert store.tasks['task-000200']['queue_seq'] == 200
    with pytest.raises(ValueError, match='contiguous'):
        store.reorder_window(['task-000001', 'task-000003'])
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
    cfg = Config({'launch': {'file_browser_roots': []}, 'master_api': {'max_task_count': 1}}).freeze()
    server = MasterApiServer(workspace=str(tmp_path), cfg=cfg)
    try:
        for number in range(101):
            key = f'task-{number:06d}'
            server._tasks[key] = {'task_id': key, 'process_status': 'waiting', 'queue_seq': number,
                                  'waiting_request': {'task_id': key, 'eligible': number == 100}}
        server._save_db()
        monkeypatch.setattr(server, '_workflow_capacity', lambda request: request['eligible'])
        monkeypatch.setattr(server, '_normalized_launch_request', lambda request: request)
        monkeypatch.setattr(server, '_validated_launch_context', lambda request: ({}, {}, {}, {}))
        started = []
        def launch(request, *args):
            """Replace process creation, preserving authoritative queue state transitions."""
            started.append(request['task_id'])
            server._tasks[request['task_id']]['process_status'] = 'running'
        monkeypatch.setattr(server, '_launch_validated_task', launch)
        server._dispatch_waiting_tasks()
        assert started == []
        server._dispatch_waiting_tasks()
        assert started == ['task-000100']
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


def test_super_import_cannot_invent_missing_acceptance_evidence(tmp_path):
    """Offline conversion preserves unknown evidence instead of defaulting it to acceptance."""
    from ucagent.runtime.task_store import import_super
    path = tmp_path / "progress.json"
    original = {"multi_agent": {"sub_budgets": {}, "budgets": []}}
    atomic_json(path, original)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="lacks restart acceptance evidence"):
        import_super(path)
    assert path.read_bytes() == before


@pytest.mark.parametrize("collection,row", [
    ("workers", {"worker_id": "old-sub", "task_id": "parent", "client_id": "run"}),
    ("tasks", {"task_id": "parent", "role": "super", "client_id": "run"}),
])
def test_superseded_multi_history_is_rejected_without_rewriting_rows(tmp_path, collection, row):
    """Old names cannot hide history or silently change the meaning of a saved Agent."""
    database = RecordDatabase(tmp_path / "management.sqlite3")
    database.collection(collection)["saved"] = row
    database.close()
    with pytest.raises(ValueError, match="superseded Multi Agent contract"):
        TaskStore(tmp_path)
    database = RecordDatabase(tmp_path / "management.sqlite3")
    try:
        assert database.collection(collection)["saved"] == row
        assert not list(database.collection("subs"))
    finally:
        database.close()
