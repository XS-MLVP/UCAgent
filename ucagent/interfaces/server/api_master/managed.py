"""Workflow preparation, execution history and evidence within the Master task queue."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import time
import uuid

from ucagent.core.multi_agent.global_agent.contracts import WorkflowRunResult
from ucagent.core.multi_agent.global_agent.session_contracts import SuperProfile
from ucagent.core.plugins import load_plugin, pinned_application_sources
from ucagent.runtime.workspace_preparation import PreparationJob, resolve_task_workflow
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
        # A key-only retry may reconcile a lost response; supplied fields must retain their original meaning.
        for name, value in request.items():
            if name in submitted and name != "client_id" and value != submitted[name]:
                raise ValueError(f"Submission key conflicts with the original {name}")
        current = self._tasks.get(previous["task_id"])
        if current is None:
            raise ValueError("This submission belongs to a removed task; inspect its execution history")
        return current

    def _workflow_source_exclusions(self, req):
        """Exclude owned output trees while allowing explicit continuation from a business workspace."""
        source = Path(req["source_workspace"]).resolve()
        candidates = [Path(self.workspace).resolve() / "log",
                      *(Path(row["workspace_dir"]).resolve() for row in self._workspaces.values())]
        output = (Path(self.workspace) / (req.get("base_root") or self.workspace)).resolve()
        if output != Path(self.workspace).resolve():
            candidates.append(output)
        owner = Path(req["owner_session_id"])
        if owner.is_absolute() and owner.is_relative_to(Path(self.workspace).resolve()):
            candidates.append(owner)
        from ucagent.util.log_files import log_source_exclusions
        return ([path for path in candidates if not source.is_relative_to(path)]
                + log_source_exclusions(req.get("output_logs", {})))

    def _workflow_submit(self, req):
        """Reserve one durable task before asynchronous preparation of a new workspace."""
        key = req.get("submission_key")
        if not isinstance(key, str) or not key:
            raise ValueError("Workflow launch requires a submission_key")
        previous = self._task_for_submission(key, req)
        if previous is not None:
            return previous
        req["submission_request"] = copy.deepcopy({name: value for name, value in req.items() if name != "submission_request"})
        if req["launch_mode"] != "process":
            raise ValueError("Managed workflows currently require the verified local process executor")
        if req.get("no_history") or req.get("template_overwrite"):
            raise ValueError("Managed workflows preserve progress; no_history/template_overwrite are not allowed")
        from ucagent.core.multi_agent.global_agent.session_contracts import SuperRequest
        spec = SuperRequest.model_validate({key: value for key, value in req.items() if key in SuperRequest.model_fields})
        workflow = resolve_task_workflow(req)
        if set(spec.inputs) != set(workflow.inputs):
            raise ValueError(f"Workflow requires exactly these inputs: {sorted(workflow.inputs)}")
        source = (Path(self.workspace) / req["source_workspace"]).resolve(strict=True)
        req["source_workspace"] = str(source)
        allowed = [Path(self.workspace).resolve(), *[(Path(self.workspace) / p).resolve() for p in self.cfg.get_value("multi.global.policy.workspace_roots", [])]]
        if not source.is_dir() or not any(source.is_relative_to(root) for root in allowed):
            raise ValueError("Workflow source must be inside the management root or an allowed workspace root")
        for target, ref in req.get("inputs", {}).items():
            self._accepted_artifact(ref["task_id"], ref["client_id"], ref["path"])
        SuperProfile.model_validate(req["profile"])
        manifest = preparation_manifest(source, self._workflow_source_exclusions(req))
        digest = preparation_digest(manifest, config=req.get("config"), source=source)
        if ((req.get("source_manifest") is not None and req["source_manifest"] != manifest)
                or (req.get("source_digest") is not None and req["source_digest"] != digest)):
            raise ValueError("Source inputs changed before admission; submit the updated inputs again")
        req.update(source_manifest=manifest, source_digest=digest)
        ws = self._create_workspace(base_root=req.get("base_root"))
        req.update(workspace_id=ws["workspace_id"], task_id=ws["task_id"], use_zip_workspace=False)
        req.setdefault("task_name", f"{req['dut_name']} · {req['workflow'].split(':')[-1]}")
        req.setdefault("selected_module", req["dut_name"])
        ws["workflow_preparation"] = {"status": "pending", "workflow": req["workflow"],
            "source_workspace": str(source), "options": req.get("preparation", {}), "outputs": list(workflow.outputs)}
        ws["launch_status"] = "launched"
        task = self._enqueue_waiting_task(req, ws, {"workspace_dir": ws["workspace_dir"], "dut_name": req["dut_name"]})
        self._save_db()
        return task

    def _prepare_workflow_task(self, task, req):
        """Run plugin preparation under the Master task's existing queue reservation."""
        ws = self._get_workspace(req["workspace_id"])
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
        job = PreparationJob(resolve_task_workflow(req), req["source_workspace"], ws["picker_workspace"],
                             req["dut_name"], req.get("preparation", {}), inputs=inputs,
                             timeout=req.get("preparation_timeout", 900), progress=progress, managed=True,
                             excluded_paths=excluded, source_manifest=req.get("source_manifest"), log_path=log_path)
        Path(ws["workspace_dir"]).mkdir(parents=True, exist_ok=True)
        self._write_launch_tmp_marker(ws["workspace_dir"], workspace_id=ws["workspace_id"], task_id=task["task_id"])
        task["preparation_log_path"] = str(job.log_path)
        self._preparation_jobs[task["task_id"]] = job
        task["process_status"] = "preparing"
        ws["workflow_preparation"]["status"] = "preparing"
        self._save_db()
        job.thread.start()

    def _refresh_workflow_tasks(self):
        """Publish drained preparation and verified exit results before dispatching more work."""
        with self._launch_lock:
            for task_id, job in list(self._preparation_jobs.items()):
                if not job.done.is_set():
                    continue
                task = self._tasks[task_id]
                ws = self._get_workspace(task["workspace_id"])
                self._preparation_jobs.pop(task_id)
                if job.error or job.cancelled.is_set():
                    task.update(process_status="stopped" if job.cancelled.is_set() else "failed",
                                task_outcome="cancelled" if job.cancelled.is_set() else "failed",
                                error=str(job.error or "Preparation cancelled"), finished_at=time.time())
                    task["preparation_failure"] = {"phase": job.phase, "exit_code": job.exit_code,
                        "log_path": str(job.log_path),
                        "next_action": "Ask the operator to inspect Task preparation logs and correct the preparation failure, then explicitly retry with retry_preparation=true."}
                    ws["workflow_preparation"]["status"] = "failed"
                else:
                    ws["workflow_preparation"]["status"] = "ready"
                    task["process_status"] = "waiting"
                self._save_db()
            for task in list(self._tasks.select(evidence="pending")):
                if task.get("agent_role") != "super" or task.get("process_status") not in {"stopped", "failed"}:
                    continue
                if task.get("evidence_status") in {"accepted", "rejected", "missing"}:
                    continue
                ws = self._get_workspace(task["workspace_id"])
                client = self._agents.get(task["client_id"], {})
                task.update(self.evidence.finalize(task, ws, client))
                self._archive_task(task)
                self._save_db()

    def _workflow_launch_context(self, req, ws):
        """Validate prepared plugin assets independently of Picker's compile status."""
        preparation = ws["workflow_preparation"]
        if preparation.get("status") != "ready" or preparation.get("workflow") != req.get("workflow"):
            raise ValueError("Workflow workspace preparation is not ready or does not match")
        if req.get("no_history") or req.get("template_overwrite"):
            raise ValueError("Original workspace continuation cannot disable history or overwrite templates")
        path = Path(ws["picker_workspace"])
        if not path.is_dir():
            raise ValueError("Prepared workflow workspace is missing")
        for other in self._live_tasks():
            if other.get("task_id") == ws["task_id"]:
                continue
            if other.get("process_status") in {"preparing", "starting", "running", "stopping", "unknown"}:
                other_ws = self._workspaces.get(other.get("workspace_id"), {})
                if Path(other_ws.get("picker_workspace", other.get("workspace_dir", ""))).resolve() == path.resolve():
                    raise ValueError("Workspace already has a writable executor")
        return ws, {"workspace_dir": ws["workspace_dir"], "picker_workspace": str(path),
                    "dut_name": req["dut_name"], "main_verilog_path": "", "use_zip_workspace": False}, {}, "ready"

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
        override.update({"runtime_options.agent_mode": "multi", "runtime_options.workflow_handoff_enabled": False,
                         "agent_run.agent_role": "super", "agent_run.task_id": req["task_id"],
                         "agent_run.workspace_id": req["workspace_id"], "agent_run.client_id": req["client_id"],
                         "agent_run.result_path": str(history / "run_result.json")})
        from ucagent.util.config import validate_launch_config
        context = copy.deepcopy(validate_launch_config(req.get("execution_config", {"layers": [], "overrides": []})))
        context["overrides"] = [override, *context["overrides"]]
        req["launch_config"] = context
        req.pop("override", None)
        from ucagent.util.log_files import super_log_files
        files = super_log_files(req.get("output_logs", {}), req["task_id"], req["client_id"])
        # Raw launch flags must never redirect siblings into one shared file.
        req.update(log=bool(files), log_file=files.get("system"), msg_file=files.get("messages"))
        return req

    def _archive_task(self, task):
        """Save an execution snapshot before replacement, leaving its original logs intact."""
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

    def _workflow_configuration_digest(self, req, workspace, config, override):
        """Use the same catalog providers and workflow context as initial Global admission."""
        from ucagent.core.multi_agent.global_agent.business import business_configuration_digest
        workflow = resolve_task_workflow(req)
        sources = pinned_application_sources(req.get("env") or {})
        providers = {item.plugin.name: item for item in (
            load_plugin(selector, check_dependencies=False)
            for selector in [*sources.values(), *req.get("application_sources", [])])}
        return business_configuration_digest(
            config, override, workspace, workflow.config_file, dut_name=req["dut_name"],
            template_context_factory=workflow.template_context_factory, config_applications=providers.values(),
            applications=req["applications"], plugin_selectors=req.get("plugin", []))

    def _validate_workflow_continuation(self, req, status):
        """Validate an existing Web or standalone workspace before adding Super orchestration."""
        info = status["ucagent_info"]
        ws = self._get_workspace(status["workspace_id"])
        saved = (status.get("task") or {}).get("workflow") or info.get("workflow_ref")
        if not saved:
            from ucagent.core.plugins import resolve_default_task_workflow
            selected = resolve_default_task_workflow(info.get("config_file") or None,
                                                     workspace=ws["picker_workspace"])
            if not selected or Path(selected).resolve() != Path(resolve_task_workflow(req).config_file).resolve():
                raise ValueError("Saved workspace workflow cannot be matched; select its original workflow/configuration")
        elif saved != req["workflow"]:
            raise ValueError("Existing workspace belongs to a different workflow")
        dut = info.get("dut_name") or status.get("compile", {}).get("dut_name")
        if dut != req["dut_name"]:
            raise ValueError("Existing workspace belongs to a different DUT")
        config = info.get("config_file")
        if config:
            baseline = ((status.get("task") or {}).get("cli_args_structured") or {}).get("override", {})
            saved_digest = self._workflow_configuration_digest(req, ws["picker_workspace"], config, baseline)
            requested_digest = self._workflow_configuration_digest(
                req, ws["picker_workspace"], req.get("config"), req.get("override", {}))
            if saved_digest != requested_digest:
                raise ValueError("Continuation must use the original business configuration")
        if req.get("inputs") or req.get("preparation"):
            raise ValueError("Existing workspace continuation cannot replace prepared inputs or preparation options")
        if not info.get("exists") or info.get("load_error"):
            raise ValueError("Existing workspace has no valid saved stage progress")

    def _run_relaunch(self, body):
        """Validate and archive before replacing one execution, with idempotent client fencing."""
        with self._launch_lock:
            body = dict(body)
            task_id = str(body.get("task_id") or "")
            current = self._tasks.get(task_id)
            key = body.get("submission_key")
            previous = self._task_for_submission(key, body)
            if previous is not None:
                if task_id and previous["task_id"] != task_id:
                    raise ValueError("Submission belongs to a different task")
                return previous
            submitted = copy.deepcopy(body)
            expected = body.pop("expected_client_id", None)
            if current and expected and current["client_id"] != expected:
                raise ValueError("Stale client_id; inspect the current task before relaunch")
            workspace = self._workspaces.get((current or {}).get("workspace_id"), {})
            preparation = workspace.get("workflow_preparation", {})
            if current and preparation and preparation.get("status") != "ready":
                blockers = self._relaunch_blockers(task_id, workspace)
                if blockers:
                    raise ValueError(" ".join(blockers))
                if not body.pop("retry_preparation", False):
                    raise ValueError("Preparation is incomplete. Use retry_preparation=true to preserve partial files in history and retry preparation.")
                req = copy.deepcopy(current["cli_args_structured"])
                req.update(body, client_id=uuid.uuid4().hex, submission_request=submitted)
                req["submission_key"] = key or uuid.uuid4().hex
                self._charge_request(req, previous=current)
                self._archive_task(current)
                partial = Path(workspace["picker_workspace"])
                if partial.exists():
                    backup = Path(self._db_dir) / "task_history" / task_id / current["client_id"] / "preparation"
                    partial.rename(backup)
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
                                           sub_workspace=body.get("sub_workspace") or body.get("sub_worspace", ""))
            if not status["can_relaunch"]:
                raise ValueError(status["message"])
            req = copy.deepcopy((current or {}).get("cli_args_structured", {}))
            req.pop("no_history", None)
            req.pop("template_overwrite", None)
            # Original submissions also recover intent for records predating service_requests.
            services = req.get("service_requests")
            if services is None and req.get("agent_role") == "super":
                services = {name: req.get("submission_request", {}).get(name) for name in
                            ("export_cmd_api", "web_terminal", "web_console")}
            if services is not None:
                services = {**services, **{name: body[name] for name in services if name in body}}
                req.update(services, service_requests=services)
            req.update(body, submission_request=submitted)
            # Relaunch resumes by default; neither old execution arguments nor launch defaults authorize a rewind.
            req["force_stage_index"] = body.get("force_stage_index")
            req.update(task_id=status["task_id"], workspace_id=status["workspace_id"], client_id=uuid.uuid4().hex)
            compile_info = status.get("compile", {})
            info = status.get("ucagent_info", {})
            if "applications" in info:
                req.setdefault("applications", info["applications"])
            req.setdefault("dut_name", compile_info.get("dut_name") or info.get("dut_name") or info.get("DUT"))
            req.setdefault("selected_module", compile_info.get("selected_module") or info.get("selected_module") or req.get("dut_name"))
            req.setdefault("config", info.get("config_file") or None)
            req.setdefault("main_verilog_path", compile_info.get("main_verilog_path") or "")
            req.setdefault("picker_args", list(compile_info.get("picker_extra_args") or []))
            if compile_info.get("simulator"):
                req.setdefault("simulator", compile_info["simulator"])
            if status.get("workspace_source") == "ucagent_info":
                req["_relaunch_from_ucagent_info"] = True
            req = self._normalized_launch_request(req)
            if req.get("agent_role") == "super" and (current or {}).get("agent_role") != "super":
                self._validate_workflow_continuation(req, status)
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
            self._validated_launch_context(req)
            if req.get("agent_role") != "super" and body.get("config"):
                # Web's explicit configuration switch retains its existing progress backups.
                self._switch_relaunch_ucagent_info_config(self._get_workspace(status["workspace_id"]), body["config"])
            if req.get("agent_role") == "super":
                self._charge_request(req, previous=current)
            if current:
                self._archive_task(current)
            self._drop_finished_task_record_for_relaunch(status["task_id"])
            try:
                task = self._run_task_launch(req)
            except Exception:
                if current and task_id not in self._tasks:
                    self._tasks[task_id] = current
                    current = self._tasks[task_id]
                    self._save_db()
                raise
            self._save_db()
            return task
