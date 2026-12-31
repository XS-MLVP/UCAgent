"""Execution discovery, offline progress and fenced continuation of a numbered task."""
from __future__ import annotations

import copy
import logging
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
import uuid

from ucagent.core.task.contracts import YAML_WORKFLOW
from ucagent.core.task.profiles import WorkflowLaunchProfile
from ucagent.core.plugins import load_plugin, pinned_application_sources
from ucagent.runtime.executions import execution_owner, run_directory, saved_snapshot
from ucagent.runtime.task_contracts import StaleExecution, TaskUnavailable, safe_task_name, validate_relaunch_fields, workflow_mode
from ucagent.runtime.workspace_preparation import resolve_task_workflow
from ucagent.util.persistence import DirectoryLease
from ucagent.util.progress import read_progress, runtime_progress_path, switch_progress_config
from ucagent.util.workspace_identity import workspace_role, controller_lock, is_numbered_task_id, read_workspace_identity


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _client_launch_continuation(saved, body, *, has_saved_stages=False):
    """Retain the task's CLI tools and configuration without replaying a terminal session."""
    from ucagent.runtime.management.settings import single_overrides
    launch = copy.deepcopy(saved["client_launch"])
    # The private control endpoint remains available for an interactive task.
    # No submitting terminal exists to acknowledge a TUI on a restart by ID.
    interactive = launch["interface"] != "none"
    launch.update(interface="console" if interactive else "none", completion_nonce=None,
                  commands=[], service_commands=[], web_console_session=None)
    launch["services"] = [s for s in launch["services"] if s in {"mcp", "http"}]
    options = launch["task_options"]
    if has_saved_stages:
        # Saved stages_info owns effective skip state after the first persist; do not replay old startup flags.
        options["stage_skip_list"] = []
        options["stage_unskip_list"] = []
    if saved["agent_role"] == "single":
        changes = single_overrides({**body, "agent_role": "single"})
        if changes:
            options["cfg_override"] = [*(options.get("cfg_override") or ()), changes]
    return launch


def continuation_request(admission, body, status, current, original, normalize=None):
    """Resolve an attempt without allocating an execution, taking a lease or running preparation."""
    body = copy.deepcopy(body)
    # Carry task inputs and operator policy forward, never another execution's
    # credentials, CLI flags, service ports, stage selection or startup commands.
    saved = (original or {}).get("cli_args_structured", {})
    if (current or {}).get("agent_role") == "super":
        if saved.get("agent_role") != "super" or original.get("task_id") != status["task_id"]:
            raise ValueError("Invalid Super launch record. Restore the original execution.")
        from ucagent.runtime.management.resume import prepare_resume
        from ucagent.runtime.management.command import default_environment, launch_environment
        prepare_resume(body, original, status["workspace"]["workspace_dir"],
                       launch_environment(saved, default_environment(admission.cfg)), cfg=admission.cfg)
    durable = {
        "resume_state",
        "agent_role", "task_name", "dut_name", "workflow", "applications",
        "application_sources", "source_workspace", "source_files", "source_categories", "source_config",
        "source_config_files", "config_root", "source_manifest", "source_digest", "inputs", "input_bundles", "preparation",
        "config", "config_digest", "business_key", "execution_config", "execution_policy",
        "owner_session_id", "request_id", "profile", "launch_profile", "instruction", "resources",
        "preparation_timeout", "failure_count", "launch_mode", "service_requests", "output_logs",
        "submission_source", "env", "plugin",
    }
    # Super settings come from the resolved snapshot. Single retains its own launch flags.
    if saved.get("agent_role") != "super":
        durable.update({"override", "output", "backend", "use_skill"})
        if not body.get("client_launch") and not saved.get("client_launch"):
            durable.update({"loop", "exit_on_completion", "embed_tools"})
            if saved.get("submission_source") == "web":
                durable.add("log")
                if body.get("log") is not False:
                    durable.update({"log_file", "msg_file"})
    if not body.get("client_launch") and not saved.get("client_launch"):
        durable.update({"mcp_server", "mcp_server_no_file_tools", "mcp_server_host", "mcp_server_port"})
    req = {key: copy.deepcopy(value) for key, value in saved.items() if key in durable}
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
            req.pop("config_root", None)
    saved_stages = read_progress(runtime_progress_path(status["workspace"]["workspace_dir"])).get("stages_info")
    has_saved_stages = isinstance(saved_stages, dict) and bool(saved_stages)
    if not body.get("client_launch") and saved.get("client_launch") and (
            saved.get("agent_role") == "single" or saved.get("workflow") == YAML_WORKFLOW):
        environment = {**saved.get("task_environment", {}), "UCAGENT_OBSERVER_ID": None}
        req.update(client_launch=_client_launch_continuation(saved, body, has_saved_stages=has_saved_stages),
                   task_environment=environment)
    if not has_saved_stages and not body.get("client_launch"):
        initial_options = saved.get("client_launch", {}).get("task_options", {})
        for req_key, opt_key in (("skip", "stage_skip_list"), ("unskip", "stage_unskip_list")):
            if req_key not in body and req_key not in req:
                values = initial_options.get(opt_key) or saved.get(req_key)
                if values:
                    req[req_key] = list(values)
    req.update(copy.deepcopy(body))
    if req.get("workflow"):
        admission.check_catalog(req, local_source=bool(req.get("client_launch")))
    admission.apply_policy(req)
    # Relaunch resumes by default; neither old execution arguments nor launch defaults authorize a rewind.
    req["force_stage_index"] = body.get("force_stage_index")
    req.update(task_id=status["task_id"], workspace_id=status["workspace_id"])
    identity = read_workspace_identity(status["workspace"]["workspace_dir"])
    if identity is None:
        raise ValueError("Workspace identity is missing. Restore the original task directory before resuming.")
    # A recorded request without CLI selectors inherits applications from its config.
    if current is None:
        req = {**identity.get("launch", {}), **req}
        req.setdefault("applications", [identity["workflow"]])
        req.setdefault("workflow", identity["workflow"])
    req.setdefault("agent_role", workspace_role(identity))
    req.setdefault("task_name", identity.get("task_name"))
    req.setdefault("dut_name", identity.get("dut", "mission"))
    req.setdefault("instruction", req.get("workflow") or req["dut_name"])
    if normalize:
        req = normalize(req)
    if req.get("agent_role") != workspace_role(identity):
        raise ValueError(f"Cannot change the mode of a {workspace_role(identity).title()} task")
    if req.get("agent_role") == "super" and (current or {}).get("agent_role") != "super":
        raise ValueError("A Single task cannot be relaunched as a Super")
    elif req.get("config_digest") and req.get("profile") is not None:
        digest = TaskContinuation._workflow_configuration_digest(
            req, req["source_workspace"], req.get("config"), WorkflowLaunchProfile.model_validate(req["profile"]).config_overrides(
                workflow_mode(req["agent_role"])))
        if digest != req["config_digest"]:
            raise ValueError("Business configuration changed; select the original configuration or create independent work")
    if req.get("workflow"):
        from ucagent.runtime.management.settings import check_execution_settings
        check_execution_settings(status["workspace"]["workspace_dir"], admission.cfg, req)
    return req, identity


def continuation_preview(req, path):
    """Project only the effective choices for this attempt, without private launch inputs."""
    from ucagent.runtime.management.resume import public_settings
    settings = public_settings(req.get("resume_state")) if req["agent_role"] == "super" else {}
    return {**settings, **req["effective_settings"],
            "force_stage_index": req.get("force_stage_index"), "agent_mode": workflow_mode(req["agent_role"]),
            "task_id": req["task_id"], "workspace_dir": str(path), "dut_name": req["dut_name"],
            "workflow": req.get("auxiliary_workflow") or req["workflow"],
            "applications": req.get("client_launch", req)["applications"], "launch_mode": req["launch_mode"]}


class TaskContinuation:
    """Management owns selection, validation, archival and execution replacement."""

    def _local_single(self, root, identity, *, persist=True):
        """Bind only a prepared direct child to its own number, never a source root."""
        if (root.parent != Path(self.workspace) or root.is_symlink() or not identity
                or identity.get("agent_mode") != "single" or identity.get("prepared") is not True):
            raise ValueError("Select a prepared Single task under the management root")
        task_id = identity["task_id"]
        with self.admission_lock, self.workspaces_lock:
            ws = self._workspaces.get(task_id)
            if ws:
                if ws["workspace_dir"] != str(root) or ws.get("agent_role") != "single":
                    raise ValueError(f"{task_id} already belongs to a different workspace")
                return ws
            if task_id in self._tasks:
                raise ValueError(f"{task_id} already belongs to another execution")
            now = time.time()
            ws = {
                "task_id": task_id, "workspace_id": task_id, "workspace_dir": str(root),
                "agent_role": "single", "task_name": identity.get("task_name"), "base_root": self.workspace,
                "materialized": True, "materialized_at": now, "launch_status": "launched",
                "last_seen": now, "created_at": now,
            }
            if not persist:
                return ws
            self._workspaces[task_id] = ws
            return self._workspaces[task_id]

    def discover_singles(self, probe):
        """Observe local CLI executions without taking ownership or a queue slot."""
        for path in Path(self.workspace).iterdir():
            if not is_numbered_task_id(path.name.partition("@")[0]) or path.is_symlink():
                continue
            try:
                identity = read_workspace_identity(path)
                if (identity and identity.get("agent_mode") == "single" and identity.get("prepared") is True
                        and identity.get("launch")):
                    owner = execution_owner(path)
                    if owner and owner["role"] == "single":
                        self._observe_single(path, owner, identity, probe)
            except (KeyError, OSError, ValueError, TaskUnavailable) as error:
                logging.getLogger(__name__).warning("Cannot read Single %s: %s", path, error)

    def _observe_single(self, root, owner, identity, probe):
        """Publish one identity per task. Endpoint passwords stay in private execution storage."""
        task_id = identity["task_id"]
        live = "port" in owner
        status = "running" if live else "stopped"
        client = owner["client_id"]
        current = self._tasks.get(task_id)
        if current and "deleting" in current:
            return
        if current and not current.get("observed"):
            if not self._task_is_finished(current):
                return
            if current["client_id"] == client:
                # Recover an exit missed while Master was offline without replacing its launch record.
                if not live and not current.get("runtime_snapshot") and current.get("started_at"):
                    with self.admission_lock:
                        current = self._tasks.get(task_id)
                        if (current and current["client_id"] == client and self._task_is_finished(current)
                                and current.get("workspace_dir") == str(root) and not current.get("runtime_snapshot")
                                and (run_directory(root, client) / "display.json").is_file()):
                            self.archive_task(current)
                return
        if not live and current and current["client_id"] == client and current.get("runtime_snapshot", {}).get("final"):
            return
        saved = saved_snapshot(root, client)
        if saved["captured_at"] < identity["created_at"]:
            return
        if live:
            if probe is None:
                raise StaleExecution("An active controller must be checked before resuming")
            state = probe(owner)
            if (state["task_id"], state["client_id"]) != (task_id, client):
                raise ValueError("Single controller identity mismatch")
            snapshot = {field: state[field] for field in (
                "instance", "execution", "stage_index", "stage_count", "recovery", "workflow", "stages"
            ) if field in state}
        else:
            snapshot = saved
        with self.admission_lock:
            # A request can finish after a different CLI run has acquired the lease.
            if execution_owner(root) != owner:
                return
            self._local_single(root, identity)
            current = self._tasks.get(task_id)
            if current and ("deleting" in current or not current.get("observed") and not self._task_is_finished(current)):
                return
            if (current and current["client_id"] == client and current["process_status"] == status
                    and current["runtime_snapshot"] == snapshot):
                return
            if not current or current["client_id"] != client:
                # A queued or failed resume never takes the controller lease. The offline
                # owner still points at the archived execution, not a fresh CLI run.
                if not live and self.store.execution(task_id, client) is not None:
                    return
                if current:
                    self.store.archive(current)
                self._archive_offline_singles(root, identity, client)
            settings = {**identity["launch"], "agent_role": "single", "task_name": identity.get("task_name")}
            if settings.get("applications"):
                settings["workflow"] = identity["workflow"]
            self._tasks[task_id] = {
                "task_id": task_id, "workspace_id": task_id, "workspace_dir": str(root), "observed": True,
                "client_id": client, "agent_role": "single", "task_name": identity.get("task_name"),
                "dut_name": identity["dut"], "workflow": snapshot.get("workflow") or identity["workflow"],
                "launch_mode": "process", "process_status": status, "created_at": saved["captured_at"],
                "runtime_snapshot": snapshot, "cli_args_structured": {**settings, "agent_mode": "single",
                    "dut_name": identity["dut"], "use_zip_workspace": False, "loop": True},
                "cmd_api": {"enabled": True, "status": status}, "terminal_api": {}, "web_console": {},
            }
            if not live:
                self.store.archive(self._tasks[task_id])
            self.flush()

    def _archive_offline_singles(self, root, identity, client):
        """Recover missed CLI runs once per owner change, without reviving an earlier workspace at this path."""
        task_id = identity["task_id"]
        for path in run_directory(root, client).parent.iterdir():
            if path.name == client or path.is_symlink() or not path.is_dir():
                continue
            previous = self.store.execution(task_id, path.name)
            if previous and (not previous.get("observed") or self._task_is_finished(previous)):
                continue
            try:
                saved = saved_snapshot(root, path.name)
                if saved["captured_at"] < identity["created_at"] or saved.get("agent_role") != "single":
                    continue
                self.store.archive({
                    "task_id": task_id, "workspace_id": task_id, "workspace_dir": str(root),
                    "agent_role": "single", "observed": True, "client_id": path.name,
                    "workflow": saved.get("workflow") or identity["workflow"], "dut_name": identity["dut"],
                    "task_name": identity.get("task_name"), "created_at": saved["captured_at"],
                    "process_status": "stopped", "runtime_snapshot": saved,
                })
            except (KeyError, OSError, ValueError) as error:
                logging.getLogger(__name__).warning("Cannot read Single execution %s: %s", path, error)

    def _task_is_finished(self, task: Optional[Dict[str, Any]]) -> bool:
        if not task:
            return False
        status = str(task.get("process_status") or "").strip().lower()
        return status in {"stopped", "failed"}

    def _task_workspace_path(self, ws: Dict[str, Any]) -> str:
        path = ws["workspace_dir"]
        return os.path.abspath(path) if path else ""

    def _relaunch_ucagent_info_path(self, ws: Dict[str, Any]) -> str:
        """Report the last execution's actual workspace and workflow-selected progress file."""
        root = Path(ws["workspace_dir"])
        return runtime_progress_path(root)

    def _relaunch_info_dut_name(self, info: Dict[str, Any]) -> str:
        value = info.get("dut_name")
        if value is None:
            return ""
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Workflow progress requires a nonempty dut_name")
        return safe_task_name(value.strip(), "DUT")

    def _relaunch_identity_from_info(self, info: Dict[str, Any]) -> Dict[str, Any]:
        identity: Dict[str, Any] = {}
        if not isinstance(info, dict):
            return identity
        dut_name = self._relaunch_info_dut_name(info)
        if dut_name:
            identity["dut_name"] = dut_name
        for key in ("task_id", "workspace_id"):
            value = str(info.get(key) or "").strip()
            if value:
                identity[key] = value
        return identity

    def _relaunch_identity_from_workspace(self, ws: Dict[str, Any], base_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        identity = self._relaunch_identity_from_info(base_info or {})
        metadata = read_workspace_identity(ws["workspace_dir"])
        if metadata and metadata.get("dut"):
            identity.update(dut_name=metadata["dut"])
        for key in ("task_id", "workspace_id"):
            value = str(ws.get(key) or "").strip()
            if value and key not in identity:
                identity[key] = value
        return identity

    def _load_relaunch_ucagent_info(self, ws: Dict[str, Any]) -> Dict[str, Any]:
        info_path = ""
        data: Dict[str, Any] = {}
        load_error = ""
        try:
            info_path = self._relaunch_ucagent_info_path(ws)
            data = read_progress(info_path)
        except (OSError, ValueError) as exc:
            # Status must still allow restarting a stale runtime to regenerate its snapshot.
            load_error = str(exc)
        exists = bool(info_path and os.path.isfile(info_path))
        config_file = str(data.get("config_file") or "").strip()
        dut_name = self._relaunch_info_dut_name(data)
        return {
            "exists": exists,
            "path": info_path,
            "workflow_ref": str(data.get("workflow_ref") or ""),
            **({"applications": data["applications"]} if "applications" in data else {}),
            "config_file": config_file,
            "dut_name": dut_name,
            "task_id": str(data.get("task_id") or "").strip(),
            "workspace_id": str(data.get("workspace_id") or "").strip(),
            "stage_index": data.get("stage_index"),
            "all_completed": data.get("all_completed"),
            "load_error": load_error,
        }

    def _switch_relaunch_ucagent_info_config(
        self,
        ws: Dict[str, Any],
        target_config: str = "",
    ) -> Dict[str, Any]:
        """Manually switch the last execution's checkpoint only while it is offline."""
        root = Path(ws["workspace_dir"])
        if not root.is_dir() or root.is_symlink() or root.parent != Path(self.workspace):
            raise ValueError("Workspace is missing or outside this management root")
        if ws.get("agent_role") != "single":
            raise ValueError("Manual progress switching requires a Single workspace")
        try:
            lease = DirectoryLease(controller_lock(root, "single"))
        except RuntimeError as error:
            raise ValueError(str(error)) from error
        try:
            metadata = read_workspace_identity(root)
            if (not metadata or workspace_role(metadata) != "single" or not metadata.get("prepared")
                    or metadata["task_id"] != ws["task_id"]):
                raise ValueError("Select the original prepared Single workspace")
            info_path = self._relaunch_ucagent_info_path(ws)
            identity = self._relaunch_identity_from_workspace(ws, read_progress(info_path))
            result = switch_progress_config(info_path, target_config, launch_root=root,
                                             identity=identity, clear=not target_config.strip())
            info = self._load_relaunch_ucagent_info(ws)
            info.update(result)
            result.pop("previous_config_file")
            result.pop("target_config_file")
            return {**result, "deleted": False, "ucagent_info": info}
        finally:
            lease.close()

    def _clear_relaunch_ucagent_info(
        self,
        *,
        task_id: str = "",
        workspace_id: str = "",
        sub_workspace: str = "",
        target_config: str = "", refresh=None, agent_status=None,
    ) -> Dict[str, Any]:
        target = self._resolve_relaunch_target(
            task_id=task_id,
            workspace_id=workspace_id,
            sub_workspace=sub_workspace,
        )
        if target["task"] and target["task"].get("agent_role") != "single":
            raise ValueError("Manual progress switching requires a Single task")
        blockers = self._relaunch_blockers(target["task_id"], target["workspace"], refresh=refresh, agent_status=agent_status)
        if blockers:
            raise ValueError(" ".join(blockers))
        switch_info = self._switch_relaunch_ucagent_info_config(target["workspace"], target_config)
        return {
            **switch_info,
            "task_id": target["task_id"],
            "workspace_id": target["workspace_id"],
        }

    def _resolve_relaunch_target(
        self,
        *,
        task_id: str = "",
        workspace_id: str = "",
        sub_workspace: str = "",
        persist: bool = True,
    ) -> Dict[str, Any]:
        task_id = str(task_id or "").strip()
        workspace_id = str(workspace_id or "").strip()
        sub_workspace = str(sub_workspace or "").strip().rstrip("/")
        task_snapshot: Optional[Dict[str, Any]] = None
        if task_id:
            with self.tasks_lock:
                existing_task = self._tasks.get(task_id)
                task_snapshot = dict(existing_task) if existing_task else None
            if task_snapshot and not workspace_id:
                workspace_id = str(task_snapshot.get("workspace_id") or "").strip()

        candidate_abs = ""
        if sub_workspace:
            expanded = os.path.expanduser(sub_workspace)
            candidate_abs = (
                os.path.abspath(expanded)
                if os.path.isabs(expanded)
                else os.path.abspath(os.path.join(self.workspace, expanded))
            )
            if not Path(candidate_abs).resolve().is_relative_to(self.workspace):
                raise ValueError("Sub workspace must be under the master workspace")

        with self.workspaces_lock:
            if workspace_id:
                workspace = self._workspaces.get(workspace_id)
                workspaces = [dict(workspace)] if workspace else []
            else:
                workspaces = [dict(ws) for ws in self._workspaces.values()]

        matches = [ws for ws in workspaces
                   if (not workspace_id or ws.get("workspace_id") == workspace_id)
                   and (not task_id or ws.get("task_id") == task_id)
                   and (not candidate_abs or os.path.realpath(ws["workspace_dir"]) == os.path.realpath(candidate_abs))]
        if not (task_id or workspace_id or candidate_abs) or len(matches) > 1:
            raise ValueError("Select exactly one task for relaunch")
        if not matches and candidate_abs and not (task_id or workspace_id):
            root = Path(candidate_abs)
            if root.parent != Path(self.workspace) or root.is_symlink():
                raise ValueError("Select a direct task directory under the management root")
            matches.append(self._local_single(root, read_workspace_identity(root), persist=persist))
        if not matches:
            if sum(bool(value) for value in (task_id, workspace_id, candidate_abs)) > 1:
                raise ValueError("Relaunch selectors must identify the same task directory")
            raise KeyError(f"Relaunch workspace for '{task_id or workspace_id or sub_workspace}' not found")
        matched = matches[0]
        task_id = matched["task_id"]

        with self.tasks_lock:
            latest_task = self._tasks.get(task_id)
            task_snapshot = dict(latest_task) if latest_task else task_snapshot

        return {
            "task_id": task_id,
            "workspace_id": str(matched.get("workspace_id") or "").strip(),
            "workspace": matched,
            "task": task_snapshot,
            "sub_workspace": sub_workspace,
        }

    def _relaunch_blockers(self, task_id: str, ws: Dict[str, Any], *, refresh=None, agent_status=None, deleting=False) -> List[str]:
        task_id = str(task_id or "").strip()
        blockers: List[str] = []
        if refresh:
            refresh()
        with self.tasks_lock:
            existing_task = self._tasks.get(task_id)
            if existing_task is not None:
                status = str(existing_task.get("process_status") or "unknown")
                if "deleting" in existing_task and not deleting:
                    blockers.append("Task deletion is incomplete. Retry Delete Task.")
                if not self._task_is_finished(existing_task):
                    blockers.append(
                        f"Task list still contains running task '{task_id}' (status: {status}). "
                        "Wait for it to exit or stop it before relaunching."
                    )

        compiled_path = self._task_workspace_path(ws)
        compiled_real = os.path.realpath(compiled_path) if compiled_path else ""
        workspace_id = str(ws.get("workspace_id") or "").strip()
        related_clients = {ws.get("last_launch_client_id")}
        if existing_task:
            related_clients.update((existing_task.get("client_id"), existing_task.get("registered_agent_id")))
        with self.agents_lock:
            for agent in self._agents.values():
                agent_id = str(agent.get("id") or "").strip()
                extra = agent.get("extra") or {}
                agent_workspace = str(extra.get("workspace") or "").strip()
                agent_workspace_real = os.path.realpath(os.path.abspath(agent_workspace)) if agent_workspace else ""
                parent_name = os.path.basename(os.path.dirname(agent_workspace_real)) if agent_workspace_real else ""
                related = False
                if agent_id and agent_id in related_clients:
                    related = True
                if task_id and (agent_id == task_id or parent_name == task_id):
                    related = True
                if workspace_id and parent_name == workspace_id:
                    related = True
                if compiled_real and agent_workspace_real == compiled_real:
                    related = True
                if related:
                    status = agent_status(agent) if agent_status else ("exit" if agent.get("client_exit") else "unknown")
                    if status == "exit":
                        continue
                    # CLI discovery can archive a Web execution before its last heartbeat expires.
                    execution = (existing_task if existing_task and existing_task.get("client_id") == agent_id
                                 else self.store.execution(task_id, agent_id))
                    if (execution and execution.get("launch_mode") == "process"
                            and self._task_is_finished(execution)
                            and extra.get("pid") and not _pid_alive(extra["pid"])):
                        continue
                    blockers.append(
                        f"Client list still contains agent '{agent_id}' related to task '{task_id}' "
                        f"(status: {status}). Wait for it to exit before modifying the task."
                    )
        return blockers

    def relaunch_status(
        self,
        *,
        task_id: str = "",
        workspace_id: str = "",
        sub_workspace: str = "",
        refresh=None, agent_status=None,
    ) -> Dict[str, Any]:
        target = self._resolve_relaunch_target(
            task_id=task_id,
            workspace_id=workspace_id,
            sub_workspace=sub_workspace, persist=False,
        )
        ws = target["workspace"]
        blockers = self._relaunch_blockers(target["task_id"], ws, refresh=refresh, agent_status=agent_status)
        ucagent_info = self._load_relaunch_ucagent_info(ws)
        preparation = ws.get("workflow_preparation")
        ready = preparation.get("status") == "ready" if preparation else ws.get("agent_role") == "single"
        retry = bool(not ready and preparation and not blockers and target["task"]
                     and target["task"].get("preparation_failure"))
        if not ready:
            blockers.append("Task preparation is incomplete. Retry preparation before resuming.")
        else:
            root = Path(ws["workspace_dir"])
            try:
                identity = read_workspace_identity(root) if root.parent == Path(self.workspace) and not root.is_symlink() else None
                if not identity or identity.get("task_id") != target["task_id"] or not identity.get("prepared"):
                    blockers.append("Workspace identity is missing or incomplete. Restore the original task directory.")
                elif target["task"] and identity.get("resume_blocker"):
                    blockers.append(identity["resume_blocker"])
                elif not target["task"]:
                    # A prepared local Single may have no execution or progress metadata yet.
                    ucagent_info.update(dut_name=identity["dut"], DUT=identity["dut"], workflow_ref=identity["workflow"])
            except (OSError, ValueError) as error:
                blockers.append(str(error))
        review = {}
        if not blockers and (target["task"] or {}).get("agent_role") == "super":
            from ucagent.runtime.management.resume import parent_id, public_settings, stage_choices
            try:
                base = target["task"]
                if parent := parent_id(base):
                    base = self.store.execution(target["task_id"], parent)
                    if not base:
                        raise ValueError("Previous execution unavailable. Restore its launch record.")
                review = {**stage_choices(base, ws["workspace_dir"]),
                          "settings": public_settings(base["cli_args_structured"].get("resume_state"))}
            except (OSError, ValueError) as error:
                blockers.append(str(error))
        can_relaunch = not blockers
        return {
            "resume": review,
            "can_relaunch": can_relaunch,
            "can_retry_preparation": retry,
            "message": "" if can_relaunch else " ".join(blockers),
            "blockers": blockers,
            "task_id": target["task_id"],
            "workspace_id": target["workspace_id"],
            "sub_workspace": sub_workspace,
            "workspace": ws,
            "ucagent_info": ucagent_info,
            "task": target["task"],
        }

    def _archive_for_relaunch(self, task_id: str, remember_agent) -> None:
        task_id = str(task_id or "").strip()
        if not task_id:
            return
        task_snapshot: Optional[Dict[str, Any]] = None
        with self.tasks_lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            if not self._task_is_finished(task):
                raise ValueError(f"Task '{task_id}' is still running and cannot be relaunched")
            task_snapshot = dict(task)
        self.archive_task(task)
        with self.tasks_lock:
            if self._tasks.get(task_id) is not task:
                raise StaleExecution("Task changed during archival")
        if remember_agent:
            remember_agent(task_snapshot)
        self.close_task_runtime(task_id)
        self.mark_dirty()

    @staticmethod
    def _workflow_configuration_digest(req, workspace, config, override, *, config_cwd=None, environment=None):
        """Use the same catalog providers and workflow context as initial Global admission."""
        from ucagent.core.task.business import business_configuration_digest
        workflow = resolve_task_workflow(req)
        sources = pinned_application_sources(req.get("env") or {})
        providers = {item.plugin.name: item for item in (
            load_plugin(selector, check_dependencies=False)
            for selector in [*sources.values(), *req.get("application_sources", [])])}
        return business_configuration_digest(
            config, override, workspace, workflow.config_file if req["applications"] else None, agent_mode=workflow_mode(req["agent_role"]),
            dut_name=req["dut_name"], config_cwd=config_cwd,
            template_context_factory=workflow.template_context_factory, config_applications=providers.values(),
            applications=req["applications"], plugin_selectors=req.get("plugin", []),
            environment=environment)

    def relaunch(self, body, *, preview=False, require_client=True, local_source=False, normalize=None, validate=None, launch=None,
                 probe=None, refresh=None, remember_agent=None, agent_status=None):
        """Validate and archive before replacing one execution, with idempotent client fencing."""
        from contextlib import ExitStack
        with self.admission_lock, ExitStack() as guards:
            if self._closing:
                raise RuntimeError("Master is shutting down")
            body = dict(body)
            task_id = str(body.get("task_id") or "")
            if not (task_id or body.get("workspace_id") or body.get("sub_workspace")):
                raise ValueError("Expected a task or workspace selector. Received fields: " + ", ".join(sorted(body)))
            if not task_id or body.get("workspace_id") or body.get("sub_workspace"):
                target = self._resolve_relaunch_target(task_id=task_id, workspace_id=body.get("workspace_id", ""),
                                                       sub_workspace=body.get("sub_workspace", ""), persist=False)
                task_id = target["task_id"]
            guards.enter_context(self.execution_lock(task_id))
            current = self._tasks.get(task_id)
            validate_relaunch_fields(body, (current or {}).get("agent_role"), local_source=local_source)
            if not preview and current and current.get("observed"):
                root = Path(current["workspace_dir"])
                owner = execution_owner(root)
                if owner and ("port" not in owner or current["client_id"] != owner["client_id"]):
                    identity = read_workspace_identity(root)
                    if identity and identity.get("launch"):
                        self._observe_single(root, owner, identity, probe)
                        current = self._tasks[task_id]
            key = body.get("submission_key")
            previous = None if preview else self.task_for_submission(key, body)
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
                self.validate_resume_fields(current, body)
            if current and preparation and preparation.get("status") != "ready":
                if preview:
                    raise ValueError("Task preparation is incomplete. Retry preparation first.")
                blockers = self._relaunch_blockers(task_id, workspace, refresh=refresh, agent_status=agent_status)
                if blockers:
                    raise ValueError(" ".join(blockers))
                return self.retry_preparation({
                    **submitted, "task_id": task_id, "expected_client_id": current["client_id"],
                })
            if body.pop("retry_preparation", False):
                raise ValueError("retry_preparation requires an incomplete preparation")
            status = self.relaunch_status(refresh=None if preview else refresh, agent_status=agent_status,
                                           task_id=task_id if current or not body.get("sub_workspace") else "", workspace_id=body.get("workspace_id", ""),
                                           sub_workspace=body.get("sub_workspace", ""))
            if not status["can_relaunch"]:
                raise ValueError(status["message"])
            from ucagent.runtime.management.resume import parent_id
            original = current
            if parent := parent_id(current):
                original = self.store.execution(task_id, parent)
                if original is None:
                    raise ValueError("Previous execution unavailable. Restore its launch record before resuming.")
            req, identity = continuation_request(self, body, status, current, original, normalize)
            if preview:
                return continuation_preview(req, status["workspace"]["workspace_dir"])
            req.update(submission_request=submitted, submission_key=key or uuid.uuid4().hex)
            try:
                ws = status["workspace"]
                path = self.prepared_workspace(req, ws)
                if validate and req["workspace_id"] in self._workspaces:
                    validate(req)
                # A CLI controller can take ownership while Master is offline.
                lease = DirectoryLease(controller_lock(status["workspace"]["workspace_dir"], workspace_role(identity)))
                lease.close()
            except RuntimeError as error:
                raise StaleExecution(str(error)) from error
            if req["workspace_id"] not in self._workspaces:
                self._local_single(Path(path), identity)
            req.setdefault("client_id", uuid.uuid4().hex)
            # Only the child has the resolved workflow progress file and its controller lease.
            req["switch_config"] = req.get("agent_role") != "super" and "config" in body
            if req.get("agent_role") == "super" or req.get("owner_session_id"):
                self.charge(req, previous=current)
            self._archive_for_relaunch(status["task_id"], remember_agent)
            # Keep the prior execution visible until its replacement is installed.
            # An intervening flush must never publish a spurious task deletion.
            self.dispatching.add(task_id)
            try:
                task = (launch(req) if launch else self.enqueue(
                    req, ws, {"workspace_dir": str(path), "dut_name": req["dut_name"]}))
                if current and task.get("process_status") == "waiting":
                    # Cancelling a queued Super restores the immediately preceding attempt.
                    # Its settings may have been inherited from an earlier ready execution.
                    previous = current if current["agent_role"] == "super" else original
                    task["resume_client_id"] = previous["client_id"]
            finally:
                self.dispatching.discard(task_id)
            self.flush()
            return task
