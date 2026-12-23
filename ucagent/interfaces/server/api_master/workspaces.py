"""Task workspace records shared by managed Single and Super launches."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from ucagent.interfaces.server.api_client import ApiClient
from ucagent.runtime.executions import execution_owner, workspace_task_id


class WorkspaceMixin:
    """Keep canonical task identity and workspace metadata in the Master store."""

    def _get_workspace(self, workspace_id):
        return self.management.workspace_record(workspace_id)

    def _get_task(self, task_id):
        return self.management.task(task_id)

    def _workspace_public(self, workspace: Dict[str, Any]) -> Dict[str, Any]:
        return {
            key: workspace[key]
            for key in ("workspace_id", "workspace_dir", "base_root", "created_at",
                        "materialized", "materialized_at", "launch_status", "last_seen", "task_id",
                        "agent_role", "workflow_preparation", "source_workspace")
            if key in workspace
        }

    def _local_single(self, root, identity, *, persist=True):
        return self.management._local_single(root, identity, persist=persist)

    @staticmethod
    def _probe_single(owner):
        endpoint = ApiClient(f"http://127.0.0.1:{owner['port']}", owner["password"], timeout=2)
        return endpoint.request("GET", "/api/session", params={"expected_client_id": owner["client_id"]})

    def _discover_singles(self):
        self.management.discover_singles(self._probe_single)

    def _single_endpoint(self, task):
        """Pin each proxied request to the same local execution."""
        root = Path(task["workspace_dir"]).resolve()
        if root.parent != Path(self.workspace) or workspace_task_id(root) != task["task_id"]:
            raise ValueError("Single task is outside this workspace")
        owner = execution_owner(root)
        if not owner or owner["client_id"] != task["client_id"] or "port" not in owner:
            raise ValueError("Single execution changed or ended. Refresh task status.")
        return ApiClient(f"http://127.0.0.1:{owner['port']}", owner["password"])
