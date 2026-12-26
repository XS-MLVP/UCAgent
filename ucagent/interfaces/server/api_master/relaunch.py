"""Saved workspace discovery and execution restart validation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ucagent.runtime.workspace.access import saved_task


class RelaunchMixin:
    """Saved workspace discovery and execution restart validation."""

    def _launched_task_for_agent_id(self, agent_id: str) -> Optional[Dict[str, Any]]:
        agent_id = str(agent_id or "").strip()
        if not agent_id:
            return None
        with self._tasks_lock, self.store.db.lock:
            matched = {task["task_id"]: task for task in self._tasks.select(client=agent_id)}
            keys = self.store.db.reader.execute(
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

    def _task_is_finished(self, task):
        return self.management._task_is_finished(task)

    def _task_workspace_path(self, ws):
        return self.management._task_workspace_path(ws)

    def _resolve_relaunch_target(self, **selectors):
        return self.management._resolve_relaunch_target(**selectors)

    def _load_relaunch_ucagent_info(self, ws):
        return self.management._load_relaunch_ucagent_info(ws)

    def _clear_relaunch_ucagent_info(self, **selectors):
        with self.management.admission_lock:
            return self.management._clear_relaunch_ucagent_info(
                refresh=self._refresh_task_states, agent_status=self._agent_status, **selectors)

    def _relaunch_blockers(self, task_id, ws, *, refresh=True):
        return self.management._relaunch_blockers(
            task_id, ws, refresh=self._refresh_task_states if refresh else None, agent_status=self._agent_status)

    def _relaunch_status(self, *, refresh=True, **selectors):
        status = self.management.relaunch_status(
            refresh=self._refresh_task_states if refresh else None, agent_status=self._agent_status, **selectors)
        status["workspace"] = self._workspace_public(status["workspace"])
        if status["task"]:
            status["task"] = self._task_public(status["task"], include_logs=False)
        return status
