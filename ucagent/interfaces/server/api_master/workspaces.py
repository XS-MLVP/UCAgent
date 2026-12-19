"""Task workspace records shared by managed Single and Super launches."""

from __future__ import annotations

import os
from typing import Any, Dict

from ucagent.util.project import allocate_task_workspace
from ucagent.interfaces.server.api_master.common import _now


class WorkspaceMixin:
    """Keep canonical task identity and workspace metadata in the Master store."""

    def _get_workspace(self, workspace_id: str) -> Dict[str, Any]:
        with self._workspaces_lock:
            workspace = self._workspaces.get(workspace_id)
            if workspace is None:
                raise KeyError(f"Workspace '{workspace_id}' not found")
            return workspace

    def _get_task(self, task_id: str) -> Dict[str, Any]:
        with self._tasks_lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(f"Task '{task_id}' not found")
            return task

    def _workspace_public(self, workspace: Dict[str, Any]) -> Dict[str, Any]:
        return {
            key: workspace[key]
            for key in ("workspace_id", "workspace_dir", "base_root", "created_at",
                        "materialized", "materialized_at", "launch_status", "last_seen", "task_id",
                        "project_mode", "workflow_preparation", "source_workspace")
            if key in workspace
        }

    def _create_workspace(self, *, spec, mode="super") -> Dict[str, Any]:
        """Reserve a task identity in the shared management-root sequence."""
        while True:
            task_id, task_path = allocate_task_workspace(
                self.workspace, spec.dut_name, spec.workflow, spec.task_name)
            if task_id not in self._tasks and not next(self._workspaces.keys_where(business=task_id, limit=1), None):
                break
        from ucagent.runtime.project_runs import project_id
        workspace_id = project_id(task_path) if mode == "single" else task_id
        workspace_dir = str(task_path)
        if os.path.lexists(workspace_dir) or next(self._workspaces.keys_where(workspace=workspace_dir, limit=1), None):
            raise ValueError(f"Task directory already in use: {workspace_dir}. Select the existing task or another name.")
        now = _now()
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
        if mode == "single":
            workspace["project_mode"] = "single"
        with self._workspaces_lock:
            self._workspaces[workspace_id] = workspace
        # The caller commits the reservation together with the waiting task.
        return self._workspaces[workspace_id]

    def _mark_workspace_launched(self, workspace_id: str, task_id: str) -> None:
        workspace = self._workspaces.get(workspace_id)
        if workspace is None:
            return
        workspace.update(launch_status="launched", materialized=True, last_seen=_now())
        workspace.setdefault("materialized_at", _now())
        self._mark_dirty()
