"""Workflow preparation, execution history and evidence within the Master task queue."""
from __future__ import annotations

from ucagent.core.locales import RESUME_FAILURE
from pathlib import Path

from ucagent.core.task.profiles import WorkflowLaunchProfile
from ucagent.runtime.management.settings import child_launch_context


class ManagedWorkflowMixin:
    """Extend existing tasks with preparation and durable results, without a second scheduler."""

    def _charge_request(self, req, *, previous=None):
        self.management.charge(req, previous=previous)

    def workflow_source_roots(self):
        return self.management.workflow_source_roots()

    def _refresh_workflow_tasks(self):
        self.management.refresh()

    def _workflow_launch_context(self, req, ws):
        """Validate the shared task identity and prepared plugin assets."""
        path = self.management.prepared_workspace(req, ws)
        preparation = ws.get("workflow_preparation")
        # Web uploads may already be released. Pin the staged business settings on first dispatch.
        if req["agent_role"] == "super" and ("config_digest" in preparation or req.get("submission_source") == "web"):
            digest = self._workflow_configuration_digest(
                req, str(path), req.get("config"), WorkflowLaunchProfile.model_validate(req["profile"]).config_overrides("multi"),
                config_cwd=path)
            if preparation.get("config_digest", digest) != digest:
                raise ValueError("Business configuration changed; restore the original configuration or create a new task")
            if "config_digest" not in preparation:
                preparation["config_digest"] = digest
                self._save_db()
        if req["agent_role"] == "single":
            req.update(agent_mode="single", use_zip_workspace=False)
        return ws, {"workspace_dir": str(path),
                    "dut_name": req["dut_name"], "use_zip_workspace": False}

    def _managed_launch_request(self, req, *, preview=False):
        """Bind role and execution identity before using the shared command builder."""
        if req.get("agent_role") not in {"single", "super"}:
            return req
        history = Path(self._db_dir) / "task_history" / req["task_id"] / req["client_id"]
        if req["agent_role"] == "single" and (not req.get("workflow") or req.get("auxiliary_workflow")):
            # Attach to this execution without issuing a primary workflow receipt,
            # while preserving Master's managed_defaults and worker execution_config.
            context = child_launch_context(req, result_path=None)
            context["overrides"].append({"agent_run.client_id": req["client_id"]})
            req["launch_config"] = context
            return req
        req["launch_config"] = child_launch_context(req, result_path=history / "run_result.json")
        if req["agent_role"] == "single":
            if req.get("owner_session_id"):
                for key in ("backend", "loop", "embed_tools", "exit_on_completion", "use_skill", "override"):
                    req.pop(key, None)
                req.update(loop_msg=req["instruction"], web_console=False, tui=False, human=False)
            return req
        if req.get("resume_parent") and req.get("submission_request", {}).get("owner_session_id"):
            # Global sends guidance only after the restored gate is visible. Keep the saved loop intent.
            req["launch_config"]["overrides"].append({"multi.super.execution.loop": False})
        profile = WorkflowLaunchProfile.model_validate(req["profile"])
        # The child resolves its selected workflow before choosing its backend and launch policy.
        req.update(loop_msg=None if req.get("resume_parent") else req["instruction"], use_zip_workspace=False)
        for key in ("agent_mode", "backend", "embed_tools", "exit_on_completion", "loop"):
            req.pop(key, None)
        # The workflow and explicit task overrides decide Skill; host form defaults do not.
        if "skill.enabled" not in profile.task:
            req.pop("use_skill", None)
        else:
            req["use_skill"] = profile.task["skill.enabled"]
        req.pop("extra_skill_path", None)
        req.pop("override", None)
        from ucagent.util.log_files import super_log_files
        files = {}
        if preview and (req.get("log") or req.get("log_file") or req.get("msg_file")):
            from ucagent.util.log_files import task_log_settings
            files = task_log_settings(Path("log") / req["task_id"] / req["client_id"], req["task_id"], req)
        elif req.get("output_logs"):
            workspace = self._get_workspace(req["workspace_id"])["workspace_dir"]
            files = super_log_files(req["output_logs"], workspace, req["client_id"])
        # Raw launch flags must never redirect siblings into one shared file.
        req.update(log=bool(files), log_file=files.get("system"), msg_file=files.get("messages"))
        if req.get("resume_parent") and req.get("client_launch"):
            req["client_launch"].update(log=req["log"], log_file=req["log_file"], msg_file=req["msg_file"])
        return req

    def _archive_task(self, task):
        self.management.archive_task(task)

    def _store_workflow_result(self, agent_id, payload):
        self.management.report_result(agent_id, payload)

    def _accepted_artifact(self, task_id, client_id, path):
        return self.management.artifact(task_id, client_id, path)

    def _workflow_configuration_digest(self, req, workspace, config, override, *, config_cwd=None):
        return self.management._workflow_configuration_digest(
            req, workspace, config, override, config_cwd=config_cwd,
            environment=self._launch_environment(req) if req.get("submission_source") == "web" else None)

    def _run_relaunch(self, body, *, require_client=False, preview=False, local_source=False):
        from ucagent.runtime.task_contracts import StaleExecution
        try:
            return self.management.relaunch(
                body, preview=preview, require_client=require_client, local_source=local_source,
                normalize=self._normalized_launch_request,
                validate=self._validated_launch_context, launch=self._run_task_launch,
                probe=self._probe_single, refresh=self._refresh_task_states,
                remember_agent=self._remember_task_launch_agent, agent_status=self._agent_status)
        except StaleExecution as error:
            raise StaleExecution(f"{RESUME_FAILURE}{error}") from error
        except (ValueError, OSError, RuntimeError) as error:
            raise ValueError(f"{RESUME_FAILURE}{error}") from error
