"""Indexed Master state, execution archives and durable request budgets."""
import copy
import hashlib
import json
import os
import re
from pathlib import Path

from ucagent.core.multi_agent.global_agent.session_contracts import SuperProfile
from ucagent.util.persistence import atomic_json
from ucagent.util.record_store import RecordDatabase
from ucagent.runtime.agent_view import DISPLAY_FIELDS, label_sub_agents, project_sub_status
from ucagent.runtime.task_contracts import TaskNotFound


class TaskStore:
    """Keep management history on disk and commit changed records atomically."""

    def __init__(self, root):
        """Open canonical storage and reject superseded naming contracts."""
        self.root = Path(root)
        path = self.root / "management.sqlite3"
        if not path.exists() and any((self.root / name).exists() for name in
                ("tasks.json", "agents.json", "workspaces.json", "pending_commit.json")):
            raise ValueError("Management data requires offline import: stop Master, then run "
                             "python -m ucagent.runtime.task_store import-json <master_db_directory>")
        self.db = RecordDatabase(path)
        obsolete = self.db.connection.execute(
            "SELECT 1 FROM records WHERE collection='workers' OR "
            "(collection IN ('tasks','history') AND json_type(data,'$.role') IS NOT NULL) LIMIT 1").fetchone()
        if obsolete:
            self.db.close()
            raise ValueError("Management data uses a superseded Multi Agent contract. Preserve this directory "
                             "and start with a new management directory using agent_role, sub_id and sub_attempt.")
        # External workspaces and controller entries cannot be dispatched as local tasks.
        incompatible = self.db.connection.execute(
            "SELECT 1 FROM records WHERE collection='workspaces' AND (key != business OR "
            "coalesce(json_extract(data,'$.agent_role'),'') NOT IN ('single','super')) LIMIT 1").fetchone()
        if incompatible:
            self.db.close()
            raise ValueError("Incompatible workspace records. Preserve this management root and start with a new workspace.")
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
        self.displays = self.db.collection("displays", index=lambda row: {"owner": row["task_id"], "client": row["client_id"]})
        self.display_children = self.db.collection("display_children")
        self.budgets = self.db.collection("budgets")
        self.metadata = self.db.collection("metadata")
        self.subs = self.db.collection("subs", index=lambda row: {
            "owner": row["task_id"], "client": row["client_id"], "status": row.get("status", "unknown")})

    def workspace_name_in_use(self, name):
        """Check active reservations and resumable workspaces for a custom task name."""
        self.flush()
        with self.db.lock:
            return self.db.connection.execute(
                # A deleted failed attempt can retain files and history without reserving its name.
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
                "queue": row.get("queue_seq", row.get("created_at", 0)), "workspace": row.get("workspace_id", ""),
                "evidence": "pending" if row.get("agent_role") == "super" and row.get("process_status") in {"stopped", "failed"}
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
            keys = {key for clause, value in queries for (key,) in self.db.connection.execute(
                "SELECT key FROM records WHERE collection='workspaces' AND " + clause, (value,))}
            keys.update(key for key, row in self.workspaces.dirty.items() if row is not None)
            return [self.workspaces[key] for key in sorted(keys) if key in self.workspaces]

    def protect_launch(self, task):
        """Move managed launch inputs into private storage before publishing task metadata."""
        saved = copy.deepcopy(task)
        if task.get("agent_role") != "super":
            return saved
        fields = ("cli_args_structured", "waiting_request", "env", "cli_args_extra")
        private = {key: saved.pop(key) for key in fields if key in saved}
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

    def restore_launch(self, task):
        """Restore private inputs for recovery; missing material must never select defaults."""
        saved = dict(task)
        reference = saved.pop("launch_material", None)
        if reference is None:
            if task.get("agent_role") == "super":
                raise ValueError("Managed task is missing private launch material; restart this task from Global")
            return saved
        if not isinstance(reference, str) or not re.fullmatch(r"[a-f0-9]{64}", reference):
            raise ValueError("Invalid private launch reference; restart this task from Global")
        path = self.root / "private_launch" / (reference + ".json")
        try:
            if path.stat().st_mode & 0o077:
                raise ValueError("Private launch material has unsafe permissions")
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError("Cannot restore private launch configuration; restart this task from Global") from error
        if (not isinstance(data, dict) or set(data) - {"cli_args_structured", "waiting_request", "env", "cli_args_extra"}
                or hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest() != reference):
            raise ValueError("Invalid private launch material; restart this task from Global")
        return {**saved, **data}

    def flush(self):
        """Publish pending management mutations in one SQLite transaction."""
        with self.db.lock:
            candidates = set(self._pending_material)
            for collection in (self.tasks, self.history):
                for key in collection.dirty:
                    old = self.db.connection.execute(
                        "SELECT json_extract(data,'$.launch_material') FROM records WHERE collection=? AND key=?",
                        (collection.name, key)).fetchone()
                    if old and old[0]:
                        candidates.add(old[0])
            self.db.flush()
            candidates.update(self._pending_material)
            for reference in candidates:
                used = self.db.connection.execute(
                    "SELECT 1 FROM records WHERE json_extract(data,'$.launch_material')=? LIMIT 1", (reference,)).fetchone()
                if not used:
                    (self.root / "private_launch" / (reference + ".json")).unlink(missing_ok=True)
            self._pending_material.clear()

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
        if (not isinstance(children, list) or any(not isinstance(child, dict)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+", str(child.get("sub_id", "")))
                or child.get("client_id", task["client_id"]) != task["client_id"] for child in children)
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
        self.flush()
        ordering = ",".join(self._sub_order)
        with self.db.lock:
            boundary = before or after
            values = None
            if boundary:
                values = self.db.connection.execute("SELECT " + ordering + " FROM records WHERE "
                    + filters + " AND key=?", (*args, boundary)).fetchone()
                if values is None:
                    raise ValueError("Unknown sub cursor; return to the first Sub page")
            comparison, direction = ("<", " DESC") if before else (">", " ASC")
            where = filters + (" AND (" + ordering + ")" + comparison + "(?,?,?,?,?)" if values else "")
            order = ",".join(expression + direction for expression in self._sub_order)
            selected = self.db.connection.execute("SELECT key FROM records WHERE " + where
                + " ORDER BY " + order + " LIMIT ?", (*args, *(values or ()), limit)).fetchall()
            keys = [row[0] for row in selected]
            if before:
                keys.reverse()
            first, last = (keys[0], keys[-1]) if keys else (boundary, boundary)
            availability = []
            for cursor, comparison in ((first, "<"), (last, ">")):
                edge = self.db.connection.execute("SELECT " + ordering
                    + " FROM records WHERE collection='subs' AND key=?", (cursor,)).fetchone() if cursor else None
                availability.append(bool(edge and self.db.connection.execute("SELECT 1 FROM records WHERE "
                    + filters + " AND (" + ordering + ")" + comparison + "(?,?,?,?,?) LIMIT 1",
                    (*args, *edge)).fetchone()))
        if summary:
            fields = ("task_id", "client_id", "sub_id", "display_name", "plan_id", "stage_index", "sub_attempt", "status",
                      "execution_started_at", "sub_sequence", "final", "partial", "warnings", "workspace_active", "workspace_mode")
            rows = []
            with self.db.lock:
                for key in keys:
                    if key in self.subs.dirty:
                        row = self.subs[key]
                        rows.append({field: copy.deepcopy(row.get(field)) for field in fields})
                    else:
                        values = self.db.connection.execute("SELECT " + ",".join(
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
        self.flush()
        with self.db.lock:
            comparison, order = ("<", "DESC") if before else (">", "ASC")
            rows = self.db.connection.execute(
                "SELECT key FROM records WHERE collection='history' AND key>=? AND key<? AND key" + comparison
                + "? ORDER BY key " + order + " LIMIT ?", (prefix, task_id + "0", before or after, limit)).fetchall()
            if before:
                rows.reverse()
        return [self.history[row[0]] for row in rows]

    def charge(self, request, previous=None):
        """Charge each submission exactly once without reading unrelated request budgets."""
        owner, origin = request.get("owner_session_id"), request.get("request_id")
        if not owner or not origin:
            raise ValueError("Managed submission requires owner_session_id and request_id")
        key = hashlib.sha256(f"{owner}:{origin}".encode()).hexdigest()
        with self.db.lock:
            entry = self.budgets.setdefault(key, {"submissions": [], "failure_counts": {}})
            submission = request["submission_key"]
            if submission in entry["submissions"]:
                return entry["failure_counts"][submission]
            if len(entry["submissions"]) >= request.get("execution_policy", {}).get("max_runs_per_request", 12):
                raise ValueError("This request exhausted its persistent launch budget")
            failures = int((previous or {}).get("failure_count", 0)) + int(bool(previous and previous.get("task_outcome") == "failed"))
            if failures >= SuperProfile.model_validate(request["profile"]).max_attempts:
                raise ValueError("Workflow failure budget exhausted; an operator must explicitly extend it")
            entry["submissions"].append(submission)
            entry["failure_counts"][submission] = failures
            self.flush()
            return failures

    def dashboard_page(self, *, page, page_size, sort_by, descending, include_self, include_offline,
                       client_status, cutoff, query):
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
        if not include_self:
            source += " AND (a.key IS NULL OR a.key!='self')"
        if not include_offline:
            source += " AND connection!='offline'"
        if client_status != "all":
            source += " AND connection=:status"
            params["status"] = client_status
        if query:
            fields = ("items.task_id", "items.client_id", "t.client", "t.dut", "t.workflow", "json_extract(t.data,'$.task_name')",
                      "json_extract(a.data,'$.host')", "json_extract(a.data,'$.task_list.mission_name')",
                      "json_extract(a.data,'$.current_stage_name')", "json_extract(a.data,'$.mission_info_ansi')")
            source += " AND (" + " OR ".join(f"instr(lower({field}),:query)" for field in fields) + ")"
            params["query"] = query.lower()
        order = {
            "id": "items.client_id", "host": "json_extract(a.data,'$.host')", "status": "connection",
            "last_seen": "coalesce(a.queue,json_extract(t.data,'$.finished_at'),json_extract(t.data,'$.created_at'))",
            "first_seen": "coalesce(json_extract(a.data,'$.first_seen'),json_extract(t.data,'$.created_at'))",
            "current_stage_index": "coalesce(json_extract(a.data,'$.current_stage_index'),json_extract(t.data,'$.runtime_snapshot.stage_index'))",
        }[sort_by]
        with self.db.lock:
            total, online, registered = self.db.connection.execute(
                "SELECT count(*),count(*) FILTER (WHERE connection='online'),count(agent_id) FROM (" + source + ")",
                params).fetchone()
            pages = (total + page_size - 1) // page_size
            page = min(page, pages or 1)
            keys = self.db.connection.execute(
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
            where += " AND (key LIKE ? OR json_extract(data,'$.host') LIKE ? OR json_extract(data,'$.mission_info_ansi') LIKE ?)"
            args.extend(["%" + query + "%"] * 3)
        if not include_self:
            where += " AND key!='self'"
        if not include_offline:
            where += " AND " + online
            args.append(cutoff)
        with self.db.lock:
            if query:
                total, live = self.db.connection.execute(
                    "SELECT count(*),coalesce(sum(" + online + "),0) FROM records WHERE " + where,
                    (cutoff, *args)).fetchone()
            else:
                live = self.db.connection.execute("SELECT count(*) FROM records WHERE collection='agents' AND " + online
                    + (" AND key!='self'" if not include_self else ""), (cutoff,)).fetchone()[0]
                total = self.count("agents") - int(not include_self and "self" in self.agents) if include_offline else live
            pages = (total + page_size - 1) // page_size
            page = min(page, pages) if pages else 1
            rows = self.db.connection.execute("SELECT key FROM records WHERE " + where + " ORDER BY " + order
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
            keys = self.db.connection.execute(
                "SELECT key FROM records WHERE collection='tasks' AND status='waiting'"
                + ((" AND (queue,key)<(?,?)" if before is not None else " AND (queue,key)>(?,?)")
                   if boundary is not None else "")
                + (" ORDER BY queue DESC,key DESC LIMIT ?" if before is not None else " ORDER BY queue,key LIMIT ?"),
                (*boundary, limit) if boundary is not None else (limit,)).fetchall()
            return [self.tasks[key] for (key,) in keys]

    def reorder_window(self, task_ids):
        """Reorder one complete contiguous queue window without touching other pages."""
        if not task_ids or len(task_ids) > 100 or len(set(task_ids)) != len(task_ids):
            raise ValueError("Queue window requires 1..100 distinct task IDs")
        rows = [self.tasks[key] for key in task_ids]
        if any(row.get("process_status") != "waiting" for row in rows):
            raise ValueError("Queue changed; refresh this page before reordering")
        positions = sorted((row.get("queue_seq", row.get("created_at", 0)), row["task_id"]) for row in rows)
        with self.db.lock:
            count = self.db.connection.execute(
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
            return self.db.connection.execute(
                "SELECT count(*) FROM records WHERE collection='tasks' AND status='waiting' AND (queue,key)<=(?,?)",
                (task.get("queue_seq", task.get("created_at", 0)), task["task_id"])).fetchone()[0]

    def queue_sequence(self):
        """Reserve positions after the greatest stored value without hydrating task records."""
        with self.db.lock:
            return self.db.connection.execute(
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
        clauses.append(f"(({role} NOT IN ('single','global') AND workflow IN ("
                       + ",".join("?" for _ in workflows) + ") AND (" + " OR ".join(sources) + "))"
                       + f" OR ({role}='single' AND substr({single_path},1,?)=? AND instr(substr({single_path},?),'/')=0))")
        parameters.extend((len(prefix), prefix, len(prefix) + 1))
        with self.db.lock:
            row = self.db.connection.execute("SELECT count(*), coalesce(sum(CASE WHEN "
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
                row = self.db.connection.execute("SELECT count FROM record_counts WHERE collection=? AND status=?",
                                                 (collection, filters.get("status", "*"))).fetchone()
                return row[0] if row else 0
        clauses = ["collection=?"] + [key + "=?" for key in filters]
        with self.db.lock:
            return self.db.connection.execute("SELECT count(*) FROM records WHERE " + " AND ".join(clauses),
                                             (collection, *filters.values())).fetchone()[0]

    def changes(self, after, *, limit=100):
        """Return a bounded change page; state reads and its watermark share one lock."""
        if type(after) is not int or after < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid task change cursor or limit")
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT seq,key,deleted FROM changes WHERE collection='tasks' AND seq>? ORDER BY seq LIMIT ?",
                (after, limit)).fetchall()
            return {"changes": [{"sequence": seq, "task_id": key, "deleted": bool(deleted)} for seq,key,deleted in rows],
                    "cursor": rows[-1][0] if rows else after, "has_more": len(rows) == limit}

    def watermark(self):
        """Capture a baseline cursor before a paginated initial snapshot."""
        with self.db.lock:
            return self.db.connection.execute("SELECT coalesce(max(seq),0) FROM changes").fetchone()[0]


def import_json(root):
    """Import one stopped JSON database explicitly; retain originals for recovery."""
    from ucagent.util.persistence import DirectoryLease
    import tempfile
    root = Path(root).resolve()
    lease = DirectoryLease(root / "writer.lock")
    target = root / "management.sqlite3"
    try:
        if target.exists():
            raise ValueError("Canonical management database already exists; refusing to replace it")
        if (root / "pending_commit.json").exists():
            raise ValueError("Finish the pending commit with the original version before importing")
        with tempfile.TemporaryDirectory(prefix="management-import-", dir=root) as temporary:
            store = TaskStore(temporary)
            # Private blobs remain at their original root, alongside the final DB.
            store.root = root
            for name, field, collection in (("tasks", "tasks", store.tasks), ("agents", "agents", store.agents),
                                             ("workspaces", "workspaces", store.workspaces)):
                path = root / (name + ".json")
                document = json.loads(path.read_text()) if path.exists() else {}
                for key, row in document.get(field, {}).items():
                    collection[key] = store.restore_launch(row) if name == "tasks" else row
                    store.flush()
                if name == "agents":
                    for key in document.get("removed", []):
                        store.removed[key] = {}
            for path in (root / "task_history").glob("*/*/task.json"):
                row = store.restore_launch(json.loads(path.read_text()))
                store.archive(row)
            budget = root / "request_budgets.json"
            if budget.exists():
                for key, row in json.loads(budget.read_text()).items():
                    store.budgets[key] = row
                    store.flush()
            store.flush()
            with store.db.lock:
                if store.db.connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Imported database integrity check failed")
                store.db.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            store.db.close()
            os.replace(Path(temporary) / "management.sqlite3", target)
            descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    finally:
        lease.close()


def import_controls(root):
    """Explicitly archive and convert embedded Global continuations without replaying any operation."""
    import sqlite3
    import tempfile
    from ucagent.util.persistence import DirectoryLease
    root = Path(root).resolve()
    lease = DirectoryLease(root / "controller.lock")
    try:
        if json.loads((root / "session.json").read_text()).get("version") != 2:
            raise ValueError("Import the Global session to version 2 before importing controls")
        path = root / "session.sqlite3"
        if not path.is_file():
            raise ValueError("Global session.sqlite3 is missing")
        database = RecordDatabase(path)
        try:
            keys = [row[0] for row in database.connection.execute(
                "SELECT key FROM records WHERE collection='references' AND json_type(data,'$.continuation') IS NOT NULL")]
            if not keys:
                return 0
            backup = root / "session.before-controls.sqlite3"
            if not backup.exists():
                # SQLite backup includes committed WAL records; a file copy could lose them.
                with tempfile.TemporaryDirectory(prefix="control-import-", dir=root) as temporary:
                    staged = Path(temporary) / backup.name
                    destination = sqlite3.connect(staged)
                    try:
                        database.connection.backup(destination)
                    finally:
                        destination.close()
                    staged.chmod(0o600)
                    with staged.open("rb") as stream:
                        os.fsync(stream.fileno())
                    os.replace(staged, backup)
            references = database.collection("references", index=lambda row: {
                "status": "settled" if row.get("settled") or row.get("deleted") else "active",
                "owner": row.get("request_id", "")})
            controls = database.collection("controls", index=lambda row: {"status": row["status"]})
            converted = []
            for task_id in keys:
                reference = references[task_id]
                control = copy.deepcopy(reference["continuation"])
                control_id = "imported-" + task_id
                key = hashlib.sha256(f"{task_id}:continue:{control_id}".encode()).hexdigest()
                if key in controls or reference.get("continuation_id"):
                    raise ValueError(f"Conflicting continuation identities for {task_id}; inspect the saved session")
                if control.get("status") not in {"pending", "succeeded", "blocked", "cancelled"}:
                    raise ValueError(f"Invalid continuation status for {task_id}")
                required = {"request_id", "client_id", "message", "issue_id", "relaunched", "action", "next_action"}
                if required - control.keys():
                    raise ValueError(f"Incomplete continuation for {task_id}: {sorted(required - control.keys())}")
                control.update(control_id=control_id, task_id=task_id)
                if control["status"] == "pending":
                    control.update(status="blocked", error_code="CONTROL_INTERRUPTED",
                        next_action="Inspect AgentStatus and submit a new explicit continue instruction.")
                if control["status"] == "cancelled":
                    control.update(action="cancelled", error_code="CONTINUATION_CANCELLED",
                        next_action="This continuation was cancelled. Submit a new explicit continue instruction when ready.")
                converted.append((task_id, key, control))
            # Validate everything before staging mutations; flush publishes all pointers atomically.
            for task_id, key, control in converted:
                controls[key] = control
                del references[task_id]["continuation"]
                references[task_id]["continuation_id"] = key
            database.flush()
            return len(converted)
        finally:
            database.close()
    finally:
        lease.close()


def import_super(checkpoint_path):
    """Convert one explicitly stopped Super's checkpoint without resetting budgets or stage evidence."""
    from uuid import uuid4
    from ucagent.util.persistence import DirectoryLease
    path = Path(checkpoint_path).resolve(strict=True)
    lease = DirectoryLease(path.with_name(path.name + ".import.lock"))
    try:
        original = path.read_bytes()
        document = json.loads(original)
        state = document.get("multi_agent")
        if not isinstance(state, dict) or "version" in state:
            raise ValueError("Expected an unversioned Super checkpoint; refusing to replace current state")
        missing = {"previous_result", "pending_submission", "resume_required"} - state.keys()
        if missing:
            raise ValueError("Super checkpoint lacks restart acceptance evidence: " + ", ".join(sorted(missing))
                             + ". Keep the checkpoint and history; start an independent task to revalidate the workspace.")
        subs = {}
        for key, index in state["sub_budgets"].items():
            if type(index) is not int or not 0 <= index < len(state["budgets"]):
                raise ValueError("Invalid saved Sub budget reference")
            budget = state["budgets"][index]
            subs[key] = [budget["stage"], budget["target"]]
        state.update(version=3, history_id=uuid4().hex, sub_budgets=subs, budget_clock=0.0,
            totals={"plans": sum(state["scope_revisions"].values()),
                    "tasks": sum(state["sub_sequences"].values()),
                    "sub_attempt_starts": sum(row["budget"]["attempts"] for row in state["budgets"])})
        atomic_json(path.with_name(path.name + ".pre-import.json"), json.loads(original), private=True)
        if path.read_bytes() != original:
            raise ValueError("Checkpoint changed during offline import; stop the Super before retrying")
        atomic_json(path, document, private=True)
    finally:
        lease.close()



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
                import tempfile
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
    parser = argparse.ArgumentParser(description="Offline management data import; stop Master first.")
    parser.add_argument("action", choices=["import-json", "import-super", "import-controls", "repair-displays"])
    parser.add_argument("directory")
    options = parser.parse_args()
    result = {"import-json": import_json,
              "import-super": import_super, "import-controls": import_controls, "repair-displays": repair_displays}[options.action](options.directory)
    if options.action == "import-controls":
        print(f"Imported controls for {result} task(s). No task was started.")
    if options.action == "repair-displays":
        print(f"Restored stage display for {result} execution(s).")
