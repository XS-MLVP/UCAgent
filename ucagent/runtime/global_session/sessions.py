"""Persistent Global conversations referencing tasks owned by the shared Master."""
from __future__ import annotations

from ucagent.core.locales import RESUME_FAILURE
import copy
from contextlib import contextmanager
from ucagent.core.orchestration import policy
import hashlib
import json
from pathlib import Path
import logging
import random
import threading
import time
from uuid import uuid4
from ucagent.runtime.task_contracts import WORKFLOW_MODES, TaskClient, TaskUnavailable, WorkflowSelection, workflow_mode
from ucagent.runtime.agent_view import project_task_status
from ucagent.runtime.views.global_session import GlobalViews
from ucagent.runtime.views.tasks import TaskViews

from ucagent.core.orchestration.session_contracts import OrchestrationRequest
from ucagent.core.orchestration.duts import DUTCatalog
from ucagent.core.task.business import business_configuration_digest
from ucagent.util.workspace_identity import global_workspace, workspace_exclusions
from ucagent.core.workspace.preparation import PreparationOptions, preparation_manifest, preparation_digest
from ucagent.runtime.global_session.events import GlobalInbox, InboxFull, SubmissionConflict
from ucagent.util.persistence import atomic_json
from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV


class GlobalSession:
    """Discover and connect tasks; the Master alone prepares, schedules and owns executions."""

    def __init__(self, workspace, *, settings, catalog, client: TaskClient, cfg=None, host=None, config_file=None):
        """Restore references before reconciliation; corrupt state must never be replaced by empty state."""
        self.cfg, self.settings, self.catalog = cfg, settings, catalog
        self.delivery = None
        self.workspace = Path(workspace).resolve()
        self.root = global_workspace(self.workspace) / ".ucagent"
        self.root.mkdir(parents=True, exist_ok=True)
        self.session_id = "global"
        self.client, self.host, self.config_file = client, host, config_file
        self.events = host.events if host else None
        self.lock = threading.RLock()
        self.launch_lock = threading.Lock()
        self.stop = threading.Event()
        self.thread, self.closed = None, False
        self.connection_state = "connected"
        self.last_synced = None
        self.retry_at = 0.0
        self._calibrate_at = 0.0
        self._retry_tasks = set()
        self.archived_agents = []
        self.current_tasks = set()
        path = self.root / "session.json"
        self._manifest_ready = path.exists()
        if self._manifest_ready:
            state = json.loads(path.read_text())
            if state != {"version": 2, "session_id": self.session_id, "workspace_dir": str(self.workspace)}:
                raise ValueError("Unsupported or mismatched Global session state")
        from ucagent.util.record_store import RecordDatabase
        self.session_db = RecordDatabase(self.root / "session.sqlite3")
        self.references = self.session_db.collection("references", index=lambda row: {
            "status": "settled" if row.get("settled") or row.get("deleted") else "active",
            "owner": row.get("request_id", "")})
        self.controls = self.session_db.collection("controls", index=lambda row: {"status": row["status"]})
        self.notifications = self.session_db.collection("notifications")
        self.requests = self.session_db.collection("requests")
        self.session_meta = self.session_db.collection("metadata")
        self.progress = self.session_meta.setdefault("progress", {"startup_sequence": 0, "change_cursor": 0})
        # Check the current reference shape and task ownership without materializing the journal.
        invalid = self.session_db.connection.execute("""
            SELECT 1 FROM records AS ref
            WHERE ref.collection = 'references' AND (
                json_type(ref.data, '$.request_id') IS NOT 'text'
                OR EXISTS (
                    SELECT 1 FROM json_each(ref.data) AS field
                    WHERE NOT (
                        (field.key IN ('request_id', 'workflow', 'continuation_id')
                            AND field.type = 'text' AND trim(field.value) != '')
                        OR (field.key IN ('settled', 'deleted') AND field.type IN ('true', 'false'))
                    )
                )
                OR (json_extract(ref.data, '$.continuation_id') IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM records AS ctrl WHERE ctrl.collection = 'controls'
                    AND ctrl.key = json_extract(ref.data, '$.continuation_id')
                    AND json_extract(ctrl.data, '$.task_id') = ref.key
                ))
            ) LIMIT 1
        """).fetchone()
        if invalid:
            self.session_db.close()
            raise ValueError("Global session has invalid control references. Restore a verified session "
                             "backup or start with a new session directory.")
        for control in self.controls.select(status="pending"):
            control.update(status="blocked", error_code="CONTROL_INTERRUPTED",
                next_action="Global stopped before this operation finished. Inspect AgentStatus and submit a new explicit instruction.")
        self.startup_sequence = self.progress["startup_sequence"]
        self._task_failed = False
        self.duts = DUTCatalog(self.workspace, self.settings.management.workspace_roots, global_workspace(self.workspace))
        self.inbox = GlobalInbox(host, self.root, delivering=self.delivering,
                                 report_saved=self._report_saved_update) if host else None
        self.views = GlobalViews(self)
        self.task_views = TaskViews(client, session=self)
        self.save()

    @contextmanager
    def delivering(self, item):
        """Bind both local and MCP actions to the single live conversation turn."""
        with self.lock:
            if self.closed or self.delivery is not None:
                raise RuntimeError("Global session is closing or another turn is active")
            self.delivery = {key: item[key] for key in ("id", "request_id", "event_id")}
        try:
            yield
        finally:
            with self.lock:
                self.delivery = None

    def _current_notification(self, event_id):
        """A queued state change can become historical before the model acts on it."""
        from ucagent.runtime.task_contracts import TaskNotFound

        task_id = event_id.partition(":")[0]
        reference = self.references.get(task_id)
        if not reference or reference.get("deleted"):
            return False
        try:
            row = self._session_status(project_task_status(self.client.task(task_id)))
        except TaskNotFound:
            return False
        return (row["orchestrated"] and self._visible(row)
                and event_id == self._notification_key(row, reference))

    def dispatch(self, action, **arguments):
        """Route a tool call through a fixed surface using only session-owned authority."""
        queries = {"list_duts": self.list_duts, "list_agents": self.list_agents,
                   "agent_status": self.agent_status, "agent_history": self.agent_history,
                   "read_agent_artifact": self.read_agent_artifact}
        if action in queries:
            return queries[action](**arguments)
        controls = {"start_workflow": self.start_workflow, "continue_workflow": self.continue_workflow,
                    "resume_workflow": self.resume_workflow,
                    "pause_workflow": self.pause_workflow, "cancel_workflow": self.cancel_workflow,
                    "message_workflow": self.message_workflow}
        if action not in controls:
            raise ValueError("Unknown Global action")
        with self.lock:
            delivery = self.delivery
            current = bool(action == "start_workflow" and delivery and delivery["event_id"]
                           and self._current_notification(delivery["event_id"]))
            denied = policy.turn_authorization(action, delivery, current_notification=current)
            if denied:
                return denied
            if self.closed:
                raise RuntimeError("Global session is closing")
            arguments.update(request_id=delivery["request_id"], control_id=delivery["id"])
            if action == "start_workflow":
                arguments["allow_continue"] = delivery["event_id"] is None
        return controls[action](**arguments)

    def save(self):
        """Store conversation references and delivery positions, never a competing task database."""
        with self.lock:
            self.progress["startup_sequence"] = self.startup_sequence
            self.session_db.flush()
            path = self.root / "session.json"
            if not self._manifest_ready:
                atomic_json(path, {"version": 2, "session_id": self.session_id, "workspace_dir": str(self.workspace)})
                self._manifest_ready = True

    def start(self):
        """Start only notification reconciliation, without any child process or launch queue."""
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name="global-notifications", daemon=True)
            self.thread.start()

    def _loop(self):
        """Retry transport failures without turning unknown task state into a shutdown decision."""
        failures, delay = 0, 1.0
        logger = logging.getLogger(__name__)
        while not self.stop.wait(delay):
            started = time.monotonic()
            try:
                if failures:
                    self.connection_state = "recovering"
                if self.client.refresh_endpoint(reconnect=bool(failures)) or failures:
                    with self.lock:
                        self._calibrate_at = 0.0
                        self.progress["active_after"] = ""
                self.tick()
            except TaskUnavailable as error:
                failures += 1
                self.connection_state = "degraded" if failures < 3 else "disconnected"
                delay = min(30.0, (2 ** min(failures - 1, 5)) * random.uniform(.8, 1.2))
                self.retry_at = time.monotonic() + delay
                if failures == 1 or failures == 3 or failures % 10 == 0:
                    logger.warning("Global Master unavailable failures=%d elapsed_ms=%.1f retry_s=%.1f cause=%s",
                                   failures, (time.monotonic() - started) * 1000, delay, type(error).__name__)
                    if self.host:
                        self.host.events.append(f"Master unavailable ({failures} attempts). Retrying: {error}",
                            view="system", source="global", kind="error", level="WARNING")
                continue
            except Exception as error:
                if self.host:
                    self.host.events.append(str(error), view="system", source="global", kind="error", level="ERROR")
                    self.host.request_shutdown("global_reconciliation_failed", exit_code=1)
                return
            self.connection_state = "connected"
            self.retry_at = 0.0
            self.last_synced = time.monotonic()
            if self.inbox and self.inbox.pending():
                self.host._wake.set()
            if failures and self.host:
                self.host.events.append(f"Master reconnected after {failures} failed attempts.",
                                        view="system", source="global", kind="state")
            failures, delay = 0, 1.0

    def dispatch_inbox(self):
        """Keep automatic work behind initial synchronization, independent of user admission."""
        if not self.closed:
            self.inbox.tick(allow_notifications=self.last_synced is not None and self.connection_state == "connected")

    def submit_input(self, text, *, session_id=None, once=False, submission_id=None):
        """Queue a durable user request in the existing single model-operation owner."""
        if self.inbox is None:
            raise RuntimeError("Global conversation runtime is not attached")
        return self.inbox.submit(text, session_id=session_id, once=once, submission_id=submission_id)

    def cancel_turn(self, operation_id, *, session_id):
        """Interrupt only the Global conversation turn observed by this operator."""
        return self.inbox.cancel_turn(operation_id, session_id=session_id)

    def list_duts(self, query=None):
        """Discover DUT sources independently of the currently associated tasks."""
        self._source_exclusions()
        return self.duts.list(query)

    def _source_exclusions(self):
        """Exclude registered managed outputs from DUT discovery and source fingerprints."""
        self.duts.excluded_paths = workspace_exclusions(self.workspace, self.client.workspaces())

    def visible_task(self, row):
        """Filter a complete Master summary without consulting a closed session database."""
        return bool(row.get("workflow") and self._visible(row))

    def _visible(self, row, *, sub_id=None):
        """Keep model tools within the selected workflow catalog and authorized source roots."""
        if row.get("agent_role") == "single" and Path(row["workspace_dir"]).resolve().parent != self.workspace:
            return False
        # Sub event snapshots carry their parent workflow and source, but cannot be listed as tasks.
        if sub_id:
            if row.get("agent_role") != "sub" or row.get("sub_id") != sub_id:
                return False
        elif row.get("agent_role") not in WORKFLOW_MODES:
            return False
        workflow = row.get("workflow") or self.references.get(row["task_id"], {}).get("workflow")
        if workflow not in self.catalog.entries:
            return False
        source = row.get("source_workspace") or row.get("workspace_dir")
        if not source:
            return False
        source = Path(source).resolve()
        roots = self.duts.roots
        return any(source.is_relative_to(root) for root in roots)

    def _task_file(self, workflow, profile):
        from ucagent.core.configuration.sources import select_task_file
        default = self.cfg.get_value("management.task_config") if self.cfg is not None else None
        return select_task_file(self.settings.launch.target_configs.get(workflow), profile.config,
                                default, self.config_file)

    def start_workflow(self, request, *, request_id="operator", control_id=None, continuation_message=None, applications=None, plugins=(), allow_continue=True, initial_options=None, on_commit=None):
        """Reuse one compatible task by default, continuing exited work through Master relaunch."""
        if self.closed:
            raise RuntimeError("Global session is closing")
        spec = OrchestrationRequest.model_validate(request)
        entry = policy.select_entry(self.catalog, self.settings, spec)
        selection = WorkflowSelection(spec.agent_mode, str(self.root), request_id)
        self._source_exclusions()
        workspaces = self.client.workspaces(workspace_id=spec.workspace_id or "") if spec.workspace_id or spec.task_id else ()
        source = spec.source_workspace
        if source is None:
            existing = [row for row in self.client.tasks(workflow=spec.workflow) if row.get("agent_role") == selection.agent_role and row.get("owner_session_id") == str(self.root) and row.get("workflow") == spec.workflow
                        and (not spec.task_name or row.get("task_name") == spec.task_name)
                        and (not spec.dut_name or row.get("dut_name") == spec.dut_name)
                        and (not spec.task_id or row["task_id"] == spec.task_id)]
            sources = {row.get("source_workspace") for row in existing if row.get("source_workspace")}
            if len(sources) == 1:
                source = next(iter(sources))
            elif spec.workspace_id or spec.task_id:
                ws = next((row for row in workspaces if (spec.workspace_id and row["workspace_id"] == spec.workspace_id)
                           or (spec.task_id and row.get("task_id") == spec.task_id)), None)
                if ws:
                    source = ws["workspace_dir"]
        dut, source = self.duts.resolve(spec.dut_name, source)
        schema = getattr(entry.workflow, "preparation_schema", None) or PreparationOptions
        options = schema.model_validate(spec.preparation).model_dump(exclude_unset=True)
        profile = self.settings.launch.profiles[spec.launch_profile]
        from ucagent.core.task.profiles import initial_profile
        profile = initial_profile(profile, initial_options)
        from ucagent.core.agent.settings import child_launch_config
        parent_cfg = self.cfg
        execution_config = child_launch_config(parent_cfg, spec.agent_mode) if parent_cfg is not None else {"layers": [], "overrides": []}
        config = self._task_file(spec.workflow, profile)
        applications = list(applications) if applications is not None else [spec.workflow]
        identity = {"agent_mode": spec.agent_mode, "applications": applications, "plugin": list(plugins), "workflow": spec.workflow, "source_workspace": str(source), "dut_name": dut,
                    "preparation": options, "config": config, "override": profile.config_overrides(spec.agent_mode),
                    "inputs": {key: ref.model_dump() for key, ref in spec.inputs.items()}}
        identity["config_digest"] = business_configuration_digest(
            config, profile.config_overrides(spec.agent_mode), str(source), entry.workflow.config_file, agent_mode=spec.agent_mode, dut_name=dut,
            template_context_factory=entry.workflow.template_context_factory,
            config_applications=self.catalog.plugins.values(), applications=applications, plugin_selectors=plugins)
        from ucagent.util.log_files import log_source_exclusions
        exclusions = [root for root in self.duts.excluded_paths if not source.is_relative_to(root)]
        exclusions.extend(log_source_exclusions(self.host.log_settings if self.host else {}))
        manifest = preparation_manifest(source, exclusions)
        identity["source_digest"] = preparation_digest(manifest, config=config, source=source)
        business_key = hashlib.sha256(json.dumps({key: value for key, value in identity.items()
                                                if key not in {"config", "override"}}, sort_keys=True).encode()).hexdigest()
        submission_key = hashlib.sha256(f"{self.root}:{request_id}:{business_key}:{spec.independent}:{spec.task_name}".encode()).hexdigest()
        start_key = self._control_key(submission_key, "start", control_id) if control_id else None
        if start_key and start_key in self.controls:
            return {**self.agent_status(self.controls[start_key]["task_id"]), "duplicate": True}
        selector = entry.owner.selector
        if Path(selector).exists():
            selector = str(Path(selector).resolve())
        payload = {**identity, **selection.task_fields(), "business_key": business_key, "submission_key": submission_key,
                   "submission_source": "global", "instruction": spec.instruction,
                   "application_sources": [selector if value == spec.workflow else self.catalog.plugins[value.split(":")[0]].selector for value in applications],
                   "output_logs": dict(self.host.log_settings) if self.host else {},
                   "source_manifest": manifest,
                   "env": {CONFIG_APPLICATION_SOURCES_ENV: json.dumps({
                       name: item.source if item.python_import_root is not None else item.selector
                       for name, item in self.catalog.plugins.items() if item.plugin.kind == "application"
                   })},
                   "execution_config": execution_config,
                   "profile": profile.model_dump(exclude_unset=True), "launch_profile": spec.launch_profile,
                   "resources": profile.resources, "preparation_timeout": profile.preparation_timeout,
                   "execution_policy": self.settings.execution_policy()}
        if spec.task_name is not None:
            payload["task_name"] = spec.task_name
        tasks = [] if spec.independent else (
            [self.client.task(spec.task_id)] if spec.task_id else
            self.client.tasks(source=str(source), dut=dut))
        task, ambiguity = policy.select_task(spec, tasks, selection.agent_role, str(self.root), business_key)
        if ambiguity:
            return ambiguity
        if task:
            task = self.client.task(task["task_id"])
            decision = policy.reuse_action(task, allow_continue)
            if decision != "continue":
                if decision == "reuse":
                    return self._session_status(project_task_status(task))
                return {**self._session_status(project_task_status(task)), "accepted": False, "error_code": "USER_INSTRUCTION_REQUIRED",
                        "next_action": "Report the existing task state. A new explicit user instruction is required to continue it."}
            with self.lock:
                if self.closed:
                    raise RuntimeError("Global session is closing")
                if on_commit is not None:
                    on_commit()
                self.references.setdefault(task["task_id"], {"request_id": request_id})["workflow"] = spec.workflow
            return self._continue(task["task_id"],
                spec.instruction if continuation_message is None else continuation_message, request_id=request_id,
                control_id=control_id, intent="reuse")
        with self.lock:
            # Input resolution can outlive shutdown; publish the task and its
            # reference together before close is allowed to drain their owner.
            if self.closed:
                raise RuntimeError("Global session is closing")
            if on_commit is not None:
                on_commit()
            task = self.client.submit(payload)
            self.current_tasks.add(task["task_id"])
            self.references[task["task_id"]] = {"request_id": request_id}
            self.requests[submission_key] = {"task_id": task["task_id"]}
            if start_key:
                self.controls[start_key] = {"control_id": control_id, "task_id": task["task_id"],
                    "request_id": request_id, "status": "succeeded"}
            self.save()
        return self.agent_status(task["task_id"])

    def workflow_submission(self, submission_id):
        """Read the durable operator receipt without executing or inferring a task outcome."""
        with self.lock:
            record = self.controls.get("launch-" + submission_id)
            if record is None:
                return {"status": "unknown"}
            return {key: copy.deepcopy(record[key]) for key in ("status", "receipt") if key in record}

    def submit_workflow(self, request, submission_id):
        """Serialize operator retries without holding the notification lock during preparation."""
        spec = OrchestrationRequest.model_validate(request)
        digest = hashlib.sha256(json.dumps(spec.model_dump(), sort_keys=True).encode()).hexdigest()
        key = "launch-" + submission_id
        with self.launch_lock:
            previous = self.controls.get(key)
            if previous:
                if previous["digest"] != digest:
                    raise SubmissionConflict("Submission ID already used for a different workflow")
                if previous.get("receipt"):
                    return previous["receipt"]
                raise SubmissionConflict("Previous submission has no confirmed receipt. Check task status before resubmitting.")
            policy.select_entry(self.catalog, self.settings, spec)

            def mark_submitted():
                self.controls[key] = {"status": "submitted", "digest": digest}
                self.save()

            row = self.start_workflow(spec, request_id=key, control_id=key, on_commit=mark_submitted)
            receipt = {field: row[field] for field in (
                "task_id", "client_id", "status", "accepted", "error_code", "error", "next_action"
            ) if field in row}
            status = "succeeded" if receipt.get("task_id") and receipt.get("accepted", True) else "blocked"
            with self.lock:
                self.controls[key] = {"status": status, "digest": digest, "receipt": receipt}
                self.save()
            return receipt

    def start_initial_task(self, *, workflow, dut_name, agent_mode="multi", task_name=None, preparation=None, source_workspace=None, instruction=None, applications=None, plugins=(), initial_options=None):
        """Resolve a CLI task with the same default reuse rule as model tool calls."""
        with self.lock:
            self.startup_sequence += 1
            request_id = f"startup-{self.startup_sequence:06d}"
            self.save()
        return self.start_workflow(OrchestrationRequest(workflow=workflow, agent_mode=agent_mode, dut_name=dut_name, task_name=task_name,
            source_workspace=source_workspace,
            preparation=preparation if preparation is not None else {},
            instruction=instruction or f"Verify {dut_name} with {workflow}."), request_id=request_id, control_id=request_id,
            continuation_message=instruction or "", applications=applications, plugins=plugins, initial_options=initial_options)

    def context_tasks(self, request_id=None):
        """Inject a bounded set of request-related/current facts; explicit tools query other history."""
        from ucagent.runtime.agent_view import task_summary
        if request_id is None and (delivery := self.delivery):
            request_id = delivery["request_id"]
        keys = list(self.references.keys_where(owner=request_id, limit=20)) if request_id else []
        keys.extend(key for key in self.references.keys_where(status="active", limit=20) if key not in keys)
        rows, size = [], 0
        from ucagent.runtime.task_contracts import TaskNotFound
        for key in keys[:20]:
            try:
                row = task_summary(self.client.task(key))
            except TaskNotFound:
                continue
            encoded = json.dumps(row, ensure_ascii=False).encode("utf-8")
            if size + len(encoded) > 16000:
                break
            size += len(encoded)
            rows.append(row)
        return {"agents": rows, "next_action": "Use ListAgents or AgentStatus to inspect other tasks or details."}

    def agent_history(self, task_id, kind="executions", after="", limit=20, client_id="", sub_id=""):
        """Read authorized execution/sub history through Master's indexed endpoints."""
        self.agent_status(task_id, live=False)
        return self.client.history(task_id, kind=kind, after=after, limit=limit,
                                   client_id=client_id, sub_id=sub_id)

    def list_agents(self, after="", limit=50, *, before="", query="", filter_by=""):
        """Return one authorized task-summary page with an explicit continuation cursor."""
        filters = {"search": query, "filter_by": filter_by} if query or filter_by else {}
        page = self.client.task_page(after=after, before=before, limit=limit, **filters)
        return {"session_id": self.session_id, "session_dir": str(self.root),
                "agents": [self._session_status(row) for row in page["tasks"] if self._visible(row)],
                "cursor": page["cursor"], "has_more": page["has_more"], "watermark": page["watermark"],
                "first": page.get("first", ""), "has_previous": page.get("has_previous", False)}

    def _session_status(self, row):
        """Attach session metadata once to an already projected task or summary."""
        row = dict(row)
        row["orchestrated"] = row.get("owner_session_id") == str(self.root)
        row["workflow"] = row.get("workflow") or self.references.get(row["task_id"], {}).get("workflow")
        continuation = self.controls.get(self.references.get(row["task_id"], {}).get("continuation_id"))
        if continuation:
            row["continuation"] = {key: continuation[key] for key in ("control_id", "status", "action", "next_action")}
            row["action"] = continuation["action"]
            row["next_action"] = continuation["next_action"]
        row["workflow_actions"] = policy.workflow_actions(row)
        return row

    def agent_status(self, task_id, *, live=True, view=None):
        """Optionally include a bounded tail from the same stream as Web and TUI."""
        row = self.client.status(task_id) if live else project_task_status(self.client.task(task_id))
        self.require_visible(row)
        row = self._session_status(row)
        if view is not None:
            from ucagent.runtime.views.contracts import Stream
            stream = Stream(task_id, row["client_id"])
            snapshot = self.task_views.initial_snapshot(task_id, seed=row)
            page = self.task_views.events(stream, snapshot, view=view, after=None, generation=None)
            row["recent_output"] = {"view": view, "available": page.get("available", True),
                "text": "".join(event["text"] for event in page["data"])[-8192:]}
        return row

    def require_visible(self, row, *, sub_id=None):
        """Check a Master record against this session's workflow and source scope."""
        if not self._visible(row, sub_id=sub_id):
            raise ValueError("Task is outside this Global workflow/source scope")

    def agent_changes(self, after, visible_ids):
        """Filter every change independently of the caller's current page membership."""
        page = self.client.changes(after)
        updated, removed = {}, set()
        reload_page = False
        for change in page["changes"]:
            key = change["task_id"]
            if change["deleted"] or not self._visible(change["task"]):
                if key in visible_ids:
                    removed.add(key)
                    reload_page = True
            elif key in visible_ids:
                updated[key] = self._session_status(change["task"])
            else:
                reload_page = True
        return {"updated": list(updated.values()), "removed": sorted(removed), "reload_page": reload_page,
                "cursor": page["cursor"], "has_more": page["has_more"]}

    def _control_key(self, task_id, action, control_id):
        """Scope a durable user action to its task and verb; retries retain the same key."""
        return hashlib.sha256(f"{task_id}:{action}:{control_id}".encode()).hexdigest()

    def _continuation_result(self, row, control, *, duplicate=False):
        """Return this operation's state alongside current task facts without changing its owner."""
        return {**row, "accepted": control["status"] not in {"blocked", "cancelled"},
                "duplicate": duplicate,
                "continuation": {key: control[key] for key in ("control_id", "status", "action", "next_action")},
                "action": control["action"], "next_action": control["next_action"],
                **({"error_code": control["error_code"]} if control.get("error_code") else {})}

    def _control_single(self, row, action, message, request_id, key, control_id):
        """Handle explicit operator commands on a separately managed Single without adopting it."""
        task_id, client = row["task_id"], row["client_id"]
        previous = self.controls.get(key)
        if previous:
            if previous["request_id"] != request_id or previous["message"] != message:
                raise ValueError("This control was already submitted with different arguments")
            return {**row, "duplicate": True, "accepted": previous["status"] == "succeeded",
                    "control": dict(previous)}
        control = self.controls.setdefault(key, {"task_id": task_id, "client_id": client,
            "request_id": request_id, "control_id": control_id, "message": message,
            "action": action, "status": "pending"})
        self.save()
        try:
            if action == "cancel":
                row = project_task_status(self.client.stop_task(task_id, expected_client_id=client))
            elif action == "pause":
                if row["process_status"] != "running":
                    raise ValueError("Only a running Single can be paused")
                state = self.client.pause_task(task_id, expected_client_id=client)
                row = project_task_status(row, state)
            elif action == "continue" and row["process_status"] in {"stopped", "failed"}:
                row = project_task_status(self.client.relaunch({"task_id": task_id,
                    "expected_client_id": client, "submission_key": key, "loop": True, "loop_msg": message}))
            elif row["process_status"] != "running" or row.get("connection_error"):
                raise ValueError("The Single controller is unavailable. Inspect its status before continuing.")
            elif action == "message" or row.get("execution") == "running":
                if message:
                    self.client.single_command(task_id, client, "workflow_message", message)
            elif row.get("execution") in {"paused", "idle", "failed"}:
                self.client.single_command(task_id, client, "loop", message)
            else:
                raise ValueError("Inspect the current Single state and resolve pending reviews before resuming.")
            control.update(status="succeeded")
        except (ValueError, RuntimeError) as error:
            control.update(status="blocked", error=str(error)[:2000])
            raise
        finally:
            self.save()
        return {**row, "accepted": True, "duplicate": False, "control": dict(control)}

    def continue_workflow(self, task_id, message="", *, request_id="operator", control_id=None, expected_client_id=None):
        """Continue a live Super without ever replacing a process."""
        return self._continue(task_id, message, request_id=request_id, control_id=control_id,
                              expected_client_id=expected_client_id, intent="continue")

    def resume_workflow(self, task_id, message="", *, request_id="operator", control_id=None,
                        expected_client_id=None, options=None, **changes):
        """Request a new execution with only explicit, user-authorized settings."""
        from ucagent.runtime.task_contracts import validate_resume_options
        if options is not None and not isinstance(options, dict):
            raise ValueError(f"{RESUME_FAILURE}Expected a mapping of options")
        options = {**(options or {}), **changes}
        if message != "":
            if "instruction" in options:
                raise ValueError(f"{RESUME_FAILURE}Supply guidance once")
            options["instruction"] = message
        try:
            validate_resume_options(options)
        except ValueError as error:
            raise ValueError(f"{RESUME_FAILURE}{error}") from error
        message = options.pop("instruction", "")
        if "config" in options:
            options["config"] = str((self.workspace / Path(options["config"]).expanduser()).resolve())
        return self._continue(task_id, message, request_id=request_id, control_id=control_id,
                              expected_client_id=expected_client_id, intent="resume", options=options)

    def _continue(self, task_id, message, *, request_id, control_id, intent, expected_client_id=None, options=None):
        """Fence one live command, explicit restart or compatible StartWorkflowTask reuse."""
        control_id = control_id or uuid4().hex
        key = self._control_key(task_id, intent, control_id)
        # Keep unvalidated option values out of the conversation journal. Only the
        # initial transaction can submit them. Follow-up ticks observe its receipt.
        fingerprint = hashlib.sha256(json.dumps(options, sort_keys=True).encode()).hexdigest() if options else None
        with self.lock:
            if self.closed:
                raise RuntimeError("Global session is closing")
            row = self.agent_status(task_id)
            if expected_client_id is not None and expected_client_id != row["client_id"]:
                raise ValueError("Execution changed. Reopen the task.")
            policy.authorize_control(row, request_id)
            if intent == "resume" and row["agent_role"] != "super":
                raise ValueError(f"{RESUME_FAILURE}Select a Super task.")
            if row.get("agent_role") == "single" and not row["orchestrated"]:
                return self._control_single(row, "continue", message, request_id, key, control_id)
            previous = self.controls.get(key)
            if previous:
                if (message != previous["message"] or request_id != previous["request_id"]
                        or previous.get("options_digest") != fingerprint):
                    return {**row, "accepted": False, "error_code": "CONTROL_CONFLICT",
                            "error": "This control identity already belongs to a different instruction.",
                            "next_action": "Submit a new user instruction; do not change a submitted control operation."}
                return self._continuation_result(row, previous, duplicate=True)
            exited = row["process_status"] in {"stopped", "failed"}
            if intent == "resume" and not exited:
                return {**row, "accepted": False, "duplicate": False, "error_code": "RESUME_FAILED",
                        "error": f"{RESUME_FAILURE}Super process has not exited.",
                        "next_action": "Use Continue for a live process or wait for the process to exit."}
            if intent == "continue" and row["agent_role"] == "super" and exited:
                raise ValueError("Super has exited. Use /resume TASK_ID or ResumeWorkflowTask.")
            reference = self.references.setdefault(task_id, {"workflow": row["workflow"]})
            continuation = self.controls.get(reference.get("continuation_id"))
            control = {"control_id": control_id, "task_id": task_id,
                "request_id": request_id, "client_id": row["client_id"], "message": message,
                "issue_id": (row.get("recovery", {}).get("issue") or {}).get("id"),
                "intent": intent, "options_digest": fingerprint,
                "relaunched": False, "auto_loop": True, "status": "pending", "action": "continuing",
                "next_action": "Continuation is pending. Status will arrive automatically; do not resubmit or poll."}
            if continuation and continuation["status"] == "pending":
                control.update(status="blocked", error_code="CONTINUATION_PENDING",
                    next_action="Another continuation is pending. Wait for its status; use MessageWorkflowTask for additional guidance.")
                self.controls[key] = control
                self.save()
                return self._continuation_result(row, control)
            self.controls[key] = control
            reference.update(settled=False, request_id=request_id, continuation_id=key)
            self.current_tasks.add(task_id)
            self.save()
            row = self._advance_continuation(task_id, row, options=options)
            return self._continuation_result(row, self.controls[key])

    def _advance_continuation(self, task_id, row, *, options=None):
        """Advance the authorized continuation once; never recover a later interruption."""
        if self.closed:
            return self._session_status(row)
        continuation = self.controls[self.references[task_id]["continuation_id"]]
        previous = dict(continuation)
        sending = False
        try:
            if row["client_id"] != continuation["client_id"]:
                continuation["error_code"] = "STALE_EXECUTION"
                raise ValueError("Task execution changed. Inspect AgentStatus before continuing again.")
            if (row.get("task_outcome") == "succeeded" and row.get("evidence_status") == "accepted"
                    and (continuation["intent"] != "resume" or continuation["relaunched"])):
                continuation.update(status="succeeded", action="reused_result", next_action="Use the accepted result; this task is complete.")
            elif row["process_status"] in {"stopped", "failed"}:
                if continuation["relaunched"] or continuation.get("operation_id"):
                    raise ValueError("Task stopped before continuation finished. Inspect AgentStatus for the failure and next action.")
                if row["agent_role"] == "super" and continuation["intent"] == "continue":
                    raise ValueError("Super exited before Continue. Use ResumeWorkflowTask.")
                preparation = next((ws.get("workflow_preparation", {}) for ws in self.client.workspaces(workspace_id=row["workspace_id"])
                                    if ws.get("workspace_id") == row["workspace_id"]), {})
                key = hashlib.sha256(f"{self.root}:{continuation['intent']}:{task_id}:{row['client_id']}:{continuation['control_id']}".encode()).hexdigest()
                payload = {"task_id": task_id, "expected_client_id": row["client_id"], "submission_key": key,
                           "request_id": continuation["request_id"], "owner_session_id": str(self.root),
                           "retry_preparation": bool(preparation and preparation.get("status") != "ready")}
                if row["agent_role"] == "super":
                    if payload["retry_preparation"] and options:
                        raise ValueError(f"{RESUME_FAILURE}Retry preparation before changing launch options.")
                    payload.update(options or {})
                    if continuation["message"] and not payload["retry_preparation"]:
                        payload["instruction"] = continuation["message"]
                else:
                    from ucagent.core.agent.settings import child_launch_config
                    execution_config = (child_launch_config(self.cfg, "single")
                                        if self.cfg is not None else {"layers": [], "overrides": []})
                    execution_config["overrides"].append({"single.execution.loop": False})
                    # Preserve the task's pinned profile, resources and config from its saved
                    # launch record (including initial_options such as --no-skills/--output).
                    payload.update(execution_config=execution_config,
                                   execution_policy=self.settings.execution_policy())
                sending = True
                task = self.client.relaunch(payload)
                sending = False
                continuation.update(client_id=task["client_id"], relaunched=True, action="starting")
                row = self._session_status(project_task_status(task))
                if row["agent_role"] == "super" and not payload["retry_preparation"]:
                    if type(task.get("resume_loop")) is not bool:
                        raise ValueError("Missing Super loop setting in the execution receipt. Inspect AgentStatus.")
                    continuation["auto_loop"] = task["resume_loop"]
                if "force_stage_index" in payload:
                    continuation["issue_id"] = None
            elif row["process_status"] == "running" and row.get("cmd_api", {}).get("status") == "running":
                if row.get("connection_error") or row.get("instance") in {"starting", "closing"} or row.get("execution") == "pausing":
                    return self._session_status(row)
                operation_id = continuation.get("operation_id")
                result = None
                if operation_id:
                    try:
                        operation = self.client.operation(task_id, operation_id)
                    except TaskUnavailable:
                        # The accepted operation belongs to this child. Keep its ID pending
                        # without delaying reconciliation for healthy siblings.
                        return self._session_status(row)
                    if operation["state"] in {"failed", "cancelled"}:
                        raise ValueError(f"Continuation command {operation['state']}: {operation.get('error')}")
                    if operation["state"] == "succeeded":
                        result = operation.get("result")
                    elif continuation.get("loop") and operation["state"] == "running" and row.get("execution") == "running":
                        # A workflow loop remains active for the task's lifetime; startup is enough.
                        result = {"accepted": True}
                    else:
                        return self._session_status(row)
                else:
                    issue = row.get("recovery", {}).get("issue") or {}
                    sending = True
                    message = continuation["message"]
                    if not continuation["auto_loop"]:
                        continuation["action"] = "started"
                        result = self.client.guide(task_id, message, expected_client_id=row["client_id"]) if message.strip() else {"accepted": True}
                    elif issue:
                        if row.get("agent_role") == "single":
                            raise ValueError("Resolve the pending Single review in the task before continuing.")
                        if continuation["issue_id"] and issue["id"] != continuation["issue_id"]:
                            raise ValueError("The interruption changed. Inspect AgentStatus and address the new issue.")
                        continuation["issue_id"] = issue["id"]
                        continuation["action"] = "resuming"
                        result = self.client.recover(task_id, {"issue_id": issue["id"],
                            "action": "reply" if message.strip() else "resume", "message": message},
                            expected_client_id=row["client_id"])
                    elif row.get("execution") in {"idle", "paused", "failed"}:
                        continuation.update(action="resuming", loop=True)
                        result = self.client.resume(task_id, message, expected_client_id=row["client_id"])
                    elif row.get("execution") == "running":
                        continuation["action"] = "already_running"
                        result = self.client.guide(task_id, message, expected_client_id=row["client_id"]) if message.strip() else {"accepted": True}
                    elif row.get("execution") == "completed":
                        continuation.update(status="succeeded", action="awaiting_result",
                            next_action="Execution finished; wait for the accepted result notification.")
                        return self._session_status(row)
                    else:
                        return self._session_status(row)
                    if isinstance(result, dict) and result.get("operation_id"):
                        continuation["operation_id"] = result["operation_id"]
                        return self._session_status(row)
                if isinstance(result, dict) and (result.get("accepted") is False or result.get("status") == "error"):
                    raise ValueError(str(result.get("error") or result.get("message") or result))
                if continuation["action"] == "resuming":
                    continuation["action"] = "resumed"
                continuation.update(status="succeeded", next_action="Continuation applied. Report the current task state; further status arrives automatically.")
                sending = False
                row = self.agent_status(task_id)
        except TaskUnavailable:
            if sending or (options and not continuation["relaunched"]):
                # The remote side may have accepted the command. Never submit it twice or
                # retry an explicit resume with missing, intentionally unpersisted options.
                continuation.update(status="blocked", error_code="CONTROL_UNCONFIRMED",
                    next_action="Inspect AgentStatus before giving a new instruction. Do not replay this command.")
            else:
                raise
        except (ValueError, RuntimeError) as error:
            continuation.update(status="blocked", next_action=str(error)[:2000])
            if continuation["intent"] == "resume" and not continuation["relaunched"]:
                continuation.setdefault("error_code", "RESUME_FAILED")
                if RESUME_FAILURE not in continuation["next_action"]:
                    continuation["next_action"] = RESUME_FAILURE + continuation["next_action"]
            continuation.setdefault("error_code", "CONTINUATION_BLOCKED")
        finally:
            if continuation != previous:
                self.save()
        return self._session_status(row)

    def pause_workflow(self, task_id, *, request_id="operator", control_id=None, expected_client_id=None):
        """Pause one live execution and withdraw pending continuation without shutting it down."""
        return self._interrupt_super(task_id, "pause", request_id=request_id, control_id=control_id,
                                     expected_client_id=expected_client_id)

    def cancel_workflow(self, task_id, *, request_id="operator", control_id=None, expected_client_id=None):
        """End one execution and withdraw pending continuation while preserving completed controls."""
        return self._interrupt_super(task_id, "cancel", request_id=request_id, control_id=control_id,
                                     expected_client_id=expected_client_id)

    def _interrupt_super(self, task_id, action, *, request_id, control_id, expected_client_id):
        """Serialize explicit interruption, persist replay results and fence the target execution."""
        control_id = control_id or uuid4().hex
        key = self._control_key(task_id, action, control_id)
        with self.lock:
            if self.closed:
                raise RuntimeError("Global session is closing")
            row = self.agent_status(task_id)
            if expected_client_id is not None and expected_client_id != row["client_id"]:
                raise ValueError("Execution changed. Reopen the task.")
            policy.authorize_control(row, request_id)
            if row.get("agent_role") == "single" and not row["orchestrated"]:
                return self._control_single(row, action, "", request_id, key, control_id)
            previous = self.controls.get(key)
            if previous:
                if previous["request_id"] != request_id:
                    return {**row, "accepted": False, "error_code": "CONTROL_CONFLICT",
                            "next_action": "Submit a new instruction; do not change a submitted control operation."}
                return {**row, "accepted": previous["status"] == "succeeded", "duplicate": True,
                        "control": dict(previous)}
            reference = self.references.setdefault(task_id, {"workflow": row["workflow"]})
            reference.update(request_id=request_id, settled=False)
            continuation = self.controls.get(reference.get("continuation_id"))
            if continuation and continuation["status"] == "pending":
                continuation.update(status="cancelled", action="cancelled", error_code="CONTINUATION_CANCELLED",
                    next_action="This continuation was cancelled. Submit a new explicit continue instruction when ready.")
            control = self.controls.setdefault(key, {"control_id": control_id, "task_id": task_id,
                "request_id": request_id, "client_id": row["client_id"], "status": "pending", "action": action})
            # Persist withdrawal before calling Master: uncertain stop responses must not restart work.
            self.save()
            try:
                if action == "pause":
                    if (row["process_status"] != "running" or row.get("cmd_api", {}).get("status") != "running"
                            or row.get("connection_error") or row.get("instance") in {"closing", "closed", "failed"}):
                        raise ValueError("Pause requires an available workflow process. Inspect AgentStatus; wait for startup or use ResumeWorkflowTask after Super exits.")
                    state = self.client.pause_task(task_id, expected_client_id=row["client_id"])
                    row = self._session_status(project_task_status(row, state))
                else:
                    row = self._session_status(project_task_status(self.client.stop_task(task_id, expected_client_id=row["client_id"])))
                control.update(status="succeeded")
            except (ValueError, RuntimeError) as error:
                control.update(status="blocked", error=str(error)[:2000],
                    next_action="Inspect AgentStatus, then submit a new explicit instruction if needed.")
                raise
            finally:
                self.save()
            return {**row, "accepted": True, "duplicate": False, "control": dict(control)}

    def message_workflow(self, task_id, message, *, request_id="operator", control_id=None):
        """Queue guidance at the Super planning boundary without implicit resume."""
        with self.lock:
            row = self.agent_status(task_id)
            policy.authorize_control(row, request_id)
            if row.get("agent_role") == "single" and not row["orchestrated"]:
                control_id = control_id or uuid4().hex
                key = self._control_key(task_id, "message", control_id)
                return self._control_single(row, "message", message, request_id, key, control_id)
            return self.client.guide(task_id, message, expected_client_id=row["client_id"])

    def read_agent_artifact(self, task_id, client_id, path, max_bytes=65536):
        """Read immutable accepted history through the same Master evidence verifier."""
        self.agent_status(task_id, live=False)
        return self.client.artifact(task_id, client_id, path, max_bytes)

    @staticmethod
    def _notification_key(row, reference):
        """Identify one observed task transition independently of its delivery time."""
        issue = row.get("recovery", {}).get("issue") or {}
        continuation = row.get("continuation", {})
        advisories = ",".join(entry["id"] for entry in row.get("stage_issues", []))
        pause = ""
        if row.get("status") in {"paused", "pausing"}:
            pause = f":{row.get('pause_operation_id')}:{row.get('stop_reason')}"
        return (f"{row['task_id']}:{row['client_id']}:{row.get('status')}:{row.get('evidence_status')}:"
                f"{issue.get('id')}:{advisories}:{reference['request_id']}:"
                f"{continuation.get('control_id')}:{continuation.get('status')}{pause}")

    def _notification_rows(self, keys):
        """Bound HTTP fan-out even during a full reconciliation or a backlog of changes."""
        rows = {}
        keys = sorted(keys)
        for offset in range(0, len(keys), 100):
            batch = self.client.status_batch(keys[offset:offset + 100])
            rows.update((key, self._session_status(project_task_status(row))) for key, row in batch.items())
        return rows

    @staticmethod
    def _routine_update(fact):
        """Report ordinary stops locally. Keep decisions, failures and downstream results actionable."""
        if fact.get("historical"):
            event = fact["event"]
            if event == "exited" and fact.get("process_status") == "stopped":
                return "stopped"
            if event == "verification" and fact.get("task_outcome") == "cancelled":
                return "cancelled"
            if event in {"requested", "resolved"} and fact.get("kind") == "operator":
                return f"operator pause {event}"
            return None
        issue = (fact.get("recovery") or {}).get("issue")
        continuation = fact.get("continuation") or {}
        if (fact.get("stage_issues") or fact.get("warnings") or (issue and issue.get("kind") != "operator")
                or continuation.get("status") in {"pending", "blocked"}):
            return None
        if fact.get("process_status") == "stopping" and not fact.get("error"):
            return "stopping"
        if (fact.get("process_status") == "stopped" and fact.get("task_outcome") == "cancelled"
                and fact.get("evidence_status") in {"missing", "rejected"}):
            return "cancelled"
        # A new interruption after a successful continuation requires a fresh decision.
        # A Single can also pause on a checker stall without a recovery issue.
        if (fact.get("process_status") == "running" and fact.get("status") in {"pausing", "paused"}
                and continuation.get("status") != "succeeded" and not fact.get("stop_reason")
                and not fact.get("error") and not fact.get("preparation_failure")):
            return fact["status"]
        return None

    def _report_saved_update(self, event_id, text):
        """Use the recorded JSON facts only for previously queued notification envelopes."""
        _, separator, payload = text.partition("\n")
        if not separator:
            return False
        try:
            fact = json.loads(payload)
        except json.JSONDecodeError:
            return False
        if not isinstance(fact, dict) or not fact.get("task_id") or not fact.get("client_id"):
            return False
        prefix = "notice:" if fact.get("historical") else ""
        if not event_id.startswith(f"{prefix}{fact['task_id']}:{fact['client_id']}:"):
            return False
        status = self._routine_update(fact)
        if not status:
            return False
        self.events.append(f"{fact['task_id']} · {fact['client_id']} · {status} (historical update)",
                           view="system", source="global", kind="state")
        return True

    def _receive_notices(self, rows):
        """Reconcile original facts with current decisions before advancing the durable cursor."""
        page = self.client.notices(self.progress.get("notice_cursor", 0), str(self.root))
        rows.update(self._notification_rows({item["task_id"] for item in page["items"]
            if item["task_id"] not in rows and item["task_id"] in self.references
            and item["owner_session_id"] == str(self.root) and self._visible(item)}))
        for item in page["items"]:
            task_id = item["task_id"]
            reference = self.references.get(task_id)
            if (not reference or reference.get("deleted") or item["owner_session_id"] != str(self.root)
                    or not self._visible(item)):
                continue
            if task_id not in rows:
                continue
            current = rows[task_id]
            if not self._visible(current):
                continue
            same = current["client_id"] == item["client_id"]
            issue = (current.get("recovery") or {}).get("issue") or {}
            active = same and current.get("process_status") == "running"
            event, source = item["event"], item["source_id"]
            # Current issues and settled results already carry the complete, actionable projection.
            covered = same and (
                (event == "requested" and active and issue.get("id") == source)
                or (event == "stage_issue" and any(row["id"] == source for row in current.get("stage_issues", [])))
                or (event in {"exited", "verification"} and current.get("process_status") in {"failed", "stopped"}
                    and current.get("evidence_status") in {"accepted", "missing", "rejected"}
                    and (event == "exited" or item["evidence_status"] == current.get("evidence_status"))))
            delivered = self.notifications.get(task_id, {})
            if (covered and delivered.get("key") == self._notification_key(current, reference)
                    and (event in {"exited", "verification"} or not delivered.get("abridged"))):
                continue
            fact = {key: value for key, value in item.items() if key not in {
                "workspace_dir", "source_workspace", "owner_session_id", "request_id", "sequence"}}
            fact.update(current_client_id=current["client_id"], current_status=current["status"],
                        current_issue_id=issue.get("id") if active else None, historical=True)
            key = f"notice:{task_id}:{item['client_id']}:{event}:{source}"
            try:
                self.inbox.submit("Historical workflow update. Report only. Check current status before advising the user. "
                                  "This record never authorizes an action.\n" + json.dumps(fact, ensure_ascii=False),
                                  request_id=item["request_id"], event_id=key, report_only=bool(self._routine_update(fact)))
            except InboxFull:
                return False
        self.progress["notice_cursor"] = page["cursor"]
        return not page["has_more"]

    def tick(self):
        """Deliver durable business notifications once per task/client/evidence or issue revision."""
        if self.closed:
            return
        # Exit only after terminal evidence from this notification pass has been delivered.
        page = self.client.changes(self.progress["change_cursor"])
        changed_ids = {entry["task_id"] for entry in page["changes"] if entry["task_id"] in self.references}
        with self.lock:
            calibrate = time.monotonic() >= self._calibrate_at
            active = list(self.references.keys_where(status="active",
                after=self.progress.get("active_after", ""), limit=100)) if calibrate else []
            active_after = active[-1] if len(active) == 100 else ""
            pending = {entry["task_id"] for entry in self.controls.select(status="pending")
                       if self.references.get(entry["task_id"], {}).get("continuation_id")
                       and not self.references[entry["task_id"]].get("deleted")}
            selected = set(active) | changed_ids | pending | self._retry_tasks
            references = [(key, copy.deepcopy(self.references[key])) for key in sorted(selected)
                          if key in self.references]
        rows = self._notification_rows(key for key, _ in references)
        retry_tasks = set()
        reported = {}
        settled = True
        delivery_blocked = False
        changed = False
        for task_id, reference in references:
            row = rows.get(task_id)
            if row is None:
                if reference.get("deleted"):
                    continue
                if self.inbox:
                    try:
                        self.inbox.submit(f"Task {task_id} was removed from Master. Its reference is closed; other tasks continue.",
                                          request_id=reference["request_id"], event_id=f"{task_id}:deleted")
                    except InboxFull:
                        settled = False
                        delivery_blocked = True
                        break
                reference["deleted"] = True
                self.current_tasks.discard(task_id)
                changed = True
                continue
            if not self._visible(row):
                continue
            with self.lock:
                current = self.references.get(task_id, {})
                if self.controls.get(current.get("continuation_id"), {}).get("status") == "pending":
                    row = self._advance_continuation(task_id, self.agent_status(task_id))
                    rows[task_id] = row
                reference.update(copy.deepcopy(current))
            if reference.pop("deleted", False):
                changed = True
            if (row.get("process_status") not in {"stopped", "failed"}
                    or row.get("evidence_status") not in {"accepted", "rejected", "missing"}):
                settled = False
            previous_notice = self.notifications.get(task_id, {}).get("key")
            new_pause = (row.get("execution") in {"pausing", "paused", "waiting_human"}
                         and row.get("process_status") == "running"
                         and self._notification_key(row, reference) != previous_notice)
            if new_pause and row.get("cmd_api", {}).get("status") != "running":
                # A Single with no reason yet may still be waiting on its first CMD heartbeat.
                if row.get("agent_role") == "single" and self._routine_update(row):
                    retry_tasks.add(task_id)
                    continue
            elif new_pause:
                # A continuation can observe live running before Master's next heartbeat.
                # Confirm a newly observed pause before asking the user to intervene.
                row = self.agent_status(task_id)
                rows[task_id] = row
                if row.get("connection_error"):
                    retry_tasks.add(task_id)
                    continue
            issue = row.get("recovery", {}).get("issue") or {}
            continuation = row.get("continuation", {})
            if continuation.get("status") == "pending":
                settled = False
                continue
            # An old continuation receipt cannot make an unverified exit a second result.
            if (continuation.get("status") != "blocked" and row.get("process_status") in {"stopped", "failed"}
                    and row.get("evidence_status") not in {"accepted", "rejected", "missing"}):
                continue
            advisories = [entry["id"] for entry in row.get("stage_issues", [])]
            if row.get("process_status") not in {"stopped", "failed"} and not issue and not advisories and not continuation and row.get("execution") not in {"pausing", "paused", "waiting_human"}:
                continue
            key = self._notification_key(row, reference)
            if row.get("process_status") in {"stopped", "failed"} and row.get("evidence_status") in {"accepted", "rejected", "missing"}:
                reference["settled"] = True
                if task_id in self.current_tasks:
                    self._task_failed |= row.get("task_outcome") in {"failed", "unknown"}
                    self.current_tasks.discard(task_id)
                changed = True
            if self.notifications.get(task_id, {}).get("key") == key:
                continue
            if not reference.get("settled"):
                self.current_tasks.add(task_id)
            abridged = False
            routine = self._routine_update(row)
            if self.inbox and not routine:
                notice = {name: row.get(name) for name in ("task_id", "client_id", "workspace_id", "workflow",
                    "dut_name", "status", "process_status", "execution", "stop_reason", "task_outcome", "evidence_status", "error",
                    "artifacts", "recovery", "stage_issues", "preparation_progress", "preparation_failure", "continuation", "warnings")}
                # Select task facts before encoding; never truncate JSON in the middle of a value.
                text = json.dumps(notice, ensure_ascii=False)
                if len(text) > 24000:
                    abridged = True
                    notice = {name: row.get(name) for name in ("task_id", "client_id", "task_outcome", "evidence_status")}
                    notice["next_action"] = "Read AgentStatus for the current recovery decision and accepted artifacts."
                    text = json.dumps(notice, ensure_ascii=False)
                try:
                    self.inbox.submit("Task state changed. Report the current continuation state, verified results or pending decision. A new interruption needs a new user instruction; do not continue or grant budgets automatically.\n" +
                                      text, request_id=reference["request_id"], event_id=key)
                except InboxFull:
                    reference["settled"] = False
                    settled = False
                    delivery_blocked = True
                    break
            # Keep only the latest delivery marker for this task; archived inbox entries retain deduplication.
            if self.events:
                if routine:
                    reported.setdefault(routine, []).append(task_id)
                self.events.append(f"{task_id} · {row['client_id']} · {row['status']} · {issue.get('kind') or row.get('evidence_status') or 'update'}",
                                   view="system", source="global", kind="state")
            self.notifications[task_id] = {"key": key, "abridged": abridged}
            changed = True
        for status, tasks in reported.items():
            names = ", ".join(tasks[:10])
            more = f" (+{len(tasks) - 10} more)" if len(tasks) > 10 else ""
            self.host.output.write(f"Global · {status} ({len(tasks)}) · {names}{more}\n")
        if changed:
            with self.lock:
                for task_id, reference in references:
                    # A concurrent new request owns its reference; never replace that request.
                    current = self.references.get(task_id)
                    if (current and current.get("request_id") == reference.get("request_id")
                            and current.get("continuation_id") == reference.get("continuation_id")):
                        current.update({key: value for key, value in reference.items() if key != "continuation_id"})
                        if not reference.get("deleted"):
                            current.pop("deleted", None)
                self.save()
        if not delivery_blocked:
            self.progress["change_cursor"] = page["cursor"]
            self._retry_tasks = retry_tasks
            if calibrate:
                self.progress["active_after"] = active_after
                if not active_after:
                    self._calibrate_at = time.monotonic() + 30
        if self.inbox and not delivery_blocked and not self._receive_notices(rows):
            settled = False
        self.session_db.flush()
        if self.inbox:
            # The live host owns dispatch. Synchronous callers drive both phases in one tick.
            if self.thread is None:
                self.inbox.tick()
            if (self.host.exit_on_completion and (self.inbox.items or self.notifications) and not self.inbox.pending()
                    and settled and not page["has_more"] and not next(self.references.keys_where(status="active", limit=1), None)
                    and self.host.operations._model_id is None):
                failed = any(rows.get(task_id, {}).get("task_outcome") in {"failed", "unknown"}
                             for task_id in self.current_tasks)
                self.host.request_shutdown("global_request_finished", exit_code=int(self.inbox.failed() or failed or self._task_failed))

    def has_active(self):
        """Read current task facts rather than infer activity from Global process handles."""
        from ucagent.runtime.task_queue import ACTIVE_TASK_STATUSES, WAITING_TASK_STATUS
        return any(row["task_id"] in self.references for row in self.client.tasks(
            owner=str(self.root), status=sorted(ACTIVE_TASK_STATUSES | {WAITING_TASK_STATUS})))

    def close(self):
        """Drain the notification loop and retain task references for reopening Global."""
        if self.session_db._closed:
            return {"closed": True}
        # Finish any admitted continuation before closing its process owner.
        with self.lock:
            self.closed = True
            self.stop.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(1)
        if self.thread and self.thread.is_alive():
            return {"closed": False}
        # Drain admitted tool calls before the final task query; a finishing turn
        # can publish a task even after admission has been closed.
        if self.delivery is not None:
            return {"closed": False}
        self.save()
        drained = not self.thread or not self.thread.is_alive()
        if drained:
            if self.events and self.events.transcript:
                from ucagent.runtime.executions import archive_agents
                try:
                    self.archived_agents = archive_agents(self)
                except (TaskUnavailable, ValueError, OSError) as error:
                    self.host.record_warning("execution_history", error)
            self.session_db.close()
        return {"closed": drained}
