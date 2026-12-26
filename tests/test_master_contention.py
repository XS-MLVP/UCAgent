"""Deterministic contention tests using the real SQLite writer and HTTP listener."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import secrets
import sqlite3
import threading

from fastapi.testclient import TestClient
import pytest
import requests

from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.util.config import Config
from ucagent.util.record_store import RecordDatabase


@contextmanager
def hold_commit(db, pool, save):
    """Pause at COMMIT, independent of the disk and the speed of this machine."""
    entered, release = threading.Event(), threading.Event()

    def trace(statement):
        if statement == "COMMIT":
            entered.set()
            release.wait(15)

    db.connection.set_trace_callback(trace)
    writer = pool.submit(save)
    try:
        assert entered.wait(3)
        yield
        assert not writer.done()
    finally:
        release.set()
        writer.result(timeout=5)
        db.connection.set_trace_callback(None)


def test_concurrent_commit_keeps_later_edits_and_rollback(tmp_path):
    db = RecordDatabase(tmp_path / "data.sqlite3", concurrent=True)
    rows = db.collection("items")
    try:
        for key in ("nested", "deleted", "replaced"):
            rows[key] = {"items": [0]}
        db.flush()
        for row in rows.values():
            row["items"].append(1)
        with ThreadPoolExecutor(2) as pool, hold_commit(db, pool, db.flush):
            def edit():
                rows["nested"]["items"].append(2)
                del rows["deleted"]
                rows["replaced"] = {"items": [3]}
            pool.submit(edit).result(timeout=3)
            assert db.reader.execute("SELECT DISTINCT data FROM records").fetchall() == [('{"items": [0]}',)]
        assert set(rows.dirty) == {"nested", "deleted", "replaced"}
        db.connection.execute("""CREATE TRIGGER fail_write BEFORE INSERT ON changes
            BEGIN SELECT RAISE(ABORT, 'commit fault'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="commit fault"):
            db.flush()
        assert db.reader.execute("SELECT DISTINCT data FROM records").fetchall() == [('{"items": [0, 1]}',)]
        assert db.reader.execute("SELECT count(*) FROM changes").fetchone() == (6,)
        db.connection.execute("DROP TRIGGER fail_write")
        db.flush()
        assert not rows.dirty
        assert db.reader.execute("SELECT key,data FROM records ORDER BY key").fetchall() == [
            ("nested", '{"items": [0, 1, 2]}'), ("replaced", '{"items": [3]}')]
    finally:
        db.close()


@pytest.fixture
def master(tmp_path):
    cfg = Config({"management": {"workspace_roots": [], "max_task_count": 1,
                                 "file_browser_roots": []}}).freeze()
    server = MasterApiServer(workspace=str(tmp_path), host="127.0.0.1", port=0, sock="", cfg=cfg,
                             password=secrets.token_hex(), access_key=secrets.token_hex())
    server.MONITOR_INTERVAL = 60
    yield server
    assert server.stop()[0]


def test_http_readers_and_heartbeat_progress_during_commit(master, tmp_path, monkeypatch):
    assert master.start()[0]
    client = MasterTaskClient(f"http://127.0.0.1:{master.port}", master.password, timeout=4)
    db = master.store.db
    assert db.connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    assert db.connection.execute("PRAGMA synchronous").fetchone() == (2,)
    key = secrets.token_hex()
    master._tasks["task-1"] = {"task_id": "task-1", "client_id": "child", "process_status": "running",
                               "child_access_key": key, "env": {"PRIVATE": key}}
    master._save_db()
    baseline = client.changes(0)
    master._tasks["task-1"]["execution"] = "paused"

    def heartbeat():
        response = requests.post(client.url + "/api/register", headers={"X-Access-Key": key},
                                 json={"id": "child"}, timeout=5)
        assert response.status_code == 200

    with ThreadPoolExecutor(24) as pool:
        with hold_commit(db, pool, master._save_db):
            with master._launch_lock:
                reads = [pool.submit(client.changes, 0) for _ in range(16)]
                registered = pool.submit(heartbeat)
                assert client.counts([str(tmp_path)], ["demo"])["active"] == 0
                status = client.status_batch(["task-1", "task-2"])
                assert list(status) == ["task-1"] and "execution" not in status["task-1"]
                assert key not in repr(status) and key not in repr(baseline)
                assert all(future.result(timeout=5) == baseline for future in reads)
                registered.result(timeout=5)
        assert client.changes(baseline["cursor"])["changes"][0]["task"]["execution"] == "paused"

        # Authentication must not park the HTTP event loop on the record lock.
        entered = threading.Event()
        lookup = master.management.managed_client
        def managed_client(credential):
            entered.set()
            return lookup(credential)

        monkeypatch.setattr(master.management, "managed_client", managed_client)
        with db.lock:
            request = pool.submit(heartbeat)
            assert entered.wait(2)
            client.request("GET", "/api/ui-meta")
            assert not request.done()
        request.result(timeout=5)


def test_one_heartbeat_one_commit_and_no_partial_ack(master):
    master._tasks["task-1"] = {"task_id": "task-1", "client_id": "child", "process_status": "running"}
    master._save_db()
    body = {"id": "child", "client_exit": True,
            "display_snapshot": {"task_id": "task-1", "client_id": "child", "mission": {"stages": []},
                                 "revision": 123, "final": True},
            "sub_updates": {"cursor": 9, "subs": [{"sub_id": "sub-1", "client_id": "other"}]}}
    commits = []
    master.store.db.connection.set_trace_callback(lambda sql: commits.append(1) if sql == "COMMIT" else None)
    with TestClient(master._app, headers={"X-Access-Key": master.access_key}) as client:
        assert client.post("/api/register", json=body).status_code == 409
        assert not commits and not master.store.displays and "child" not in master._agents
        body["sub_updates"]["subs"][0]["client_id"] = "child"
        body["sub_updates"]["subs"].append({"client_id": "child", "sub_id": "bad", "sub_attempt": []})
        assert client.post("/api/register", json=body).status_code == 400
        assert not commits and not master.store.subs and not master.store.displays
        body["sub_updates"]["subs"].pop()
        response = client.post("/api/register", json=body)
        assert response.status_code == 200
        assert response.json()["sub_cursor"] == 9 and response.json()["display_revision"] == 123
        assert commits == [1]
        assert client.post("/api/register", json=body).json()["display_revision"] == 123
        assert len(master.store.subs) == 1
        for keys in ([], ["task-1", "task-1"], ["../task"], list(map(str, range(101)))):
            assert client.post("/api/tasks/status-batch", auth=("", master.password),
                               json={"task_ids": keys}).status_code == 400


def test_probe_does_not_lock_or_overwrite_replacement(master, monkeypatch):
    task = master._create_task_record({"task_id": "task-1", "client_id": "first"})
    task.update(process_status="running", cmd_api={"enabled": True, "status": "starting"})
    entered, release = threading.Event(), threading.Event()

    def probe(target):
        entered.set()
        release.wait(10)
        return None, {"cmd_api": True, "terminal_api": False}

    monkeypatch.setattr(master, "_probe_execution", probe)
    with ThreadPoolExecutor(2) as pool:
        refresh = pool.submit(master._refresh_task_states)
        try:
            assert entered.wait(3)
            assert pool.submit(master._active_task_count).result(timeout=2) == 1
            master._tasks["task-1"] = {**task, "client_id": "second"}
        finally:
            release.set()
        refresh.result(timeout=3)
    assert master._tasks["task-1"]["cmd_api"]["status"] == "starting"


def test_dispatch_reserves_capacity_without_blocking_other_tasks(master):
    owner = master.management
    task = owner.enqueue({"workspace_id": "task-1", "client_id": "first"}, {"task_id": "task-1"},
                         {"workspace_dir": master.workspace, "dut_name": "test"})
    entered, release = threading.Event(), threading.Event()

    def launch(req):
        entered.set()
        release.wait(10)
        task["process_status"] = "running"

    with ThreadPoolExecutor(4) as pool:
        dispatch = pool.submit(owner.dispatch, launch)
        try:
            assert entered.wait(2)
            assert pool.submit(owner.active_task_count).result(timeout=2) == 1
            with owner.reserve_slot("task-2", {}) as granted:
                assert not granted
            stop = pool.submit(owner.stop_task, "task-1", expected_client_id="first",
                               shutdown=lambda task: False, terminate=lambda *args, **kwargs: None)
            assert not stop.done()
        finally:
            release.set()
        dispatch.result(timeout=3)
        assert stop.result(timeout=3)[0]["process_status"] == "stopping"
    assert not owner.dispatching


def test_failed_heartbeat_ack_requires_successful_retry(master):
    """A failed write never acknowledges the pending display or cursor."""
    master._tasks["task-1"] = {"task_id": "task-1", "client_id": "child", "process_status": "running"}
    master._save_db()
    db = master.store.db
    body = {"id": "child",
            "display_snapshot": {"task_id": "task-1", "client_id": "child", "mission": {"stages": []},
                                 "revision": 42, "final": False},
            "sub_updates": {"cursor": 1, "subs": []}}
    db.connection.execute("""CREATE TRIGGER fail_display BEFORE INSERT ON records
        WHEN NEW.collection='displays' BEGIN SELECT RAISE(ABORT, 'write fault'); END""")
    with TestClient(master._app, headers={"X-Access-Key": master.access_key},
                    raise_server_exceptions=False) as client:
        try:
            assert client.post("/api/register", json=body).status_code == 500
            assert db.reader.execute("SELECT count(*) FROM records WHERE collection='displays'").fetchone() == (0,)
        finally:
            db.connection.execute("DROP TRIGGER fail_display")
        reply = client.post("/api/register", json=body).json()
        assert reply["display_revision"] == 42 and reply["sub_cursor"] == 1
        assert db.reader.execute("SELECT count(*) FROM records WHERE collection='displays'").fetchone() == (1,)


def test_cached_credential_cannot_authorize_new_execution(master):
    first, second = secrets.token_hex(), secrets.token_hex()
    master._tasks["task-1"] = {"task_id": "task-1", "client_id": "first", "process_status": "running",
                               "child_access_key": first}
    lookup = master.management.managed_client
    assert lookup(first) == "first"
    master._tasks["task-1"] = {"task_id": "task-1", "client_id": "next", "process_status": "running",
                               "child_access_key": second}
    assert lookup(first) is None
    assert lookup(second) == "next"


def test_slow_commit_diagnostics_do_not_log_values(master, caplog, monkeypatch):
    """A delayed transaction reports its commit component with no SQL or secrets."""
    import time
    from ucagent.util import timing

    monkeypatch.setattr(timing, "_last", {})
    token = secrets.token_hex()
    master.store.metadata["diagnostics"] = {"secret": token}
    db = master.store.db
    db.connection.set_trace_callback(lambda sql: time.sleep(.15) if sql == "COMMIT" else None)
    try:
        master._save_db()
    finally:
        db.connection.set_trace_callback(None)
    assert "Slow SQLite transaction" in caplog.text and "commit_ms=" in caplog.text
    assert "Slow records.writer.hold" in caplog.text
    assert token not in caplog.text
