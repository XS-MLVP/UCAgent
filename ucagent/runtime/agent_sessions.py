"""Persistent Global conversations referencing tasks owned by the shared Master."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import threading
from ucagent.runtime.task_contracts import TaskClient, TaskUnavailable
from ucagent.runtime.agent_view import project_task_status

from ucagent.core.multi_agent.global_agent.session_contracts import SuperRequest
from ucagent.core.multi_agent.global_agent.duts import DUTCatalog
from ucagent.core.multi_agent.global_agent.business import business_configuration_digest
from ucagent.core.workspace.preparation import PreparationOptions, preparation_manifest, preparation_digest
from ucagent.runtime.agent_events import GlobalInbox, InboxFull
from ucagent.util.persistence import atomic_json
from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV


class AgentSessions:
    """Discover and connect tasks; the Master alone prepares, schedules and owns executions."""

    def __init__(self, service, workspace, *, client: TaskClient, host=None, session_dir=None, config_file=None):
        """Restore references before reconciliation; corrupt state must never be replaced by empty state."""
        self.service, self.settings, self.catalog = service, service.settings, service.catalog
        self.workspace = Path(workspace).resolve()
        self.root = Path(session_dir or self.workspace / ".ucagent/master_db/global_sessions/default").resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.session_id = self.root.name
        self.client, self.host, self.config_file = client, host, config_file
        self.events = host.events if host else None
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.thread, self.closed = None, False
        self.owns_master = False
        self.current_tasks = set()
        path = self.root / "session.json"
        state = json.loads(path.read_text()) if path.exists() else {
            "version": 1, "workspace_dir": str(self.workspace), "tasks": {}, "notifications": {}, "requests": {}}
        if state.get("version") not in (1, 2) or state.get("workspace_dir") != str(self.workspace):
            raise ValueError("Unsupported or mismatched Global session state")
        from ucagent.util.record_store import RecordDatabase
        if state.get("version") == 1 and any(state.get(key) for key in ("tasks", "notifications", "requests")):
            raise ValueError("Global session requires offline import: python -m ucagent.runtime.task_store import-session <session_directory>")
        self.session_db = RecordDatabase(self.root / "session.sqlite3")
        self.references = self.session_db.collection("references", index=lambda row: {
            "status": "settled" if row.get("settled") or row.get("deleted") else "active",
            "owner": row.get("request_id", "")})
        self.notifications = self.session_db.collection("notifications")
        self.requests = self.session_db.collection("requests")
        self.session_meta = self.session_db.collection("metadata")
        self.progress = self.session_meta.setdefault("progress", {"startup_sequence": 0, "change_cursor": 0})
        for reference in self.references.select(status="active"):
            continuation = reference.get("continuation", {})
            if continuation.get("status") == "pending":
                continuation.update(status="blocked", next_action="Global stopped before continuation finished. Inspect AgentStatus and request ContinueSuper again.")
        self.startup_sequence = self.progress["startup_sequence"]
        self._task_failed = False
        self._manifest_ready = state.get("version") == 2
        self.duts = DUTCatalog(self.workspace, self.settings.workspace_roots, self.root)
        self.inbox = GlobalInbox(host, self.root) if host else None
        self.save()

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
        """Surface failures instead of replacing unavailable Master facts with empty results."""
        failures = 0
        while not self.stop.wait(1):
            try:
                self.tick()
                failures = 0
            except TaskUnavailable as error:
                failures += 1
                if self.host:
                    self.host.events.append(f"Master unavailable ({failures}/3): {error}", view="system", source="global", kind="error", level="ERROR")
                if failures < 3:
                    continue
                if self.host:
                    self.host.request_shutdown("global_reconciliation_failed", exit_code=1)
                return
            except Exception as error:
                if self.host:
                    self.host.events.append(str(error), view="system", source="global", kind="error", level="ERROR")
                    self.host.request_shutdown("global_reconciliation_failed", exit_code=1)
                return

    def submit_input(self, text):
        """Queue a durable user request in the existing single model-operation owner."""
        if self.inbox is None:
            raise RuntimeError("Global conversation runtime is not attached")
        return self.inbox.submit(text)

    def list_duts(self, query=None):
        """Discover DUT sources independently of the currently associated tasks."""
        self._source_exclusions()
        return self.duts.list(query)

    def _source_exclusions(self):
        """Exclude registered managed outputs from DUT discovery and source fingerprints."""
        output_root = self.root.parent
        excluded = [self.root]
        if output_root != self.workspace:
            excluded.append(output_root)
        for row in self.client.workspaces():
            if not row.get("workspace_dir"):
                continue
            path = Path(row["workspace_dir"]).resolve()
            if any(path.is_relative_to(root) for root in excluded):
                continue
            excluded = [root for root in excluded if not root.is_relative_to(path)]
            excluded.append(path)
        self.duts.excluded_paths = tuple(excluded)

    def _entry(self, spec):
        """Apply the existing workflow/profile and accepted-input declaration policy."""
        entry = self.catalog.entries.get(spec.workflow)
        if entry is None or entry.unavailable:
            raise ValueError("Workflow is unavailable; inspect ListWorkflows")
        if spec.launch_profile not in self.settings.launch_profiles:
            raise ValueError("Unknown launch profile; inspect ListLaunchProfiles")
        if set(spec.inputs) != set(entry.workflow.inputs):
            raise ValueError(f"Workflow requires exactly these inputs: {sorted(entry.workflow.inputs)}")
        return entry

    def _visible(self, row):
        """Keep model tools within the selected workflow catalog and authorized source roots."""
        workflow = row.get("workflow") or self.references.get(row["task_id"], {}).get("workflow")
        if workflow not in self.catalog.entries:
            return False
        source = Path(row.get("source_workspace") or row.get("workspace_dir", "")).resolve()
        roots = self.duts.roots
        return any(source.is_relative_to(root) for root in roots)

    def start_super(self, request, *, request_id="operator", continuation_message=None, applications=None, plugins=()):
        """Reuse one compatible task by default, continuing exited work through Master relaunch."""
        if self.closed:
            raise RuntimeError("Global session is closing")
        spec = SuperRequest.model_validate(request)
        entry = self._entry(spec)
        self._source_exclusions()
        workspaces = self.client.workspaces(workspace_id=spec.workspace_id or "") if spec.workspace_id or spec.task_id else ()
        source = spec.source_workspace
        if source is None:
            existing = [row for row in self.client.tasks(workflow=spec.workflow) if row.get("workflow") == spec.workflow
                        and (not spec.dut_name or row.get("dut_name") == spec.dut_name)
                        and (not spec.task_id or row["task_id"] == spec.task_id)]
            sources = {row.get("source_workspace") for row in existing if row.get("source_workspace")}
            if len(sources) == 1:
                source = next(iter(sources))
            elif spec.workspace_id or spec.task_id:
                ws = next((row for row in workspaces if (spec.workspace_id and row["workspace_id"] == spec.workspace_id)
                           or (spec.task_id and row.get("task_id") == spec.task_id)), None)
                if ws:
                    source = ws.get("picker_workspace") or ws["workspace_dir"]
        dut, source = self.duts.resolve(spec.dut_name, source)
        schema = getattr(entry.workflow, "preparation_schema", None) or PreparationOptions
        options = schema.model_validate(spec.preparation).model_dump(exclude_unset=True)
        profile = self.settings.launch_profiles[spec.launch_profile]
        from ucagent.core.agent.settings import child_launch_config
        parent_cfg = getattr(getattr(self.service, "agent", None), "cfg", None)
        execution_config = child_launch_config(parent_cfg) if parent_cfg is not None else {"layers": [], "overrides": []}
        config = self.settings.target_configs.get(spec.workflow) or profile.config or self.config_file
        if config and not Path(config).is_absolute():
            config = str((self.workspace / config).resolve())
        applications = list(applications) if applications is not None else [spec.workflow]
        identity = {"applications": applications, "plugin": list(plugins), "workflow": spec.workflow, "source_workspace": str(source), "dut_name": dut,
                    "preparation": options, "config": config, "override": profile.config_overrides(),
                    "inputs": {key: ref.model_dump() for key, ref in spec.inputs.items()}}
        identity["config_digest"] = business_configuration_digest(
            config, profile.config_overrides(), str(source), entry.workflow.config_file, dut_name=dut,
            template_context_factory=entry.workflow.template_context_factory,
            config_applications=self.catalog.plugins.values(), applications=applications, plugin_selectors=plugins)
        from ucagent.util.log_files import log_source_exclusions
        exclusions = [root for root in self.duts.excluded_paths if not source.is_relative_to(root)]
        exclusions.extend(log_source_exclusions(self.host.log_settings if self.host else {}))
        manifest = preparation_manifest(source, exclusions)
        identity["source_digest"] = preparation_digest(manifest, config=config, source=source)
        business_key = hashlib.sha256(json.dumps({key: value for key, value in identity.items()
                                                if key not in {"config", "override"}}, sort_keys=True).encode()).hexdigest()
        submission_key = hashlib.sha256(f"{self.root}:{request_id}:{business_key}:{spec.independent}".encode()).hexdigest()
        selector = entry.owner.selector
        if Path(selector).exists():
            selector = str(Path(selector).resolve())
        payload = {**identity, "business_key": business_key, "submission_key": submission_key,
                   "instruction": spec.instruction, "role": "super",
                   "application_sources": [selector if value == spec.workflow else self.catalog.plugins[value.split(":")[0]].selector for value in applications],
                   "output_logs": dict(self.host.log_settings) if self.host else {},
                   "base_root": str(self.root.parent), "source_manifest": manifest,
                   "env": {CONFIG_APPLICATION_SOURCES_ENV: json.dumps({
                       name: item.source if item.python_import_root is not None else item.selector
                       for name, item in self.catalog.plugins.items() if item.plugin.kind == "application"
                   })},
                   "execution_config": execution_config,
                   "profile": profile.model_dump(exclude_unset=True), "launch_profile": spec.launch_profile, "owner_session_id": str(self.root), "request_id": request_id,
                   "resources": profile.resources, "preparation_timeout": profile.preparation_timeout,
                   "execution_policy": {"max_parallel_supers": self.settings.max_parallel_supers,
                                        "max_runs_per_request": self.settings.max_runs_per_request,
                                        "resources": self.settings.resources}}
        workspaces = [] if spec.independent else list(self.client.workspaces(str(source), workspace_id=spec.workspace_id or ""))
        by_workspace = {row.get("workspace_id"): row for row in workspaces}
        tasks = [] if spec.independent else ([self.client.task(spec.task_id)] if spec.task_id else
                  list(self.client.tasks(source=str(source), dut=dut)))
        candidates = []
        for row in tasks:
            ws = by_workspace.get(row.get("workspace_id"), {})
            info = ws.get("ucagent_info", {})
            same_workspace = str(source) == str(Path(ws.get("picker_workspace") or row.get("workspace_dir", "")).resolve())
            compatible = (row.get("business_key") == business_key or
                          (not row.get("business_key") and same_workspace
                           and (not (row.get("workflow") or info.get("workflow_ref"))
                                or (row.get("workflow") or info.get("workflow_ref")) == spec.workflow)
                           and (row.get("dut_name") or info.get("dut_name")) == dut))
            selected = (not spec.task_id or row["task_id"] == spec.task_id) and (
                        not spec.workspace_id or row.get("workspace_id") == spec.workspace_id)
            if compatible and selected:
                candidates.append(row)
        known = {row.get("workspace_id") for row in tasks}
        for ws in workspaces:
            info = ws.get("ucagent_info", {})
            if ws.get("workspace_id") in known or not info.get("exists"):
                continue
            if (spec.task_id and ws["task_id"] != spec.task_id) or (spec.workspace_id and ws["workspace_id"] != spec.workspace_id):
                continue
            if Path(ws.get("picker_workspace") or ws["workspace_dir"]).resolve() != source or info.get("dut_name") != dut:
                continue
            if info.get("workflow_ref") and info["workflow_ref"] != spec.workflow:
                continue
            candidates.append({"task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
                               "workspace_dir": ws["workspace_dir"], "process_status": "stopped", "import_workspace": True})
        if (spec.task_id or spec.workspace_id) and not candidates:
            raise ValueError("Selected task/workspace is missing or incompatible with the source, DUT or workflow")
        if not spec.independent and len(candidates) > 1:
            return {"accepted": False, "candidates": candidates,
                    "next_action": "Select an explicit task_id or workspace_id; several compatible tasks exist."}
        if candidates and not spec.independent:
            task = candidates[0]
            if not task.get("import_workspace"):
                task = self.client.task(task["task_id"])
            if task.get("role") != "super" and task["process_status"] in {"stopped", "failed"}:
                task = self.client.relaunch({**payload,
                    "task_id": task["task_id"], "workspace_id": task["workspace_id"],
                    "expected_client_id": task.get("client_id")})
            with self.lock:
                self.references.setdefault(task["task_id"], {})["workflow"] = spec.workflow
            return self.continue_super(task["task_id"],
                spec.instruction if continuation_message is None else continuation_message, request_id=request_id)
        task = self.client.submit(payload)
        with self.lock:
            self.current_tasks.add(task["task_id"])
            self.references[task["task_id"]] = {"request_id": request_id}
            self.requests[submission_key] = {"task_id": task["task_id"]}
            self.save()
        return self.agent_status(task["task_id"])

    def start_initial_task(self, *, workflow, dut_name, instruction=None, applications=None, plugins=()):
        """Resolve a CLI task with the same default reuse rule as model tool calls."""
        with self.lock:
            self.startup_sequence += 1
            request_id = f"startup-{self.startup_sequence:06d}"
            self.save()
        return self.start_super(SuperRequest(workflow=workflow, dut_name=dut_name,
            instruction=instruction or f"Verify {dut_name} with {workflow}."), request_id=request_id,
            continuation_message=instruction or "", applications=applications, plugins=plugins)

    def context_tasks(self, request_id=None):
        """Inject a bounded set of request-related/current facts; explicit tools query other history."""
        from ucagent.runtime.agent_view import task_summary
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

    def agent_history(self, task_id, kind="executions", after="", limit=20, client_id="", worker_id=""):
        """Read authorized execution/worker history through Master's indexed endpoints."""
        self.agent_status(task_id, live=False)
        return self.client.history(task_id, kind=kind, after=after, limit=limit,
                                   client_id=client_id, worker_id=worker_id)

    def agent_counts(self):
        """Count active tasks within the same workflow and source scope as task browsing."""
        return self.client.counts([str(root) for root in self.duts.roots], list(self.catalog.entries))

    def list_agents(self, after="", limit=50, *, before=""):
        """Return one authorized task-summary page with an explicit continuation cursor."""
        page = self.client.task_page(after=after, before=before, limit=limit)
        return {"session_id": self.session_id, "session_dir": str(self.root),
                "agents": [self._status(row) for row in page["tasks"] if self._visible(row)],
                "cursor": page["cursor"], "has_more": page["has_more"], "watermark": page["watermark"],
                "first": page.get("first", ""), "has_previous": page.get("has_previous", False)}

    def _status(self, row):
        """Apply session workflow metadata to the shared task projection."""
        row = project_task_status(row)
        row["workflow"] = row.get("workflow") or self.references.get(row["task_id"], {}).get("workflow")
        continuation = self.references.get(row["task_id"], {}).get("continuation")
        if continuation:
            row["continuation"] = {key: continuation[key] for key in ("status", "action", "next_action")}
            row["action"] = continuation["action"]
            row["next_action"] = continuation["next_action"]
        return row

    def agent_status(self, task_id, *, live=True):
        """Read saved status for immediate display, or refresh the live execution projection."""
        row = self.client.status(task_id) if live else self.client.task(task_id)
        if not self._visible(row):
            raise ValueError("Task is outside this Global workflow/source scope")
        return self._status(row)

    def continue_super(self, task_id, message="", *, request_id="operator"):
        """Continue one original task, following process startup through to workflow recovery."""
        with self.lock:
            if self.closed:
                raise RuntimeError("Global session is closing")
            row = self.agent_status(task_id)
            reference = self.references.setdefault(task_id, {"workflow": row["workflow"]})
            continuation = reference.get("continuation")
            if continuation and (continuation["status"] == "pending" or
                    (request_id != "operator" and continuation["request_id"] == request_id)):
                if message.strip() and message != continuation["message"]:
                    return {**row, "accepted": False,
                            "error": "This continuation is already submitted.",
                            "next_action": "Use MessageSuper for additional guidance while continuation is pending."}
                return {**row, "accepted": continuation["status"] not in {"blocked", "cancelled"}}
            reference["settled"] = False
            reference["request_id"] = request_id
            reference["continuation"] = {
                "request_id": request_id, "client_id": row["client_id"], "message": message,
                "issue_id": (row.get("recovery", {}).get("issue") or {}).get("id"),
                "relaunched": False, "status": "pending", "action": "continuing",
                "next_action": "Continuation is pending. Status will arrive automatically; do not resubmit or poll."}
            self.current_tasks.add(task_id)
            self.save()
            row = self._advance_continuation(task_id, row)
            return {**row, "accepted": reference["continuation"]["status"] != "blocked"}

    def _advance_continuation(self, task_id, row):
        """Advance the authorized continuation once; never recover a later interruption."""
        if self.closed:
            return self._status(row)
        continuation = self.references[task_id]["continuation"]
        previous = dict(continuation)
        try:
            if row["client_id"] != continuation["client_id"]:
                raise ValueError("Task execution changed. Inspect AgentStatus before continuing again.")
            if row.get("task_outcome") == "succeeded" and row.get("evidence_status") == "accepted":
                continuation.update(status="succeeded", action="reused_result", next_action="Use the accepted result; this task is complete.")
            elif row["process_status"] in {"stopped", "failed"}:
                if continuation["relaunched"] or continuation.get("operation_id"):
                    raise ValueError("Task stopped before continuation finished. Inspect AgentStatus for the failure and next action.")
                profile = self.settings.launch_profiles[row.get("launch_profile", "standard")]
                config = self.settings.target_configs.get(row["workflow"]) or profile.config or self.config_file
                preparation = next((ws.get("workflow_preparation", {}) for ws in self.client.workspaces(workspace_id=row["workspace_id"])
                                    if ws.get("workspace_id") == row["workspace_id"]), {})
                key = hashlib.sha256(f"{self.root}:continue:{task_id}:{row['client_id']}:{continuation['request_id']}".encode()).hexdigest()
                from ucagent.core.agent.settings import child_launch_config
                parent_cfg = getattr(getattr(self.service, "agent", None), "cfg", None)
                task = self.client.relaunch({"task_id": task_id,
                    "execution_config": child_launch_config(parent_cfg) if parent_cfg is not None else {"layers": [], "overrides": []}, "expected_client_id": row["client_id"],
                    "submission_key": key, "request_id": continuation["request_id"],
                    "retry_preparation": bool(preparation and preparation.get("status") != "ready"),
                    "owner_session_id": str(self.root), "resources": profile.resources,
                    "execution_policy": {"max_parallel_supers": self.settings.max_parallel_supers,
                                         "max_runs_per_request": self.settings.max_runs_per_request,
                                         "resources": self.settings.resources},
                    "config": str((self.workspace / config).resolve()) if config else None,
                    "profile": profile.model_dump(exclude_unset=True)})
                continuation.update(client_id=task["client_id"], relaunched=True, action="starting")
                row = self._status(task)
            elif row["process_status"] == "running" and row.get("cmd_api", {}).get("status") == "running":
                if row.get("connection_error") or row.get("instance") in {"starting", "closing"}:
                    return self._status(row)
                operation_id = continuation.get("operation_id")
                result = None
                if operation_id:
                    operation = self.client.operation(task_id, operation_id)
                    if operation["state"] in {"failed", "cancelled"}:
                        raise ValueError(f"Continuation command {operation['state']}: {operation.get('error')}")
                    if operation["state"] == "succeeded":
                        result = operation.get("result")
                    elif continuation.get("loop") and operation["state"] == "running" and row.get("execution") == "running":
                        # A workflow loop remains active for the task's lifetime; startup is enough.
                        result = {"accepted": True}
                    else:
                        return self._status(row)
                else:
                    issue = row.get("recovery", {}).get("issue") or {}
                    message = continuation["message"]
                    if issue:
                        if continuation["issue_id"] and issue["id"] != continuation["issue_id"]:
                            raise ValueError("The interruption changed. Inspect AgentStatus and address the new issue.")
                        continuation["issue_id"] = issue["id"]
                        continuation["action"] = "resuming"
                        result = self.client.recover(task_id, {"issue_id": issue["id"],
                            "action": "reply" if message.strip() else "resume", "message": message})
                    elif row.get("execution") in {"idle", "paused", "failed"}:
                        continuation.update(action="resuming", loop=True)
                        result = self.client.resume(task_id, message)
                    elif row.get("execution") == "running":
                        continuation["action"] = "already_running"
                        result = self.client.guide(task_id, message) if message.strip() else {"accepted": True}
                    elif row.get("execution") == "completed":
                        continuation.update(status="succeeded", action="awaiting_result",
                            next_action="Execution finished; wait for the accepted result notification.")
                        return self._status(row)
                    else:
                        return self._status(row)
                    if isinstance(result, dict) and result.get("operation_id"):
                        continuation["operation_id"] = result["operation_id"]
                        return self._status(row)
                if isinstance(result, dict) and (result.get("accepted") is False or result.get("status") == "error"):
                    raise ValueError(str(result.get("error") or result.get("message") or result))
                if continuation["action"] == "resuming":
                    continuation["action"] = "resumed"
                continuation.update(status="succeeded", next_action="Continuation applied. Report the current task state; further status arrives automatically.")
                row = self.agent_status(task_id)
        except (ValueError, RuntimeError) as error:
            continuation.update(status="blocked", next_action=str(error)[:2000])
        finally:
            if continuation != previous:
                self.save()
        return self._status(row)

    def cancel_super(self, task_id):
        """Stop the task and its workers, withdrawing any pending continuation."""
        with self.lock:
            self.agent_status(task_id)
            continuation = self.references.get(task_id, {}).get("continuation")
            if continuation:
                continuation.update(status="cancelled", action="stopping", next_action="Stop requested; files and history are retained. Use ContinueSuper when ready.")
                self.save()
            return self._status(self.client.stop_task(task_id))

    def message_super(self, task_id, message):
        """Queue guidance at the Super planning boundary without implicit resume."""
        self.agent_status(task_id)
        return self.client.guide(task_id, message)

    def read_agent_artifact(self, task_id, client_id, path, max_bytes=65536):
        """Read immutable accepted history through the same Master evidence verifier."""
        self.agent_status(task_id)
        return self.client.artifact(task_id, client_id, path, max_bytes)

    def tick(self):
        """Deliver durable business notifications once per task/client/evidence or issue revision."""
        if self.closed:
            return
        # Exit only after terminal evidence from this notification pass has been delivered.
        page = self.client.changes(self.progress["change_cursor"])
        changed_ids = {entry["task_id"] for entry in page["changes"] if entry["task_id"] in self.references}
        with self.lock:
            active = list(self.references.keys_where(status="active", after=self.progress.get("active_after", ""), limit=100))
            active_after = active[-1] if len(active) == 100 else ""
            selected = set(active) | changed_ids
            references = [(key, copy.deepcopy(self.references[key])) for key in sorted(selected)]
        rows = {}
        from ucagent.runtime.task_contracts import TaskNotFound
        for task_id, reference in references:
            try:
                rows[task_id] = self._status(self.client.task(task_id))
            except TaskNotFound:
                pass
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
            with self.lock:
                current = self.references.get(task_id, {})
                if current.get("continuation", {}).get("status") == "pending":
                    row = self._advance_continuation(task_id, self.agent_status(task_id))
                    rows[task_id] = row
                reference.update(copy.deepcopy(current))
            if reference.pop("deleted", False):
                changed = True
            if (row.get("process_status") not in {"stopped", "failed"}
                    or row.get("evidence_status") not in {"accepted", "rejected", "missing"}):
                settled = False
            issue = row.get("recovery", {}).get("issue") or {}
            continuation = row.get("continuation", {})
            if continuation.get("status") == "pending":
                settled = False
                continue
            if not continuation and row.get("process_status") in {"stopped", "failed"} and row.get("evidence_status") not in {"accepted", "rejected", "missing"}:
                continue
            advisories = [entry["id"] for entry in row.get("stage_issues", [])]
            if row.get("process_status") not in {"stopped", "failed"} and not issue and not advisories and not continuation:
                continue
            key = f"{task_id}:{row['client_id']}:{row.get('evidence_status')}:{issue.get('id')}:{','.join(advisories)}:{reference['request_id']}:{continuation.get('status')}"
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
            if self.inbox:
                notice = {name: row.get(name) for name in ("task_id", "client_id", "workspace_id", "workflow",
                    "dut_name", "process_status", "execution", "task_outcome", "evidence_status", "error",
                    "artifacts", "recovery", "stage_issues", "preparation_progress", "preparation_failure", "continuation")}
                # Select task facts before encoding; never truncate JSON in the middle of a value.
                text = json.dumps(notice, ensure_ascii=False)
                if len(text) > 24000:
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
            self.notifications[task_id] = {"key": key}
            changed = True
        if changed:
            with self.lock:
                for task_id, reference in references:
                    # A concurrent new request owns its reference; never replace that request.
                    current = self.references.get(task_id)
                    if current and current.get("request_id") == reference.get("request_id"):
                        current.update({key: value for key, value in reference.items() if key != "continuation"})
                        if not reference.get("deleted"):
                            current.pop("deleted", None)
                self.save()
        if not delivery_blocked:
            self.progress["change_cursor"] = page["cursor"]
            self.progress["active_after"] = active_after
        self.session_db.flush()
        if self.inbox:
            self.inbox.tick()
            if (self.host.exit_on_completion and self.inbox.items and not self.inbox.pending()
                    and settled and not page["has_more"] and not next(self.references.keys_where(status="active", limit=1), None)
                    and self.host.operations._model_id is None):
                failed = any(rows.get(task_id, {}).get("task_outcome") in {"failed", "unknown"}
                             for task_id in self.current_tasks)
                self.host.request_shutdown("global_request_finished", exit_code=int(self.inbox.failed() or failed or self._task_failed))

    def has_active(self):
        """Read current task facts rather than infer activity from Global process handles."""
        from ucagent.runtime.task_queue import ACTIVE_TASK_STATUSES, WAITING_TASK_STATUS
        return any(row["task_id"] in self.references
                   for status in (*sorted(ACTIVE_TASK_STATUSES), WAITING_TASK_STATUS)
                   for row in self.client.tasks(owner=str(self.root), status=status))

    def close(self):
        """Drain the notification loop and retain task references for reopening default."""
        if self.session_db._closed:
            return {"closed": True}
        # Finish any admitted continuation before closing its process owner.
        with self.lock:
            self.closed = True
            self.stop.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(1)
        if self.owns_master:
            from ucagent.runtime.task_queue import ACTIVE_TASK_STATUSES, WAITING_TASK_STATUS
            active = False
            for status in (*sorted(ACTIVE_TASK_STATUSES), WAITING_TASK_STATUS):
                for row in self.client.tasks(owner=str(self.root), status=status):
                    active = True
                    self.client.stop_task(row["task_id"])
            if active:
                return {"closed": False}
        self.save()
        drained = not self.thread or not self.thread.is_alive()
        if drained:
            self.session_db.close()
        return {"closed": drained}
