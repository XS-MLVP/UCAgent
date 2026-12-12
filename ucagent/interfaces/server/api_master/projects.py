"""Web project registration and launch using the ordinary CLI workspace contract."""
from pathlib import Path
import hashlib

from ucagent.util.project import declare_project, project_path, read_project
from ucagent.util.persistence import DirectoryLease
from ucagent.interfaces.server.api_master.common import _now


class ProjectMixin:
    """Keep project records in the existing management store and reuse its executor."""

    def _open_project(self, workspace, mode=None, dut=None):
        """Register a project in an allowed root without copying or nesting its files."""
        if not isinstance(workspace, str) or not workspace.strip():
            raise ValueError("workspace must name a project directory")
        root = project_path(Path(self.workspace) / Path(workspace).expanduser())
        allowed = [project_path(self.workspace), *(project_path(row['path']) for row in self._launch_roots)]
        if not any(root.is_relative_to(path) for path in allowed):
            raise ValueError("Project workspace must be inside the management root or a configured launch.file_browser_roots directory")
        data = read_project(root)
        mode = mode or (data or {}).get("mode")
        if not isinstance(mode, str) or mode not in {"single", "multi"}:
            raise ValueError("Select single or multi when creating a project")
        data = declare_project(root, mode, dut)
        # A stable path identity lets Web reopen CLI projects without inventing task directories.
        key = "project-" + hashlib.sha256(str(root).encode()).hexdigest()[:16]
        with self._launch_lock, self._workspaces_lock:
            if key not in self._workspaces:
                self._workspaces[key] = {
                    "workspace_id": key, "task_id": key, "workspace_dir": str(root),
                    "picker_workspace": str(root), "base_root": str(root.parent),
                    "created_at": _now(), "last_seen": _now(), "materialized": True,
                    "materialized_at": _now(), "launch_status": "launched", "files": [],
                    "compile": {}, "manual_relaunch_workspace": True, "project_mode": mode,
                }
            self._save_db()
        return {**data, "project_id": key}

    def _project_launch_context(self, req, ws):
        """Validate mode and execution ownership before launching a project in place."""
        root = project_path(ws['workspace_dir'])
        data = read_project(root)
        if data is None or data['mode'] != ws['project_mode']:
            raise ValueError("Project identity changed; reopen the project before launching")
        if req.get('agent_mode', data['mode']) != data['mode'] or req.get('agent_role'):
            raise ValueError("Launch mode must match the project identity")
        if req['launch_mode'] != 'process':
            raise ValueError("Project launch requires local process execution")
        # The child holds this same lock for its lifetime; no Web-only lock can bypass CLI ownership.
        lease = DirectoryLease(root / '.ucagent/controller.lock')
        lease.close()
        dut = req.get('dut_name') or data.get('dut')
        if not dut and (data['mode'] == 'single' or req.get('applications')):
            raise ValueError("A DUT name is required to start this workflow")
        declare_project(root, data['mode'], dut)
        req.update(agent_mode=data['mode'], use_zip_workspace=False, dut_name=dut or 'mission',
                   selected_module=dut or 'mission')
        req.setdefault('log', True)
        req.setdefault('web_console', True)
        req.setdefault('exit_on_completion', False)
        if data['mode'] == 'single':
            req.setdefault('loop', True)
        return ws, {"workspace_dir": str(root), "picker_workspace": str(root),
                    "dut_name": dut or 'mission', "main_verilog_path": "", "use_zip_workspace": False}, {}, 'ready'

    def _start_project(self, project_id, options):
        """Start or resume a registered project through the existing task queue."""
        with self._launch_lock:
            ws = self._get_workspace(project_id)
            if not ws.get('project_mode'):
                raise ValueError("Select a registered project")
            current = self._tasks.get(project_id)
            if current and not self._task_is_finished(current):
                return current
            data = read_project(ws['workspace_dir'])
            if data is None:
                raise ValueError("Project identity is missing; reopen the project")
            req = dict(options) if current else {**data.get('launch', {}), **options}
            req.update(workspace_id=project_id, task_id=project_id)
            if current:
                return self._run_relaunch(req)
            return self._run_task_launch(req)
