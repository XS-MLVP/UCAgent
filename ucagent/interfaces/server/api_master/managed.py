"""Workflow preparation, execution history and evidence within the Master task queue."""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
import time
import uuid

from ucagent.core.multi_agent.global_agent.contracts import WorkflowRunResult
from ucagent.core.multi_agent.global_agent.session_contracts import SuperProfile
from ucagent.core.plugins import load_plugin, pinned_application_sources
from ucagent.interfaces.server.api_master.common import StaleExecution
from ucagent.util.persistence import DirectoryLease
from ucagent.util.workspace_identity import controller_lock, read_workspace_identity, source_roots, workspace_exclusions
from ucagent.runtime.executions import saved_snapshot
from ucagent.runtime.workspace_preparation import preparation_options, resolve_task_workflow
from ucagent.core.workspace.preparation import preparation_manifest, preparation_digest


class ManagedWorkflowMixin:
    """Extend existing tasks with preparation and durable results, without a second scheduler."""

    def _workflow_capacity(self, req, *, exclude=None):
        """Apply session execution and named resource limits in the shared launch queue."""
        with self._tasks_lock:
            return self.queue.capacity(self._live_tasks(), req, exclude=exclude)

    def _charge_request(self, req, *, previous=None):
        """Durably charge only real submissions, never attaches or uncertain duplicate requests."""
        req["failure_count"] = self.store.charge(req, previous)

    def _task_for_submission(self, key, request):
        """Reconcile retries without allowing a submission key to authorize different work."""
        if not key:
            return None
        previous = next(self._tasks.select(submission=key, limit=1), None)
        if previous is None:
            previous = next(self.store.history.select(submission=key, limit=1), None)
        if previous is None:
            return None
        submitted = previous["cli_args_structured"]["submission_request"]
        if "task_name" in request and request["task_name"] != submitted.get("task_name"):
            raise ValueError("Submission key conflicts with the original task_name")
        # A key-only retry may reconcile a lost response; supplied fields must retain their original meaning.
        for name, value in request.items():
            if name in submitted and name != "client_id" and value != submitted[name]:
                raise ValueError(f"Submission key conflicts with the original {name}")
        current = self._tasks.get(previous["task_id"])
        if current is None:
            raise ValueError("This submission belongs to a removed task; inspect its execution history")
        return current

    def workflow_source_roots(self):
        """Report and enforce the same source boundary for every Global sharing this Master."""
        return source_roots(self.workspace, [*self.cfg.get_value("multi.global.policy.workspace_roots", []),
                                             *(row["path"] for row in self._launch_roots)])

    def _workflow_source_exclusions(self, req):
        """Exclude owned output trees while allowing explicit continuation from a business workspace."""
        source = Path(req["source_workspace"]).resolve()
        root = Path(self.workspace).resolve()
        candidates = workspace_exclusions(root, self._workspaces.values())
        from ucagent.util.log_files import log_source_exclusions
        return ([path for path in candidates if not source.is_relative_to(path)]
                + log_source_exclusions(req.get("output_logs", {})))

    def _validate_workflow_request(self, req, workflow):
        """Apply the same read-only admission checks to previews and locked submissions."""
        if req["agent_role"] == "super" and req["launch_mode"] != "process":
            raise ValueError("Managed workflows currently require the verified local process executor")
        if req.get("no_history") or req.get("template_overwrite"):
            raise ValueError("Managed workflows preserve progress; no_history/template_overwrite are not allowed")
        from ucagent.core.multi_agent.global_agent.session_contracts import SuperRequest
        spec = SuperRequest.model_validate({key: value for key, value in req.items() if key in SuperRequest.model_fields})
        if spec.dut_name is None:
            raise ValueError("Managed launch requires a concrete dut_name")
        preparation_options(workflow, req.get("preparation", {}))
        if set(spec.inputs) != set(workflow.inputs):
            raise ValueError(f"Workflow requires exactly these inputs: {sorted(workflow.inputs)}")
        for ref in req.get("inputs", {}).values():
            self._accepted_artifact(ref["task_id"], ref["client_id"], ref["path"])
        if req["agent_role"] == "super":
            SuperProfile.model_validate(req["profile"])
        if spec.task_name is not None and self.store.workspace_name_in_use(spec.task_name):
            raise ValueError(f"Task name already in use: {spec.task_name}. Select the existing task or another name.")
        return spec

    def _workflow_submit(self, req):
        """Reserve one durable task before asynchronous preparation of a new workspace."""
        if "base_root" in req:
            raise ValueError("Super directories are allocated by Master. Use task_name to choose a name.")
        key = req.get("submission_key")
        if not isinstance(key, str) or not key:
            raise ValueError("Workflow launch requires a submission_key")
        previous = self._task_for_submission(key, req)
        if previous is not None:
            return previous
        req["submission_request"] = copy.deepcopy({name: value for name, value in req.items() if name != "submission_request"})
        workflow = resolve_task_workflow(req)
        spec = self._validate_workflow_request(req, workflow)
        source = (Path(self.workspace) / req["source_workspace"]).resolve(strict=True)
        req["source_workspace"] = str(source)
        if not source.is_dir() or not any(source.is_relative_to(root) for root in self.workflow_source_roots()):
            raise ValueError("Workflow source must be inside the management root or an allowed workspace root")
        upload_root = req.pop("upload_root", None)
        uploads = Path(self.workspace) / ".ucagent/manual_launch_uploads"
        if source.is_relative_to(uploads) or upload_root:
            upload = self._launch_uploads.get(upload_root)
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
        ws = self._create_workspace(spec=spec, mode=req["agent_role"])
        req.update(workspace_id=ws["workspace_id"], task_id=ws["task_id"], use_zip_workspace=False)
        req["task_name"] = spec.task_name
        req.setdefault("selected_module", req["dut_name"])
        ws["workflow_preparation"] = {"status": "pending", "workflow": req["workflow"],
            "source_workspace": str(source), "options": req.get("preparation", {}), "outputs": list(workflow.outputs)}
        if upload_root:
            ws["manual_upload"] = source.name
        ws["launch_status"] = "launched"
        try:
            task = self._enqueue_waiting_task(req, ws, {"workspace_dir": ws["workspace_dir"], "dut_name": req["dut_name"]})
        except Exception:
            self._tasks.pop(ws["task_id"], None)
            self._workspaces.pop(ws["workspace_id"])
            self._save_db()
            raise
        self._save_db()
        if upload_root:
            # Publish ownership with the queued task before consuming its browser handle.
            del self._launch_uploads[upload_root]
        return task

    def _prepare_workflow_task(self, task, req):
        """Run plugin preparation under the Master task's existing queue reservation."""
        ws = self._get_workspace(req["workspace_id"])
        if req["agent_role"] == "super":
            self._charge_request(req)
            task["failure_count"] = req["failure_count"]
            task["waiting_request"]["failure_count"] = req["failure_count"]
            task["cli_args_structured"]["failure_count"] = req["failure_count"]
        inputs = [(target, *self._accepted_artifact(ref["task_id"], ref["client_id"], ref["path"]))
                  for target, ref in req.get("inputs", {}).items()]
        def progress(message):
            """Expose bounded preparation progress without a second event protocol."""
            task["preparation_progress"] = str(message)[:500]
            self._mark_dirty()
        excluded = self._workflow_source_exclusions(req)
        log_path = Path(self._db_dir) / "task_history" / task["task_id"] / task["client_id"] / "preparation.log"
        from ucagent.runtime.task_workspaces import task_preparation
        job = task_preparation(task_id=task["task_id"], workspace=ws["workspace_dir"],
            mode=req["agent_role"], workflow_ref=req["workflow"], workflow=resolve_task_workflow(req),
            source=req["source_workspace"], dut=req["dut_name"], task_name=req.get("task_name"),
            options=req.get("preparation", {}), inputs=inputs,
            timeout=req.get("preparation_timeout", 900), progress=progress,
            excluded_paths=excluded, source_manifest=req.get("source_manifest"),
            selected_paths=req.get("source_files"), source_categories=req.get("source_categories"), log_path=log_path)
        task["preparation_log_path"] = str(job.log_path)
        self._preparation_jobs[task["task_id"]] = job
        task["process_status"] = "preparing"
        ws["workflow_preparation"]["status"] = "preparing"
        self._save_db()
        try:
            job.thread.start()
        except RuntimeError:
            self._preparation_jobs.pop(task["task_id"])
            raise

    def _publish_preparation(self, task_id, job):
        """Commit one completed attempt before releasing its job and any temporary source."""
        task = self._tasks[task_id]
        ws = self._get_workspace(task["workspace_id"])
        if job.error:
            task.update(process_status="stopped" if job.cancelled.is_set() else "failed",
                        task_outcome="cancelled" if job.cancelled.is_set() else "failed",
                        error=str(job.error or "Preparation cancelled"), finished_at=time.time())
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
            self._mark_task_services_stopped(task)
        self._save_db()
        self._preparation_jobs.pop(task_id)
        if ws["workflow_preparation"]["status"] == "ready":
            self._cleanup_manual_upload(ws)

    def _refresh_workflow_tasks(self):
        """Publish drained preparation and verified exit results before dispatching more work."""
        with self._launch_lock:
            for task_id, job in list(self._preparation_jobs.items()):
                if not job.done.is_set():
                    continue
                try:
                    self._publish_preparation(task_id, job)
                except Exception:
                    logging.getLogger(__name__).exception("Cannot publish preparation for %s", task_id)
            for task in list(self._tasks.select(evidence="pending")):
                if task.get("agent_role") != "super" or task.get("process_status") not in {"stopped", "failed"}:
                    continue
                if task.get("evidence_status") in {"accepted", "rejected", "missing"}:
                    continue
                ws = self._get_workspace(task["workspace_id"])
                client = self._agents.get(task["client_id"], {})
                try:
                    task.update(self.evidence.finalize(task, ws, client))
                except Exception:
                    logging.getLogger(__name__).exception("Cannot finalize evidence for %s", task["task_id"])
                    continue
                self._archive_task(task)
                self._save_db()

    def _workflow_launch_context(self, req, ws):
        """Validate the shared task identity and prepared plugin assets."""
        if req.get("agent_role") == "global" or req.get("agent_mode") == "multi":
            raise ValueError("Global controllers must be started from the CLI")
        preparation = ws.get("workflow_preparation")
        if preparation and (preparation.get("status") != "ready" or preparation.get("workflow") != req.get("workflow")):
            raise ValueError("Workflow workspace preparation is not ready or does not match")
        if req.get("no_history") or req.get("template_overwrite"):
            raise ValueError("Original workspace continuation cannot disable history or overwrite templates")
        path = Path(ws["workspace_dir"])
        if path.is_symlink() or path.parent != Path(self.workspace) or not path.is_dir():
            raise ValueError("Prepared workflow workspace is missing or relocated")
        identity = read_workspace_identity(path)
        if not preparation:
            if not identity or identity["mode"] != "single" or ws.get("agent_role") != "single":
                raise ValueError("Select a prepared Single task workspace")
            if req.get("agent_mode", "single") != "single":
                raise ValueError("Cannot change the task mode")
            req.setdefault("agent_role", "single")
            req.setdefault("task_name", identity.get("task_name"))
            req.setdefault("dut_name", identity["dut"])
            req.setdefault("selected_module", identity["dut"])
            req.setdefault("log", True)
        if (not identity or identity.get("prepared") is not True or identity["workflow"] != req.get("workflow", identity["workflow"])
                or identity["mode"] != req.get("agent_role")
                or identity["task_id"] != ws["task_id"] or identity.get("task_name") != req.get("task_name")
                or identity["dut"] != req.get("dut_name")):
            raise ValueError("Task identity does not match the prepared workspace")
        for other in self._live_tasks():
            if other.get("task_id") == ws["task_id"]:
                continue
            if other.get("process_status") in {"preparing", "starting", "running", "stopping", "unknown"}:
                other_ws = self._workspaces.get(other.get("workspace_id"), {})
                if Path(other_ws.get("workspace_dir", other.get("workspace_dir", ""))).resolve() == path.resolve():
                    raise ValueError("Workspace already has a writable executor")
        # Web uploads may already be released. Pin the staged business settings on first dispatch.
        if req["agent_role"] == "super" and ("config_digest" in preparation or req.get("owner_session_id") == "web"):
            digest = self._workflow_configuration_digest(
                req, str(path), req.get("config"), SuperProfile.model_validate(req["profile"]).config_overrides(),
                config_cwd=path)
            if preparation.get("config_digest", digest) != digest:
                raise ValueError("Business configuration changed; restore the original configuration or create a new task")
            if "config_digest" not in preparation:
                preparation["config_digest"] = digest
                self._save_db()
        if req["agent_role"] == "single":
            req.update(agent_mode="single", use_zip_workspace=False)
            req.setdefault("loop", True)
            req.setdefault("web_console", True)
            req.setdefault("exit_on_completion", False)
        return ws, {"workspace_dir": str(path),
                    "dut_name": req["dut_name"], "main_verilog_path": "", "use_zip_workspace": False}

    def _managed_launch_request(self, req):
        """Bind role and execution identity before using the shared command builder."""
        if req.get("agent_role") != "super":
            return req
        profile = SuperProfile.model_validate(req["profile"])
        history = Path(self._db_dir) / "task_history" / req["task_id"] / req["client_id"]
        override = profile.config_overrides()
        # The child resolves its selected workflow before choosing its backend and launch policy.
        req.update(loop_msg=req["instruction"], use_zip_workspace=False, no_history=False)
        for key in ("backend", "no_embed_tools", "exit_on_completion", "loop"):
            req.pop(key, None)
        # The workflow and explicit task overrides decide Skill; host form defaults do not.
        if "skill.use_skill" not in profile.task:
            req.pop("use_skill", None)
        else:
            req["use_skill"] = profile.task["skill.use_skill"]
        req.pop("extra_skill_path", None)
        override.update({"runtime_options.agent_mode": "multi",
                         "agent_run.agent_role": "super", "agent_run.task_id": req["task_id"],
                         "agent_run.workspace_id": req["workspace_id"], "agent_run.client_id": req["client_id"],
                         "agent_run.result_path": str(history / "run_result.json")})
        from ucagent.util.config import validate_launch_config
        context = copy.deepcopy(validate_launch_config(req.get("execution_config", {"layers": [], "overrides": []})))
        context["overrides"] = [override, *context["overrides"]]
        req["launch_config"] = context
        req.pop("override", None)
        from ucagent.util.log_files import super_log_files
        files = {}
        if req.get("output_logs"):
            workspace = self._get_workspace(req["workspace_id"])["workspace_dir"]
            files = super_log_files(req["output_logs"], workspace, req["client_id"])
        # Raw launch flags must never redirect siblings into one shared file.
        req.update(log=bool(files), log_file=files.get("system"), msg_file=files.get("messages"))
        return req

    def _archive_task(self, task):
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

    def _store_workflow_result(self, agent_id, payload):
        """Durably accept one exact, current-client receipt; verification follows actual exit."""
        result = WorkflowRunResult.model_validate(payload)
        with self._launch_lock:
            task = self._get_task(result.task_id)
            self.evidence.report(task, agent_id, result.model_dump(), registered=agent_id in self._agents)
            task["evidence_status"] = "reported"
            self._save_db()

    def _accepted_artifact(self, task_id, client_id, path):
        """Resolve only immutable, digest-verified accepted artifact versions."""
        return self.evidence.artifact(task_id, client_id, path)

    def _workflow_configuration_digest(self, req, workspace, config, override, *, config_cwd=None):
        """Use the same catalog providers and workflow context as initial Global admission."""
        from ucagent.core.multi_agent.global_agent.business import business_configuration_digest
        workflow = resolve_task_workflow(req)
        sources = pinned_application_sources(req.get("env") or {})
        providers = {item.plugin.name: item for item in (
            load_plugin(selector, check_dependencies=False)
            for selector in [*sources.values(), *req.get("application_sources", [])])}
        return business_configuration_digest(
            config, override, workspace, workflow.config_file, dut_name=req["dut_name"], config_cwd=config_cwd,
            template_context_factory=workflow.template_context_factory, config_applications=providers.values(),
            applications=req["applications"], plugin_selectors=req.get("plugin", []),
            environment=self._launch_environment(req) if req.get("owner_session_id") == "web" else None)

    def _run_relaunch(self, body, *, require_client=False):
        """Validate and archive before replacing one execution, with idempotent client fencing."""
        with self._launch_lock:
            body = dict(body)
            task_id = str(body.get("task_id") or "")
            if not task_id or body.get("workspace_id") or body.get("sub_workspace"):
                target = self._resolve_relaunch_target(task_id=task_id, workspace_id=body.get("workspace_id", ""),
                                                       sub_workspace=body.get("sub_workspace", ""))
                task_id = target["task_id"]
            current = self._tasks.get(task_id)
            if current and current.get("observed"):
                from ucagent.runtime.executions import execution_owner
                root = Path(current["workspace_dir"])
                owner = execution_owner(root)
                if owner and ("port" not in owner or current["client_id"] != owner["client_id"]):
                    identity = read_workspace_identity(root)
                    if identity and identity.get("launch"):
                        self._observe_single(root, owner, identity)
                        current = self._tasks[task_id]
            key = body.get("submission_key")
            previous = self._task_for_submission(key, body)
            if previous is not None:
                if task_id and previous["task_id"] != task_id:
                    raise ValueError("Submission belongs to a different task")
                return previous
            submitted = copy.deepcopy(body)
            expected = body.pop("expected_client_id", None)
            if (require_client and current and not expected) or (expected and (not current or current["client_id"] != expected)):
                raise StaleExecution("Refresh the task and supply its current expected_client_id before relaunch")
            workspace = self._workspaces.get((current or {}).get("workspace_id"), {})
            preparation = workspace.get("workflow_preparation", {})
            if current and preparation:
                original = current["cli_args_structured"]
                for field in ("agent_role", "task_name", "dut_name", "workflow", "workspace_id"):
                    if field in body and body[field] != current[field]:
                        raise ValueError(f"Cannot change {field} when resuming a task")
                for field in ("source_workspace", "source_config", "source_config_files", "source_manifest", "source_digest", "config_digest",
                              "source_files", "source_categories", "inputs", "application_sources", "applications"):
                    if field in body and body[field] != original.get(field):
                        raise ValueError(f"Cannot change {field} when resuming a task")
            if current and preparation and preparation.get("status") != "ready":
                blockers = self._relaunch_blockers(task_id, workspace)
                if blockers:
                    raise ValueError(" ".join(blockers))
                if not body.pop("retry_preparation", False):
                    raise ValueError("Preparation is incomplete. Use retry_preparation=true to preserve partial files in history and retry preparation.")
                req = copy.deepcopy(current["cli_args_structured"])
                req.update(body, client_id=uuid.uuid4().hex, submission_request=submitted)
                req["submission_key"] = key or uuid.uuid4().hex
                partial = Path(workspace["workspace_dir"])
                if partial.is_symlink() or (partial.exists() and (read_workspace_identity(partial) or {}).get("task_id") != task_id):
                    raise ValueError(f"Task directory already in use: {partial}")
                preparation_options(resolve_task_workflow(req), req.get("preparation", {}))
                try:
                    lease = DirectoryLease(partial / ".ucagent/controller.lock") if partial.exists() else None
                except RuntimeError as error:
                    raise StaleExecution(str(error)) from error
                try:
                    if lease:
                        declared = read_workspace_identity(partial)
                        if (not declared or declared.get("mode") != req["agent_role"]
                                or declared.get("task_id") != task_id or declared.get("workflow") != req["workflow"]
                                or declared.get("dut") != req["dut_name"] or declared.get("task_name") != req.get("task_name")):
                            raise ValueError("Partial directory no longer belongs to this task")
                    if req["agent_role"] == "super":
                        self._charge_request(req, previous=current)
                    self._archive_task(current)
                    if lease:
                        backup = Path(self._db_dir) / "task_history" / task_id / current["client_id"] / "preparation"
                        backup.parent.mkdir(parents=True, exist_ok=True)
                        partial.rename(backup)
                finally:
                    if lease:
                        lease.close()
                preparation["status"] = "pending"
                self._dispatching.add(task_id)
                try:
                    task = self._enqueue_waiting_task(req, workspace, {
                        "workspace_dir": workspace["workspace_dir"], "dut_name": req["dut_name"]})
                finally:
                    self._dispatching.discard(task_id)
                self._save_db()
                return task
            status = self._relaunch_status(task_id=task_id, workspace_id=body.get("workspace_id", ""),
                                           sub_workspace=body.get("sub_workspace", ""))
            if not status["can_relaunch"]:
                raise ValueError(status["message"])
            launch = current
            if current and current.get("resume_client_id") and current.get("task_outcome") == "cancelled":
                # Stop retains the cancelled attempt for inspection. Its overrides never ran.
                launch = self.store.execution(task_id, current["resume_client_id"])
                if launch is None:
                    raise ValueError("Previous execution unavailable. Restore its launch record before resuming.")
            req = copy.deepcopy((launch or {}).get("cli_args_structured", {}))
            req.pop("no_history", None)
            req.pop("template_overwrite", None)
            if req.get("agent_role") == "super" and "service_requests" not in req:
                raise ValueError("Missing saved service settings. Restore the task record or start a new task.")
            if "service_requests" in req:
                req.update(req.pop("service_requests"))
            if req.get("agent_role") == "single" and "config" in body:
                config = body["config"]
                if config is not None and (not isinstance(config, str) or not config.strip()):
                    raise ValueError("Supply a configuration file path or null to use the default")
                if config and req.get("source_config"):
                    candidate = Path(status["workspace"]["workspace_dir"]) / config
                    if str(candidate.resolve()) == req.get("config"):
                        body["config"] = req["config"]
                if body["config"] != req.get("config"):
                    # Only the initial source selection is bound to its staged dependency list.
                    req.pop("source_config", None)
                    req.pop("source_config_files", None)
            req.update(body, submission_request=submitted)
            req["submission_key"] = key or uuid.uuid4().hex
            # Relaunch resumes by default; neither old execution arguments nor launch defaults authorize a rewind.
            req["force_stage_index"] = body.get("force_stage_index")
            req.update(task_id=status["task_id"], workspace_id=status["workspace_id"], client_id=uuid.uuid4().hex)
            identity = read_workspace_identity(status["workspace"]["workspace_dir"])
            if identity is None:
                raise ValueError("Workspace identity is missing. Restore the original task directory before resuming.")
            # A recorded request without CLI selectors inherits applications from its config.
            if current is None:
                req = {**identity.get("launch", {}), **req}
                req.setdefault("applications", [identity["workflow"]] if identity.get("workflow") else [])
            req.setdefault("dut_name", identity.get("dut", "mission"))
            req.setdefault("selected_module", req["dut_name"])
            req = self._normalized_launch_request(req)
            if req.get("agent_role") == "super" and (current or {}).get("agent_role") != "super":
                raise ValueError("A Single task cannot be relaunched as a Super")
            elif req.get("agent_role") == "super" and req.get("config_digest"):
                digest = self._workflow_configuration_digest(
                    req, req["source_workspace"], req.get("config"), SuperProfile.model_validate(req["profile"]).config_overrides())
                if digest != req["config_digest"]:
                    raise ValueError("Business configuration changed; select the original configuration or create independent work")
            rewind = req.get("force_stage_index")
            if req.get("agent_role") == "super" and rewind is not None:
                if (type(rewind) is not int or not 0 <= rewind < len((current or {}).get("stages", []))
                        or (current or {}).get("evidence_status") != "accepted" or not body.get("instruction")):
                    raise ValueError("Reopening stages requires an accepted task, a valid force_stage_index and an explicit instruction")
            if req.get("agent_role") == "super" and (req.get("no_history") or req.get("template_overwrite")):
                raise ValueError("Relaunch must preserve existing history and templates")
            try:
                self._validated_launch_context(req)
                # A CLI controller can take ownership while Master is offline.
                lease = DirectoryLease(controller_lock(status["workspace"]["workspace_dir"], identity["mode"]))
                lease.close()
            except RuntimeError as error:
                raise StaleExecution(str(error)) from error
            # Only the child has the resolved workflow progress file and its controller lease.
            req["switch_config"] = req.get("agent_role") != "super" and "config" in body
            if req.get("agent_role") == "super":
                self._charge_request(req, previous=current)
            if current:
                self._archive_task(current)
            self._drop_finished_task_record_for_relaunch(status["task_id"])
            try:
                task = self._run_task_launch(req)
                if current and task.get("agent_role") == "single" and task.get("process_status") == "waiting":
                    task["resume_client_id"] = launch["client_id"]
            except Exception:
                if current and task_id not in self._tasks:
                    self._tasks[task_id] = current
                    current = self._tasks[task_id]
                    self._save_db()
                raise
            self._save_db()
            return task
