"""Web project registration and launch using the ordinary CLI workspace contract."""
import logging
import uuid
from pathlib import Path

from ucagent.runtime.project_runs import project_id, project_task_id, registration, saved_snapshot
from ucagent.interfaces.server.api_client import ApiClient
from ucagent.runtime.task_contracts import TaskUnavailable

from ucagent.util.project import (
    controller_lock, declare_project, project_path, read_project, reserve_project_tasks, validate_task_name,
)
from ucagent.util.persistence import DirectoryLease
from ucagent.interfaces.server.api_master.common import StaleExecution, _now


class ProjectMixin:
    """Keep project records in the existing management store and reuse its executor."""

    def project_roots(self):
        """Return the operator-configured real roots for discovery and manual opening."""
        return [project_path(self.workspace), *(project_path(row["path"]) for row in self._launch_roots)]

    def _discover_singles(self):
        """Index local controllers without taking ownership of their process or queue slot."""
        for path in Path(self.workspace).iterdir():
            if path.is_symlink() or not (path / ".ucagent/project.json").is_file():
                continue
            try:
                identity = read_project(path)
                owner = registration(path)
                if owner and owner["role"] == "single":
                    self._observe_single(path, owner, identity)
            except (OSError, ValueError, TaskUnavailable) as error:
                logging.getLogger(__name__).warning("Cannot index Single %s: %s", path, error)

    def _observe_single(self, root, owner, identity):
        """Publish one identity per task. Endpoint passwords stay in the private registry."""
        project_key = project_id(root)
        if not identity or identity["mode"] != "single":
            return
        task_id = identity["task_id"]
        live = "port" in owner
        status = "running" if live else "stopped"
        client = owner["client_id"]
        if self._workspaces.get(project_key, {}).get("removed_client_id") == client:
            return
        current = self._tasks.get(task_id)
        if current and not current.get("observed") and (
                not self._task_is_finished(current) or current["client_id"] == client):
            return
        if not live and current and current["client_id"] == client and current.get("runtime_snapshot", {}).get("final"):
            return
        if not identity.get("launch"):
            return
        saved = saved_snapshot(root, client)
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
            self._check_project_task(task_id, project_key)
            if self._workspaces.get(project_key, {}).get("removed_client_id") == client:
                return
            current = self._tasks.get(task_id)
            if current and not current.get("observed") and not self._task_is_finished(current):
                return
            if (current and current["client_id"] == client and current["process_status"] == status
                    and current["runtime_snapshot"] == snapshot):
                return
            if project_key not in self._workspaces:
                self._open_project(str(root))
            if current and current["client_id"] != client:
                self.store.archive(current)
            settings = identity["launch"]
            if self._workspaces[project_key].get("workflow_preparation"):
                settings = {**settings, "agent_role": "single", "task_name": identity.get("task_name"),
                            "workflow": identity["workflow"]}
            self._tasks[task_id] = {
                "task_id": task_id, "workspace_id": project_key, "workspace_dir": str(root), "observed": True,
                "client_id": client, "agent_role": "single", "task_name": identity.get("task_name"),
                "dut_name": identity["dut"], "workflow": snapshot.get("workflow") or identity["workflow"],
                "launch_mode": "process", "process_status": status, "created_at": saved["captured_at"],
                "runtime_snapshot": snapshot, "cli_args_structured": {**settings, "agent_mode": "single",
                    "dut_name": identity["dut"], "use_zip_workspace": False, "loop": True},
                "cmd_api": {"enabled": True, "status": status}, "terminal_api": {}, "web_console": {},
            }
            self._save_db()

    def _single_endpoint(self, task):
        """Pin each proxied request to the same registered, local execution."""
        root = project_path(task["workspace_dir"])
        if root.parent != Path(self.workspace) or project_task_id(root) != task["task_id"]:
            raise ValueError("Single task is outside this workspace")
        owner = registration(root)
        if not owner or owner["client_id"] != task["client_id"] or "port" not in owner:
            raise ValueError("Single execution changed or ended. Refresh task status.")
        return ApiClient(f"http://127.0.0.1:{owner['port']}", owner["password"])

    def _check_project_task(self, task_id, key):
        """A Master indexes current executions by local number. Reject ambiguous imports."""
        current = self._tasks.get(task_id)
        if ((current and current["workspace_id"] != key)
                or any(other != key for other in self._workspaces.keys_where(business=task_id))):
            raise ValueError(f"{task_id} belongs to another project. Open it in a separate Master.")

    def _open_project(self, workspace, mode=None, dut=None, workflow=None, task_name=None):
        """Register an existing task or a Global controller without allocating a task."""
        if not isinstance(workspace, str) or not workspace.strip():
            raise ValueError("workspace must name a project directory")
        root = project_path(Path(self.workspace) / Path(workspace).expanduser())
        allowed = self.project_roots()
        if not any(root.is_relative_to(path) for path in allowed):
            raise ValueError("Project workspace must be inside the management root or a configured launch.file_browser_roots directory")
        data = read_project(root)
        if data and data["mode"] == "super":
            raise ValueError(f"Open Super task {data['task_id']} on the Task page of its original Master to view or resume it.")
        mode = mode or (data or {}).get("mode")
        if not isinstance(mode, str) or mode not in {"single", "multi"}:
            raise ValueError("Select single or multi when creating a project")
        management = Path(self.workspace)
        if root.is_relative_to(management):
            parts = root.relative_to(management).parts
            if (not parts and mode == "single") or (parts and parts[0] in {".ucagent", "global", "log"}):
                raise ValueError("Select a source directory for Single or the management root for Multi")
        if mode == "single" and data is None:
            raise ValueError("Select an existing Single task directory; create new tasks with Launch")
        elif mode == "single":
            if data["mode"] != "single":
                raise ValueError("Selected directory is not a Single task")
            if data.get("prepared") is not True:
                raise ValueError("Task preparation is incomplete. Retry preparation before opening.")
            if dut and dut != data["dut"]:
                raise ValueError("DUT must match the existing Single task directory")
        else:
            data = declare_project(root, mode, dut)
        # A stable path identity lets Web reopen CLI projects without inventing task directories.
        key = project_id(root)
        with self._launch_lock, self._workspaces_lock:
            if mode == "single":
                self._check_project_task(data["task_id"], key)
                reserve_project_tasks(management, [(data["task_id"], root)])
            if key not in self._workspaces:
                self._workspaces[key] = {
                    "workspace_id": key, "task_id": data.get("task_id", key), "workspace_dir": str(root),
                    "base_root": str(root.parent),
                    "created_at": _now(), "last_seen": _now(), "materialized": True,
                    "materialized_at": _now(), "launch_status": "launched", "files": [],
                    "project_mode": mode,
                }
            self._save_db()
        return {**data, "project_id": key}

    def _project_launch_context(self, req, ws):
        """Validate mode and execution ownership before launching a project in place."""
        root = project_path(ws['workspace_dir'])
        data = read_project(root)
        if data is None or data['mode'] != ws['project_mode']:
            raise ValueError("Project identity changed; reopen the project before launching")
        if data["mode"] == "single" and data.get("prepared") is not True:
            raise ValueError("Task preparation is incomplete. Retry preparation before starting.")
        if req.get('agent_mode', data['mode']) != data['mode'] or req.get('agent_role'):
            raise ValueError("Launch mode must match the project identity")
        # The child holds this same lock for its lifetime; no Web-only lock can bypass CLI ownership.
        lease = DirectoryLease(controller_lock(root, data['mode']))
        lease.close()
        dut = req.get('dut_name') or data.get('dut')
        if not dut and (data['mode'] == 'single' or req.get('applications')):
            raise ValueError("A DUT name is required to start this workflow")
        if "task_name" in req:
            validate_task_name(req["task_name"])
            if data["mode"] == "single" and req["task_name"] != data.get("task_name"):
                raise ValueError("Task name must match the Single task directory")
            if data["mode"] == "multi" and (not dut or not req.get("applications")):
                raise ValueError("A Super task name requires a DUT and an initial workflow")
        if data["mode"] == "single" and req.get("applications") and data["workflow"] not in req["applications"]:
            raise ValueError("Application workflow must match the Single task directory")
        declare_project(root, data['mode'], dut, task_id=data.get("task_id"),
                        workflow=data.get("workflow"), task_name=data.get("task_name"))
        if "preparation" in req and (data["mode"] != "multi" or not dut or not req.get("applications")):
            raise ValueError("Preparation options require Multi with a DUT and an initial workflow")
        if data["mode"] == "multi" and root == Path(self.workspace):
            roots = self.cfg.get_value("multi.global.policy.workspace_roots", [])
            if roots:
                req.setdefault("override", {}).setdefault("multi.global.policy.workspace_roots", list(roots))
        req.update(agent_mode=data['mode'], use_zip_workspace=False, dut_name=dut or 'mission',
                   selected_module=dut or 'mission')
        req.setdefault('log', True)
        req.setdefault('web_console', True)
        req.setdefault('exit_on_completion', False)
        if data['mode'] == 'single':
            req.setdefault('loop', True)
        return ws, {"workspace_dir": str(root),
                    "dut_name": dut or 'mission', "main_verilog_path": "", "use_zip_workspace": False}

    def _start_project(self, project_id, options):
        """Start or resume a registered project through the existing task queue."""
        with self._launch_lock:
            ws = self._get_workspace(project_id)
            if not ws.get('project_mode'):
                raise ValueError("Select a registered project")
            task_id = ws["task_id"]
            self._check_project_task(task_id, project_id)
            current = self._tasks.get(task_id)
            if "expected_client_id" in options and options["expected_client_id"] != (current or {}).get("client_id"):
                raise StaleExecution("Project execution changed. Refresh Projects before starting.")
            if current and not current.get("observed") and not self._task_is_finished(current):
                return current
            root = Path(ws["workspace_dir"])
            data = read_project(root)
            if data is None:
                raise ValueError("Project identity is missing; reopen the project")
            if current and current.get("observed"):
                # A CLI controller may have exited or changed since the last monitor poll.
                owner = registration(root)
                if owner and ("port" not in owner or owner["client_id"] != current["client_id"]):
                    self._observe_single(root, owner, data)
                    current = self._tasks[task_id]
                    if "expected_client_id" in options and options["expected_client_id"] != current["client_id"]:
                        raise StaleExecution("Project execution changed. Refresh Projects before starting.")
                if not self._task_is_finished(current):
                    return current
            req = dict(options) if current else {**data.get('launch', {}), **options}
            if ws.get("workflow_preparation") and not current:
                saved = self.store.history.get(task_id + "/" + ws.get("removed_client_id", ""))
                if not saved or saved["workspace_id"] != project_id:
                    raise ValueError("Missing launch history for the prepared task")
                original = saved["cli_args_structured"]
                req = {**original, **original.get("service_requests", {}), **options, "client_id": uuid.uuid4().hex,
                       "submission_key": uuid.uuid4().hex}
            if not current:
                req.pop("expected_client_id", None)
                req["switch_config"] = "config" in options
            req.update(workspace_id=project_id, task_id=task_id)
            if current:
                return self._run_relaunch(req)
            return self._run_task_launch(req)
