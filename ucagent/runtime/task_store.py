"""Indexed Master state, execution archives and durable request budgets."""
import copy
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

from ucagent.core.task.profiles import WorkflowLaunchProfile
from ucagent.util.persistence import atomic_json, directory_scope
from ucagent.util.record_store import RecordDatabase
from ucagent.util.timing import slow
from ucagent.util.workspace_identity import IDENTITY_VERSION, validate_management_root
from ucagent.runtime.agent_view import DISPLAY_FIELDS, label_sub_agents, project_sub_status
from ucagent.runtime.task_contracts import TaskNotFound


@contextmanager
def read_management_database(path):
    """Read live SQLite state or a stable offline snapshot without writing to a stopped project."""
    path = Path(path)
    owner = path.parent / "writer.lock"
    if path.is_symlink() or owner.is_symlink():
        raise ValueError("Management storage and its lock must be regular files under this root")
    with ExitStack() as scope:
        # Writers take the exclusive file lease before opening SQLite. A directory
        # lock also keeps cleanup (or a first writer with no lock file) out.
        scope.enter_context(directory_scope(path.parent, exclusive=not owner.exists(), create=False))
        live = False
        if owner.exists():
            lock = scope.enter_context(owner.open("rb"))
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                live = True
        uri = path.resolve().as_uri() + "?mode=ro"
        if not live:
            # mode=ro can create -shm and -wal files. immutable=1 avoids both,
            # but ignores committed WAL frames. Recover those only on a private copy.
            journals = [path.with_name(path.name + suffix) for suffix in ("-wal", "-journal")]
            if any(item.is_symlink() for item in journals):
                raise ValueError("Management journals must be regular files under this root")
            pending = [item for item in journals if item.is_file() and item.stat().st_size]
            if pending:
                directory = Path(scope.enter_context(tempfile.TemporaryDirectory(prefix="ucagent-read-")))
                for item in (path, *pending):
                    shutil.copyfile(item, directory / item.name)
                uri = (directory / path.name).resolve().as_uri() + "?mode=rw"
            else:
                uri += "&immutable=1"
        connection = scope.enter_context(closing(sqlite3.connect(uri, uri=True)))
        connection.execute("PRAGMA query_only=ON")
        yield connection


class TaskStore:
    """Keep management history on disk and commit changed records atomically."""

    _PRIVATE_FIELDS = ("cli_args_structured", "waiting_request", "env", "cli_args_extra",
                       "child_access_key", "resolved_command")

    @staticmethod
    def _check_existing(connection):
        """Reject unsupported records before enabling WAL, changing permissions or creating indexes."""
        connection.execute("BEGIN")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
            return
        if version != 1:
            raise ValueError("Unsupported record database version. Preserve this directory and use a new one.")
        invalid_queue = connection.execute(
            "SELECT 1 FROM records WHERE collection='tasks' AND status='waiting' "
            "AND coalesce(json_type(data,'$.queue_seq'),'') NOT IN ('integer','real') LIMIT 1").fetchone()
        if invalid_queue:
            raise ValueError("Missing or invalid queue_seq. Restore a complete management backup or use a new root.")
        # External workspaces and controller entries cannot be dispatched as local tasks.
        incompatible = connection.execute(
            "SELECT 1 FROM records WHERE collection='workspaces' AND (key != business OR "
            "coalesce(json_extract(data,'$.agent_role'),'') NOT IN ('single','super')) LIMIT 1").fetchone()
        if incompatible:
            raise ValueError("Incompatible workspace records. Preserve this management root and start with a new workspace.")
        # A queued task may not have published a workspace identity yet.
        version = connection.execute(
            "SELECT json_extract(data, '$.version') FROM records "
            "WHERE collection='metadata' AND key='workspace_identity'").fetchone()
        if (version is not None and version[0] != IDENTITY_VERSION) or (
                version is None and connection.execute(
                    "SELECT 1 FROM records WHERE collection IN ('tasks','workspaces','history','budgets') LIMIT 1"
                ).fetchone()):
            raise ValueError("Missing or invalid workspace identity in management.sqlite3.")

    @classmethod
    def validate_workspace(cls, workspace):
        """Check published identities and queued work before starting a writer or allocating a task."""
        validate_management_root(workspace)
        cls.validate_directory(Path(workspace) / ".ucagent/master_db")

    @classmethod
    def validate_directory(cls, root):
        """Reject stale queues even if no task has published a directory yet."""
        root = Path(root)
        path = root / "management.sqlite3"
        if path.is_symlink():
            raise ValueError("Management storage must be a regular file under this root")
        if path.is_file():
            with read_management_database(path) as connection:
                cls._check_existing(connection)

    def __init__(self, root):
        """Validate record integrity before opening the writer."""
        self.root = Path(root)
        self.validate_directory(self.root)
        self.db = RecordDatabase(self.root / "management.sqlite3", concurrent=True)
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS launch_refs ON records(json_extract(data,'$.launch_material'))")
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS record_workspace_dir ON records(collection,json_extract(data,'$.workspace_dir'))")
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS workspace_task_name ON records(collection,json_extract(data,'$.task_name'))")
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS task_registered_agent ON records(collection,json_extract(data,'$.registered_agent_id'))")
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS task_owner_status ON records(collection,owner,status,key)")
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS numbered_task_order ON records(collection,length(key),key)")
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS queue_order ON records(collection,status,queue,key)")
        for field in ("host", "first_seen", "current_stage_index"):
            self.db.connection.execute(f"CREATE INDEX IF NOT EXISTS agent_sort_{field} ON records(collection,json_extract(data,'$.{field}'),key)")
        for name, expression in (
                ("workspace_last_client", "json_extract(data,'$.last_launch_client_id')"),
                ("workspace_sync_agent", "json_extract(data,'$.last_sync_back.agent_id')"),
                ):
            self.db.connection.execute(f"CREATE INDEX IF NOT EXISTS {name} ON records(collection,{expression},key)")
        self._sub_order = ("coalesce(json_extract(data,'$.stage_index'),2147483647)",
            "coalesce(json_extract(data,'$.execution_started_at'),0)",
            "coalesce(json_extract(data,'$.sub_sequence'),0)", "json_extract(data,'$.sub_id')", "key")
        self.db.connection.execute("CREATE INDEX IF NOT EXISTS sub_stage_order ON records(collection,owner,"
                                   + ",".join(self._sub_order) + ")")
        self._pending_material = set()
        self.tasks = self.db.collection("tasks", encode=self.protect_launch, decode=self.restore_launch, index=self.task_index)
        self.agents = self.db.collection("agents", encode=self.encode_agent,
            index=lambda row: {"status": "exited" if row.get("client_exit") or row.get("monitor_offline") else "online", "queue": row.get("last_seen", 0)})
        self.workspaces = self.db.collection("workspaces", index=lambda row: {
            "status": row.get("launch_status", "pending"),
            "source": row.get("workflow_preparation", {}).get("source_workspace") or row.get("workspace_dir", ""),
            "workspace": row.get("workspace_dir", ""), "business": row.get("task_id", "")})
        self.removed = self.db.collection("removed")
        self.history = self.db.collection("history", encode=self.protect_launch, decode=self.restore_launch, index=self.task_index)
        self.notices = self.db.collection("notices", index=lambda row: {"owner": row["owner_session_id"]})
        self.displays = self.db.collection("displays", index=lambda row: {"owner": row["task_id"], "client": row["client_id"]})
        self.display_children = self.db.collection("display_children")
        self.budgets = self.db.collection("budgets")
        self.metadata = self.db.collection("metadata")
        if "workspace_identity" not in self.metadata:
            self.metadata["workspace_identity"] = {"version": IDENTITY_VERSION}
            self.db.flush()
        self.subs = self.db.collection("subs", index=lambda row: {
            "owner": row["task_id"], "client": row["client_id"], "status": row.get("status", "unknown")})

    def agent_is_managed(self, agent_id):
        """Exclude current and historical task registrations from client-only cleanup."""
        with self.db.lock:
            return self.db.reader.execute(
                "SELECT 1 FROM records WHERE collection IN ('tasks','history') "
                "AND (client=? OR json_extract(data,'$.registered_agent_id')=?) LIMIT 1",
                (agent_id, agent_id)).fetchone() is not None

    def dependent_task(self, task_id, root):
        """Protect source directories and upstream evidence until consumers have copied their inputs."""
        with self.db.lock:
            rows = self.db.reader.execute(
                """SELECT t.key, t.source, json_extract(w.data,'$.workflow_preparation.status')
                   FROM records t LEFT JOIN records w ON w.collection='workspaces' AND w.key=t.workspace
                   WHERE t.collection='tasks' AND t.key!=?""", (task_id,))
            for key, source, preparation in rows:
                if source and Path(source).resolve().is_relative_to(root):
                    return key
                if preparation and preparation != "ready":
                    cli_args = self.tasks[key].get("cli_args_structured", {})
                    inputs = cli_args.get("inputs", {})
                    bundles = cli_args.get("input_bundles", {})
                    if any(ref["task_id"] == task_id for ref in inputs.values()) or any(
                            ref["task_id"] == task_id for ref in bundles.values()):
                        return key
        return None

    def delete_task_records(self, task_id):
        """Drop one task, all executions and their private material in one store publication."""
        with self.db.lock:
            clients = set()
            row = self.tasks[task_id]
            clients.update(filter(None, (row.get("client_id"), row.get("registered_agent_id"))))
            for collection in (self.history, self.displays, self.display_children, self.subs, self.notices):
                # Slash-delimited keys distinguish task-1 from task-10 and task-11.
                keys = self.db.reader.execute(
                    "SELECT key FROM records WHERE collection=? AND key>=? AND key<?",
                    (collection.name, task_id + "/", task_id + "0")).fetchall()
                for (key,) in keys:
                    if collection is self.history:
                        row = collection[key]
                        clients.update(filter(None, (row.get("client_id"), row.get("registered_agent_id"))))
                    del collection[key]
            self.workspaces.pop(task_id, None)
            del self.tasks[task_id]
            for client in clients - {"self"}:
                self.agents.pop(client, None)
                self.removed.pop(client, None)
        self.flush()

    def workspace_name_in_use(self, name):
        """Check active reservations and resumable workspaces for a custom task name."""
        self.flush()
        with self.db.lock:
            return self.db.reader.execute(
                # Only a current task can reserve a name during incomplete preparation.
                """SELECT 1 FROM records w WHERE w.collection='workspaces' AND json_extract(w.data,'$.task_name')=?
                   AND (coalesce(json_extract(w.data,'$.workflow_preparation.status'),'ready')
                        NOT IN ('pending','failed','interrupted') OR EXISTS (
                            SELECT 1 FROM records t WHERE t.collection='tasks' AND t.key=w.business AND t.workspace=w.key))
                   LIMIT 1""",
                (name,)).fetchone() is not None

    @staticmethod
    def encode_agent(row):
        """Exclude command transport credentials from durable registration records."""
        return {key: value for key, value in row.items() if key != "cmd_api_password"}

    @staticmethod
    def task_index(row):
        """Index business selection and live scheduling independently of display details."""
        return {"status": row.get("process_status", "unknown"), "owner": row.get("owner_session_id", ""),
                "client": row.get("client_id", ""), "business": row.get("business_key", ""),
                "submission": row.get("submission_key", ""), "source": row.get("source_workspace", row.get("workspace_dir", "")),
                "workflow": row.get("workflow", ""), "dut": row.get("dut_name", ""),
                "queue": row["queue_seq"] if row.get("process_status") == "waiting" else row.get("queue_seq", 0),
                "workspace": row.get("workspace_id", ""),
                "evidence": "pending" if (row.get("agent_role") == "super" or row.get("receipt_required"))
                    and row.get("process_status") in {"stopped", "failed"}
                    and row.get("evidence_status") not in {"accepted", "rejected", "missing"} else "settled"}

    def workspaces_for_agent(self, agent_id, workspace=""):
        """Read indexed workspace associations for one dashboard row, including pending edits."""
        queries = [
            ("json_extract(data,'$.last_launch_client_id')=?", agent_id),
            ("json_extract(data,'$.last_sync_back.agent_id')=?", agent_id),
        ]
        if workspace:
            root = os.path.realpath(os.path.abspath(workspace))
            parent = os.path.basename(os.path.dirname(root))
            queries.extend([("key=?", parent), ("business=?", parent),
                ("json_extract(data,'$.workspace_dir')=?", root),
                ("workspace=?", os.path.dirname(root))])
        with self.db.lock:
            keys = {key for clause, value in queries for (key,) in self.db.reader.execute(
                "SELECT key FROM records WHERE collection='workspaces' AND " + clause, (value,))}
            keys.update(key for key, row in self.workspaces.dirty.items() if row is not None)
            return [self.workspaces[key] for key in sorted(keys) if key in self.workspaces]

    def protect_launch(self, task):
        """Move managed launch inputs into private storage before publishing task metadata."""
        saved = copy.deepcopy(task)
        if task.get("agent_role") not in {"single", "super"} or task.get("observed"):
            return saved
        private = {key: saved.pop(key) for key in self._PRIVATE_FIELDS if key in saved}
        directory = self.root / "private_launch"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        encoded = json.dumps(private, sort_keys=True).encode("utf-8")
        reference = hashlib.sha256(encoded).hexdigest()
        path = directory / (reference + ".json")
        if not path.exists():
            atomic_json(path, private, private=True)
        self._pending_material.add(reference)
        saved["launch_material"] = reference
        return saved

    @classmethod
    def continuation_snapshot(cls, workspace, task_id):
        """Read just one execution and its resume base without opening a management writer."""
        root = Path(workspace) / ".ucagent/master_db"
        db = root / "management.sqlite3"
        if not db.exists() and not db.is_symlink():
            return None, None
        with read_management_database(db) as connection:
            cls._check_existing(connection)

            def read(collection, key):
                row = connection.execute("SELECT data FROM records WHERE collection=? AND key=?",
                                         (collection, key)).fetchone()
                return cls._restore_launch(root, json.loads(row[0])) if row else None

            current = read("tasks", task_id)
            original = current
            from ucagent.runtime.management.resume import parent_id
            if parent := parent_id(current):
                original = read("history", task_id + "/" + parent)
                if original is None:
                    raise ValueError("Previous execution unavailable. Restore its launch record before resuming.")
            return current, original

    def restore_launch(self, task):
        """Restore private inputs for recovery; missing material must never select defaults."""
        return self._restore_launch(self.root, task)

    @classmethod
    def _restore_launch(cls, root, task):
        saved = dict(task)
        reference = saved.pop("launch_material", None)
        if reference is None:
            if task.get("agent_role") == "super":
                raise ValueError("Managed task is missing private launch material. Restore the private launch files or submit a new task.")
            return saved
        if not isinstance(reference, str) or not re.fullmatch(r"[a-f0-9]{64}", reference):
            raise ValueError("Invalid private launch reference. Restore the private launch files or submit a new task.")
        path = root / "private_launch" / (reference + ".json")
        try:
            if path.stat().st_mode & 0o077:
                raise ValueError("Private launch material has unsafe permissions")
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError("Cannot restore private launch configuration. Restore the private launch files or submit a new task.") from error
        if (not isinstance(data, dict) or set(data).difference(cls._PRIVATE_FIELDS)
                or hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest() != reference):
            raise ValueError("Invalid private launch material. Restore the private launch files or submit a new task.")
        return {**saved, **data}

    def _notice(self, task, fact):
        """Journal a single transition under its original execution and authorization scope."""
        if not task.get("owner_session_id") or not task.get("request_id"):
            return
        key = "/".join((task["task_id"], task["client_id"], fact["event"], fact["source_id"]))
        if key not in self.notices:
            self.notices[key] = {**{field: task.get(field) for field in (
                "task_id", "client_id", "owner_session_id", "request_id", "workflow", "agent_role",
                "source_workspace", "workspace_dir")}, **fact}

    def receive_notices(self, task, rows):
        """Validate a whole page before accepting any fact, including delayed relaunch exports."""
        from ucagent.core.task.notices import WorkflowNotice

        if not isinstance(rows, list) or not 1 <= len(rows) <= 20 or task.get("agent_role") not in {"single", "super"}:
            raise ValueError("Invalid workflow notice page")
        notices = [WorkflowNotice.model_validate(row) for row in rows]
        if any(item.client_id != task["client_id"] for item in notices):
            raise ValueError("Unknown workflow notice execution")
        for item in notices:
            self._notice(task, item.public())

    def _pending_notices(self, task_id, client_id):
        """Collect the final outbox outside the shared record lock."""
        from ucagent.core.task.notices import WorkflowOutbox

        history_root = self.root / "task_history"
        directory = history_root / task_id / client_id
        if (directory.resolve() != directory.absolute() or directory.parent.parent != history_root
                or directory.name != client_id or directory.parent.name != task_id):
            raise ValueError("Invalid execution history directory")
        outbox = WorkflowOutbox(directory, client_id)
        return outbox, outbox.pending(limit=None)

    def _snapshot(self):
        """Fence collected outboxes to the executions actually included in this commit."""
        pending = {}
        while True:
            with self.db.lock:
                ended = {(task["task_id"], task["client_id"]): task for task in self.tasks.dirty.values()
                         if task and task.get("process_status") in {"failed", "stopped"}
                         and task.get("owner_session_id") and task.get("request_id")}
                required = {key for key, task in ended.items() if task.get("launch_mode") == "process"}
                missing = required - pending.keys()
                if not missing:
                    retirements = []
                    for key, task in ended.items():
                        if key in required:
                            outbox, page = pending[key]
                            if page:
                                items = list(page.values())
                                for offset in range(0, len(items), 20):
                                    self.receive_notices(task, items[offset:offset + 20])
                                retirements.append((outbox, page))
                        self._record_outcome(task)
                    return self.db.snapshot_pending(), retirements
            for key in missing:
                pending[key] = self._pending_notices(*key)

    def _record_outcome(self, task):
        """Commit process termination and acceptance independently of worker telemetry."""
        self._notice(task, {"event": "exited", "source_id": task["process_status"],
                            "process_status": task["process_status"]})
        if task.get("evidence_status") in {"accepted", "rejected", "missing"}:
            self._notice(task, {"event": "verification", "source_id": str(task.get("evidence_revision") or 0)
                                + "-" + task["evidence_status"], "evidence_status": task["evidence_status"],
                                "task_outcome": task.get("task_outcome")})

    def notice_page(self, after, owner):
        """Read immutable facts through private management access, never the public task feed."""
        if type(after) is not int or after < 0 or not isinstance(owner, str) or not owner:
            raise ValueError("Invalid notice owner or cursor")
        with self.db.lock:
            rows = self.db.reader.execute("""
                SELECT c.seq,r.data FROM changes c JOIN records r
                ON r.collection=c.collection AND r.key=c.key
                WHERE c.collection='notices' AND c.deleted=0 AND c.seq>? AND r.owner=?
                ORDER BY c.seq LIMIT 50""", (after, owner)).fetchall()
            return {"items": [dict(json.loads(data), sequence=seq) for seq, data in rows],
                    "cursor": rows[-1][0] if rows else after, "has_more": len(rows) == 50}

    def flush(self):
        """Publish outcomes with task changes. Acknowledge external facts only after COMMIT."""
        started = time.monotonic()
        with self.db.commit_lock:
            acquired = time.monotonic()
            batch, retirements = self._snapshot()
            prepared = time.monotonic()
            candidates = set(self._pending_material)
            for collection, key, _, _ in batch:
                if collection is self.tasks or collection is self.history:
                    old = self.db.connection.execute(
                        "SELECT json_extract(data,'$.launch_material') FROM records WHERE collection=? AND key=?",
                        (collection.name, key)).fetchone()
                    if old and old[0]:
                        candidates.add(old[0])
            self.db.commit_snapshot(batch)
            published = time.monotonic()
            for outbox, page in retirements:
                outbox.acknowledge(page)
            candidates.update(self._pending_material)
            for reference in candidates:
                used = self.db.connection.execute(
                    "SELECT 1 FROM records WHERE json_extract(data,'$.launch_material')=? LIMIT 1", (reference,)).fetchone()
                if not used:
                    with self.db.lock:
                        (self.root / "private_launch" / (reference + ".json")).unlink(missing_ok=True)
            self._pending_material.clear()
        slow("Master flush", time.monotonic() - started, records=len(batch),
             wait_ms=round((acquired-started)*1000, 1), snapshot_ms=round((prepared-acquired)*1000, 1),
             cleanup_ms=round((time.monotonic()-published)*1000, 1))

    @staticmethod
    def validate_reported_sub(row):
        """Check all fields used to merge a heartbeat before changing any display or history."""
        if (not isinstance(row, dict) or not isinstance(row.get("sub_id"), str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+", row["sub_id"])):
            raise ValueError("Invalid display sub identities")
        if (type(row.get("sub_attempt", 0)) is not int
                or type(row.get("captured_at", 0)) not in (int, float)
                or not isinstance(row.get("state", row.get("status", "unknown")), str)):
            raise ValueError("Invalid sub attempt, timestamp or state")
        mission = row.get("mission", {})
        if (not isinstance(mission, dict) or not isinstance(mission.get("stages", []), list)
                or any(not isinstance(stage, dict) for stage in mission.get("stages", []))
                or not isinstance(row.get("display_name") or "", str)):
            raise ValueError("Invalid sub display")

    def save_display(self, task, display):
        """Fence presentation updates to an execution and retain final facts against stale arrivals."""
        if (display.get("task_id"), display.get("client_id")) != (task["task_id"], task["client_id"]):
            raise ValueError("Display snapshot belongs to a different execution")
        if (set(display) - DISPLAY_FIELDS or type(display.get("revision")) is not int
                or display["revision"] < 0 or type(display.get("final")) is not bool
                or not isinstance(display.get("mission"), dict)
                or not isinstance(display["mission"].get("stages"), list)):
            raise ValueError("Invalid display fields or revision")
        children = display.get("children", [])
        if not isinstance(children, list):
            raise ValueError("Invalid display children")
        for child in children:
            self.validate_reported_sub(child)
        if (any(child.get("client_id", task["client_id"]) != task["client_id"] for child in children)
                or len({child["sub_id"] for child in children}) != len(children)):
            raise ValueError("Invalid display sub identities")
        key = task["task_id"] + "/" + task["client_id"]
        previous = self.displays.get(key)
        if previous and ((previous.get("final") and not previous.get("partial")) or previous["revision"] >= display["revision"]):
            if previous["revision"] == display["revision"] and previous != display:
                raise ValueError("Conflicting display snapshot for the same revision")
            return previous["revision"]
        self.displays[key] = copy.deepcopy(display)
        child_fields = ("task_id", "client_id", "sub_id", "display_name", "status", "sub_attempt", "stage_index",
                        "execution_started_at", "sub_sequence", "final", "partial", "warnings", "workspace_active", "workspace_mode")
        summaries = []
        for child in display.get("children", []):
            self.save_sub(task["task_id"], task["client_id"], child)
            saved = self.subs[task["task_id"] + "/" + task["client_id"] + "/" + child["sub_id"]]
            summaries.append({key: copy.deepcopy(saved[key]) for key in child_fields if key in saved})
        children = {"children": summaries, "final": display["final"], "partial": display.get("partial", False)}
        if self.display_children.get(key) != children:
            self.display_children[key] = children
        return display["revision"]

    def presentation_complete(self, task):
        """Freeze browsing only after final display capture and the drained exit heartbeat."""
        client = task.get("client_id", "")
        display = self.display_children.get(task.get("task_id", "") + "/" + client, {})
        return bool(display.get("final") and not display.get("partial")
                    and self.agents.get(client, {}).get("client_exit"))

    def archive(self, task):
        """Save one execution by stable task/client identity without nested history."""
        saved = {key: value for key, value in task.items() if key != "sub_history"}
        for child in task.get("runtime_snapshot", {}).get("children", []):
            self.save_sub(task["task_id"], task["client_id"], child)
        saved.pop("sub_history", None)
        if "runtime_snapshot" in saved:
            saved["runtime_snapshot"] = {key: value for key, value in saved["runtime_snapshot"].items() if key != "children"}
        self.history[task["task_id"] + "/" + task["client_id"]] = saved
        self.flush()

    def save_sub(self, task_id, client_id, sub):
        """Keep an execution-scoped sub detail independent of the task summary."""
        row = copy.deepcopy(sub)
        row["state"] = row["status"] = row.get("state", row.get("status", "unknown"))
        row.update(task_id=task_id, client_id=client_id)
        task = self.tasks.get(task_id, {})
        if task.get("client_id") != client_id:
            task = self.execution(task_id, client_id) or {}
        row["execution_started_at"] = task.get("started_at") or task.get("created_at") or row.get("execution_started_at", 0)
        label_sub_agents([row])
        key = task_id + "/" + client_id + "/" + row["sub_id"]
        previous = self.subs.get(key, {})
        if previous and 0 < previous.get("sub_attempt", 0) < row.get("sub_attempt", 0):
            # The short key follows the current attempt. Freeze the prior record before replacement.
            self.subs[key + "/" + str(previous["sub_attempt"])] = {
                **copy.deepcopy(previous), "historical": True, "workspace_active": False}
        if previous.get("sub_attempt", 0) > row.get("sub_attempt", 0):
            return
        if previous.get("sub_attempt", 0) == row.get("sub_attempt", 0):
            terminal = {"verified", "failed", "cancelled", "completed", "needs_attention"}
            if (previous.get("status") in terminal
                    and row.get("status") in {"queued", "submitted", "running", "cancelling"}):
                return
            finishing = row.get("status") in terminal and previous.get("status") not in terminal
            if not finishing and (previous.get("final") and not row.get("final")
                    or previous.get("captured_at", 0) > row.get("captured_at", 0)):
                return
            row = {**copy.deepcopy(previous), **row}
        if previous != row:
            self.subs[key] = row

    def sub_page(self, task_id, *, client_id="", after="", before="", limit=50, summary=False):
        """Return a bounded sub page, explicitly separating prior execution identities."""
        if not 1 <= limit <= 100:
            raise ValueError("Sub page limit must be between 1 and 100")
        if after and before:
            raise ValueError("Use either after or before")
        filters, args = "collection='subs' AND owner=?", [task_id]
        if client_id:
            filters += " AND client=?"
            args.append(client_id)
        if self.subs.dirty:
            self.flush()
        ordering = ",".join(self._sub_order)
        with self.db.lock:
            boundary = before or after
            values = None
            if boundary:
                values = self.db.reader.execute("SELECT " + ordering + " FROM records WHERE "
                    + filters + " AND key=?", (*args, boundary)).fetchone()
                if values is None:
                    raise ValueError("Unknown sub cursor; return to the first Sub page")
            comparison, direction = ("<", " DESC") if before else (">", " ASC")
            where = filters + (" AND (" + ordering + ")" + comparison + "(?,?,?,?,?)" if values else "")
            order = ",".join(expression + direction for expression in self._sub_order)
            selected = self.db.reader.execute("SELECT key FROM records WHERE " + where
                + " ORDER BY " + order + " LIMIT ?", (*args, *(values or ()), limit)).fetchall()
            keys = [row[0] for row in selected]
            if before:
                keys.reverse()
            first, last = (keys[0], keys[-1]) if keys else (boundary, boundary)
            availability = []
            for cursor, comparison in ((first, "<"), (last, ">")):
                edge = self.db.reader.execute("SELECT " + ordering
                    + " FROM records WHERE collection='subs' AND key=?", (cursor,)).fetchone() if cursor else None
                availability.append(bool(edge and self.db.reader.execute("SELECT 1 FROM records WHERE "
                    + filters + " AND (" + ordering + ")" + comparison + "(?,?,?,?,?) LIMIT 1",
                    (*args, *edge)).fetchone()))
        if summary:
            fields = ("task_id", "client_id", "sub_id", "display_name", "plan_id", "stage_index", "sub_attempt", "status",
                      "execution_started_at", "sub_sequence", "final", "partial", "warnings", "workspace_active", "workspace_mode", "historical")
            rows = []
            with self.db.lock:
                for key in keys:
                    if key in self.subs.dirty:
                        row = self.subs[key]
                        rows.append({field: copy.deepcopy(row.get(field)) for field in fields})
                    else:
                        values = self.db.reader.execute("SELECT " + ",".join(
                            "json_extract(data,'$." + field + "')" for field in fields)
                            + " FROM records WHERE collection='subs' AND key=?", (key,)).fetchone()
                        row = dict(zip(fields, values))
                        row["warnings"] = json.loads(row["warnings"]) if row["warnings"] is not None else []
                        rows.append(row)
        else:
            rows = [copy.deepcopy(self.subs[key]) for key in keys]
        executions = {}
        for index, row in enumerate(rows):
            origin = row["client_id"]
            if origin not in executions:
                current = self.tasks.get(task_id, {})
                executions[origin] = current if current.get("client_id") == origin else self.execution(task_id, origin) or {}
            rows[index] = project_sub_status(row, executions[origin])
        return {"subs": label_sub_agents(rows), "cursor": last, "first": first,
                "has_previous": availability[0], "has_more": availability[1]}

    def execution(self, task_id, client_id):
        """Read an archived execution without scanning other tasks or runs."""
        return self.history.get(task_id + "/" + client_id)

    def resolve_execution(self, task_id, client_id=None):
        """Resolve the current or exact archived owner for detail and log queries."""
        task = self.tasks.get(task_id)
        if client_id and (task is None or task["client_id"] != client_id):
            task = self.execution(task_id, client_id)
            if task is None:
                raise TaskNotFound("Execution not found")
        if task is None:
            raise TaskNotFound("Task not found")
        return task

    def executions(self, task_id, *, after="", before="", limit=50):
        """Read a bounded execution page using its task/client primary-key prefix."""
        prefix = task_id + "/"
        if self.history.dirty:
            self.flush()
        with self.db.lock:
            comparison, order = ("<", "DESC") if before else (">", "ASC")
            rows = self.db.reader.execute(
                "SELECT key FROM records WHERE collection='history' AND key>=? AND key<? AND key" + comparison
                + "? ORDER BY key " + order + " LIMIT ?", (prefix, task_id + "0", before or after, limit)).fetchall()
            if before:
                rows.reverse()
        return [self.history[row[0]] for row in rows]

    def charge(self, request, previous=None):
        """Charge each submission exactly once without reading unrelated request budgets."""
        owner, origin = request.get("owner_session_id"), request.get("request_id")
        if owner and origin:
            scope = f"{owner}:{origin}"
        elif not owner and not origin and request.get("task_id"):
            # A direct workflow has its own retry budget and no Global request.
            scope = json.dumps(["task", request["task_id"]])
        else:
            raise ValueError("Supply both owner_session_id and request_id or a direct task_id")
        limit = request.get("execution_policy", {}).get("max_runs_per_request")
        if type(limit) is not int or limit < 1:
            raise ValueError("Missing or invalid execution_policy.max_runs_per_request")
        key = hashlib.sha256(scope.encode()).hexdigest()
        with self.db.lock:
            entry = self.budgets.setdefault(key, {"submissions": [], "failure_counts": {}})
            submission = request["submission_key"]
            if submission in entry["submissions"]:
                return entry["failure_counts"][submission]
            if len(entry["submissions"]) >= limit:
                raise ValueError("This request exhausted its persistent launch budget")
            failures = int((previous or {}).get("failure_count", 0)) + int(bool(previous and previous.get("task_outcome") == "failed"))
            if failures >= WorkflowLaunchProfile.model_validate(request["profile"]).max_attempts:
                raise ValueError("Workflow failure budget exhausted; an operator must explicitly extend it")
            entry["submissions"].append(submission)
            entry["failure_counts"][submission] = failures
        self.flush()
        return failures

    def dashboard_page(self, *, page, page_size, sort_by, descending, include_self, include_offline,
                       scope, client_status, cutoff, query):
        """Page current tasks and independent registrations before loading their display data."""
        # Prefer an exact execution ID. Master may also have matched a heartbeat
        # by PID or workspace, but never reuse a previous execution's client.
        # Unary + removes SQLite's text affinity so the registered_agent_id
        # expression index can be used for both current and historical lookups.
        source = """
            WITH other_clients AS MATERIALIZED (
                SELECT a.key, (
                    SELECT t.key FROM records t
                    WHERE t.collection='tasks' AND json_extract(t.data,'$.registered_agent_id')=+a.key
                    ORDER BY json_extract(t.data,'$.created_at') DESC, t.key LIMIT 1
                ) AS task_id
                FROM records a WHERE a.collection='agents'
                  AND NOT EXISTS (SELECT 1 FROM records r
                                  WHERE r.collection IN ('tasks','history') AND r.client=a.key)
                  AND NOT EXISTS (SELECT 1 FROM records h WHERE h.collection='history'
                                  AND json_extract(h.data,'$.registered_agent_id')=+a.key)
            ), items(task_id, client_id) AS (
                SELECT t.key, CASE WHEN c.key IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM records e WHERE e.collection='agents' AND e.key=t.client
                ) THEN c.key ELSE t.client END FROM records t
                LEFT JOIN other_clients c ON c.task_id=t.key WHERE t.collection='tasks'
                UNION ALL
                SELECT NULL, key FROM other_clients WHERE task_id IS NULL
            )
            SELECT items.task_id, a.key AS agent_id,
                   CASE WHEN a.key IS NULL THEN 'unregistered'
                        WHEN a.status='online' AND a.queue>=:cutoff THEN 'online'
                        ELSE 'offline' END AS connection
            FROM items
            LEFT JOIN records t ON t.collection='tasks' AND t.key=items.task_id
            LEFT JOIN records a ON a.collection='agents' AND a.key=items.client_id
            WHERE 1
        """
        params = {"cutoff": cutoff}
        source += " AND items.task_id IS NULL" if scope == "clients" else " AND items.task_id IS NOT NULL"
        if not include_self:
            source += " AND (a.key IS NULL OR a.key!='self')"
        if scope == "clients" and not include_offline:
            source += " AND connection!='offline'"
        if scope == "clients" and client_status != "all":
            source += " AND connection=:status"
            params["status"] = client_status
        if query:
            fields = ("items.task_id", "items.client_id", "t.client", "t.dut", "t.workflow", "json_extract(t.data,'$.task_name')",
                      "json_extract(a.data,'$.host')", "json_extract(a.data,'$.task_list.mission_name')",
                      "json_extract(a.data,'$.current_stage_name')")
            source += " AND (" + " OR ".join(f"instr(lower({field}),:query)" for field in fields) + ")"
            params["query"] = query.lower()
        order = {
            "id": "items.client_id" if scope == "clients" else "CAST(substr(items.task_id,6) AS INTEGER)",
            "host": "json_extract(a.data,'$.host')", "status": "connection" if scope == "clients" else "t.status",
            "last_seen": "coalesce(a.queue,json_extract(t.data,'$.finished_at'),json_extract(t.data,'$.created_at'))",
            "first_seen": "coalesce(json_extract(a.data,'$.first_seen'),json_extract(t.data,'$.created_at'))",
            "current_stage_index": "coalesce(json_extract(a.data,'$.current_stage_index'),json_extract(t.data,'$.runtime_snapshot.stage_index'))",
        }[sort_by]
        with self.db.lock:
            total, online, registered = self.db.reader.execute(
                "SELECT count(*),count(*) FILTER (WHERE connection='online'),count(agent_id) FROM (" + source + ")",
                params).fetchone()
            pages = (total + page_size - 1) // page_size
            page = min(page, pages or 1)
            keys = self.db.reader.execute(
                source + " ORDER BY " + order + (" DESC" if descending else " ASC")
                + ",items.task_id,items.client_id LIMIT :size OFFSET :offset",
                {**params, "size": page_size, "offset": (page - 1) * page_size}).fetchall()
        return {"keys": keys, "page": page, "total_pages": pages, "count": total, "online_count": online,
                "offline_count": registered - online, "unregistered_count": total - registered}

    def agent_page(self, *, page, page_size, sort_by, descending, include_offline, include_self, cutoff, query=""):
        """Select client keys and counts in SQLite before loading one display page."""
        order = {"id": "key", "host": "json_extract(data,'$.host')", "last_seen": "queue",
                 "first_seen": "json_extract(data,'$.first_seen')",
                 "current_stage_index": "json_extract(data,'$.current_stage_index')",
                 "status": "CASE WHEN status='exited' THEN 2 WHEN status='online' AND queue>=? THEN 0 ELSE 1 END"}[sort_by]
        online = "status='online' AND queue>=?"
        where, args = "collection='agents'", []
        if query:
            fields = ("key", "json_extract(data,'$.host')", "json_extract(data,'$.task_list.mission_name')",
                      "json_extract(data,'$.current_stage_name')")
            where += " AND (" + " OR ".join(f"{field} LIKE ?" for field in fields) + ")"
            args.extend(["%" + query + "%"] * len(fields))
        if not include_self:
            where += " AND key!='self'"
        if not include_offline:
            where += " AND " + online
            args.append(cutoff)
        with self.db.lock:
            if query:
                total, live = self.db.reader.execute(
                    "SELECT count(*),coalesce(sum(" + online + "),0) FROM records WHERE " + where,
                    (cutoff, *args)).fetchone()
            else:
                live = self.db.reader.execute("SELECT count(*) FROM records WHERE collection='agents' AND " + online
                    + (" AND key!='self'" if not include_self else ""), (cutoff,)).fetchone()[0]
                total = self.count("agents") - int(not include_self and "self" in self.agents) if include_offline else live
            pages = (total + page_size - 1) // page_size
            page = min(page, pages) if pages else 1
            rows = self.db.reader.execute("SELECT key FROM records WHERE " + where + " ORDER BY " + order
                + (" DESC" if descending else " ASC") + ",key LIMIT ? OFFSET ?",
                (*args, *((cutoff,) if sort_by == "status" else ()), page_size, (page - 1) * page_size)).fetchall()
            return {"keys": [row[0] for row in rows], "count": total, "online_count": live,
                    "offline_count": total - live, "total_pages": pages, "page": page}

    def waiting(self, *, limit=100, after=None, before=None):
        """Read a bounded FIFO window in either direction using queue positions, not task IDs."""
        if after is not None and before is not None:
            raise ValueError("Use either after or before")
        boundary = before if before is not None else after
        with self.db.lock:
            keys = self.db.reader.execute(
                "SELECT key FROM records WHERE collection='tasks' AND status='waiting'"
                + ((" AND (queue,key)<(?,?)" if before is not None else " AND (queue,key)>(?,?)")
                   if boundary is not None else "")
                + (" ORDER BY queue DESC,key DESC LIMIT ?" if before is not None else " ORDER BY queue,key LIMIT ?"),
                (*boundary, limit) if boundary is not None else (limit,)).fetchall()
            return [row for (key,) in keys if (row := self.tasks.get(key)) and row.get("process_status") == "waiting"]

    def reorder_window(self, task_ids):
        """Reorder one complete contiguous queue window without touching other pages."""
        if (not task_ids or len(task_ids) > 100 or any(not isinstance(key, str) or not key for key in task_ids)
                or len(set(task_ids)) != len(task_ids)):
            raise ValueError("Queue window requires 1..100 distinct task IDs")
        rows = [self.tasks.get(key) for key in task_ids]
        if any(row is None or row.get("process_status") != "waiting" for row in rows):
            raise ValueError("Queue changed; refresh this page before reordering")
        positions = sorted((row["queue_seq"], row["task_id"]) for row in rows)
        with self.db.lock:
            count = self.db.reader.execute(
                "SELECT count(*) FROM records WHERE collection='tasks' AND status='waiting' AND (queue,key)>=(?,?) AND (queue,key)<=(?,?)",
                (*positions[0], *positions[-1])).fetchone()[0]
        if count != len(rows) or len({position for position, _ in positions}) != len(rows):
            raise ValueError("Queue window is no longer contiguous; refresh before reordering")
        for row, (position, _) in zip(rows, positions):
            row["queue_seq"] = position
        return task_ids

    def queue_position(self, task):
        """Count preceding indexed queue entries without hydrating their launch payloads."""
        with self.db.lock:
            return self.db.reader.execute(
                "SELECT count(*) FROM records WHERE collection='tasks' AND status='waiting' AND (queue,key)<=(?,?)",
                (task["queue_seq"], task["task_id"])).fetchone()[0]

    def queue_sequence(self):
        """Reserve positions after the greatest stored value without hydrating task records."""
        with self.db.lock:
            return self.db.reader.execute(
                "SELECT coalesce(max(queue),0) FROM records WHERE collection='tasks'").fetchone()[0]

    def active_counts(self, roots, workflows):
        """Aggregate indexed live tasks in the Global scope without reading historical payloads."""
        if not roots:
            return {"active": 0, "waiting_human": 0}
        clauses = ["collection='tasks'", "status IN ('waiting','preparing','starting','running','stopping')",
                   "json_extract(data,'$.task_outcome') IS NULL"]
        parameters = list(workflows)
        sources = []
        for root in roots:
            root = str(Path(root).resolve())
            prefix = root.rstrip("/") + "/"
            sources.append("(source=? OR (source>=? AND source<?))")
            parameters.extend((root, prefix, prefix[:-1] + "0"))
        role = "coalesce(json_extract(data,'$.agent_role'),'')"
        prefix = str(Path(roots[0]).resolve()).rstrip("/") + "/"
        single_path = "json_extract(data,'$.workspace_dir')"
        clauses.append(f"(({role} ='super' AND workflow IN ("
                       + ",".join("?" for _ in workflows) + ") AND (" + " OR ".join(sources) + "))"
                       + f" OR ({role}='single' AND substr({single_path},1,?)=? AND instr(substr({single_path},?),'/')=0))")
        parameters.extend((len(prefix), prefix, len(prefix) + 1))
        with self.db.lock:
            row = self.db.reader.execute("SELECT count(*), coalesce(sum(CASE WHEN "
                "coalesce(json_extract(data,'$.runtime_snapshot.execution'), "
                "json_extract(data,'$.execution'))='waiting_human' THEN 1 ELSE 0 END),0) "
                "FROM records WHERE " + " AND ".join(clauses), parameters).fetchone()
        return {"active": row[0], "waiting_human": row[1]}

    def count(self, collection, **filters):
        """Count indexed facts; management callers flush complete mutations before polling."""
        if set(filters) - {"status", "owner", "workspace"}:
            raise ValueError("Unsupported count filter")
        if not filters or set(filters) == {"status"}:
            with self.db.lock:
                row = self.db.reader.execute("SELECT count FROM record_counts WHERE collection=? AND status=?",
                                                 (collection, filters.get("status", "*"))).fetchone()
                return row[0] if row else 0
        clauses = ["collection=?"] + [key + "=?" for key in filters]
        with self.db.lock:
            return self.db.reader.execute("SELECT count(*) FROM records WHERE " + " AND ".join(clauses),
                                             (collection, *filters.values())).fetchone()[0]

    @contextmanager
    def published(self):
        """Pin one committed WAL snapshot while reading a page and its watermark."""
        with self.db.lock, self.db.reader:
            self.db.reader.execute("BEGIN")
            yield

    def published_task(self, key):
        """Read the committed record even when a newer execution is being prepared."""
        row = self.db.reader.execute("SELECT data FROM records WHERE collection='tasks' AND key=?",
                                     (key,)).fetchone()
        if row is None:
            return None
        task = json.loads(row[0])
        # Public status needs only the effective model switch from the launch
        # material. Prefer the identity cache for an unchanged committed row.
        if "launch_material" in task:
            current = self.tasks.identities.get(key) if key not in self.tasks.dirty else None
            if current is None:
                current = self.restore_launch(task)
            effective = current.get("cli_args_structured", {}).get("effective_settings", {})
            if "agent_model_enabled" in effective:
                task.setdefault("agent_model_enabled", effective["agent_model_enabled"])
        return task

    def changes(self, after, *, limit=100):
        """Return a bounded change page; state reads and its watermark share one lock."""
        if type(after) is not int or after < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid task change cursor or limit")
        with self.db.lock:
            rows = self.db.reader.execute(
                "SELECT seq,key,deleted FROM changes WHERE collection='tasks' AND seq>? ORDER BY seq LIMIT ?",
                (after, limit)).fetchall()
            return {"changes": [{"sequence": seq, "task_id": key, "deleted": bool(deleted)} for seq,key,deleted in rows],
                    "cursor": rows[-1][0] if rows else after, "has_more": len(rows) == limit}

    def watermark(self):
        """Capture a baseline cursor before a paginated initial snapshot."""
        with self.db.lock:
            return self.db.reader.execute("SELECT coalesce(max(seq),0) FROM changes").fetchone()[0]


def repair_displays(directory):
    """Recover missing stage presentation from exact final heartbeats during an offline repair."""
    from ucagent.util.persistence import DirectoryLease
    root = Path(directory).resolve()
    lease = DirectoryLease(root / "writer.lock")
    try:
        store = TaskStore(root)
        restored = 0
        try:
            # Preserve a database-level backup before adding presentation-only records.
            import sqlite3
            backup_path = root / "management.before-display-repair.sqlite3"
            if not backup_path.exists():
                descriptor, temporary = tempfile.mkstemp(prefix=".display-backup-", dir=root)
                os.close(descriptor)
                try:
                    with sqlite3.connect(temporary) as backup:
                        store.db.connection.backup(backup)
                        if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            raise ValueError("Pre-repair database backup failed integrity validation")
                    os.replace(temporary, backup_path)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            for task in store.tasks.select():
                key = task["task_id"] + "/" + task["client_id"]
                previous = store.displays.get(key)
                workspace = store.workspaces.get(task.get("workspace_id", ""), {})
                source = workspace.get("workspace_dir")
                local = Path(source) / ".ucagent" / "display" / (task["client_id"] + ".json") if source else None
                if local is not None and local.is_file():
                    candidate = json.loads(local.read_text())
                    store.save_display(task, candidate)
                    if store.displays.get(key) != previous:
                        store.flush()
                        restored += 1
                    continue
                if previous is not None:
                    continue
                agent = store.agents.get(task["client_id"])
                if not agent or not agent.get("client_exit"):
                    continue
                saved = agent.get("task_list") or {}
                stages = (saved.get("task_list") or {}).get("stage_list", [])
                if not stages or any(not all(k in row for k in ("index", "title", "fail_count", "time_cost")) for row in stages):
                    continue
                display = {"task_id": task["task_id"], "client_id": task["client_id"],
                           "revision": 0, "final": True, "partial": True,
                           "captured_at": agent.get("last_seen"),
                           "mission": {"mission_name": saved["mission_name"],
                                       "current_index": saved["task_index"],
                                       "stages": [{**row, "time_running": False} for row in stages]}}
                store.save_display(task, display)
                store.flush()
                restored += 1
            for sub in store.subs.select():
                if not sub.get("display_name"):
                    store.save_sub(sub["task_id"], sub["client_id"], sub)
                    store.flush()
            return restored
        finally:
            store.db.close()
    finally:
        lease.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Repair saved stage displays while Master is stopped.")
    parser.add_argument("action", choices=["repair-displays"])
    parser.add_argument("directory")
    options = parser.parse_args()
    restored = repair_displays(options.directory)
    print(f"Restored stage display for {restored} execution(s).")
