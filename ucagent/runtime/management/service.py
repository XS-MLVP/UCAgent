"""One management root's durable tasks, workflow preparation, queue and evidence."""
from __future__ import annotations

import copy
from contextlib import ExitStack, contextmanager
import logging
import os
import secrets
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Dict, List
import uuid
import weakref

from ucagent.core.agent.settings import plain, validate_scopes
from ucagent.core.task.catalog import CatalogSettings
from ucagent.core.task.contracts import WorkflowRunResult, WorkflowRequest
from ucagent.core.task.launch import normalize_launch_mode
from ucagent.core.task.profiles import ManagementPolicy, WorkflowLaunchProfile
from ucagent.core.workspace.preparation import preparation_digest, preparation_manifest
from ucagent.runtime.executions import saved_snapshot
from ucagent.runtime.management.continuation import TaskContinuation
from ucagent.runtime.management.monitor import ManagementMonitor
from ucagent.runtime.management.resources import close_execution_resources, start_local_process
from ucagent.runtime.management.workspaces import prepared_workspace
from ucagent.runtime.task_contracts import (
    StaleExecution, TaskNotFound, WorkflowSelection, safe_task_name, task_controls, validate_launch_fields,
    validate_relaunch_fields, workflow_mode,
)
from ucagent.runtime.task_queue import ACTIVE_TASK_STATUSES, TaskQueue, WAITING_TASK_STATUS
from ucagent.runtime.task_store import TaskStore
from ucagent.runtime.views.management import ManagementViews
from ucagent.runtime.agent_view import task_summary
from ucagent.runtime.workflow_evidence import WorkflowEvidence
from ucagent.runtime.transcript import record_failure
from ucagent.runtime.workspace_preparation import preparation_options, resolve_task_workflow
from ucagent.util.functions import get_abs_path_cwd_ucagent
from ucagent.util.timing import TimedLock
from ucagent.util.log import warning
from ucagent.util.persistence import DirectoryLease
from ucagent.util.redaction import redact_config
from ucagent.util.workspace_cleanup import removal_guard, task_cleanup_target
from ucagent.util.workspace_identity import (
    is_numbered_task_id, workspace_role,
    allocate_task_id, allocate_task_workspace, read_workspace_identity, source_roots,
    workspace_exclusions,
)


class WorkflowAdmission:
    """Resolve submissions with optional live management state, without acquiring a writer lease."""

    def __init__(self, workspace, cfg, *, launch_roots=()):
        self.workspace = os.path.realpath(workspace)
        self.cfg = cfg
        validate_scopes(cfg)
        self.launch_roots = list(launch_roots)
        self.uploads = {}
        self.store = None
        self._workspaces = {}

    def workflow_source_roots(self):
        """Report and enforce the same source boundary for workflows sharing this Master."""
        return source_roots(self.workspace, [*self.cfg.get_value("management.workspace_roots", []),
                                             *(row["path"] for row in self.launch_roots)])

    def _workflow_source_exclusions(self, req):
        """Exclude owned output trees while allowing explicit continuation from a business workspace."""
        source = Path(req["source_workspace"]).resolve()
        root = Path(self.workspace).resolve()
        candidates = workspace_exclusions(root, self._workspaces.values()) if root.is_dir() else ()
        from ucagent.util.log_files import log_source_exclusions
        return ([path for path in candidates if not source.is_relative_to(path)]
                + log_source_exclusions(req.get("output_logs", {})))

    def validate_workflow(self, req, workflow):
        """Apply the same read-only admission checks to previews and locked submissions."""
        if (req["agent_role"] == "super" or req.get("owner_session_id")) and req["launch_mode"] != "process":
            raise ValueError("Managed workflows currently require the verified local process executor")
        from ucagent.runtime.management.settings import validate_managed_options
        validate_managed_options(req)
        fields = {key: value for key, value in req.items() if key in WorkflowRequest.model_fields}
        fields["agent_mode"] = workflow_mode(req["agent_role"], requested=req.get("agent_mode"))
        spec = WorkflowRequest.model_validate(fields)
        WorkflowSelection(spec.agent_mode, req.get("owner_session_id"), req.get("request_id"))
        if spec.dut_name is None:
            raise ValueError("Managed launch requires a concrete dut_name")
        if workflow.in_place_for:
            raise ValueError("This workflow must be run in an existing compatible task directory")
        preparation_options(workflow, req.get("preparation", {}))
        required_inputs = set(workflow.inputs)
        optional_inputs = set(getattr(workflow, "optional_inputs", {}) or {})
        supplied_inputs = set(spec.inputs)
        if not required_inputs <= supplied_inputs or not supplied_inputs <= (required_inputs | optional_inputs):
            if not optional_inputs:
                raise ValueError(f"Workflow requires exactly these inputs: {sorted(required_inputs)}")
            raise ValueError(
                f"Workflow requires inputs {sorted(required_inputs)} and accepts optional_inputs {sorted(optional_inputs)}"
            )
        for ref in req.get("inputs", {}).values():
            self.artifact(ref["task_id"], ref["client_id"], ref["path"])
        declared_bundles = getattr(workflow, "input_bundles", {}) or {}
        if set(spec.input_bundles) != set(declared_bundles):
            raise ValueError(f"Workflow requires exactly these input_bundles: {sorted(declared_bundles)}")
        for ref in req.get("input_bundles", {}).values():
            self.bundle(ref["task_id"], ref["client_id"], ref.get("prefix", ""),
                        ref.get("include", ()), ref.get("exclude", ()))
        if req["agent_role"] == "super" or req.get("owner_session_id"):
            if not isinstance(req.get("profile"), dict):
                raise ValueError("A managed Super or Global workflow requires a launch profile")
            WorkflowLaunchProfile.model_validate(req["profile"])
        if spec.task_name is not None and self.store is not None and self.store.workspace_name_in_use(spec.task_name):
            raise ValueError(f"Task name already in use: {spec.task_name}. Select the existing task or another name.")
        return spec

    def check_catalog(self, req, *, local_source=False):
        """Only the authenticated local CLI can select an application outside the browser catalog."""
        if local_source and req.get("client_launch") and not req.get("owner_session_id"):
            return
        catalog = CatalogSettings.model_validate(plain(self.cfg.get_value("management.catalog", {})))
        if catalog.allowed_workflows and req["workflow"] not in catalog.allowed_workflows:
            raise ValueError("Workflow is outside management.catalog.allowed_workflows for this Master")

    def apply_policy(self, req):
        """Bound each caller's limits by the operator policy before allocating a task."""
        requested = req.get("execution_policy", {})
        root = ManagementPolicy.from_config(self.cfg).execution_policy()
        if not isinstance(requested, dict) or not isinstance(requested.get("resources", {}), dict):
            raise ValueError("execution_policy and its resources must be mappings")
        policy = {}
        for key in ("max_parallel_supers", "max_runs_per_request"):
            limit = root[key]
            value = requested.get(key, limit)
            if type(value) is not int or type(limit) is not int or min(value, limit) < 1:
                raise ValueError(f"{key} must be a positive integer")
            policy[key] = min(limit, value)
        capacities = root.get("resources", {})
        resources = req.get("resources", [])
        if (not isinstance(resources, list) or not all(isinstance(key, str) and key.strip() for key in resources)
                or len(resources) != len(set(resources))):
            raise ValueError("resources must be a list of distinct resource names")
        policy["resources"] = {}
        for key in resources:
            limit = capacities.get(key)
            if type(limit) is not int or limit < 1:
                raise ValueError(f"Resource {key!r} has no capacity in this management root")
            value = requested.get("resources", {}).get(key, limit)
            if type(value) is not int or value < 1:
                raise ValueError(f"Invalid capacity for resource {key!r}")
            policy["resources"][key] = min(value, limit)
        req["execution_policy"] = policy

    def resolve_submission(self, req, *, local_source=False):
        """Resolve inputs without allocation, preparation, consumption or a budget charge."""
        validate_launch_fields(req)
        self.check_catalog(req, local_source=local_source)
        workflow = resolve_task_workflow(req)
        self.apply_policy(req)
        spec = self.validate_workflow(req, workflow)
        source = (Path(self.workspace) / req["source_workspace"]).resolve(strict=True)
        req["source_workspace"] = str(source)
        configured = self.cfg.get_value("management.workspace_roots", [])
        if req.get("owner_session_id") and configured:
            # A local Global submission still respects the operator's declared DUT boundary.
            allowed = source_roots(self.workspace, configured)
        else:
            allowed = None if local_source else self.workflow_source_roots()
        if not source.is_dir() or (allowed is not None and not any(source.is_relative_to(root) for root in allowed)):
            raise ValueError("Workflow source must be inside the management root or an allowed workspace root")
        upload_root = req.get("upload_root")
        uploads = Path(self.workspace) / ".ucagent/manual_launch_uploads"
        if source.is_relative_to(uploads) or upload_root:
            upload = self.uploads.get(upload_root)
            if not upload or source.parent != uploads or str(source) != upload["path"]:
                raise ValueError("This upload is missing or already claimed. Upload the files again.")
        config = req.get("source_config")
        if config and (config not in (req.get("source_files") or [])
                       or (req.get("source_categories") or {}).get(config) != "config"
                       or str(source / config) != req.get("config")):
            raise ValueError("The configuration must match a selected source file tagged as Config")
        manifest = preparation_manifest(source, self._workflow_source_exclusions(req), selected_paths=req.get("source_files"))
        digest = preparation_digest(manifest, config=req.get("config"), source=source)
        if ((req.get("source_manifest") is not None and req["source_manifest"] != manifest)
                or (req.get("source_digest") is not None and req["source_digest"] != digest)):
            raise ValueError("Source inputs changed before admission; submit the updated inputs again")
        req.update(source_manifest=manifest, source_digest=digest)
        from ucagent.runtime.management.settings import submission_settings
        req["effective_settings"] = submission_settings(self.workspace, self.cfg, req, workflow)
        return workflow, spec, source

    def preview(self, request, *, local_source=False):
        """Expose safe effective choices, never raw overrides, environment or credentials."""
        req = copy.deepcopy(request)
        mode = workflow_mode(req["agent_role"], requested=req.get("agent_mode"))
        self.resolve_submission(req, local_source=local_source)
        effective = req.get("effective_settings", {})
        return {**{key: effective[key] for key in ("backend", "output", "use_skill", "agent_model_enabled") if key in effective},
                "agent_mode": mode, "workflow": req["workflow"], "applications": req["applications"],
                "dut_name": req["dut_name"], "source_workspace": req["source_workspace"],
                "source_count": len(req["source_manifest"]), "source_digest": req["source_digest"],
                "launch_mode": req["launch_mode"],
                "preparation": redact_config(req.get("preparation", {})),
                "resources": req.get("resources", []), "execution_policy": req["execution_policy"]}


class MasterManagement(TaskContinuation, WorkflowAdmission):
    """Sole writer for a management root. Execution and transport are supplied by callers."""

    def __init__(self, workspace, cfg, *, launch_roots=(), process_factory=start_local_process):
        """Take the writer lease before opening the store or recovering interrupted work."""
        if not workspace:
            raise ValueError("A management root is required")
        super().__init__(workspace, cfg, launch_roots=launch_roots)
        TaskStore.validate_workspace(self.workspace)
        self.preparation_jobs = {}
        self.task_runtime = {}
        self._process_factory = process_factory
        self.dispatching = set()
        self.launch_lock = TimedLock("master.launch", reentrant=True)
        # Namespace operations fence upload consumption, submission keys, deletion and idle shutdown.
        # Only the short slot/queue decision needs launch_lock. Never wait for a task while holding it.
        self.admission_lock = TimedLock("master.admission", reentrant=True)
        self._execution_locks = weakref.WeakValueDictionary()
        self._slots = {}
        self._reporters = {}
        self.agents_lock = threading.Lock()
        self.tasks_lock = TimedLock("master.tasks")
        self.workspaces_lock = threading.Lock()
        self._dirty = False
        self._closing = False
        self._publisher = None
        self._queue_scan_after = None
        self._order_revision = 0
        self._lifecycle_lock = threading.Lock()
        self.monitor = ManagementMonitor()
        self.db_dir = get_abs_path_cwd_ucagent(self.workspace, "master_db")
        os.makedirs(self.db_dir, exist_ok=True)
        lease = DirectoryLease(os.path.join(self.db_dir, "writer.lock"))
        self._release = weakref.finalize(self, lease.close)
        try:
            self.store = TaskStore(self.db_dir)
            self.evidence = WorkflowEvidence(self.db_dir)
            self.logs_dir = os.path.join(self.db_dir, "task_logs")
            os.makedirs(self.logs_dir, exist_ok=True)
            self.reconcile()
        except BaseException:
            try:
                if self.store is not None:
                    self.store.db.close()
            finally:
                self._release()
            raise

    @property
    def closed(self):
        """A drained service holds neither the database nor the writer lease."""
        return not self._release.alive

    def acquire_publication(self):
        """Allow one host to advertise the management root until its clients drain."""
        with self._lifecycle_lock:
            if self._closing:
                raise RuntimeError("Master is shutting down")
            if self._publisher is not None:
                raise RuntimeError("This management root already has a publisher")
            self._publisher = object()
            return self._publisher

    def release_publication(self, token):
        """A failed or stale host cannot release another host's publication."""
        with self._lifecycle_lock:
            if token is not self._publisher or token is None:
                raise RuntimeError("Stale Master publication")
            self._publisher = None

    def close(self, timeout=5):
        """Stop preparation and release the writer only after all jobs have drained."""
        deadline = time.monotonic() + timeout
        with self._lifecycle_lock:
            if self._publisher is not None:
                return False
            self._closing = True
        if not self.monitor.stop(timeout):
            return False
        with self.admission_lock:
            if self.closed:
                return True
            for job in self.preparation_jobs.values():
                job.cancelled.set()
            for job in self.preparation_jobs.values():
                job.thread.join(max(0, deadline - time.monotonic()))
                if job.thread.is_alive() or not job.done.is_set():
                    return False
            self.refresh()
            if self.preparation_jobs:
                return False
            for upload in self.uploads.values():
                self.release_upload(upload["name"], upload["path"], upload["id"])
            self.uploads.clear()
            if self._dirty:
                self.flush()
            self.store.db.close()
            self._release()
            return True

    def start_monitor(self, launch, *, probes=(), interval=1.0):
        """Run caller-supplied execution probes before publishing results and dispatching."""
        def dispatch():
            self.dispatch(launch)

        with self._lifecycle_lock:
            if self._closing:
                raise RuntimeError("Master is shutting down")
            self.monitor.start(interval, (*probes, self.refresh, dispatch))

    def execution_lock(self, task_id):
        """Serialize launch, claim, cancellation and replacement for just one task."""
        with self.launch_lock:
            return self._execution_locks.setdefault(task_id, threading.RLock())

    @contextmanager
    def reserve_slot(self, task_id, req):
        """Count a launch immediately, even before its process record exists."""
        with self.launch_lock:
            available = (task_id not in self._slots and self.active_task_count() < self.max_task_count()
                         and self.capacity(req))
            if available:
                self._slots[task_id] = {**req, "task_id": task_id, "process_status": "pending"}
        try:
            yield available
        finally:
            if available:
                with self.launch_lock:
                    del self._slots[task_id]

    def _slot_tasks(self):
        """Use a reservation until a real active record takes over its slot."""
        pending = dict(self._slots)
        for task in self.live_tasks():
            pending.pop(task["task_id"], None)
            yield task
        yield from pending.values()

    def submit(self, request, *, local_source=False):
        """Admit one resolved workflow once, even if multiple clients submit concurrently."""
        with self.admission_lock:
            if self._closing:
                raise RuntimeError("Master is shutting down")
            mode = workflow_mode(request.get("agent_role"), requested=request.get("agent_mode"))
            WorkflowSelection(mode, request.get("owner_session_id"), request.get("request_id"))
            req = copy.deepcopy(request)
            return self._workflow_submit(req, local_source=local_source)

    def reconcile(self) -> None:
        """Reconcile incomplete preparations and grants that never reached a worker."""
        self._agents, self._tasks = self.store.agents, self.store.tasks
        self._workspaces, self._removed = self.store.workspaces, self.store.removed
        for task in self._tasks.select(status=("pending", "starting")):
            # Claim and PID publication share the dispatch lock. Without either, a
            # scheduled process cannot have entered the workflow. Revoke its grant
            # before publishing the new owner, including for an in-flight launcher.
            if (task.get("launch_mode") != "process" or not task.get("child_access_key")
                    or task.get("worker_claimed") or task.get("pid") or task.get("started_at")
                    or task["task_id"] in self.task_runtime or task["task_id"] in self.dispatching):
                continue
            task.pop("child_access_key")
            task.update(process_status="failed", task_outcome="failed", finished_at=time.time(),
                        error="Master stopped before the worker claimed this execution. Resume the prepared task explicitly.")
            self.retire_services(task)
        for task in self._tasks.select(status="preparing"):
            ws = self._workspaces.get(task.get("workspace_id"), {})
            request = task.get("waiting_request", {})
            path = Path(ws["workspace_dir"]) if ws.get("workspace_dir") else None
            identity = (read_workspace_identity(path) if path and path.parent == Path(self.workspace)
                        and not path.is_symlink() and path.is_dir() else None)
            if (identity and identity.get("prepared") is True and identity.get("task_id") == task["task_id"]
                    and identity["workflow"] == task["workflow"] and identity.get("agent_mode") == workflow_mode(task["agent_role"])
                    and identity["dut"] == task["dut_name"] and request and not request.get("source_config")):
                # on_ready already committed the inputs. Never rerun the preparation hook.
                ws.update(materialized=True)
                ws["workflow_preparation"]["status"] = "ready"
                if task.get("stop_requested"):
                    task.update(process_status="stopped", finished_at=time.time(),
                                task_outcome="cancelled")
                    task.pop("waiting_request")
                    self.retire_services(task)
                else:
                    task["process_status"] = "waiting"
                continue
            task.update(process_status="failed", finished_at=time.time(), task_outcome="failed",
                        error="Master stopped during preparation; partial files were preserved. Retry preparation explicitly.")
            self.retire_services(task)
            task["preparation_failure"] = {"phase": "interrupted", "next_action": "Retry preparation explicitly."}
            ws = self._workspaces.get(task.get("workspace_id"), {})
            if ws.get("workflow_preparation"):
                ws["workflow_preparation"]["status"] = "interrupted"
        self.store.flush()
        self.queue = TaskQueue([{"queue_seq": self.store.queue_sequence()}])
        self.views = ManagementViews(self.store, self.queue)

    def flush(self) -> None:
        """Commit changed records; historical records are never copied for a save."""
        self.store.flush()
        with self.store.db.lock:
            self._dirty = any(c.dirty for c in self.store.db.collections.values())

    def managed_client(self, access_key):
        """Resolve a current execution credential off the listener thread."""
        # A hint only. Always recheck the credential and live execution before authorizing.
        with self.store.db.lock:
            task_id = self._reporters.get(access_key)
            if task_id:
                task = self._tasks.get(task_id)
                if (task and task.get("process_status") in ACTIVE_TASK_STATUSES and not task.get("observed")
                        and secrets.compare_digest(task.get("child_access_key") or "", access_key)):
                    return task["client_id"]
                self._reporters.pop(access_key)
            for task in self.live_tasks():
                if task.get("child_access_key") and secrets.compare_digest(task["child_access_key"], access_key):
                    if len(self._reporters) >= self.max_task_count():
                        self._reporters.pop(next(iter(self._reporters)))
                    self._reporters[access_key] = task["task_id"]
                    return task["client_id"]
        return None

    def register_agent(self, registration, display, updates, *, managed, ready):
        """Stage one heartbeat under agents_lock and the record lock. Confirm only after flush."""
        agent_id = registration["id"]
        task = None
        if managed or display is not None or updates is not None:
            task = next(self._tasks.select(client=agent_id, limit=1), None)
            if task is None:
                raise StaleExecution("Registration belongs to a stale execution")
        if updates is not None:
            if (not isinstance(updates, dict) or type(updates.get("cursor")) is not int
                    or updates["cursor"] < 0 or not isinstance(updates.get("subs"), list)
                    or len(updates["subs"]) > 20):
                raise ValueError("Invalid sub update page")
            for row in updates["subs"]:
                self.store.validate_reported_sub(row)
                origin = row.get("client_id")
                if not isinstance(origin, str) or not origin:
                    raise ValueError("Invalid sub execution identity")
                if origin != agent_id and self.store.execution(task["task_id"], origin or "") is None:
                    raise StaleExecution("Sub history belongs to an unknown execution")
        revision = cursor = None
        confirm = False
        if display is not None:
            if (not isinstance(display, dict) or type(display.get("revision")) is not int
                    or type(display.get("final")) is not bool or not isinstance(display.get("mission"), dict)):
                raise ValueError("Invalid display snapshot")
            try:
                revision = self.store.save_display(task, display)
            except ValueError as error:
                raise StaleExecution(str(error)) from error
            confirm = task["task_id"] + "/" + agent_id in self.store.displays.dirty
        if updates is not None:
            for row in updates["subs"]:
                self.store.save_sub(task["task_id"], row["client_id"], row)
            key = "subs/" + agent_id
            marker = self.store.metadata.setdefault(key, {"cursor": 0})
            marker["cursor"] = cursor = max(marker["cursor"], updates["cursor"])
            confirm |= bool(updates["subs"]) or key in self.store.metadata.dirty
        if managed and ready and task.get("agent_role") == "super":
            task["resume_ready"] = True
            confirm |= task["task_id"] in self._tasks.dirty
        self._agents[agent_id] = registration
        return revision, cursor, confirm

    def live_tasks(self):
        """Select executors still needing process supervision or final evidence."""
        for task in self._tasks.select(status=ACTIVE_TASK_STATUSES):
            if not task.get("observed"):
                yield task
        for task_id in tuple(self.task_runtime):
            task = self._tasks.get(task_id)
            if task and task.get("process_status") in {"stopped", "failed"}:
                yield task

    def mark_dirty(self) -> None:
        self._dirty = True

    def workspace_record(self, workspace_id: str) -> Dict[str, Any]:
        with self.workspaces_lock:
            workspace = self._workspaces.get(workspace_id)
            if workspace is None:
                raise KeyError(f"Workspace '{workspace_id}' not found")
            return workspace

    def task(self, task_id: str) -> Dict[str, Any]:
        with self.tasks_lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(f"Task '{task_id}' not found")
            return task

    def reserve_workspace(self, *, spec, agent_role) -> Dict[str, Any]:
        """Reserve a task identity in the shared management-root sequence."""
        workspace = self._allocate_workspace(spec, agent_role)
        with self.workspaces_lock:
            key = workspace["workspace_id"]
            self._workspaces[key] = workspace
            return self._workspaces[key]

    def _allocate_workspace(self, spec, agent_role):
        """Build a detached workspace so admission can publish it together with its task."""
        while True:
            task_id, task_path = allocate_task_workspace(
                self.workspace, spec.dut_name, spec.workflow, spec.task_name)
            if task_id not in self._tasks and not next(self._workspaces.keys_where(business=task_id, limit=1), None):
                break
        workspace_id = task_id
        workspace_dir = str(task_path)
        if os.path.lexists(workspace_dir) or next(self._workspaces.keys_where(workspace=workspace_dir, limit=1), None):
            raise ValueError(f"Task directory already in use: {workspace_dir}. Select the existing task or another name.")
        now = time.time()
        workspace = {
            "workspace_id": workspace_id,
            "workspace_dir": workspace_dir,
            "base_root": self.workspace,
            "created_at": now,
            "last_seen": now,
            "materialized": False,
            "materialized_at": 0,
            "launch_status": "reserved",
            "task_id": task_id,
            "task_name": spec.task_name,
        }
        workspace["agent_role"] = agent_role
        return workspace

    def mark_workspace_launched(self, workspace_id: str, task_id: str) -> None:
        workspace = self._workspaces.get(workspace_id)
        if workspace is None:
            return
        workspace.update(launch_status="launched", materialized=True, last_seen=time.time())
        workspace.setdefault("materialized_at", time.time())
        self.mark_dirty()

    def create_task_record(self, data: Dict[str, Any]) -> Dict[str, Any]:
        task_id = safe_task_name(str(data.get("task_id") or "").strip(), "")
        requested_task_id = bool(task_id)
        if not task_id:
            task_id = allocate_task_id(self.workspace)
        with self.tasks_lock:
            if requested_task_id and task_id in self._tasks and task_id not in self.dispatching:
                raise ValueError(f"Task '{task_id}' already exists")
        client_id = str(data.get("client_id") or uuid.uuid4().hex)
        log_dir = Path(self.db_dir) / "task_history" / task_id / client_id
        log_dir.mkdir(parents=True, exist_ok=True)
        stdout_log = str(log_dir / "stdout.log")
        stderr_log = str(log_dir / "stderr.log")
        web_console_log = str(log_dir / "web_console.log")
        launch_mode = normalize_launch_mode(data.get("launch_mode", "process"))
        req = data.get("cli_args_structured", {})
        task = {
            "task_id": task_id,
            "task_name": req.get("task_name") if req.get("agent_role") in {"single", "super"} else data.get("task_name") or task_id,
            "client_id": client_id,
            "workspace_id": data.get("workspace_id", ""),
            "launch_mode": launch_mode,
            "cluster": data.get("cluster", {}),
            "workspace_dir": data.get("workspace_dir", ""),
            "dut_name": data.get("dut_name", ""),
            "env": data.get("env", {}),
            "cli_args_structured": data.get("cli_args_structured", {}),
            "cli_args_extra": data.get("cli_args_extra", []),
            "resolved_command": data.get("resolved_command", []),
            "pid": None,
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "process_status": "pending",
            "exit_code": None,
            "registered_to_master": False,
            "registered_agent_id": "",
            "stdout_log_path": stdout_log,
            "stderr_log_path": stderr_log,
            "web_console_log_path": web_console_log,
            "cmd_api": data.get("cmd_api", {}),
            "terminal_api": data.get("terminal_api", {}),
            "web_console": data.get("web_console", {}),
        }
        for key in ("workflow", "auxiliary_workflow", "plugin", "source_workspace", "agent_role", "owner_session_id", "resources",
                    "submission_key", "submission_source", "business_key", "instruction", "request_id",
                    "failure_count", "launch_profile"):
            if key in req:
                task[key] = copy.deepcopy(req[key])
        if any("agent_run.result_path" in item for item in req.get("launch_config", {}).get("overrides", [])):
            task["receipt_required"] = True
        if task.get("agent_role") == "super":
            task["output_logs"] = ({"system": req["log_file"], "messages": req["msg_file"]}
                                   if req.get("log_file") and req.get("msg_file") else {})
            task.update(stdout_log_path="", stderr_log_path="", web_console_log_path="")
        else:
            Path(stdout_log).touch()
            Path(stderr_log).touch()
            Path(web_console_log).touch()
        with self.launch_lock, self.tasks_lock, self.store.db.lock:
            if task_id in self._tasks and task_id not in self.dispatching:
                if requested_task_id:
                    raise ValueError(f"Task '{task_id}' already exists")
                raise ValueError("Generated duplicate task id")
            previous = self._tasks.get(task_id, {})
            if previous.get("client_id") == client_id:
                for key in ("preparation_log_path", "preparation_progress", "preparation_failure"):
                    if key in previous:
                        task[key] = copy.deepcopy(previous[key])
            if "waiting_request" in data:
                self.queue.enqueue(task)
                task["waiting_request"] = data["waiting_request"]
            if data.get("new_workspace") is not None:
                self._workspaces[task["workspace_id"]] = data["new_workspace"]
            self._tasks[task_id] = task
            task = self._tasks[task_id]
        if task["workspace_id"]:
            with self.workspaces_lock:
                ws = self._workspaces.get(task["workspace_id"])
                if ws is not None:
                    ws["task_id"] = task_id
        self.mark_dirty()
        return task

    def retire_services(self, task: Dict[str, Any]) -> None:
        """Retire all service endpoints together when the execution ends."""
        task.pop("awaiting_finalization", None)
        for name in ("cmd_api", "terminal_api", "web_console"):
            if task.get(name):
                task[name]["status"] = "stopped"
        if task.get("agent_role") == "single" and task.get("started_at"):
            self.archive_task(task)

    def append_task_log(self, path: str, message: str) -> None:
        if not path:
            return
        try:
            with open(path, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(message)
                if message and not message.endswith("\n"):
                    fh.write("\n")
        except OSError as exc:
            warning(f"Failed to append task log '{path}': {exc}")

    def cleanup_upload(self, workspace):
        """Release only the upload claimed by this workspace, after publishing task state."""
        token = workspace.get("manual_upload")
        if token and self.release_upload(token, workspace["workflow_preparation"]["source_workspace"], workspace["task_id"]):
            workspace.pop("manual_upload")
            self.flush()

    def release_upload(self, token, expected_source, owner):
        """Remove a matching private upload and tolerate an already removed directory."""
        source = Path(self.workspace) / ".ucagent/manual_launch_uploads" / token
        try:
            if not token.isalnum() or source.resolve() != source or str(source) != expected_source:
                logging.getLogger(__name__).error("Upload ownership changed for %s; refusing cleanup", owner)
                return False
            shutil.rmtree(source)
        except OSError as error:
            if not isinstance(error, FileNotFoundError) or source.exists():
                logging.getLogger(__name__).exception("Cannot release upload for %s", owner)
                return False
        return True

    def capacity(self, req, *, exclude=None):
        """Apply current management-root ceilings and per-session limits in the shared launch queue."""
        limits = ManagementPolicy.from_config(self.cfg).execution_policy()
        with self.launch_lock, self.tasks_lock, self.store.db.lock:
            return self.queue.capacity(self._slot_tasks(), req, exclude=exclude, limits=limits)

    def charge(self, req, *, previous=None):
        """Durably charge only real submissions, bounded by current management-root limits."""
        limits = ManagementPolicy.from_config(self.cfg).execution_policy()
        policy = req.get("execution_policy")
        bounded = req
        if isinstance(policy, dict) and type(policy.get("max_runs_per_request")) is int:
            bounded = {**req, "execution_policy": {
                **policy,
                "max_runs_per_request": min(policy["max_runs_per_request"], limits["max_runs_per_request"]),
            }}
        req["failure_count"] = self.store.charge(bounded, previous)

    def task_for_submission(self, key, request, *, exact_execution=False):
        """Validate a retry and return its original receipt or the current task for management."""
        if not key:
            return None
        previous = next(self._tasks.select(submission=key, limit=1), None)
        if previous is None:
            previous = next(self.store.history.select(submission=key, limit=1), None)
        if previous is None:
            return None
        submitted = previous["cli_args_structured"]["submission_request"]
        for name in ("task_name", "form_digest"):
            if name in request and request[name] != submitted.get(name):
                raise ValueError(f"Submission key conflicts with the original {name}")
        # A key-only retry may reconcile a lost response; supplied fields must retain their original meaning.
        resumed = previous["cli_args_structured"].get("resume_parent")
        for name, value in request.items():
            if name != "client_id" and ((name in submitted and value != submitted[name])
                                         or (resumed and name not in submitted)):
                raise ValueError(f"Submission key conflicts with the original {name}")
        current = self._tasks.get(previous["task_id"])
        if current is None:
            raise ValueError("This submission belongs to a removed task; inspect its execution history")
        return previous if exact_execution else current

    def _workflow_submit(self, req, *, local_source=False):
        """Reserve one durable task before asynchronous preparation of a new workspace."""
        validate_launch_fields(req)
        key = req.get("submission_key")
        if not isinstance(key, str) or not key:
            raise ValueError("Workflow launch requires a submission_key")
        previous = self.task_for_submission(key, req)
        if previous is not None:
            # A duplicate may follow a lost acknowledgement or failed commit.
            self.flush()
            return previous
        req["submission_request"] = copy.deepcopy({name: value for name, value in req.items() if name != "submission_request"})
        workflow, spec, source = self.resolve_submission(req, local_source=local_source)
        if not req.get("client_id"):
            req["client_id"] = uuid.uuid4().hex
        upload_root = req.pop("upload_root", None)
        ws = self._allocate_workspace(spec, req["agent_role"])
        req.update(workspace_id=ws["workspace_id"], task_id=ws["task_id"], use_zip_workspace=False)
        if (req["agent_role"] == "super" and req.get("submission_source") == "web"
                and (req.get("log") or req.get("log_file") or req.get("msg_file"))):
            from ucagent.util.log_files import task_log_settings
            req["output_logs"] = task_log_settings(ws["workspace_dir"], req["task_id"], req)
        req["task_name"] = spec.task_name
        ws["workflow_preparation"] = {"status": "pending", "workflow": req["workflow"],
            "source_workspace": str(source), "options": req.get("preparation", {}), "outputs": list(workflow.outputs)}
        if upload_root:
            ws["manual_upload"] = source.name
        ws["launch_status"] = "launched"
        with self.execution_lock(ws["task_id"]):
            task = self.enqueue(req, ws, {"workspace_dir": ws["workspace_dir"], "dut_name": req["dut_name"]},
                                new_workspace=True)
            self.flush()
        if upload_root:
            # Publish ownership with the queued task before consuming its browser handle.
            del self.uploads[upload_root]
        return task

    @staticmethod
    def validate_resume_fields(current, body):
        """Keep the identity and original sources immutable across attempts."""
        mode = workflow_mode(current["agent_role"], requested=body.get("agent_mode"))
        original = current["cli_args_structured"]
        owner = original.get("owner_session_id")
        if body.get("owner_session_id", owner) != owner:
            raise ValueError("Cannot change owner_session_id when resuming a task")
        WorkflowSelection(mode, owner, body.get("request_id", original.get("request_id")))
        if "workspace_id" in body and body["workspace_id"] != current["workspace_id"]:
            raise ValueError("Cannot change workspace_id when resuming a task")
        if current["agent_role"] == "super":
            return
        for field in ("agent_role", "task_name", "dut_name", "workflow"):
            if field in body and body[field] != current[field]:
                raise ValueError(f"Cannot change {field} when resuming a task")
        for field in ("source_workspace", "source_config", "source_config_files", "config_root", "source_manifest", "source_digest", "config_digest",
                      "source_files", "source_categories", "inputs", "input_bundles", "application_sources", "applications"):
            if field in body and body[field] != original.get(field):
                raise ValueError(f"Cannot change {field} when resuming a task")

    def retry_preparation(self, request):
        """Preserve an interrupted workspace and queue a new attempt for the same task."""
        submitted = copy.deepcopy(request)
        body = dict(submitted)
        task_id = body["task_id"]
        key = body.get("submission_key")
        with self.admission_lock, self.execution_lock(task_id):
            if self._closing:
                raise RuntimeError("Master is shutting down")
            current = self.task(task_id)
            validate_relaunch_fields(request, current["agent_role"])
            previous = self.task_for_submission(key, submitted)
            if previous is not None:
                if previous["task_id"] != task_id:
                    raise ValueError("Submission belongs to a different task")
                return previous
            if "deleting" in current:
                raise StaleExecution("Task deletion is incomplete. Retry Delete Task.")
            if body.pop("expected_client_id", None) != current["client_id"]:
                raise StaleExecution("Refresh the task before retrying preparation")
            if current["process_status"] not in {"failed", "stopped"} or task_id in self.preparation_jobs:
                raise ValueError("Wait for the current execution to exit before retrying preparation")
            workspace = self.workspace_record(current["workspace_id"])
            preparation = workspace.get("workflow_preparation", {})
            if preparation.get("status") not in {"pending", "interrupted", "failed"}:
                raise ValueError("This task has no incomplete preparation to retry")
            self.validate_resume_fields(current, body)
            if not body.pop("retry_preparation", False):
                raise ValueError("Preparation is incomplete. Use retry_preparation=true to preserve partial files in history and retry preparation.")
            req = copy.deepcopy(current["cli_args_structured"])
            req.update(body, submission_request=submitted)
            req["submission_key"] = key or uuid.uuid4().hex
            self.check_catalog(req, local_source=bool(current["cli_args_structured"].get("client_launch")))
            self.apply_policy(req)
            partial = Path(workspace["workspace_dir"])
            if (partial.parent != Path(self.workspace) or partial.is_symlink()
                    or (partial.exists() and (read_workspace_identity(partial) or {}).get("task_id") != task_id)):
                raise ValueError(f"Task directory already in use: {partial}")
            workflow = resolve_task_workflow(req)
            preparation_options(workflow, req.get("preparation", {}))
            from ucagent.runtime.management.settings import submission_settings
            req["effective_settings"] = submission_settings(self.workspace, self.cfg, req, workflow)
            try:
                lease = DirectoryLease(partial / ".ucagent/controller.lock") if partial.exists() else None
            except RuntimeError as error:
                raise StaleExecution(str(error)) from error
            try:
                if lease:
                    declared = read_workspace_identity(partial)
                    if (not declared or declared.get("agent_mode") != workflow_mode(req["agent_role"])
                            or declared.get("task_id") != task_id or declared.get("workflow") != req["workflow"]
                            or declared.get("dut") != req["dut_name"] or declared.get("task_name") != req.get("task_name")):
                        raise ValueError("Partial directory no longer belongs to this task")
                req["client_id"] = uuid.uuid4().hex
                if req["agent_role"] == "super" or req.get("owner_session_id"):
                    self.charge(req, previous=current)
                self.archive_task(current)
                if lease:
                    backup = Path(self.db_dir) / "task_history" / task_id / current["client_id"] / "preparation"
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    partial.rename(backup)
            finally:
                if lease:
                    lease.close()
            preparation["status"] = "pending"
            self.dispatching.add(task_id)
            try:
                task = self.enqueue(req, workspace, {
                    "workspace_dir": workspace["workspace_dir"], "dut_name": req["dut_name"]})
            finally:
                self.dispatching.discard(task_id)
            self.flush()
            return task

    def _prepare_workflow_task(self, task, req):
        """Run plugin preparation under the Master task's existing queue reservation."""
        ws = self.workspace_record(req["workspace_id"])
        if req["agent_role"] == "super" or req.get("owner_session_id"):
            self.charge(req)
            task["failure_count"] = req["failure_count"]
            task["waiting_request"]["failure_count"] = req["failure_count"]
            task["cli_args_structured"]["failure_count"] = req["failure_count"]
        inputs = [(target, *self.artifact(ref["task_id"], ref["client_id"], ref["path"]))
                  for target, ref in req.get("inputs", {}).items()]
        input_bundles = [(target, *self.bundle(ref["task_id"], ref["client_id"], ref.get("prefix", ""),
                                               ref.get("include", ()), ref.get("exclude", ())))
                         for target, ref in req.get("input_bundles", {}).items()]
        def progress(message):
            """Expose bounded preparation progress without a second event protocol."""
            task["preparation_progress"] = str(message)[:500]
            self.mark_dirty()
        excluded = self._workflow_source_exclusions(req)
        log_path = Path(self.db_dir) / "task_history" / task["task_id"] / task["client_id"] / "preparation.log"
        from ucagent.runtime.task_workspaces import task_preparation
        timeout = req.get("preparation_timeout")
        if timeout is None:
            timeout = WorkflowLaunchProfile.model_validate(req.get("profile", {})).preparation_timeout
        job = task_preparation(task_id=task["task_id"], workspace=ws["workspace_dir"],
            mode=req["agent_role"], workflow_ref=req["workflow"], workflow=resolve_task_workflow(req),
            source=req["source_workspace"], dut=req["dut_name"], task_name=req.get("task_name"),
            options=req.get("preparation", {}), inputs=inputs, input_bundles=input_bundles,
            timeout=timeout, progress=progress,
            launch={key: req[key] for key in ("applications", "application_sources", "config")
                    if key in req and (key == "applications" or req[key])},
            source_config=req.get("source_config"),
            excluded_paths=excluded, source_manifest=req.get("source_manifest"),
            selected_paths=req.get("source_files"), source_categories=req.get("source_categories"), log_path=log_path)
        with self.store.db.lock:
            task.update(preparation_log_path=str(job.log_path), process_status="preparing")
            ws["workflow_preparation"]["status"] = "preparing"
        self.preparation_jobs[task["task_id"]] = job
        try:
            self.flush()
            job.thread.start()
        except Exception:
            self.preparation_jobs.pop(task["task_id"])
            raise

    def _publish_preparation(self, task_id, job):
        """Commit one completed attempt before releasing its job and any temporary source."""
        task = self._tasks[task_id]
        ws = self.workspace_record(task["workspace_id"])
        with self.store.db.lock:
            self._apply_preparation(task, ws, job)
        self.flush()
        self.preparation_jobs.pop(task_id)
        if ws["workflow_preparation"]["status"] == "ready":
            self.cleanup_upload(ws)

    def _apply_preparation(self, task, ws, job):
        """Publish workspace readiness and queue eligibility in the same batch."""
        if job.error:
            task.update(process_status="stopped" if job.cancelled.is_set() else "failed",
                        task_outcome="cancelled" if job.cancelled.is_set() else "failed",
                        finished_at=time.time())
            record_failure(task, "preparation", job.error, "Correct the preparation inputs and retry preparation.")
            task["preparation_failure"] = {"phase": job.phase, "exit_code": job.exit_code,
                "log_path": str(job.log_path),
                "next_action": "Ask the operator to inspect Task preparation logs and correct the preparation failure, then explicitly retry with retry_preparation=true."}
            ws["workflow_preparation"]["status"] = "failed"
        else:
            config = task["waiting_request"].get("source_config")
            if config:
                # The plugin may have moved the config underneath a DUT subdirectory.
                path = str(job.context.copied[config])
                ws["workflow_preparation"]["staged_config"] = path
                for request in (task["waiting_request"], task["cli_args_structured"]):
                    request["config"] = path
                    if request.get("profile"):
                        request["profile"]["config"] = path
            ws["materialized"] = True
            ws["workflow_preparation"]["status"] = "ready"
            # A stop can arrive after the worker committed readiness but before this poll.
            if job.cancelled.is_set():
                task.update(process_status="stopped", task_outcome="cancelled", finished_at=time.time())
            else:
                task["process_status"] = "waiting"
        if task["process_status"] in {"failed", "stopped"}:
            self.retire_services(task)

    def refresh(self):
        """Publish drained preparation and verified exit results before dispatching more work."""
        for task_id in tuple(self.task_runtime):
            with self.execution_lock(task_id):
                task = self._tasks.get(task_id)
                if task and task.get("launch_mode") == "process":
                    self._drain_process(task)
        for task_id, job in list(self.preparation_jobs.items()):
            if not job.done.is_set():
                continue
            with self.execution_lock(task_id):
                if self.preparation_jobs.get(task_id) is not job:
                    continue
                try:
                    self._publish_preparation(task_id, job)
                except Exception:
                    logging.getLogger(__name__).exception("Cannot publish preparation for %s", task_id)
        for task in list(self._tasks.select(evidence="pending")):
            with self.execution_lock(task["task_id"]):
                if self._tasks.get(task["task_id"]) is not task or task.get("process_status") not in {"stopped", "failed"}:
                    continue
                if task.get("evidence_status") in {"accepted", "rejected", "missing"}:
                    continue
                ws = self.workspace_record(task["workspace_id"])
                client = self._agents.get(task["client_id"], {})
                try:
                    task.update(self.evidence.finalize(task, ws, client))
                except Exception:
                    logging.getLogger(__name__).exception("Cannot finalize evidence for %s", task["task_id"])
                    continue
                self.archive_task(task)
                self.flush()

    def max_task_count(self) -> int:
        """Maximum number of tasks the master executes in parallel."""
        return ManagementPolicy.from_config(self.cfg).max_task_count

    def active_task_count(self) -> int:
        """Number of tasks currently occupying an execution slot."""
        with self.launch_lock, self.tasks_lock, self.store.db.lock:
            return self.queue.active_count(self._slot_tasks())

    def waiting_tasks(self) -> List[Dict[str, Any]]:
        """Read the runtime queue's ordering from the canonical task records."""
        self.flush()
        return self.store.waiting()

    def reorder(self, task_ids: List[Any]) -> List[str]:
        """Serialize validated ordering changes with dispatch and concurrent enqueue."""
        with self.launch_lock:
            if any(isinstance(key, str) and key in self._slots for key in task_ids):
                raise ValueError("Queue changed during dispatch. Refresh before reordering.")
            with self.tasks_lock, self.store.db.lock:
                normalized = self.queue.reorder(self._tasks.select(status="waiting"), task_ids)
                self._order_revision += 1
            self.mark_dirty()
        return normalized

    def reorder_window(self, task_ids):
        """Reject changes to a queue window whose executor has already been reserved."""
        self.flush()
        with self.launch_lock, self.store.db.lock:
            if any(isinstance(key, str) and key in self._slots for key in task_ids):
                raise ValueError("Queue changed during dispatch. Refresh before reordering.")
            order = self.store.reorder_window(task_ids)
            self._order_revision += 1
        self.flush()
        return order

    def waiting_queue_positions(self) -> Dict[str, int]:
        """Map each waiting task id to its 1-based position in the launch queue."""
        return {
            str(task.get("task_id") or ""): position
            for position, task in enumerate(self.waiting_tasks(), start=1)
        }

    @staticmethod
    def service_requests(req):
        """Capture requested bindings before queue persistence or execution-specific port allocation."""
        return {name: req.get(name) for name in ("export_cmd_api", "web_terminal", "web_console")}

    def enqueue(
        self, req: Dict[str, Any], ws: Dict[str, Any], prepared: Dict[str, Any], *, new_workspace=False
    ) -> Dict[str, Any]:
        """Store a validated launch request as a waiting task record."""
        req["service_requests"] = self.service_requests(req)
        workspace_id = str(ws.get("workspace_id") or "")
        task = self.create_task_record({
            "task_id": str(ws.get("task_id") or workspace_id).strip(),
            "task_name": req.get("task_name") or req.get("dut_name"),
            "client_id": req.get("client_id", ""),
            "workspace_id": workspace_id,
            "launch_mode": normalize_launch_mode(req.get("launch_mode", "process")),
            "workspace_dir": prepared["workspace_dir"],
            "dut_name": prepared["dut_name"],
            "env": req.get("env") or {},
            "cli_args_structured": req,
            "cli_args_extra": req.get("extra_args", []),
            "cmd_api": {"enabled": False, "status": WAITING_TASK_STATUS},
            "terminal_api": {"enabled": False, "status": WAITING_TASK_STATUS},
            "web_console": {"enabled": False, "status": WAITING_TASK_STATUS},
            "waiting_request": dict(req),
            "new_workspace": ws if new_workspace else None,
        })
        self.append_task_log(
            task["stderr_log_path"],
            f"Task queued: "
            f"{self.active_task_count()}/{self.max_task_count()} task slot(s) in use. "
            "It starts automatically in submission order when a slot frees up.",
        )
        self.mark_dirty()
        return task

    def prepared_workspace(self, req, workspace):
        """Resolve a ready workspace against the active tasks in this management root."""
        return prepared_workspace(self.workspace, req, workspace, live_tasks=self.live_tasks(),
                                  workspaces=self._workspaces)

    def dispatch(self, launch) -> None:
        """Start waiting tasks in submission order while execution slots are free."""
        while True:
            with self.launch_lock:
                revision = self._order_revision
            self.flush()
            # Hydrate private launch files without the scheduling lock. Bind the
            # selection to its current position before reserving the executor.
            waiting = self.store.waiting(after=self._queue_scan_after)
            with self.launch_lock:
                if self._closing:
                    return
                if revision != self._order_revision:
                    continue
                if not waiting:
                    self._queue_scan_after = None
                    return
                if self.active_task_count() >= self.max_task_count():
                    return
                first = next((row for row in waiting if self.capacity(row.get("waiting_request", {}))), None)
                if first is None:
                    self._queue_scan_after = (self.queue.order(waiting[-1]), waiting[-1]["task_id"]) if len(waiting) == 100 else None
                    return
                self._queue_scan_after = None
                task_id = str(first.get("task_id") or "")
                position = self.queue.order(first)
            with self.execution_lock(task_id):
                if self._tasks.get(task_id) is not first or first.get("process_status") != WAITING_TASK_STATUS:
                    continue
                req = dict(first.get("waiting_request") or {})
                with self.reserve_slot(task_id, req) as reserved:
                    if not reserved or self._closing:
                        return
                    if self.queue.order(first) != position:
                        continue
                    self._dispatch_reserved(first, req, launch)

    def _dispatch_reserved(self, first, req, launch):
        """Perform executor I/O under the selected task's fence only."""
        task_id = first["task_id"]
        ws = self._workspaces.get(req.get("workspace_id"), {})
        if ws.get("workflow_preparation", {}).get("status") == "pending":
            try:
                self._prepare_workflow_task(first, req)
            except Exception as error:
                logging.getLogger(__name__).exception("Cannot start preparation for %s", task_id)
                record_failure(first, "preparation", error, "Correct the inputs and retry preparation.")
                first.update(process_status="failed", task_outcome="failed", finished_at=time.time(),
                             preparation_failure={"phase": "startup", "next_action": "Correct the input and retry preparation."})
                ws["workflow_preparation"]["status"] = "failed"
                self.flush()
            return
        with self.tasks_lock:
            current = self._tasks.get(task_id)
            if current is None or current.get("process_status") != WAITING_TASK_STATUS:
                return
            # Keep the queued record visible until its replacement is installed.
            self.dispatching.add(task_id)
        self.mark_dirty()
        if not req:
            self._record_dispatch_failure(
                task_id, {}, ValueError("Waiting task record has no launch request")
            )
            self.dispatching.discard(task_id)
            return
        try:
            if req.get("workflow"):
                path = self.prepared_workspace(req, ws)
                from ucagent.runtime.management.settings import check_execution_settings
                check_execution_settings(path, self.cfg, req, dispatch=True)
            launch(req)
            record = self._tasks.get(task_id)
            if record is None or record.get("process_status") == WAITING_TASK_STATUS:
                raise RuntimeError("Launcher did not transition the waiting task to an execution")
        except Exception as exc:
            self._record_dispatch_failure(task_id, req, exc)
        finally:
            self.dispatching.discard(task_id)

    def _record_dispatch_failure(self, task_id: str, req: Dict[str, Any], exc: Exception) -> None:
        """Keep a failed task record when a dequeued waiting task cannot start."""
        with self.tasks_lock:
            task = self._tasks.get(task_id)
        if task is None:
            task = self.create_task_record({
                "task_id": task_id,
                "task_name": req.get("task_name") or req.get("dut_name") or task_id,
                "client_id": req.get("client_id", ""),
                "workspace_id": req.get("workspace_id", ""),
                "launch_mode": normalize_launch_mode(req.get("launch_mode", "process")),
                "cli_args_structured": req,
                "cli_args_extra": req.get("extra_args", []),
                "cmd_api": {"enabled": False, "status": "stopped"},
                "terminal_api": {"enabled": False, "status": "stopped"},
                "web_console": {"enabled": False, "status": "stopped"},
            })
        task["process_status"] = "failed"
        task["finished_at"] = time.time()
        detail = record_failure(task, "dispatch", exc, "Review the task settings and resume the prepared task.")
        if task.get("agent_role") == "super":
            task["launch_error"] = detail
        else:
            self.append_task_log(task["stderr_log_path"], f"Waiting task launch failed: {detail}")
        self.mark_dirty()
        logging.getLogger(__name__).error("Waiting task %s failed to start: %s", task_id, detail)

    def stop_task(self, task_id, *, expected_client_id, shutdown, terminate, force=False):
        """Fence cancellation and termination against the observed execution under the task lock."""
        with self.execution_lock(task_id):
            task = self.task(task_id)
            if expected_client_id is not None and task["client_id"] != expected_client_id:
                raise StaleExecution("Stale client_id; inspect the current task before stopping")
            if task["process_status"] in {"stopped", "failed"}:
                return task, "Task already stopped"
            if task.get("observed"):
                shutdown(task)
                return task, "Shutdown requested"
            task["stop_requested"] = True
            if task_id in self.preparation_jobs:
                self.preparation_jobs[task_id].cancelled.set()
                return task, "Preparation is draining"
            if task["process_status"] == WAITING_TASK_STATUS:
                task["process_status"] = "stopped"
                task["task_outcome"] = "cancelled"
                workspace = self._workspaces.get(task["workspace_id"], {})
                if workspace.get("workflow_preparation", {}).get("status") == "pending":
                    task["preparation_failure"] = {"phase": "queued", "next_action": "Retry preparation to start the task."}
                task["finished_at"] = time.time()
                self.retire_services(task)
                self.append_task_log(task["stderr_log_path"], "Task removed from the waiting queue before it started.")
                self.flush()
                return task, "Task removed from waiting queue"
            if task["process_status"] == "stopping" and not force:
                return task, "Task is still draining"
            graceful = False
            if (not force and task.get("agent_role") in {"single", "super"}
                    and task.get("cmd_api", {}).get("status") == "running"):
                try:
                    graceful = shutdown(task)
                except StaleExecution:
                    task.pop("stop_requested", None)
                    raise
            task["process_status"] = "stopping"
            if graceful:
                # Allow the child to restore protected paths and publish its final snapshot.
                task["shutdown_deadline"] = time.time() + 30
            else:
                task.pop("shutdown_deadline", None)
                terminate(task, force=force)
            self.mark_dirty()
            return task, ""

    def start_local_process(self, task, env):
        """Start at most one local process for the currently reserved execution."""
        task_id = task["task_id"]
        with self.execution_lock(task_id):
            if self._closing:
                raise RuntimeError("Master is shutting down")
            if self.task(task_id)["client_id"] != task["client_id"]:
                raise StaleExecution("Task execution changed before dispatch")
            if task_id in self.task_runtime:
                raise RuntimeError(f"Task {task_id} already has an active execution")
            runtime = self._process_factory(task, env)
            self.task_runtime[task_id] = runtime
            return runtime["process"]

    @staticmethod
    def process_group_alive(pid):
        """A child may still own workspace files after its process leader exits."""
        if not pid:
            return False
        try:
            os.killpg(int(pid), 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def record_exit(self, task, exit_code):
        """Publish one confirmed exit only after capturing its final diagnostics."""
        self.close_task_runtime(task["task_id"])
        stopped = task["process_status"] == "stopping" or exit_code in (None, 0)
        task.update(finished_at=task.get("finished_at") or time.time(), exit_code=exit_code,
                    process_status="stopped" if stopped else "failed")
        self.retire_services(task)
        self.mark_dirty()

    def _drain_process(self, task):
        runtime = self.task_runtime.get(task["task_id"], {})
        process = runtime.get("process")
        if process is not None:
            code = process.poll()
            if code is not None and not self.process_group_alive(task.get("pid")):
                self.record_exit(task, code)
                return
        for key in ("stdout_log", "stderr_log"):
            stream = runtime.get(key)
            if stream is not None:
                try:
                    stream.flush()
                except (OSError, ValueError):
                    logging.getLogger(__name__).warning("Cannot flush %s for %s", key, task["task_id"], exc_info=True)

    def drain_execution(self, task):
        """A late log request must never drain a newer client of the same task."""
        with self.execution_lock(task["task_id"]):
            current = self._tasks.get(task["task_id"])
            if current and current.get("client_id") == task["client_id"]:
                self._drain_process(current)

    def close_task_runtime(self, task_id, join_timeout=5.0):
        """Drain capture and forwarding handles without terminating a task process."""
        runtime = self.task_runtime.pop(task_id, None)
        if runtime:
            close_execution_resources(runtime, self._tasks.get(task_id), join_timeout)

    def cancel_task(self, task_id, *, expected_client_id):
        """Withdraw only a queued submission. A queued resume returns to the preceding execution."""
        with self.execution_lock(task_id):
            current = self._tasks.get(task_id)
            if current is None:
                raise TaskNotFound(f"Task '{task_id}' not found")
            if not expected_client_id or expected_client_id != current["client_id"]:
                raise StaleExecution("Execution changed. Refresh the queue before cancelling.")
            if current["process_status"] != WAITING_TASK_STATUS:
                raise StaleExecution("Task is no longer queued. Refresh before stopping it.")
            task = dict(current)
            task.update(process_status="stopped", task_outcome="cancelled", finished_at=time.time())
            task.pop("waiting_request", None)
            self.retire_services(task)
            if task.get("resume_client_id"):
                previous = self.store.execution(task_id, task["resume_client_id"])
                if previous is None:
                    raise StaleExecution("Previous execution unavailable. Refresh the task before cancelling.")
                self._tasks[task_id] = previous
            else:
                workspace = self._workspaces.get(task["workspace_id"], {})
                self.cleanup_upload(workspace)
                if workspace.get("manual_upload"):
                    raise OSError("Cannot release the queued upload. Retry cancellation.")
                if workspace.get("materialized"):
                    # Keep prepared work reachable for Resume and Delete Task.
                    self._tasks[task_id] = task
                else:
                    self._workspaces.pop(task["workspace_id"], None)
                    del self._tasks[task_id]
            self.store.archive(task)
            self.flush()

    def delete_task(self, task_id, *, expected_client_id):
        """Permanently remove a drained task under the same fence that admits a new execution."""
        if not is_numbered_task_id(task_id):
            raise ValueError("Expected a numbered task")
        with self.admission_lock, self.execution_lock(task_id), ExitStack() as guards:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFound(f"Task '{task_id}' not found")
            if not expected_client_id or expected_client_id != task["client_id"]:
                raise StaleExecution("Execution changed. Refresh the task before deleting.")
            if (not task_controls(task_summary(task)).get("delete") or task_id in self.preparation_jobs
                    or task_id in self.dispatching or (task.get("launch_mode") == "process"
                    and self.process_group_alive(task.get("pid")))):
                raise StaleExecution("Wait for the task, its children and verification to finish before deleting.")
            ws = self._workspaces.get(task_id)
            if (not ws or task.get("workspace_id") != task_id or ws.get("task_id") != task_id
                    or ws["workspace_dir"] != task.get("workspace_dir")
                    or ws.get("agent_role") != task.get("agent_role")):
                raise ValueError("Task and workspace identities do not match")
            root = Path(ws["workspace_dir"])
            if root.parent != Path(self.workspace) or task_cleanup_target(self.workspace, root.name) != root:
                raise ValueError("Task is outside its management root")
            if root.name.partition("@")[0] != task_id or "@" not in root.name:
                raise ValueError("Workspace does not belong to the selected task")
            blockers = self._relaunch_blockers(task_id, ws, deleting=True)
            if blockers:
                raise StaleExecution(" ".join(blockers))
            self.flush()
            dependent = self.store.dependent_task(task_id, root)
            if dependent:
                raise StaleExecution(f"Task {dependent} still uses this workspace or its artifacts")
            # Check every writer before removing any data. Persist the directory identities
            # first so a failed filesystem cleanup can be retried, never resumed as a run.
            pinned = task.get("deleting")
            targets = {}
            for path in (root, Path(self.db_dir) / "task_history" / task_id, Path(self.logs_dir) / task_id):
                scope = "task" if path == root else "root"
                if not guards.enter_context(removal_guard(path, scope=scope)):
                    continue
                stat = path.stat()
                targets[str(path)] = [stat.st_dev, stat.st_ino]
                if pinned is not None and pinned.get(str(path)) != targets[str(path)]:
                    raise StaleExecution("Directory changed during deletion. Inspect the task before retrying.")
                if path == root and pinned is None:
                    identity = read_workspace_identity(root)
                    if (not identity or identity.get("task_id") != task_id
                            or workspace_role(identity) != task["agent_role"]
                            or identity["dut"] != task["dut_name"] or identity["workflow"] != task["workflow"]):
                        raise ValueError("Workspace identity does not match the task")
            self.close_task_runtime(task_id)
            task["deleting"] = targets if pinned is None else pinned
            self.flush()
            self.cleanup_upload(ws)
            if ws.get("manual_upload"):
                raise OSError("Cannot release the task upload. Retry deletion.")
            for path in targets:
                shutil.rmtree(path)
            with self.agents_lock:
                self.store.delete_task_records(task_id)

    def archive_task(self, task):
        """Save an execution snapshot before replacement, leaving its original logs intact."""
        if (task.get("agent_role") == "single" and not task.get("observed")
                and task.get("started_at") and not task.get("runtime_snapshot", {}).get("final")):
            try:
                root = Path(task["workspace_dir"])
                if root.parent != Path(self.workspace) or root.is_symlink():
                    raise ValueError("Single workspace outside the management root")
                snapshot = saved_snapshot(root, task["client_id"])
                if snapshot.get("agent_role") != "single" or snapshot["task_id"] != task["task_id"]:
                    raise ValueError("Single execution identity mismatch")
                task["runtime_snapshot"] = snapshot
            except (KeyError, OSError, ValueError) as error:
                logging.getLogger(__name__).warning("Cannot load Single display for %s/%s: %s",
                                                    task["task_id"], task["client_id"], error)
        self.store.archive(task)

    def report_result(self, agent_id, payload):
        """Durably accept one exact, current-client receipt; verification follows actual exit."""
        result = WorkflowRunResult.model_validate(payload)
        with self.execution_lock(result.task_id):
            task = self.task(result.task_id)
            self.evidence.report(task, agent_id, result.model_dump(), registered=agent_id in self._agents)
            if task.get("evidence_status") in {"accepted", "rejected", "missing"}:
                return
            task["evidence_status"] = "reported"
            self.flush()

    def artifact(self, task_id, client_id, path):
        """Resolve only immutable, digest-verified accepted artifact versions."""
        return self.evidence.artifact(task_id, client_id, path)

    def bundle(self, task_id, client_id, prefix="", include=(), exclude=()):
        """Resolve an immutable, digest-verified set of accepted artifacts."""
        return self.evidence.bundle(task_id, client_id, prefix, include, exclude)
