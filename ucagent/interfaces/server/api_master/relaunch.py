"""Completed task workspace discovery and relaunch validation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ucagent.runtime.workspace.access import saved_task
from ucagent.util.persistence import DirectoryLease
from ucagent.util.progress import read_progress, runtime_progress_path, switch_progress_config
from ucagent.util.workspace_identity import controller_lock, read_workspace_identity
from ucagent.interfaces.server.api_master.common import (
    _is_pid_alive,
    _path_is_under,
    _safe_name,
)


class RelaunchMixin:
    """Completed task workspace discovery and relaunch validation."""

    def _launched_task_for_agent_id(self, agent_id: str) -> Optional[Dict[str, Any]]:
        agent_id = str(agent_id or "").strip()
        if not agent_id:
            return None
        with self._tasks_lock, self.store.db.lock:
            matched = {task["task_id"]: task for task in self._tasks.select(client=agent_id)}
            keys = self.store.db.connection.execute(
                "SELECT key FROM records WHERE collection='tasks' AND json_extract(data,'$.registered_agent_id')=?",
                (agent_id,)).fetchall()
            for (key,) in keys:
                task = self._tasks.get(key)
                if task and task.get("registered_agent_id") == agent_id:
                    matched[key] = task
            for key, task in self._tasks.dirty.items():
                if task and task.get("registered_agent_id") == agent_id:
                    matched[key] = task
            return max(matched.values(), key=lambda row: row.get("created_at", 0), default=None)

    def _agent_cached_launch_task_id(self, agent: Dict[str, Any]) -> str:
        if not agent:
            return ""
        for key in ("launch_task_id", "last_launch_task_id", "managed_task_id"):
            value = str(agent.get(key) or "").strip()
            if value:
                return value
        extra = agent.get("extra") or {}
        if isinstance(extra, dict):
            for key in ("launch_task_id", "task_id", "ucagent_task_id"):
                value = str(extra.get(key) or "").strip()
                if value:
                    return value
        agent_id = str(agent.get("id") or "").strip()
        if not agent_id:
            return ""
        agent_workspace = str(extra.get("workspace") or "").strip() if isinstance(extra, dict) else ""
        agent_workspace_real = os.path.realpath(os.path.abspath(agent_workspace)) if agent_workspace else ""
        agent_workspace_parent = os.path.basename(os.path.dirname(agent_workspace_real)) if agent_workspace_real else ""

        def _num(value: Any) -> float:
            try:
                return float(value or 0)
            except (TypeError, ValueError):
                return 0.0

        candidates: List[Tuple[float, str]] = []
        with self._workspaces_lock:
            workspaces = self.store.workspaces_for_agent(agent_id, agent_workspace)
        for ws in workspaces:
            ws_id = str(ws.get("workspace_id") or "").strip()
            ws_task_id = str(ws.get("task_id") or "").strip()
            if not ws_task_id:
                continue
            last_client_id = str(ws.get("last_launch_client_id") or "").strip()
            sync_info = ws.get("last_sync_back") or {}
            sync_agent_id = str(sync_info.get("agent_id") or "").strip() if isinstance(sync_info, dict) else ""
            related = bool(last_client_id and last_client_id == agent_id)
            related = related or bool(sync_agent_id and sync_agent_id == agent_id)
            if agent_workspace_parent:
                related = related or agent_workspace_parent in {ws_id, ws_task_id}
            if not related:
                continue
            recency = max(
                _num(ws.get("last_seen")),
                _num(ws.get("created_at")),
                _num(sync_info.get("synced_at") if isinstance(sync_info, dict) else 0),
            )
            candidates.append((recency, ws_task_id))
        if not candidates:
            return ""
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    def saved_task_status(self, path):
        """Expose only process state and end time to the local saved-workspace viewer."""
        task_id = Path(path).name.partition("@")[0]
        with self._tasks_lock, self.store.db.lock:
            # The operator can stop the Master API while its CMD viewer remains open.
            if self.store.db._closed:
                return None, None
            task = self._tasks.get(task_id)
            if task and task.get("workspace_dir") == str(path):
                return task.get("process_status"), task.get("finished_at") or None
        return None, None

    def _task_completed_sub_workspace(self, task: Optional[Dict[str, Any]]) -> str:
        if not task:
            return ""
        candidate = ""
        sync_info = task.get("workspace_sync_back") or {}
        if isinstance(sync_info, dict):
            candidate = str(sync_info.get("target_dir") or "").strip()
        if not candidate:
            workspace_id = str(task.get("workspace_id") or "").strip()
            if workspace_id:
                try:
                    with self._workspaces_lock:
                        ws = self._workspaces.get(workspace_id)
                        ws = dict(ws) if ws else None
                    if ws:
                        candidate = self._launchable_workspace_dir(ws)
                except (KeyError, ValueError, OSError):
                    candidate = ""
        return self._completed_sub_workspace_from_path(candidate, task_id=task["task_id"])

    def _completed_sub_workspace_from_path(self, path: str, *, task_id: str = "") -> str:
        candidate = str(path or "").strip()
        if not candidate:
            return ""
        candidate = os.path.abspath(candidate)
        base = os.path.abspath(self.workspace)
        if not saved_task(base, candidate, task_id=task_id):
            return ""
        rel = os.path.relpath(candidate, base)
        return "" if rel == "." else rel

    def _agent_completed_sub_workspace(self, agent: Dict[str, Any], launch_task: Optional[Dict[str, Any]] = None) -> str:
        if launch_task:
            return self._task_completed_sub_workspace(launch_task)
        agent_id = str((agent or {}).get("id") or "").strip()
        if not agent_id:
            return ""
        extra = (agent or {}).get("extra") or {}
        agent_workspace = str(extra.get("workspace") or "").strip()
        agent_workspace_real = os.path.realpath(os.path.abspath(agent_workspace)) if agent_workspace else ""
        agent_workspace_parent = os.path.basename(os.path.dirname(agent_workspace_real)) if agent_workspace_real else ""

        def _num(value: Any) -> float:
            try:
                return float(value or 0)
            except (TypeError, ValueError):
                return 0.0

        candidates: List[Tuple[int, float, str]] = []
        with self._workspaces_lock:
            workspaces = self.store.workspaces_for_agent(agent_id, agent_workspace)
        for ws in workspaces:
            ws_id = str(ws.get("workspace_id") or "").strip()
            ws_task_id = str(ws.get("task_id") or "").strip()
            last_client_id = str(ws.get("last_launch_client_id") or "").strip()
            sync_info = ws.get("last_sync_back") or {}
            sync_agent_id = str(sync_info.get("agent_id") or "").strip() if isinstance(sync_info, dict) else ""
            related = bool(last_client_id and last_client_id == agent_id)
            related = related or bool(sync_agent_id and sync_agent_id == agent_id)
            if agent_workspace_parent:
                related = related or agent_workspace_parent in {ws_id, ws_task_id}
            try:
                compiled_path = self._task_workspace_path(ws)
            except Exception:
                compiled_path = ""
            compiled_real = os.path.realpath(os.path.abspath(compiled_path)) if compiled_path else ""
            if agent_workspace_real and compiled_real and agent_workspace_real == compiled_real:
                related = True
            if not related:
                continue
            recency = max(_num(ws.get("last_seen")), _num(ws.get("created_at")), _num(sync_info.get("synced_at") if isinstance(sync_info, dict) else 0))
            sync_target = str(sync_info.get("target_dir") or "").strip() if isinstance(sync_info, dict) else ""
            if sync_target:
                candidates.append((0, -recency, sync_target))
            if compiled_path:
                candidates.append((1, -recency, compiled_path))
        candidates.sort()
        for _priority, _recency, candidate in candidates:
            completed = self._completed_sub_workspace_from_path(candidate)
            if completed:
                return completed
        return ""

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
        if not isinstance(info, dict):
            return ""
        for key in ("dut_name", "DUT", "dut", "target_dut"):
            value = str(info.get(key) or "").strip()
            if value:
                return _safe_name(value, "DUT")
        meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
        for key in ("dut_name", "DUT", "dut", "target_dut"):
            value = str(meta.get(key) or "").strip()
            if value:
                return _safe_name(value, "DUT")
        return ""

    def _relaunch_identity_from_info(self, info: Dict[str, Any]) -> Dict[str, Any]:
        identity: Dict[str, Any] = {}
        if not isinstance(info, dict):
            return identity
        dut_name = self._relaunch_info_dut_name(info)
        if dut_name:
            identity["dut_name"] = dut_name
            identity["DUT"] = dut_name
        for key in ("selected_module", "task_id", "workspace_id"):
            value = str(info.get(key) or "").strip()
            if value:
                identity[key] = value
        return identity

    def _relaunch_identity_from_workspace(self, ws: Dict[str, Any], base_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        identity = self._relaunch_identity_from_info(base_info or {})
        metadata = read_workspace_identity(ws["workspace_dir"])
        if metadata and metadata.get("dut"):
            identity.update(dut_name=metadata["dut"], DUT=metadata["dut"], selected_module=metadata["dut"])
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
        config_file = str(data.get("config_file") or data.get("config_arg") or "").strip()
        dut_name = self._relaunch_info_dut_name(data)
        return {
            "exists": exists,
            "path": info_path,
            "workflow_ref": str(data.get("workflow_ref") or ""),
            **({"applications": data["applications"]} if "applications" in data else {}),
            "config_file": config_file,
            "config_arg": config_file,
            "dut_name": dut_name,
            "DUT": dut_name,
            "selected_module": str(data.get("selected_module") or "").strip(),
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
        root = Path(self._launchable_workspace_dir(ws))
        try:
            lease = DirectoryLease(controller_lock(root, ws.get("agent_role")))
        except RuntimeError as error:
            raise ValueError(str(error)) from error
        try:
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
        target_config: str = "",
    ) -> Dict[str, Any]:
        target = self._resolve_relaunch_target(
            task_id=task_id,
            workspace_id=workspace_id,
            sub_workspace=sub_workspace,
        )
        blockers = self._relaunch_blockers(target["task_id"], target["workspace"])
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
            with self._tasks_lock:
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
            if not _path_is_under(self.workspace, candidate_abs):
                raise ValueError("Sub workspace must be under the master workspace")

        with self._workspaces_lock:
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

        with self._tasks_lock:
            latest_task = self._tasks.get(task_id)
            task_snapshot = dict(latest_task) if latest_task else task_snapshot

        return {
            "task_id": task_id,
            "workspace_id": str(matched.get("workspace_id") or "").strip(),
            "workspace": matched,
            "task": task_snapshot,
            "sub_workspace": sub_workspace,
        }

    def _relaunch_blockers(self, task_id: str, ws: Dict[str, Any], *, refresh=True) -> List[str]:
        task_id = str(task_id or "").strip()
        blockers: List[str] = []
        if refresh:
            self._refresh_task_states()
        with self._tasks_lock:
            existing_task = self._tasks.get(task_id)
            if existing_task is not None:
                status = str(existing_task.get("process_status") or "unknown")
                if not self._task_is_finished(existing_task):
                    blockers.append(
                        f"Task list still contains running task '{task_id}' (status: {status}). "
                        "Wait for it to exit or stop it before relaunching."
                    )

        compiled_path = self._task_workspace_path(ws)
        compiled_real = os.path.realpath(compiled_path) if compiled_path else ""
        workspace_id = str(ws.get("workspace_id") or "").strip()
        last_client_id = str(ws.get("last_launch_client_id") or "").strip()
        with self._agents_lock:
            for agent in self._agents.values():
                agent_id = str(agent.get("id") or "").strip()
                extra = agent.get("extra") or {}
                agent_workspace = str(extra.get("workspace") or "").strip()
                agent_workspace_real = os.path.realpath(os.path.abspath(agent_workspace)) if agent_workspace else ""
                parent_name = os.path.basename(os.path.dirname(agent_workspace_real)) if agent_workspace_real else ""
                related = False
                if last_client_id and agent_id == last_client_id:
                    related = True
                if task_id and (agent_id == task_id or parent_name == task_id):
                    related = True
                if workspace_id and parent_name == workspace_id:
                    related = True
                if compiled_real and agent_workspace_real == compiled_real:
                    related = True
                if related:
                    status = self._agent_status(agent)
                    if status == "exit":
                        continue
                    # CLI discovery can archive a Web execution before its last heartbeat expires.
                    execution = (existing_task if existing_task and existing_task.get("client_id") == agent_id
                                 else self.store.execution(task_id, agent_id))
                    if (execution and execution.get("launch_mode") == "process"
                            and self._task_is_finished(execution)
                            and extra.get("pid") and not _is_pid_alive(extra["pid"])):
                        continue
                    blockers.append(
                        f"Client list still contains agent '{agent_id}' related to task '{task_id}' "
                        f"(status: {status}). Wait for it to exit or remove it from the client list before relaunching."
                    )
        return blockers

    def _relaunch_status(
        self,
        *,
        task_id: str = "",
        workspace_id: str = "",
        sub_workspace: str = "",
        refresh: bool = True,
    ) -> Dict[str, Any]:
        target = self._resolve_relaunch_target(
            task_id=task_id,
            workspace_id=workspace_id,
            sub_workspace=sub_workspace, persist=False,
        )
        ws = target["workspace"]
        blockers = self._relaunch_blockers(target["task_id"], ws, refresh=refresh)
        ucagent_info = self._load_relaunch_ucagent_info(ws)
        preparation = ws.get("workflow_preparation")
        ready = preparation.get("status") == "ready" if preparation else ws.get("agent_role") == "single"
        retry = bool(not ready and preparation and not blockers and target["task"]
                     and target["task"].get("preparation_failure"))
        if not ready:
            blockers.append("Task preparation is incomplete. Retry preparation before resuming.")
        elif not target["task"] and (preparation or ws.get("removed_client_id")):
            blockers.append(f"This {ws['agent_role'].title()} task record was removed. Saved files and execution history remain available.")
        else:
            root = Path(ws["workspace_dir"])
            try:
                identity = read_workspace_identity(root) if root.parent == Path(self.workspace) and not root.is_symlink() else None
                if not identity or identity.get("task_id") != target["task_id"] or not identity.get("prepared"):
                    blockers.append("Workspace identity is missing or incomplete. Restore the original task directory.")
                elif target["task"] and identity.get("resume_blocker"):
                    blockers.append(identity["resume_blocker"])
            except (OSError, ValueError) as error:
                blockers.append(str(error))
        can_relaunch = not blockers
        return {
            "can_relaunch": can_relaunch,
            "can_retry_preparation": retry,
            "message": "" if can_relaunch else " ".join(blockers),
            "blockers": blockers,
            "task_id": target["task_id"],
            "workspace_id": target["workspace_id"],
            "sub_workspace": sub_workspace,
            "workspace": self._workspace_public(ws),
            "ucagent_info": ucagent_info,
            "task": self._task_public(target["task"], include_logs=False) if target.get("task") else None,
        }

    def _drop_finished_task_record_for_relaunch(self, task_id: str) -> None:
        task_id = str(task_id or "").strip()
        if not task_id:
            return
        task_snapshot: Optional[Dict[str, Any]] = None
        with self._tasks_lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            if not self._task_is_finished(task):
                raise ValueError(f"Task '{task_id}' is still running and cannot be relaunched")
            task_snapshot = dict(task)
            self._archive_task(task)
            self._tasks.pop(task_id, None)
        self._remember_task_launch_agent(task_snapshot)
        self._close_task_runtime(task_id)
        self._mark_dirty()
