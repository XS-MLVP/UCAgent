"""Task workspace records shared by managed Single and Super launches."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict

from ucagent.interfaces.server.api_client import ApiClient
from ucagent.runtime.executions import execution_owner, run_directory, saved_snapshot, workspace_task_id
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.util.workspace_identity import allocate_task_workspace, is_numbered_task_id, read_workspace_identity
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
                        "agent_role", "workflow_preparation", "source_workspace")
            if key in workspace
        }

    def _create_workspace(self, *, spec, mode="super") -> Dict[str, Any]:
        """Reserve a task identity in the shared management-root sequence."""
        while True:
            task_id, task_path = allocate_task_workspace(
                self.workspace, spec.dut_name, spec.workflow, spec.task_name)
            if task_id not in self._tasks and not next(self._workspaces.keys_where(business=task_id, limit=1), None):
                break
        workspace_id = task_id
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
        workspace["agent_role"] = mode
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

    def _local_single(self, root, identity, *, persist=True):
        """Bind only a prepared direct child to its own number, never a source root."""
        if (root.parent != Path(self.workspace) or root.is_symlink() or not identity
                or identity["mode"] != "single" or identity.get("prepared") is not True):
            raise ValueError("Select a prepared Single task under the management root")
        task_id = identity["task_id"]
        with self._launch_lock, self._workspaces_lock:
            ws = self._workspaces.get(task_id)
            if ws:
                if ws["workspace_dir"] != str(root) or ws.get("agent_role") != "single":
                    raise ValueError(f"{task_id} already belongs to a different workspace")
                return ws
            if task_id in self._tasks:
                raise ValueError(f"{task_id} already belongs to another execution")
            now = _now()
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

    def _discover_singles(self):
        """Observe local CLI executions without taking ownership or a queue slot."""
        for path in Path(self.workspace).iterdir():
            if not is_numbered_task_id(path.name.partition("@")[0]) or path.is_symlink():
                continue
            try:
                identity = read_workspace_identity(path)
                if (identity and identity["mode"] == "single" and identity.get("prepared") is True
                        and identity.get("launch")):
                    owner = execution_owner(path)
                    if owner and owner["role"] == "single":
                        self._observe_single(path, owner, identity)
            except (KeyError, OSError, ValueError, TaskUnavailable) as error:
                logging.getLogger(__name__).warning("Cannot read Single %s: %s", path, error)

    def _observe_single(self, root, owner, identity):
        """Publish one identity per task. Endpoint passwords stay in private execution storage."""
        task_id = identity["task_id"]
        live = "port" in owner
        status = "running" if live else "stopped"
        client = owner["client_id"]
        if self._workspaces.get(task_id, {}).get("removed_client_id") == client:
            return
        current = self._tasks.get(task_id)
        if current and not current.get("observed"):
            if not self._task_is_finished(current):
                return
            if current["client_id"] == client:
                # Recover an exit missed while Master was offline without replacing its launch record.
                if not live and not current.get("runtime_snapshot") and current.get("started_at"):
                    with self._launch_lock:
                        current = self._tasks.get(task_id)
                        if (current and current["client_id"] == client and self._task_is_finished(current)
                                and current.get("workspace_dir") == str(root) and not current.get("runtime_snapshot")
                                and (run_directory(root, client) / "display.json").is_file()):
                            self._archive_task(current)
                return
        if not live and current and current["client_id"] == client and current.get("runtime_snapshot", {}).get("final"):
            return
        saved = saved_snapshot(root, client)
        if saved["captured_at"] < identity["created_at"]:
            return
        if live:
            endpoint = ApiClient(f"http://127.0.0.1:{owner['port']}", owner["password"], timeout=2)
            state = endpoint.request("GET", "/api/session", params={"expected_client_id": client})
            if (state["task_id"], state["client_id"]) != (task_id, client):
                raise ValueError("Single controller identity mismatch")
            snapshot = {field: state[field] for field in (
                "instance", "execution", "stage_index", "stage_count", "recovery", "workflow", "stages"
            ) if field in state}
        else:
            snapshot = saved
        with self._launch_lock:
            # A request can finish after a different CLI run has acquired the lease.
            if execution_owner(root) != owner:
                return
            self._local_single(root, identity)
            if self._workspaces.get(task_id, {}).get("removed_client_id") == client:
                return
            current = self._tasks.get(task_id)
            if current and not current.get("observed") and not self._task_is_finished(current):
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
            self._save_db()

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

    def _single_endpoint(self, task):
        """Pin each proxied request to the same local execution."""
        root = Path(task["workspace_dir"]).resolve()
        if root.parent != Path(self.workspace) or workspace_task_id(root) != task["task_id"]:
            raise ValueError("Single task is outside this workspace")
        owner = execution_owner(root)
        if not owner or owner["client_id"] != task["client_id"] or "port" not in owner:
            raise ValueError("Single execution changed or ended. Refresh task status.")
        return ApiClient(f"http://127.0.0.1:{owner['port']}", owner["password"])
