"""Master server lifecycle, persistence, task queue, and task coordination."""

from __future__ import annotations

import asyncio
import copy
import base64
import json
import logging
import os
import pathlib
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from ucagent.runtime.services import lifecycle_timeout, start_http_listeners, stop_http_listeners
import uuid
import weakref
from ucagent.util.persistence import DirectoryLease, atomic_json
from ucagent.util.redaction import redact_config, secret_field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from ucagent.runtime.agent_view import DISPLAY_FIELDS, super_display_name
from ucagent.util.workspace_identity import allocate_task_id
from ucagent.util.config import Config, get_config, resolve_user_config_file
from ucagent.util.functions import find_available_port, get_abs_path_cwd_ucagent
from ucagent.util.log import warning
from ucagent.util.workspace_archive import create_workspace_archive, extract_workspace_root_archive

from ucagent.interfaces.server.api_master.common import (
    HTTPException,
    _CONTAINER_LAUNCH_MODES,
    _K8S_JOB_STATUS_JSONPATH,
    _LAUNCH_CLEANUP_INTERVAL_SECONDS,
    _as_bool,
    _config_default_env_bool_literals,
    _is_pid_alive,
    _mask_secret,
    _master_log,
    _merge_launch_default_args,
    _merge_runtime_service_info,
    _normalize_launch_mode,
    _now,
    _parse_service_spec,
    _parse_web_terminal_spec,
    _plain_config_value,
    _resolve_launch_env_references,
    _resolve_web_console_spec,
    _safe_name,
    _split_master_spec,
    _task_logs_for_display,
    _workspace_sync_ignore_patterns_from_cfg,
)

from ucagent.interfaces.server.api_master.workspaces import WorkspaceMixin
from ucagent.interfaces.server.api_master.launch_runtime import LaunchRuntimeMixin
from ucagent.interfaces.server.api_master.relaunch import RelaunchMixin
from ucagent.interfaces.server.api_master.routes import RoutesMixin
from ucagent.interfaces.server.api_master.managed import ManagedWorkflowMixin
from ucagent.interfaces.server.api_master.manual_launch import ManualLaunchMixin
from ucagent.runtime.task_queue import TaskQueue, ACTIVE_TASK_STATUSES, WAITING_TASK_STATUS
from ucagent.runtime.task_store import TaskStore
from ucagent.runtime.views.management import ManagementViews
from ucagent.runtime.workflow_evidence import WorkflowEvidence


class MasterApiServer(
    ManualLaunchMixin, ManagedWorkflowMixin, WorkspaceMixin, LaunchRuntimeMixin, RelaunchMixin, RoutesMixin,
):
    """FastAPI-based master that aggregates agents and manages launched tasks."""

    MONITOR_INTERVAL: float = 1.0

    CHILD_READY_TIMEOUT: float = 30.0

    _TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates")

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8800,
        sock: Optional[str] = None,
        tcp: bool = True,
        offline_timeout: float = 30.0,
        workspace: str = "",
        access_key: str = "",
        password: str = "",
        cfg: Any = None,
    ) -> None:
        """Validate Master configuration and initialize persistent records, runtimes, and routes."""

        self._auto_sock = sock is None
        if sock is None:
            sock = f"/tmp/ucagent_master_{port}.sock" if port else f"/tmp/ucagent_master_{os.getpid()}_{id(self):x}.sock"
        elif sock == "":
            sock = None
        if not tcp and not sock:
            raise ValueError("At least one of 'tcp' or 'sock' must be enabled.")
        if not workspace:
            raise ValueError("'workspace' is required and must not be empty.")

        self.host = host
        self.port = port
        self.sock = sock
        self.tcp = tcp
        self.offline_timeout = lifecycle_timeout(offline_timeout)
        if self.offline_timeout == 0:
            raise ValueError("offline_timeout must be positive")
        self.workspace = os.path.realpath(workspace)
        if (pathlib.Path(self.workspace) / ".ucagent/workspace.json").exists():
            raise ValueError("Start Master at the management root, outside Single and Super task directories")
        self.access_key = access_key
        self.password = password

        self.cfg = cfg if cfg is not None else get_config(workspace=self.workspace)

        self._db_dir = get_abs_path_cwd_ucagent(self.workspace, "master_db")
        os.makedirs(self._db_dir, exist_ok=True)
        self._db_lease = DirectoryLease(os.path.join(self._db_dir, "writer.lock"))
        self._lease_finalizer = weakref.finalize(self, self._db_lease.close)
        self._persistence_lock = threading.RLock()
        try:
            self.store = TaskStore(self._db_dir)
        except BaseException:
            self._db_lease.close()
            raise
        self.evidence = WorkflowEvidence(self._db_dir)
        self._logs_dir = os.path.join(self._db_dir, "task_logs")
        os.makedirs(self._logs_dir, exist_ok=True)

        self._agents: Dict[str, Dict[str, Any]] = {}
        self._agents_lock = threading.Lock()
        self._removed: set = set()
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._tasks_lock = threading.Lock()
        self._workspaces: Dict[str, Dict[str, Any]] = {}
        self._workspaces_lock = threading.Lock()
        self._preparation_jobs = {}
        self._dispatching = set()
        self._task_runtime: Dict[str, Dict[str, Any]] = {}
        # Serializes saturation checks with task starts so concurrent launches
        # cannot each grab the last free execution slot. Reentrant because
        # waiting-task dispatch re-enters the launch path while holding it.
        self._launch_lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._listener_sockets = []
        self._listener_errors = []
        self._owned_sock_path = None
        self._stop_requested = False
        self._running = False
        self.started_at: Optional[float] = None
        self._tcp_server = None
        self._tcp_thread: Optional[threading.Thread] = None
        self._sock_server = None
        self._sock_thread: Optional[threading.Thread] = None
        self._monitor_thread: Optional[threading.Thread] = None
        self._monitor_stop = threading.Event()
        self._monitor_progress = time.monotonic()
        self._online_cache: Dict[str, bool] = {}
        self._proxy_sessions = {}
        self._dirty = False

        self._launch_roots = self._resolve_launch_roots()
        self._launch_uploads = {}

        try:
            self._load_db()
            self._app = self._build_app()
        except BaseException:
            self._db_lease.close()
            raise

    def _resolve_launch_roots(self) -> List[Dict[str, str]]:
        """Browse configured roots or the repository examples directory by default."""
        configured = _plain_config_value(self.cfg.get_value("launch.file_browser_roots", None))
        raw_roots = [{"name": "examples", "path": str(pathlib.Path(__file__).resolve().parents[4] / "examples")}]
        if isinstance(configured, list):
            raw_roots.extend(configured)
        resolved: List[Dict[str, str]] = []
        seen = set()
        for idx, item in enumerate(raw_roots):
            if isinstance(item, dict):
                path = os.path.realpath(os.path.expanduser(str(item.get("path", "")).strip()))
                name = str(item.get("name", "")).strip() or os.path.basename(path) or f"root-{idx + 1}"
            else:
                path = os.path.realpath(os.path.expanduser(str(item).strip()))
                name = os.path.basename(path) or f"root-{idx + 1}"
            if not path or path in seen or not os.path.isdir(path):
                continue
            seen.add(path)
            resolved.append({"id": f"root-{uuid.uuid4().hex}", "name": name, "path": path})
        if not resolved:
            # Installed distributions may have no adjacent examples directory.
            resolved.append({"id": f"root-{uuid.uuid4().hex}", "name": os.path.basename(self.workspace) or "workspace",
                             "path": self.workspace})
        return resolved

    def _add_launch_root(self, path: str) -> Dict[str, str]:
        """Add a user-selected source directory to this Master's DUT browser."""
        if not path.strip():
            raise ValueError("Enter a DUT source path")
        root_path = pathlib.Path(path).expanduser().resolve(strict=True)
        if not root_path.is_dir():
            raise ValueError(f"DUT source path is not a directory: {root_path}")
        if root_path.is_relative_to(pathlib.Path(self.workspace) / ".ucagent/manual_launch_uploads"):
            raise ValueError("Use the upload returned by Launch instead of adding an upload path")
        with self._launch_lock:
            existing = next((root for root in self._launch_roots if root["path"] == str(root_path)), None)
            if existing:
                return existing
            root = {"id": f"root-{uuid.uuid4().hex}", "name": root_path.name, "path": str(root_path)}
            self._launch_roots.append(root)
            return root

    def _load_db(self) -> None:
        """Attach lazy indexed collections and reconcile only interrupted preparations."""
        self._agents, self._tasks = self.store.agents, self.store.tasks
        self._workspaces, self._removed = self.store.workspaces, self.store.removed
        for task in self._tasks.select(status="preparing"):
            task.update(process_status="failed", finished_at=_now(), task_outcome="failed",
                        error="Master stopped during preparation; partial files were preserved. Retry preparation explicitly.")
            self._mark_task_services_stopped(task)
            task["preparation_failure"] = {"phase": "interrupted", "next_action": "Retry preparation explicitly."}
            ws = self._workspaces.get(task.get("workspace_id"), {})
            if ws.get("workflow_preparation"):
                ws["workflow_preparation"]["status"] = "interrupted"
        self.store.flush()
        self.queue = TaskQueue([{"queue_seq": self.store.queue_sequence()}])
        self.views = ManagementViews(self.store, self.queue)
        self._discover_singles()

    def _save_db(self) -> None:
        """Commit changed records; historical records are never copied for a save."""
        with self._launch_lock, self._persistence_lock:
            self.store.flush()
            self._dirty = False

    def _live_tasks(self):
        """Select executors still needing process supervision or final evidence."""
        for task in self._tasks.select(status=("preparing", "unknown", "pending", "starting", "running", "stopping")):
            if not task.get("observed"):
                yield task
        for task_id in tuple(self._task_runtime):
            task = self._tasks.get(task_id)
            if task and task.get("process_status") in {"stopped", "failed"}:
                yield task

    def _allocate_task_id(self, *, base_root: str | None = None) -> str:
        """Reserve a task ID from the workspace-wide Single/Super sequence."""
        return allocate_task_id(self.workspace)

    def _mark_dirty(self) -> None:
        self._dirty = True

    def _agent_is_online(self, agent: Dict[str, Any]) -> bool:
        return not bool(agent.get("client_exit")) and (_now() - agent.get("last_seen", 0)) <= self.offline_timeout

    def _agent_status(self, agent: Dict[str, Any]) -> str:
        if bool(agent.get("client_exit")):
            return "exit"
        return "online" if self._agent_is_online(agent) else "offline"

    def _get_launch_root(self, root_id: str) -> Dict[str, str]:
        if root_id in self._launch_uploads:
            return self._launch_uploads[root_id]
        for root in self._launch_roots:
            if root["id"] == root_id:
                return root
        raise KeyError(f"Launch root '{root_id}' not found")

    def _safe_under_root(self, root_path: str, rel_path: str) -> str:
        root = os.path.realpath(root_path)
        clean = (rel_path or "").strip().lstrip("/")
        candidate = os.path.realpath(os.path.join(root, clean))
        if not (candidate == root or candidate.startswith(root + os.sep)):
            raise ValueError("Path traversal is not allowed")
        return candidate

    def _launchable_workspace_dir(self, ws):
        """Resolve the canonical workspace used by execution and archive transport."""
        path = pathlib.Path(ws["workspace_dir"])
        if not path.is_dir() or path.is_symlink():
            raise ValueError(f"Task workspace is missing or is a symlink: {path}")
        return str(path)

    def _create_task_workspace_archive(self, ws: Dict[str, Any], archive_stem: str = "") -> Tuple[str, str, str]:
        workspace_dir = self._launchable_workspace_dir(ws)
        archive_stem = _safe_name(
            archive_stem or os.path.basename(os.path.abspath(ws.get("workspace_dir", ""))),
            "workspace",
        )
        return create_workspace_archive(
            workspace_dir,
            archive_stem=archive_stem,
            root_name="workspace",
            ignore_patterns=_workspace_sync_ignore_patterns_from_cfg(self.cfg),
        )

    def _workspace_archive_download_url(self, archive_ref: str, launch_mode: str, master_host: str = "") -> str:
        if not self.tcp:
            raise ValueError("Current master has no TCP listener; cannot provide workspace archive URL")
        host = str(master_host or "").strip() or self._cluster_master_ip(launch_mode)
        return f"http://{host}:{self.port}/api/workspace/{archive_ref}.tar.gz"

    def _sync_workspace_back_enabled(self) -> bool:
        default_args = _plain_config_value(self.cfg.get_value("launch.default_args", {}) or {})
        if isinstance(default_args, dict) and "use_zip_workspace" in default_args:
            return _as_bool(default_args.get("use_zip_workspace"), True)
        return _as_bool(self.cfg.get_value("launch.default_args.use_zip_workspace", True), True)

    def _task_uses_zip_workspace(self, task: Dict[str, Any]) -> bool:
        structured = task.get("cli_args_structured") or {}
        if isinstance(structured, dict) and "use_zip_workspace" in structured:
            return _as_bool(structured.get("use_zip_workspace"), True)
        return True

    def _resolve_workspace_sync_target(self, agent_id: str) -> Dict[str, Any]:
        agent_id = str(agent_id or "").strip()
        if not agent_id:
            raise ValueError("'agent_id' is required")
        with self._agents_lock:
            agents = list(self._agents.select(status="online"))
            agent = next((item for item in agents if str(item.get("id") or "").strip() == agent_id), None)
        associated = self._launched_task_for_agent_id(agent_id)
        with self._tasks_lock:
            tasks = [associated] if associated is not None else list(self._live_tasks())

        def task_sort_key(task: Dict[str, Any]) -> float:
            try:
                return float(task.get("started_at") or task.get("created_at") or 0)
            except (TypeError, ValueError):
                return 0.0

        matched_tasks: List[Dict[str, Any]] = []
        for task in sorted(tasks, key=task_sort_key, reverse=True):
            if str(task.get("client_id") or "").strip() == agent_id:
                matched_tasks.append(task)
                continue
            if str(task.get("registered_agent_id") or "").strip() == agent_id:
                matched_tasks.append(task)
                continue
            if agent is not None and self._agent_for_task_unlocked(task, [agent]) is not None:
                matched_tasks.append(task)
        if not matched_tasks:
            raise ValueError(f"No managed task is associated with agent '{agent_id}'")

        task = matched_tasks[0]
        if not self._task_uses_zip_workspace(task):
            raise ValueError("The matched task was launched with a shared workspace; sync-back is not needed")
        workspace_id = str(task.get("workspace_id") or "").strip()
        if not workspace_id:
            raise ValueError(f"Task '{task.get('task_id')}' has no workspace_id")
        ws = self._get_workspace(workspace_id)
        target_dir = self._launchable_workspace_dir(ws)
        return {
            "agent": agent,
            "task": task,
            "workspace": ws,
            "target_dir": target_dir,
        }

    def _workspace_sync_status(self, agent_id: str = "") -> Dict[str, Any]:
        agent_id = str(agent_id or "").strip()
        data: Dict[str, Any] = {
            "enabled": False,
            "use_zip_workspace": self._sync_workspace_back_enabled(),
            "agent_id": agent_id,
            "reason": "",
        }
        if not data["use_zip_workspace"]:
            data["reason"] = "Disabled because launch.default_args.use_zip_workspace is false"
            return data
        if not agent_id:
            data["enabled"] = True
            data["reason"] = "Sync-back is globally available for zip workspace launches"
            return data
        try:
            target = self._resolve_workspace_sync_target(agent_id)
        except (KeyError, ValueError) as exc:
            data["reason"] = str(exc)
            return data
        task = target["task"]
        ws = target["workspace"]
        data.update({
            "enabled": True,
            "reason": "Sync-back is available",
            "task_id": task.get("task_id", ""),
            "workspace_id": ws.get("workspace_id", ""),
            "target_dir": target["target_dir"],
            "dut_name": task.get("dut_name", ""),
            "selected_module": task.get("selected_module", ""),
        })
        return data

    def _remove_path(self, path: str) -> None:
        if os.path.islink(path) or os.path.isfile(path):
            os.unlink(path)
        elif os.path.isdir(path):
            shutil.rmtree(path)

    def _replace_directory(self, source_dir: str, target_dir: str) -> None:
        source_dir = os.path.abspath(source_dir)
        target_dir = os.path.abspath(target_dir)
        if not os.path.isdir(source_dir):
            raise ValueError(f"Source directory not found: {source_dir}")
        if os.path.exists(target_dir) and not os.path.isdir(target_dir):
            raise ValueError(f"Sync target exists but is not a directory: {target_dir}")
        parent = os.path.dirname(target_dir)
        os.makedirs(parent, exist_ok=True)
        base = os.path.basename(target_dir.rstrip(os.sep)) or "workspace"
        token = secrets.token_hex(6)
        tmp_target = os.path.join(parent, f".{base}.sync-{token}.new")
        backup_target = os.path.join(parent, f".{base}.sync-{token}.bak")
        moved_old = False
        try:
            if os.path.exists(tmp_target):
                self._remove_path(tmp_target)
            shutil.move(source_dir, tmp_target)
            if os.path.exists(target_dir) or os.path.islink(target_dir):
                os.rename(target_dir, backup_target)
                moved_old = True
            os.rename(tmp_target, target_dir)
        except Exception:
            if os.path.exists(tmp_target) or os.path.islink(tmp_target):
                self._remove_path(tmp_target)
            if moved_old and not (os.path.exists(target_dir) or os.path.islink(target_dir)) and (
                os.path.exists(backup_target) or os.path.islink(backup_target)
            ):
                os.rename(backup_target, target_dir)
            raise
        else:
            if moved_old and (os.path.exists(backup_target) or os.path.islink(backup_target)):
                self._remove_path(backup_target)

    def _restore_workspace_archive_to_target(self, archive_path: str, target_dir: str) -> None:
        staging_dir = tempfile.mkdtemp(prefix="ucagent_workspace_sync_")
        try:
            extracted_root = extract_workspace_root_archive(archive_path, staging_dir, root_name="workspace")
            self._replace_directory(extracted_root, target_dir)
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

    def _sync_workspace_archive_back(self, agent_id: str, archive_path: str, archive_size: int = 0) -> Dict[str, Any]:
        if not self._sync_workspace_back_enabled():
            raise ValueError("Workspace sync-back is disabled because launch.default_args.use_zip_workspace is false")
        target = self._resolve_workspace_sync_target(agent_id)
        task = target["task"]
        ws = target["workspace"]
        target_dir = target["target_dir"]
        self._restore_workspace_archive_to_target(archive_path, target_dir)
        sync_info = {
            "agent_id": str(agent_id or "").strip(),
            "task_id": task.get("task_id", ""),
            "workspace_id": ws.get("workspace_id", ""),
            "target_dir": target_dir,
            "archive_size": int(archive_size or 0),
            "synced_at": _now(),
        }
        with self._workspaces_lock:
            ws_locked = self._workspaces.get(ws.get("workspace_id"))
            if ws_locked is not None:
                ws_locked["last_sync_back"] = dict(sync_info)
        with self._tasks_lock:
            task_locked = self._tasks.get(task.get("task_id"))
            if task_locked is not None:
                task_locked["workspace_sync_back"] = dict(sync_info)
        self._mark_dirty()
        _master_log(
            f"Workspace sync-back from agent '{agent_id}' restored task '{sync_info['task_id']}' "
            f"to {target_dir}"
        )
        return sync_info

    def _snapshot_agents(self) -> List[Dict[str, Any]]:
        with self._agents_lock:
            return [dict(v) for v in self._agents.select(status="online")]

    def _create_task_record(self, data: Dict[str, Any]) -> Dict[str, Any]:
        task_id = _safe_name(str(data.get("task_id") or "").strip(), "")
        requested_task_id = bool(task_id)
        if not task_id:
            task_id = self._allocate_task_id()
        with self._tasks_lock:
            if requested_task_id and task_id in self._tasks and task_id not in self._dispatching:
                raise ValueError(f"Task '{task_id}' already exists")
        client_id = str(data.get("client_id") or uuid.uuid4().hex)
        log_dir = pathlib.Path(self._db_dir) / "task_history" / task_id / client_id
        log_dir.mkdir(parents=True, exist_ok=True)
        stdout_log = str(log_dir / "stdout.log")
        stderr_log = str(log_dir / "stderr.log")
        web_console_log = str(log_dir / "web_console.log")
        launch_mode = _normalize_launch_mode(data.get("launch_mode", "process"))
        req = data.get("cli_args_structured", {})
        task = {
            "task_id": task_id,
            "task_name": req.get("task_name") if req.get("agent_role") in {"single", "super"} else data.get("task_name") or task_id,
            "client_id": client_id,
            "workspace_id": data.get("workspace_id", ""),
            "launch_mode": launch_mode,
            "cluster": data.get("cluster", {}),
            "workspace_dir": data.get("workspace_dir", ""),
            "dut_name": data.get("dut_name", ""),
            "selected_module": data.get("selected_module", ""),
            "main_verilog_path": data.get("main_verilog_path", ""),
            "env": data.get("env", {}),
            "cli_args_structured": data.get("cli_args_structured", {}),
            "cli_args_extra": data.get("cli_args_extra", []),
            "resolved_command": data.get("resolved_command", []),
            "pid": None,
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "process_status": "pending",
            "exit_code": None,
            "registered_to_master": False,
            "registered_agent_id": "",
            "stdout_log_path": stdout_log,
            "stderr_log_path": stderr_log,
            "web_console_log_path": web_console_log,
            "cmd_api": data.get("cmd_api", {}),
            "terminal_api": data.get("terminal_api", {}),
            "web_console": data.get("web_console", {}),
        }
        for key in ("workflow", "plugin", "source_workspace", "agent_role", "owner_session_id", "resources",
                    "submission_key", "business_key", "instruction", "request_id", "failure_count", "launch_profile"):
            if key in req:
                task[key] = copy.deepcopy(req[key])
        if task.get("agent_role") == "super":
            task["output_logs"] = ({"system": req["log_file"], "messages": req["msg_file"]}
                                   if req.get("log_file") and req.get("msg_file") else {})
            task.update(stdout_log_path="", stderr_log_path="", web_console_log_path="")
        else:
            pathlib.Path(stdout_log).touch()
            pathlib.Path(stderr_log).touch()
            pathlib.Path(web_console_log).touch()
        with self._tasks_lock:
            if task_id in self._tasks and task_id not in self._dispatching:
                if requested_task_id:
                    raise ValueError(f"Task '{task_id}' already exists")
                raise ValueError("Generated duplicate task id")
            previous = self._tasks.get(task_id, {})
            if previous.get("client_id") == client_id:
                for key in ("preparation_log_path", "preparation_progress", "preparation_failure"):
                    if key in previous:
                        task[key] = copy.deepcopy(previous[key])
            self._tasks[task_id] = task
            task = self._tasks[task_id]
        if task["workspace_id"]:
            with self._workspaces_lock:
                ws = self._workspaces.get(task["workspace_id"])
                if ws is not None:
                    ws["task_id"] = task_id
        self._mark_dirty()
        return task

    def _build_ucagent_command(
        self,
        req: Dict[str, Any],
        prepared: Dict[str, Any],
        cmd_api: Dict[str, Any],
        master_host: str = "",
    ) -> Tuple[List[str], Dict[str, str]]:
        """Build the child Agent CLI command and resolve its environment from launch settings."""
        import ucagent
        cli_path = self._master_source_cli_path() or os.path.join(os.path.dirname(ucagent.__file__), "__main__.py")
        workspace_dir = prepared["workspace_dir"]
        launch_mode = _normalize_launch_mode(req.get("launch_mode", "process"))
        if req.get("use_zip_workspace", True):
            archive_ref = str(req.get("task_id") or req.get("workspace_id") or "").strip()
            workspace_arg = self._workspace_archive_download_url(archive_ref, launch_mode, master_host)
        else:
            workspace_arg = workspace_dir
        argv = [sys.executable, cli_path, workspace_arg, prepared["dut_name"]]

        def add_flag(flag: str, enabled: Any) -> None:
            if enabled:
                argv.append(flag)

        def add_value(flag: str, value: Any) -> None:
            if value is None:
                return
            if isinstance(value, str) and not value.strip():
                return
            argv.extend([flag, str(value)])

        def add_list(flag: str, values: List[Any]) -> None:
            for value in values or []:
                add_value(flag, value)

        add_flag("--internal-super", req.get("agent_role") == "super")
        add_flag("--internal-switch-config", req.get("switch_config"))
        if req.get("agent_role") != "super":
            add_value("--agent-mode", req.get("agent_mode"))
            if req.get("agent_mode") == "multi":
                add_value("--task-name", req.get("task_name"))
                if "preparation" in req:
                    add_value("--prepare-options", json.dumps(req["preparation"]))
        add_value("--config", req.get("config"))
        add_list("--plugin", req.get("plugin", []))
        add_list("--application", req.get("applications", []))
        add_value("--workspace-base", req.get("workspace_base"))
        add_value("--template-dir", req.get("template_dir"))
        add_flag("--template-overwrite", req.get("template_overwrite"))
        add_list("--template-cfg-override", req.get("template_cfg_override", []))
        add_value("--output", req.get("output"))

        override = req.get("override") or {}
        if req.get("agent_mode") in {"single", "multi"} and req.get("client_id"):
            override = {**override, "agent_run.client_id": req["client_id"]}
        if override:
            override_str = ",".join(f"{k}={v!r}" for k, v in override.items())
            add_value("--override", override_str)
        if req.get("applications") == []:
            add_value("--override", "applications=[]")
        if req.get("plugin") == []:
            add_value("--override", "plugin.selectors=[]")

        add_flag("--stream-output", req.get("stream_output"))
        add_flag("--human", req.get("human"))
        add_value("--interaction-mode", req.get("interaction_mode"))
        if req.get("force_todo") is not None:
            argv.append("--force-todo" if req["force_todo"] else "--no-force-todo")
        if req.get("use_todo_tools") is not None:
            argv.append("--use-todo-tools" if req["use_todo_tools"] else "--no-use-todo-tools")
        add_flag("--emulate-config", req.get("emulate_config"))
        if req.get("use_skill") is True:
            argv.append("--use-skill")
        elif req.get("use_skill") is False:
            argv.append("--no-use-skill")
        if req.get("extra_skill_path"):
            add_value("--extra-skill-path", req.get("extra_skill_path"))
        add_value("--seed", req.get("seed"))
        add_flag("--tui", req.get("tui"))
        web_console = req.get("web_console")
        if web_console in (True, "__default__", "__bare__", "__enabled__"):
            # Use cmd_api password when web console is enabled without explicit config
            argv.append("--web-console")
        elif isinstance(web_console, str) and web_console.strip():
            # Check if password is already provided in the web_console spec (format: [ip[:port]] [password])
            web_console_spec = web_console.strip()
            if " " not in web_console_spec:  # no password provided, add cmd_api password
                web_console_spec = f"{web_console_spec} {cmd_api['password']}"
            add_value("--web-console", web_console_spec)
        web_terminal = req.get("web_terminal")
        if web_terminal in (True, "__default__", "__bare__", "__enabled__"):
            argv.append("--web-terminal")
        else:
            add_value("--web-terminal", web_terminal)
        add_value("--sys-tips", req.get("sys_tips"))
        add_list("--ex-tools", req.get("ex_tools", []))
        if req.get("no_embed_tools") is not None:
            if req.get("no_embed_tools") is True:
                argv.append("--no-embed-tools")
            else:
                add_value("--no-embed-tools", "false")
        if req.get("loop") is not None:
            argv.append("--loop" if req["loop"] else "--no-loop")
        add_value("--loop-msg", req.get("loop_msg"))
        add_flag("--log", req.get("log"))
        add_value("--log-file", req.get("log_file"))
        add_value("--msg-file", req.get("msg_file"))
        add_flag("--mcp-server", req.get("mcp_server"))
        add_flag("--mcp-server-no-file-tools", req.get("mcp_server_no_file_tools"))
        add_value("--mcp-server-host", req.get("mcp_server_host"))
        if req.get("mcp_server_port") is not None:
            add_value("--mcp-server-port", req.get("mcp_server_port"))
        if req.get("force_stage_index") is not None:
            add_value("--force-stage-index", req.get("force_stage_index"))
        if req.get("no_write"):
            argv.append("--no-write")
            argv.extend([str(v) for v in req.get("no_write", [])])
        add_value("--gen-instruct-file", req.get("gen_instruct_file"))
        add_value("--backend", req.get("backend"))
        add_list("--append-py-path", req.get("append_py_path", []))
        add_list("--ref", req.get("ref", []))
        add_list("--skip", req.get("skip", []))
        add_list("--unskip", req.get("unskip", []))
        add_list("--icmd", req.get("icmd", []))
        add_flag("--no-history", req.get("no_history"))
        add_flag("--enable-context-manage-tools", req.get("enable_context_manage_tools"))
        if req.get("exit_on_completion") is not None:
            argv.append("--exit-on-completion" if req["exit_on_completion"] else "--no-exit-on-completion")
        add_value("--client-id", req.get("client_id"))
        raw_meta = req.get("meta") or {}
        if isinstance(raw_meta, dict):
            for key, value in raw_meta.items():
                meta_key = str(key or "").strip()
                if not meta_key:
                    continue
                if isinstance(value, (dict, list, tuple)):
                    meta_value = json.dumps(value, ensure_ascii=False)
                elif value is None:
                    meta_value = ""
                else:
                    meta_value = str(value)
                add_value("--meta", f"{meta_key}={meta_value}")
        elif isinstance(raw_meta, list):
            for item in raw_meta:
                text = str(item or "").strip()
                if "=" in text:
                    add_value("--meta", text)

        master_spec = (req.get("master") or "").strip()
        if not master_spec:
            if not self.tcp:
                raise ValueError("Current master has no TCP listener; cannot auto-connect launched task")
            launch_mode = _normalize_launch_mode(req.get("launch_mode", "process"))
            master_host_for_task = str(master_host or "").strip() or self._cluster_master_ip(launch_mode)
            host_port = f"{master_host_for_task}:{self.port}"
            if self.access_key:
                master_spec = f"{host_port} {self.access_key}"
            else:
                master_spec = host_port
        host_port, key = _split_master_spec(master_spec)
        if host_port:
            argv.extend(["--master", host_port])
            if key:
                argv.append(key)

        export_cmd_spec = req.get("export_cmd_api")
        if not export_cmd_spec:
            export_cmd_spec = f"{cmd_api['host']}:{cmd_api['port']} {cmd_api['password']}"
        add_value("--export-cmd-api", export_cmd_spec)
        add_value("--web-console-capture-path", req.get("web_console_capture_path"))

        argv.extend([str(v) for v in req.get("extra_args", []) if str(v).strip()])

        env = self._launch_environment(req)
        if req.get("application_sources"):
            from ucagent.core.plugins import load_plugins, pinned_application_sources
            from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
            sources = pinned_application_sources(env)
            for item in load_plugins(req["application_sources"], check_dependencies=False):
                sources[item.plugin.name] = str(pathlib.Path(item.source).resolve()) if item.python_import_root is not None else item.selector
            env[CONFIG_APPLICATION_SOURCES_ENV] = json.dumps(sources)
        if self.access_key:
            env["UCAGENT_WORKSPACE_ARCHIVE_KEY"] = self.access_key
        if self.password:
            env["UCAGENT_WORKSPACE_ARCHIVE_PASSWORD"] = self.password
        return argv, env

    def _pipe_task_log(self, task_id: str, stream: Any, log_fh: Any, stream_name: str) -> None:
        try:
            read = ((lambda: stream.read(4096)) if self._tasks.get(task_id, {}).get("agent_role") == "super"
                    else stream.readline)
            for line in iter(read, ""):
                log_fh.write(line)
        except Exception as exc:
            warning(f"Task {task_id} {stream_name} capture failed: {exc}")
        finally:
            try:
                stream.close()
            except Exception:
                pass
            try:
                log_fh.flush()
            except Exception:
                pass

    def _close_task_runtime(self, task_id: str, join_timeout: float = 5.0) -> None:
        runtime = self._task_runtime.pop(task_id, None)
        if not runtime:
            return
        for key in ("log_process",):
            proc = runtime.get(key)
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                except OSError:
                    pass
        stop_event = runtime.get("log_stop_event")
        if stop_event is not None:
            try:
                stop_event.set()
            except Exception:
                pass
        for proc in runtime.get("port_forward_processes") or []:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                except OSError:
                    pass
        current_thread = threading.current_thread()
        for key in ("stdout_thread", "stderr_thread"):
            thread = runtime.get(key)
            if thread is not None and thread is not current_thread:
                try:
                    thread.join(timeout=join_timeout)
                except RuntimeError:
                    pass
        task = self._tasks.get(task_id)
        if task and task.get("agent_role") == "super" and runtime.get("stderr_log") is not None:
            process = runtime.get("process")
            if process is not None and process.poll() not in (None, 0):
                task["launch_error"] = (runtime["stdout_log"].snapshot()
                                        + runtime["stderr_log"].snapshot())[-32768:]
        for key in ("stdout_log", "stderr_log"):
            fh = runtime.get(key)
            if fh is None:
                continue
            try:
                fh.flush()
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass

    def _cluster_alive_status(self, task: Dict[str, Any]) -> Tuple[bool, Optional[int], str]:
        mode = task.get("launch_mode", "process")
        cluster = task.get("cluster") or {}
        name = str(cluster.get("name") or "").strip()
        if mode == "docker":
            if not name:
                return False, None, "missing docker container name"
            if not self._docker_cli_available():
                try:
                    container = self._docker_sdk_client().containers.get(name)
                    container.reload()
                    state = container.attrs.get("State") or {}
                    running = bool(state.get("Running"))
                    exit_code = state.get("ExitCode")
                    return running, int(exit_code) if exit_code is not None else None, str(state.get("Status") or "")
                except Exception as exc:
                    return False, None, str(exc)
            code, stdout, stderr = self._run_control_command(
                ["docker", "inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", name],
                timeout=3.0,
            )
            if code != 0:
                return False, None, (stderr or stdout).strip()
            parts = stdout.strip().split()
            running = bool(parts and parts[0].lower() == "true")
            exit_code = None
            if len(parts) > 1:
                try:
                    exit_code = int(parts[1])
                except ValueError:
                    exit_code = None
            return running, exit_code, stdout.strip()
        if mode == "docker_swarm":
            if not name:
                return False, None, "missing docker service name"
            if not self._docker_cli_available():
                try:
                    service = self._docker_sdk_client().services.get(name)
                    tasks = service.tasks()
                    states = [str(((item.get("Status") or {}).get("State")) or "").lower() for item in tasks]
                    detail = ", ".join(states)
                    if any(state in {"running", "preparing", "starting", "pending", "assigned"} for state in states):
                        return True, None, detail
                    if any(state in {"failed", "rejected"} for state in states):
                        return False, 1, detail
                    if any(state in {"complete", "shutdown"} for state in states):
                        return False, 0, detail
                    return False, None, detail
                except Exception as exc:
                    return False, None, str(exc)
            code, stdout, stderr = self._run_control_command(
                ["docker", "service", "ps", name, "--no-trunc", "--format", "{{.CurrentState}}"],
                timeout=3.0,
            )
            if code != 0:
                return False, None, (stderr or stdout).strip()
            current = stdout.strip().lower()
            if "running" in current or "preparing" in current or "starting" in current:
                return True, None, stdout.strip()
            if "complete" in current or "shutdown" in current:
                return False, 0, stdout.strip()
            if "failed" in current or "rejected" in current:
                return False, 1, stdout.strip()
            return False, None, stdout.strip()
        if mode == "k8s":
            if not name:
                return False, None, "missing Kubernetes job name"
            namespace = str(cluster.get("namespace") or self._launch_cluster_config()["k8s_namespace"])
            if not self._k8s_cli_available():
                try:
                    _k8s_client, _core = self._k8s_sdk_clients()
                    job = _k8s_client.BatchV1Api().read_namespaced_job(name=name, namespace=namespace)
                    status = job.status
                    return self._cluster_job_status(
                        self._int_or_zero(status.active if status else 0),
                        self._int_or_zero(status.succeeded if status else 0),
                        self._int_or_zero(status.failed if status else 0),
                    )
                except Exception as exc:
                    return False, None, str(exc)
            code, stdout, stderr = self._run_control_command(
                [
                    "kubectl", "get", "job", name,
                    "-n", namespace,
                    "-o", f"jsonpath={_K8S_JOB_STATUS_JSONPATH}",
                ],
                timeout=4.0,
            )
            if code != 0:
                return False, None, (stderr or stdout).strip()
            parts = stdout.strip().split()
            return self._cluster_job_status(
                self._int_or_zero(parts[0] if len(parts) > 0 else 0),
                self._int_or_zero(parts[1] if len(parts) > 1 else 0),
                self._int_or_zero(parts[2] if len(parts) > 2 else 0),
            )
        return False, None, ""

    def _flush_task_runtime_logs(self, task_id: str) -> None:
        runtime = self._task_runtime.get(task_id)
        if not runtime:
            return
        task = self._tasks.get(task_id)
        if task and task.get("agent_role") == "super" and runtime.get("stderr_log") is not None:
            process = runtime.get("process")
            if process is not None and process.poll() not in (None, 0):
                task["launch_error"] = (runtime["stdout_log"].snapshot()
                                        + runtime["stderr_log"].snapshot())[-32768:]
        for key in ("stdout_log", "stderr_log"):
            fh = runtime.get(key)
            if fh is None:
                continue
            try:
                fh.flush()
            except Exception:
                pass

    def _mark_task_services_stopped(self, task: Dict[str, Any]) -> None:
        """Retire all service endpoints together when the execution ends."""
        for name in ("cmd_api", "terminal_api", "web_console"):
            if task.get(name):
                task[name]["status"] = "stopped"
        if task.get("agent_role") == "single" and task.get("started_at"):
            self._archive_task(task)

    def _drain_finished_task_runtime(self, task: Dict[str, Any]) -> None:
        runtime = self._task_runtime.get(task.get("task_id"))
        if not runtime:
            return
        proc = runtime.get("process")
        if proc is not None and proc.poll() is not None:
            self._close_task_runtime(task["task_id"])
            task["exit_code"] = proc.returncode
            task["finished_at"] = task.get("finished_at") or _now()
            task["process_status"] = (
                "stopped"
                if task.get("process_status") == "stopping" or proc.returncode == 0
                else "failed"
            )
            self._mark_task_services_stopped(task)
            self._mark_dirty()
        else:
            self._flush_task_runtime_logs(task["task_id"])

    def _probe_child_service(self, svc: Dict[str, Any], task: Optional[Dict[str, Any]] = None) -> bool:
        if not svc.get("enabled"):
            return False
        import requests

        try:
            kwargs: Dict[str, Any] = {"timeout": 1.5}
            if svc.get("password"):
                kwargs["auth"] = ("", svc["password"])
            base = self._task_service_base_url(task, svc) if task else str(svc.get("base_url_internal") or "").strip()
            if not base:
                return False
            url = base.rstrip("/") + "/api/status"
            resp = requests.get(url, **kwargs)
            return resp.ok
        except Exception:
            return False

    def _task_swarm_service_base_url(self, task: Dict[str, Any], svc: Dict[str, Any]) -> str:
        if task.get("launch_mode") != "docker_swarm":
            return ""
        cluster = task.get("cluster") or {}
        name = str(cluster.get("name") or "").strip()
        if not name:
            return ""
        try:
            port = int(svc.get("port"))
        except (TypeError, ValueError):
            return ""
        return f"http://{name}:{port}"

    def _task_service_base_url(self, task: Dict[str, Any], svc: Dict[str, Any]) -> str:
        base = self._task_swarm_service_base_url(task, svc)
        if not base:
            base = str(svc.get("base_url_internal") or svc.get("tcp_url") or "").strip()
        if not base and svc.get("host") and svc.get("port"):
            base = f"{svc['host']}:{svc['port']}"
        if base and not base.startswith("http"):
            base = f"http://{base}"
        return base.rstrip("/")

    def _agent_for_task_unlocked(self, task: Dict[str, Any], agents: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        task_client_id = str(task.get("client_id") or "").strip()
        pid = task.get("pid")
        pid_str = str(pid) if pid not in (None, "") else ""
        task_workspace = os.path.abspath(task.get("workspace_dir", "")) if task.get("workspace_dir") else ""
        for agent in agents:
            agent_id = str(agent.get("id") or "").strip()
            if task_client_id and agent_id == task_client_id:
                return agent
            if task.get("agent_role") in {"super", "single"} and task_client_id:
                continue
            extra = agent.get("extra") or {}
            agent_pid = extra.get("pid")
            agent_pid_str = str(agent_pid) if agent_pid not in (None, "") else ""
            agent_workspace = str(extra.get("workspace") or "").strip()
            agent_workspace_abs = os.path.abspath(agent_workspace) if agent_workspace else ""
            if (pid_str and agent_pid_str == pid_str) or (task_workspace and agent_workspace_abs == task_workspace):
                return agent
        return None

    def _remember_agent_launch_task_id(self, agent_id: str, task_id: str) -> bool:
        agent_id = str(agent_id or "").strip()
        task_id = str(task_id or "").strip()
        if not agent_id or not task_id:
            return False
        with self._agents_lock:
            agent = self._agents.get(agent_id)
            if agent is None or agent.get("last_launch_task_id") == task_id:
                return False
            agent["last_launch_task_id"] = task_id
        self._mark_dirty()
        return True

    def _remember_task_launch_agent(self, task: Dict[str, Any]) -> None:
        task_id = str((task or {}).get("task_id") or "").strip()
        if not task_id:
            return
        for key in ("registered_agent_id", "client_id"):
            if self._remember_agent_launch_task_id(str((task or {}).get(key) or ""), task_id):
                return
        with self._agents_lock:
            agents = list(self._agents.select(status="online"))
        matched_agent = self._agent_for_task_unlocked(task or {}, agents)
        matched_agent_id = str((matched_agent or {}).get("id") or "").strip()
        self._remember_agent_launch_task_id(matched_agent_id, task_id)

    def _merge_task_agent_runtime_info(self, task: Dict[str, Any], agent: Dict[str, Any]) -> bool:
        changed = False
        if task.get("agent_role") == "single" and task.get("client_id") == agent.get("id"):
            execution = (agent.get("extra") or {}).get("runtime", {}).get("execution")
            if execution and task.get("execution") != execution:
                task["execution"] = execution
                changed = True
        if task.get("agent_role") == "super":
            runtime = (agent.get("extra") or {}).get("runtime", {})
            if task.get("execution_reserved") and runtime.get("reservation") != task.get("execution_reservation"):
                runtime = {}  # A heartbeat captured before resume cannot release its new reservation.
            if runtime.get("snapshot") and task.get("runtime_snapshot") != runtime["snapshot"]:
                task["runtime_snapshot"] = copy.deepcopy(runtime["snapshot"])
                changed = True
            for key in ("execution", "subs_drained"):
                if key in runtime and task.get(key) != runtime[key]:
                    task[key] = runtime[key]
                    changed = True
            if runtime.get("subs_drained") and runtime.get("execution") in {"paused", "waiting_human"}:
                task["execution_reserved"] = False
        cmd_api_tcp = str(agent.get("cmd_api_tcp") or "").strip()
        if cmd_api_tcp:
            reported_cmd_api = {"tcp_url": cmd_api_tcp}
            if task.get("cmd_api", {}).get("port") == 0:
                reported_cmd_api["port"] = urlsplit(cmd_api_tcp).port
            if task.get("launch_mode") != "docker_swarm":
                reported_cmd_api["base_url_internal"] = cmd_api_tcp
            merged_cmd_api = _merge_runtime_service_info(task.get("cmd_api"), reported_cmd_api)
            if merged_cmd_api != (task.get("cmd_api") or {}):
                task["cmd_api"] = merged_cmd_api
                changed = True
        reported_terminal_api = agent.get("terminal_api") or {}
        merged_terminal_api = _merge_runtime_service_info(task.get("terminal_api"), reported_terminal_api)
        if merged_terminal_api != (task.get("terminal_api") or {}):
            task["terminal_api"] = merged_terminal_api
            changed = True
        reported_web_console = agent.get("web_console") or {}
        merged_web_console = _merge_runtime_service_info(task.get("web_console"), reported_web_console)
        if merged_web_console != (task.get("web_console") or {}):
            task["web_console"] = merged_web_console
            changed = True
        return changed

    def _refresh_task_runtime_info_from_agent(self, task: Dict[str, Any]) -> None:
        with self._agents_lock:
            agent = self._agent_for_task_unlocked(task, list(self._agents.select(status="online")))
        if agent and self._merge_task_agent_runtime_info(task, agent):
            self._mark_dirty()

    def _refresh_task_states(self) -> None:
        now = _now()
        agents = self._snapshot_agents()
        remembered_launch_agents: List[Tuple[str, str]] = []
        with self._tasks_lock:
            for task in list(self._live_tasks()):
                task_id = task["task_id"]
                if str(task.get("process_status") or "") in {WAITING_TASK_STATUS, "preparing"}:
                    # Waiting tasks have no process, agent, or services to probe;
                    # the dispatch loop starts them when a slot frees up.
                    continue
                launch_mode = task.get("launch_mode", "process")
                pid = task.get("pid")
                runtime = self._task_runtime.get(task_id)
                registered = self._agents.get(task.get("client_id"))
                matched_agent = self._agent_for_task_unlocked(task, [registered] if registered else agents)
                matched_agent_id = str((matched_agent or {}).get("id") or "").strip()
                matched_agent_online = bool(matched_agent and self._agent_is_online(matched_agent))
                matched_agent_exited = bool(matched_agent and matched_agent.get("client_exit"))
                if matched_agent_id:
                    remembered_launch_agents.append((matched_agent_id, task_id))
                if matched_agent and self._merge_task_agent_runtime_info(task, matched_agent):
                    self._mark_dirty()
                registered = matched_agent_online
                if task.get("registered_to_master") != registered:
                    task["registered_to_master"] = registered
                    self._mark_dirty()
                if task.get("registered_agent_id") != matched_agent_id:
                    task["registered_agent_id"] = matched_agent_id
                    self._mark_dirty()

                if (
                    task.get("process_status") == "starting"
                    and not task.get("started_at")
                    and not task.get("finished_at")
                    and (
                        (launch_mode == "process" and not runtime and not pid)
                        or (
                            launch_mode in _CONTAINER_LAUNCH_MODES
                            and not str((task.get("cluster") or {}).get("name") or "").strip()
                        )
                    )
                ):
                    continue

                alive = False
                runtime_exit_detected = False
                cluster_state_unknown = False
                exit_code = task.get("exit_code")
                if launch_mode in _CONTAINER_LAUNCH_MODES:
                    alive, cluster_exit_code, _cluster_detail = self._cluster_alive_status(task)
                    if cluster_exit_code is not None:
                        exit_code = cluster_exit_code
                    cluster_state_unknown = not alive and cluster_exit_code is None
                    runtime_exit_detected = not alive and cluster_exit_code is not None
                    if launch_mode == "k8s" and alive:
                        self._start_k8s_port_forwards(task)
                elif runtime and runtime.get("process") is not None:
                    code = runtime["process"].poll()
                    alive = code is None
                    if code is not None:
                        exit_code = code
                        runtime_exit_detected = True
                else:
                    alive = _is_pid_alive(pid)
                    runtime_exit_detected = bool(pid) and not alive

                if runtime_exit_detected and launch_mode == "process" and pid:
                    try:
                        os.killpg(int(pid), 0)
                    except ProcessLookupError:
                        pass
                    except PermissionError:
                        alive, runtime_exit_detected = True, False
                    else:
                        alive, runtime_exit_detected = True, False

                if task["process_status"] in {"starting", "running", "stopping", "unknown"}:
                    cmd_ok = self._probe_child_service(task["cmd_api"], task)
                    term_ok = self._probe_child_service(task["terminal_api"], task)
                    term_enabled = bool((task.get("terminal_api") or {}).get("enabled"))
                    if cluster_state_unknown:
                        started_at = float(task.get("started_at") or task.get("created_at") or 0)
                        if task["process_status"] == "starting" and started_at and (now - started_at) < 15:
                            continue
                        task["process_status"] = "unknown"
                        task["error"] = "Executor status is unavailable; workspace remains reserved"
                        self._mark_dirty()
                        continue
                    if not runtime_exit_detected and (matched_agent_online or cmd_ok):
                        alive = True
                    if not alive:
                        task["finished_at"] = task.get("finished_at") or now
                        task["exit_code"] = exit_code
                        task["process_status"] = (
                            "stopped"
                            if task["process_status"] == "stopping" or exit_code in (None, 0)
                            else "failed"
                        )
                        if launch_mode == "docker_swarm" and not task.get("cluster_debug_logged"):
                            cluster_name = str((task.get("cluster") or {}).get("name") or "").strip()
                            detail = self._docker_swarm_task_detail(cluster_name)
                            if detail:
                                self._append_task_log(
                                    task["stderr_log_path"],
                                    f"Docker Swarm task detail for {cluster_name}:\n{detail}",
                                )
                            task["cluster_debug_logged"] = True
                        self._mark_task_services_stopped(task)
                        self._close_task_runtime(task_id)
                        self._mark_dirty()
                    else:
                        new_cmd_status = "running" if cmd_ok else "unavailable"
                        if (task["process_status"] == "stopping" and task.get("shutdown_deadline")
                                and now >= task["shutdown_deadline"]):
                            task.pop("shutdown_deadline")
                            self._append_task_log(task["stderr_log_path"], "Shutdown timed out. Terminating executor.")
                            self._terminate_task(task)
                            self._mark_dirty()
                        if term_enabled:
                            new_term_status = "running" if term_ok else "unavailable"
                        else:
                            new_term_status = "stopped"
                        if task["cmd_api"].get("status") != new_cmd_status:
                            task["cmd_api"]["status"] = new_cmd_status
                            self._mark_dirty()
                        if task["terminal_api"].get("status") != new_term_status:
                            task["terminal_api"]["status"] = new_term_status
                            self._mark_dirty()
                        console = task.get("web_console")
                        if console and console.get("enabled") and console.get("port"):
                            status = "running" if self._probe_child_service(console, task) else "unavailable"
                            if console.get("status") != status:
                                console["status"] = status
                                self._mark_dirty()
                        if task["process_status"] in {"starting", "unknown"} and cmd_ok and (term_ok or not term_enabled):
                            task["process_status"] = "running"
                            self._mark_dirty()
                if matched_agent_exited and task.get("process_status") in {"stopped", "failed"} and not alive:
                    self._close_task_runtime(task_id)
                    self._mark_dirty()
        for agent_id, task_id in remembered_launch_agents:
            self._remember_agent_launch_task_id(agent_id, task_id)

    def _run_task_launch(self, req: Dict[str, Any]) -> Dict[str, Any]:
        """Validate a launch request and start it, or queue it when the master is saturated.

        A task occupies one execution slot from creation until it finishes. When
        active tasks already fill ``master_api.max_task_count`` slots, or earlier
        submissions are still waiting, the validated request is stored as a
        ``waiting`` task and started automatically in submission order once a
        slot frees up.
        """
        with self._launch_lock:
            req = self._normalized_launch_request(req)
            if req.get("agent_role") in {"single", "super"} and not req.get("workspace_id"):
                return self._workflow_submit(req)
            ws, prepared = self._validated_launch_context(req)
            if (
                self._waiting_tasks() or self._active_task_count() >= self._max_task_count() or not self._workflow_capacity(req)
            ):
                return self._enqueue_waiting_task(req, ws, prepared)
            return self._launch_validated_task(req, ws, prepared)

    def _normalized_launch_request(self, req: Dict[str, Any]) -> Dict[str, Any]:
        """Merge launch defaults and validate explicit settings without probing compilation tools."""
        req = dict(req)
        default_args = self.cfg.get_value("launch.default_args", {}) or {}
        if hasattr(default_args, "as_dict"):
            default_args = default_args.as_dict()
        workspace = self._workspaces.get(req.get("workspace_id"), {})
        if req.get("source_config") and workspace.get("workflow_preparation", {}).get("status") == "ready":
            staged = pathlib.Path(req.get("config") or "")
            if (str(staged) != workspace["workflow_preparation"].get("staged_config")
                    or not staged.is_file() or staged.resolve() != staged
                    or not staged.is_relative_to(pathlib.Path(workspace["workspace_dir"]))):
                raise ValueError("Prepared configuration is missing or outside the task directory")
            # Check the actual layout on dispatch and resume, including after upload cleanup.
            for name in req.get("source_config_files", []):
                relative = os.path.relpath(name, pathlib.Path(req["source_config"]).parent)
                dependency = pathlib.Path(os.path.abspath(staged.parent / relative))
                if (not dependency.is_relative_to(workspace["workspace_dir"]) or dependency.resolve() != dependency
                        or not dependency.is_file()):
                    raise ValueError(f"Prepared configuration dependency {name} is missing. Restore the selected Config file.")
        if isinstance(default_args, dict):
            if workspace.get("agent_role") == "single":
                # Single tasks inherit workflow choices just like a direct CLI launch.
                default_args.pop("use_skill", None)
            req = _merge_launch_default_args(req, default_args)
        if any(key in req for key in ("workflow_ref", "plugin_workflow")):
            raise ValueError("Select the task with applications: [application-ID:workflow-name].")
        if "workflow" in req and not req.get("applications"):
            raise ValueError("Select the task with applications: [application-ID:workflow-name].")
        if "applications" in req:
            from ucagent.core.plugins import configured_plugin_search_paths, load_plugin, resolve_application_selection
            application_cfg = self.cfg
            if workspace.get("agent_role") == "single":
                root = pathlib.Path(workspace["workspace_dir"])
                config_path = resolve_user_config_file(req.get("config"), str(pathlib.Path.home()),
                                                       self.cfg.get_value("lang", "zh"), cwd=root)
                if config_path:
                    req["config"] = str(pathlib.Path(config_path).resolve())
                elif req.get("config"):
                    raise ValueError("Configuration file not found. Select an existing task or operator configuration.")
                application_cfg = get_config(req.get("config"), req.get("override"), str(root), discovery=True, config_cwd=root)
                application_cfg.update_template({"WORKSPACE": str(root), "DUT": req.get("dut_name") or "",
                                                 "OUT": req.get("output") or ""})
                # The child resolves relative plugin roots from its workspace.
                plugin_paths = application_cfg.get_value("plugin.search_paths", [])
                origin = pathlib.Path(application_cfg.__dict__.get("_config_sources", {}).get("plugin.search_paths", ""))
                if (origin.parts[-2:] != (".ucagent", "setting.yaml") and isinstance(plugin_paths, list)
                        and all(isinstance(path, str) and path.strip() for path in plugin_paths)):
                    application_cfg = Config({"plugin": {"search_paths": [
                        str(root / pathlib.Path(path).expanduser()) for path in plugin_paths]}})
            paths = configured_plugin_search_paths(application_cfg)
            sources = [load_plugin(value, search_paths=paths, check_dependencies=False)
                       for value in req.get("application_sources", [])]
            applications, selected = resolve_application_selection(
                req["applications"], sources, search_paths=paths, check_dependencies=False)
            req["application_sources"] = [str(pathlib.Path(item.source).resolve())
                if item.python_import_root is not None else item.selector for item in applications]
            if selected:
                workflow_ref = f"{selected[0].plugin.name}:{selected[1].name}"
                if req.get("workflow") not in (None, workflow_ref):
                    raise ValueError("Task workflow identity conflicts with its application selection")
                req["workflow"] = workflow_ref
                req["applications"] = [workflow_ref if item.plugin.name == selected[0].plugin.name
                                       else item.plugin.name for item in applications]
        enabled_launch_modes = self._enabled_launch_modes()
        if "launch_type" in req or "runtime" in req:
            raise ValueError("Select the executor with launch_mode: process, docker, docker_swarm or k8s")
        requested_launch_mode = req.get("launch_mode")
        if isinstance(requested_launch_mode, (list, tuple, set)):
            requested_launch_mode = next(iter(requested_launch_mode), None)
        launch_mode = (
            _normalize_launch_mode(requested_launch_mode)
            if requested_launch_mode not in (None, "")
            else enabled_launch_modes[0]
        )
        if launch_mode not in enabled_launch_modes:
            raise ValueError(
                f"Launch mode '{launch_mode}' is not enabled. Enabled launch modes: {', '.join(enabled_launch_modes)}"
        )
        req["launch_mode"] = launch_mode
        workspace_base = req.get("workspace_base")
        if isinstance(workspace_base, dict):
            req["workspace_base"] = workspace_base.get(launch_mode, workspace_base.get("*", ""))
        self._ensure_launch_mode_supported(launch_mode)
        if not str(req.get("client_id") or "").strip():
            req["client_id"] = uuid.uuid4().hex
        return req

    def _validated_launch_context(
        self, req: Dict[str, Any]
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Validate the task identity and its prepared workspace before execution."""
        workspace_id = req.get("workspace_id", "")
        if not workspace_id:
            raise ValueError("'workspace_id' is required for launch")
        ws = self._get_workspace(workspace_id)
        if req.get("task_id", ws["task_id"]) != ws["task_id"]:
            raise ValueError("Task number and workspace do not match")
        return self._workflow_launch_context(req, ws)

    def _max_task_count(self) -> int:
        """Maximum number of tasks the master executes in parallel."""
        raw = self.cfg.get_value("master_api.max_task_count", 100)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return 100
        return value if value > 0 else 100

    def _active_task_count(self) -> int:
        """Number of tasks currently occupying an execution slot."""
        with self._tasks_lock:
            return self.queue.active_count(self._live_tasks())

    def _waiting_tasks(self) -> List[Dict[str, Any]]:
        """Read the runtime queue's ordering from the canonical task records."""
        with self._launch_lock:
            self._save_db()
            return self.store.waiting()

    def _reorder_waiting_tasks(self, task_ids: List[Any]) -> List[str]:
        """Serialize validated ordering changes with dispatch and concurrent enqueue."""
        with self._launch_lock:
            with self._tasks_lock:
                normalized = self.queue.reorder(self._tasks.select(status="waiting"), task_ids)
            self._mark_dirty()
        return normalized

    def _waiting_queue_positions(self) -> Dict[str, int]:
        """Map each waiting task id to its 1-based position in the launch queue."""
        return {
            str(task.get("task_id") or ""): position
            for position, task in enumerate(self._waiting_tasks(), start=1)
        }

    @staticmethod
    def _service_requests(req):
        """Capture requested bindings before queue persistence or execution-specific port allocation."""
        return {name: req.get(name) for name in ("export_cmd_api", "web_terminal", "web_console")}

    def _enqueue_waiting_task(
        self, req: Dict[str, Any], ws: Dict[str, Any], prepared: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Store a validated launch request as a waiting task record."""
        req["service_requests"] = self._service_requests(req)
        workspace_id = str(ws.get("workspace_id") or "")
        task = self._create_task_record({
            "task_id": str(ws.get("task_id") or workspace_id).strip(),
            "task_name": req.get("task_name") or (req.get("selected_module") or "").strip(),
            "client_id": req.get("client_id", ""),
            "workspace_id": workspace_id,
            "launch_mode": _normalize_launch_mode(req.get("launch_mode", "process")),
            "workspace_dir": prepared["workspace_dir"],
            "dut_name": prepared["dut_name"],
            "selected_module": (req.get("selected_module") or "").strip(),
            "main_verilog_path": prepared.get("main_verilog_path", ""),
            "env": req.get("env") or {},
            "cli_args_structured": req,
            "cli_args_extra": req.get("extra_args", []),
            "cmd_api": {"enabled": False, "status": WAITING_TASK_STATUS},
            "terminal_api": {"enabled": False, "status": WAITING_TASK_STATUS},
            "web_console": {"enabled": False, "status": WAITING_TASK_STATUS},
        })
        self.queue.enqueue(task)
        task["waiting_request"] = dict(req)
        self._append_task_log(
            task["stderr_log_path"],
            f"Task queued: "
            f"{self._active_task_count()}/{self._max_task_count()} task slot(s) in use. "
            "It starts automatically in submission order when a slot frees up.",
        )
        self._mark_dirty()
        return task

    def _dispatch_waiting_tasks(self) -> None:
        """Start waiting tasks in submission order while execution slots are free."""
        while True:
            with self._launch_lock:
                self._save_db()
                waiting = self.store.waiting(after=getattr(self, "_queue_scan_after", None))
                if not waiting:
                    self._queue_scan_after = None
                    return
                if self._active_task_count() >= self._max_task_count():
                    return
                first = next((row for row in waiting if self._workflow_capacity(row.get("waiting_request", {}))), None)
                if first is None:
                    self._queue_scan_after = (self.queue.order(waiting[-1]), waiting[-1]["task_id"]) if len(waiting) == 100 else None
                    return
                self._queue_scan_after = None
                task_id = str(first.get("task_id") or "")
                req = dict(first.get("waiting_request") or {})
                ws = self._workspaces.get(req.get("workspace_id"), {})
                if ws.get("workflow_preparation", {}).get("status") == "pending":
                    try:
                        self._prepare_workflow_task(first, req)
                    except Exception as error:
                        logging.getLogger(__name__).exception("Cannot start preparation for %s", task_id)
                        first.update(process_status="failed", task_outcome="failed", error=str(error), finished_at=_now(),
                                     preparation_failure={"phase": "startup", "next_action": "Correct the input and retry preparation."})
                        ws["workflow_preparation"]["status"] = "failed"
                        self._save_db()
                    continue
                with self._tasks_lock:
                    current = self._tasks.get(task_id)
                    if current is None or current.get("process_status") != WAITING_TASK_STATUS:
                        continue
                    # Keep the queued record visible until its replacement is installed.
                    self._dispatching.add(task_id)
                self._mark_dirty()
                if not req:
                    self._record_dispatch_failure(
                        task_id, {}, ValueError("Waiting task record has no launch request")
                    )
                    self._dispatching.discard(task_id)
                    continue
                try:
                    # Bypass the saturation check: this slot was reserved by the
                    # check above while holding the launch lock.
                    dispatched = self._normalized_launch_request(req)
                    ws, prepared = self._validated_launch_context(dispatched)
                    self._launch_validated_task(dispatched, ws, prepared)
                except Exception as exc:
                    self._record_dispatch_failure(task_id, req, exc)
                finally:
                    self._dispatching.discard(task_id)

    def _record_dispatch_failure(self, task_id: str, req: Dict[str, Any], exc: Exception) -> None:
        """Keep a failed task record when a dequeued waiting task cannot start."""
        with self._tasks_lock:
            task = self._tasks.get(task_id)
        if task is None:
            task = self._create_task_record({
                "task_id": task_id,
                "task_name": req.get("task_name") or (req.get("selected_module") or "").strip() or task_id,
                "client_id": req.get("client_id", ""),
                "workspace_id": req.get("workspace_id", ""),
                "launch_mode": _normalize_launch_mode(req.get("launch_mode", "process")),
                "cli_args_structured": req,
                "cli_args_extra": req.get("extra_args", []),
                "cmd_api": {"enabled": False, "status": "stopped"},
                "terminal_api": {"enabled": False, "status": "stopped"},
                "web_console": {"enabled": False, "status": "stopped"},
            })
        task["process_status"] = "failed"
        task["finished_at"] = _now()
        detail = redact_config(str(exc))[-16384:]
        task["error"] = detail
        if task.get("agent_role") == "super":
            task["launch_error"] = detail
        else:
            self._append_task_log(task["stderr_log_path"], f"Waiting task launch failed: {detail}")
        self._mark_dirty()
        _master_log(f"Waiting task '{task_id}' failed to start: {detail}")

    def _purge_waiting_task_workspace(self, task: Dict[str, Any]) -> str:
        """Release an unused reservation while preserving files and resumable workspaces."""
        workspace_id = str(task.get("workspace_id") or "").strip()
        ws_snapshot: Dict[str, Any] = {}
        if workspace_id:
            with self._workspaces_lock:
                ws_snapshot = dict(self._workspaces.get(workspace_id) or {})
                workflow = ws_snapshot.get("workflow_preparation")
                if workflow:
                    if workflow["status"] in {"pending", "failed", "interrupted"}:
                        self._workspaces.pop(workspace_id)
                    return ""
                if ws_snapshot.get("materialized"):
                    return ""
                self._workspaces.pop(workspace_id, None)
        self._mark_dirty()
        return ""

    def _launch_validated_task(
        self,
        req: Dict[str, Any],
        ws: Dict[str, Any],
        prepared: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Start an already validated launch request as a managed task.

        Allocates the child service ports, creates the task record, starts the
        process/container, and marks the workspace as launched.
        """
        req = self._managed_launch_request(req)
        if req.get("agent_role") == "super":
            req["child_access_key"] = secrets.token_hex(32)
            req["master"] = f"{self._cluster_master_ip('process')}:{self.port} {req['child_access_key']}"
        launch_mode = _normalize_launch_mode(req.get("launch_mode", "process"))
        automatic_bind = launch_mode == "process" and req.get("agent_role") in {"single", "super"}
        workspace_id = str(req.get("workspace_id") or "")
        selected_module = (req.get("selected_module") or "").strip()
        req["service_requests"] = self._service_requests(req)
        reserved_ports = {int(service["port"]) for task in self._live_tasks()
                          if task.get("launch_mode", "process") == "process"
                          and task.get("process_status") in ACTIVE_TASK_STATUSES
                          for name in ("cmd_api", "terminal_api", "web_console")
                          if (service := task.get(name, {})).get("enabled") and service.get("port")}
        if launch_mode != "process":
            reserved_ports.clear()

        def reserve_port(port, *, explicit, service):
            """Reserve before spawn: a starting child may not have bound its port yet."""
            if explicit and port in reserved_ports:
                raise ValueError(f"{service} port {port} is reserved by another managed service")
            while port in reserved_ports:
                port = find_available_port(start_port=port + 1, end_port=65535)
            reserved_ports.add(port)
            return port

        cmd_spec = str(req.get("export_cmd_api") or "")
        cmd_explicit = ":" in cmd_spec.partition(" ")[0]
        # Bind automatic Super services in the child to avoid a race across independent Masters.
        cmd_default_port = (0 if automatic_bind else
                            find_available_port(start_port=int(self.cfg.get_value("cmd_api.port", 8765))))
        cmd_api_host, cmd_api_port, cmd_api_password = _parse_service_spec(cmd_spec, "127.0.0.1", cmd_default_port)
        if cmd_api_port:
            cmd_api_port = reserve_port(cmd_api_port, explicit=cmd_explicit, service="CMD API")
        cmd_api = {
            "enabled": True,
            "host": self._launch_bind_host(launch_mode, cmd_api_host),
            "port": cmd_api_port,
            "password": cmd_api_password or secrets.token_hex(8),
            "base_url_internal": self._service_base_url(launch_mode, cmd_api_host, cmd_api_port) if cmd_api_port else "",
            "status": "starting",
        }
        req["export_cmd_api"] = f"{cmd_api['host']}:{cmd_api['port']} {cmd_api['password']}"

        terminal_api = {"enabled": False, "status": "stopped"}
        web_terminal_spec = req.get("web_terminal")
        if web_terminal_spec is not None:
            term_host, term_port, term_password = _parse_web_terminal_spec(str(web_terminal_spec))
            term_explicit = ":" in str(web_terminal_spec).partition(" ")[0]
            if not term_explicit:
                term_port = 0 if automatic_bind else find_available_port(start_port=term_port)
            if term_port:
                term_port = reserve_port(term_port, explicit=term_explicit, service="Web terminal")
            # Use cmd_api password if web terminal password is not provided
            if not term_password:
                term_password = cmd_api["password"]
            req["web_terminal"] = f"{self._launch_bind_host(launch_mode, term_host)}:{term_port} {term_password}"
            terminal_api = {
                "enabled": True,
                "host": self._launch_bind_host(launch_mode, term_host),
                "port": term_port,
                "password": term_password,
                "base_url_internal": self._service_base_url(launch_mode, term_host, term_port) if term_port else "",
                "status": "starting",
            }
        web_console = {"enabled": False, "status": "stopped"}
        web_console_spec = req.get("web_console")
        if web_console_spec not in (None, False, ""):
            wc_host, wc_port, wc_password = _resolve_web_console_spec(web_console_spec, bind_automatically=automatic_bind)
            wc_address = str(web_console_spec).partition(" ")[0]
            wc_explicit = ":" in wc_address and not wc_address.endswith(":-1")
            if wc_port:
                wc_port = reserve_port(wc_port, explicit=wc_explicit, service="Web console")
            # Use cmd_api password if web console password is not provided
            if not wc_password:
                wc_password = cmd_api["password"]
            # Build command line argument with space-separated format
            req["web_console"] = f"{self._launch_bind_host(launch_mode, wc_host)}:{wc_port or -1} {wc_password}"
            web_console = {
                "enabled": True,
                "host": self._launch_bind_host(launch_mode, wc_host),
                "port": wc_port,
                "password": wc_password,
                "base_url_internal": self._service_base_url(launch_mode, wc_host, wc_port) if wc_port else "",
                "status": "starting",
            }

        task = self._create_task_record({
            "task_id": str(ws.get("task_id") or workspace_id).strip(),
            "task_name": req.get("task_name") or selected_module,
            "client_id": req.get("client_id", ""),
            "workspace_id": workspace_id,
            "launch_mode": launch_mode,
            "workspace_dir": prepared["workspace_dir"],
            "dut_name": prepared["dut_name"],
            "selected_module": selected_module,
            "main_verilog_path": prepared["main_verilog_path"],
            "env": req.get("env") or {},
            "cli_args_structured": req,
            "cli_args_extra": req.get("extra_args", []),
            "cmd_api": cmd_api,
            "terminal_api": terminal_api,
            "web_console": web_console,
        })

        with self._workspaces_lock:
            ws_locked = self._workspaces.get(workspace_id)
            if ws_locked is not None:
                ws_locked["last_launch_client_id"] = str(req.get("client_id") or "").strip()

        req["task_id"] = task["task_id"]
        if req.get("child_access_key"):
            task["child_access_key"] = req["child_access_key"]
        self._save_db()

        if web_console.get("enabled"):
            req["web_console_capture_path"] = task["web_console_log_path"]

        master_host_for_task = ""
        if launch_mode in {"docker", "docker_swarm"}:
            network = str(self._launch_cluster_config().get("docker_network") or "").strip()
            network_master_host = self._prepare_docker_task_network(launch_mode, network, task)
            if launch_mode == "docker" and network_master_host:
                master_host_for_task = network_master_host
            self._append_docker_connectivity_debug(
                task,
                launch_mode,
                master_host_for_task,
                cmd_api,
                terminal_api,
                web_console,
            )

        resolved_command, env = self._build_ucagent_command(req, prepared, cmd_api, master_host_for_task)
        task["resolved_command"] = resolved_command
        task["process_status"] = "starting"
        try:
            if launch_mode == "process":
                proc = self._start_task_process(task, env)
                task["pid"] = proc.pid
            elif launch_mode == "docker":
                self._start_task_docker(task, env, prepared, cmd_api, terminal_api, web_console, master_host_for_task)
                proc = None
            elif launch_mode == "docker_swarm":
                self._start_task_docker_swarm(task, env, prepared, cmd_api, terminal_api, web_console)
                proc = None
            elif launch_mode == "k8s":
                self._start_task_k8s(task, env, prepared, cmd_api, terminal_api, web_console)
                proc = None
            else:
                raise ValueError(f"Unsupported launch mode '{launch_mode}'")
        except Exception as exc:
            task["process_status"] = "failed"
            task["exit_code"] = task.get("exit_code")
            task["finished_at"] = _now()
            self._mark_task_services_stopped(task)
            if task.get("agent_role") == "super":
                task["launch_error"] = str(exc)[-16384:]
            else:
                self._append_task_log(task["stderr_log_path"], f"Launch failed in {launch_mode} mode: {exc}")
            self._mark_dirty()
            raise
        task["started_at"] = _now()
        code = proc.poll() if proc is not None else None
        if proc is not None and code is not None:
            self._close_task_runtime(task["task_id"])
            task["process_status"] = "failed" if code != 0 else "stopped"
            task["exit_code"] = code
            task["finished_at"] = _now()
            self._mark_task_services_stopped(task)
        else:
            task["cmd_api"]["status"] = "starting"
            if not task["terminal_api"].get("enabled"):
                task["terminal_api"]["status"] = "stopped"
        self._mark_workspace_launched(workspace_id, task["task_id"])
        if launch_mode == "docker_swarm":
            cleaned = self._cleanup_stale_swarm_services()
            if cleaned:
                _master_log(f"Cleaned {cleaned} stale Docker Swarm service(s)")
        self._mark_dirty()
        return task

    def _terminate_task(self, task: Dict[str, Any], force: bool = False) -> None:
        launch_mode = task.get("launch_mode", "process")
        if launch_mode == "docker":
            name = str((task.get("cluster") or {}).get("name") or "").strip()
            if name:
                if self._docker_cli_available():
                    cmd = ["docker", "rm", "-f", name] if force else ["docker", "stop", name]
                    self._run_control_command(cmd, timeout=15.0)
                else:
                    try:
                        container = self._docker_sdk_client().containers.get(name)
                        if force:
                            container.remove(force=True)
                        else:
                            container.stop(timeout=15)
                    except Exception as exc:
                        self._append_task_log(task["stderr_log_path"], f"Failed to stop Docker container via SDK: {exc}")
            return
        if launch_mode == "docker_swarm":
            name = str((task.get("cluster") or {}).get("name") or "").strip()
            if name:
                self._remove_docker_swarm_service(name, task, reason="task stop requested")
            return
        if launch_mode == "k8s":
            cluster = task.get("cluster") or {}
            name = str(cluster.get("name") or "").strip()
            namespace = str(cluster.get("namespace") or self._launch_cluster_config()["k8s_namespace"])
            if name:
                grace = "0" if force else "30"
                if self._k8s_cli_available():
                    self._run_control_command(
                        ["kubectl", "delete", "job", name, "-n", namespace, "--grace-period", grace, "--ignore-not-found=true"],
                        timeout=20.0,
                    )
                else:
                    try:
                        _k8s_client, _core = self._k8s_sdk_clients()
                        body = _k8s_client.V1DeleteOptions(
                            grace_period_seconds=int(grace),
                            propagation_policy="Background",
                        )
                        _k8s_client.BatchV1Api().delete_namespaced_job(name=name, namespace=namespace, body=body)
                    except Exception as exc:
                        self._append_task_log(task["stderr_log_path"], f"Failed to delete Kubernetes job via SDK: {exc}")
            self._close_task_runtime(task["task_id"], join_timeout=1.0)
            return
        pid = task.get("pid")
        if not pid:
            return
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.killpg(pid, sig)
        except OSError:
            try:
                os.kill(pid, sig)
            except OSError:
                pass

    def _task_public(self, task: Dict[str, Any], include_logs: bool = False) -> Dict[str, Any]:
        # Keep admission manifests and private queue payloads out of query serialization.
        request = task.get("cli_args_structured", {})
        public = {key: value for key, value in task.items()
                  if key not in {"cli_args_structured", "waiting_request", "child_access_key", "display_snapshot"}}
        if task.get("agent_role") == "single" and "runtime_snapshot" in task:
            fields = DISPLAY_FIELDS | {"instance", "execution", "stage_index", "stage_count", "recovery",
                                       "workflow", "stages", "status", "readonly", "historical", "connected"}
            public["runtime_snapshot"] = redact_config({
                key: value for key, value in task.get("runtime_snapshot", {}).items() if key in fields})
        public["cli_args_structured"] = {key: value for key, value in request.items()
                                         if key in {"workflow", "plugin", "config", "backend", "output",
                                                    "selected_module", "dut_name", "launch_mode"}}
        data = json.loads(json.dumps(public))
        data.update(super_display_name(task))
        display = self.views.presentation(task)
        if display is not None:
            data["display_snapshot"] = display
        data["history_complete"] = self.store.presentation_complete(task)
        if isinstance(data.get("cmd_api"), dict):
            data["cmd_api"].pop("password", None)
        if isinstance(data.get("terminal_api"), dict):
            data["terminal_api"].pop("password", None)
        if isinstance(data.get("web_console"), dict):
            data["web_console"].pop("password", None)
        # Preserve Web command inspection while redacting transport credentials and environment values.
        from ucagent.util.redaction import redact_command
        data["cli_args_structured"]["web_console"] = bool(request.get("web_console"))
        data["resolved_command"] = redact_command(data.get("resolved_command", []))
        extra = list(data.get("cli_args_extra", []))
        for index, value in enumerate(extra):
            if value.startswith("--") and "=" not in value and secret_field(value.lstrip("-")) and index + 1 < len(extra):
                extra[index + 1] = "<redacted>"
        data["cli_args_extra"] = redact_config(extra)
        data["env"] = {key: "<redacted>" for key in data.get("env", {})}
        data.pop("waiting_request", None)
        data.pop("child_access_key", None)
        if include_logs and not task.get("observed"):
            logs = _task_logs_for_display(task)
            data["stdout_tail"] = logs["stdout"]
            data["stderr_tail"] = logs["stderr"]
        else:
            data.pop("stdout_log_path", None)
            data.pop("stderr_log_path", None)
            data.pop("web_console_log_path", None)
        return data

    def _build_proxy_headers(self, password: str, original_headers: Dict[str, str]) -> Dict[str, str]:
        headers = {}
        for key, value in original_headers.items():
            lk = key.lower()
            if lk in {"host", "content-length", "authorization"}:
                continue
            headers[key] = value
        if password:
            token = base64.b64encode(f":{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        return headers

    def _build_ws_proxy_headers(self, password: str, original_headers: Dict[str, str]) -> Dict[str, str]:
        headers = {}
        for key, value in original_headers.items():
            lk = key.lower()
            if lk in {
                "host",
                "connection",
                "upgrade",
                "authorization",
                "cookie",
                "origin",
                "sec-websocket-key",
                "sec-websocket-version",
                "sec-websocket-extensions",
                "sec-websocket-accept",
            }:
                continue
            headers[key] = value
        if password:
            token = base64.b64encode(f":{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        return headers

    def _launch_env_preview(self) -> List[Dict[str, Any]]:
        configured = self.cfg.get_value("launch.default_env", []) or []
        if hasattr(configured, "as_dict"):
            configured = configured.as_dict()
        if not isinstance(configured, list):
            configured = []
        loaded_config_files = getattr(self.cfg, "__dict__", {}).get("_loaded_config_files", [])
        bool_literals = _config_default_env_bool_literals(loaded_config_files)
        secret_markers = ("KEY", "TOKEN", "SECRET", "PASSWORD")
        ref_pattern = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")
        items = []
        for entry in configured:
            if hasattr(entry, "as_dict"):
                entry = entry.as_dict()
            mode = "required"
            reference_key = ""
            raw_value = ""
            if isinstance(entry, str):
                key = entry.strip()
            elif isinstance(entry, dict) and len(entry) == 1:
                key, raw = next(iter(entry.items()))
                key = str(key).strip()
                raw_value = str(raw)
                match = ref_pattern.match(raw_value.strip())
                if match:
                    mode = "reference"
                    reference_key = match.group(1)
                else:
                    mode = "literal"
            else:
                continue
            if not key:
                continue
            resolved_value = ""
            if mode == "required":
                resolved_value = os.environ.get(key, "")
            elif mode == "reference":
                resolved_value = os.environ.get(reference_key, "")
            else:
                resolved_value = raw_value
            masked = any(marker in key for marker in secret_markers) or any(marker in reference_key for marker in secret_markers)
            items.append({
                "key": key,
                "mode": mode,
                "reference_key": reference_key,
                "raw_value": (raw_value if (not masked or mode == "reference") else ""),
                "raw_literal": bool_literals.get(key, ""),
                "present": "yes" if resolved_value else "no",
                "value": _mask_secret(resolved_value) if (resolved_value and masked) else resolved_value,
                "masked": masked,
                "source": "config" if mode in {"literal", "reference"} else "environment",
            })
        return items

    def _launch_environment(self, req):
        """Resolve per-task substitutions for configuration preview and execution without changing Master."""
        env = os.environ.copy()
        env_updates = self._launch_default_env_updates()
        env_updates.update(_resolve_launch_env_references(req.get("env") or {}, {**env, **env_updates}))
        env.update({str(k): str(v) for k, v in env_updates.items()})
        return env

    def _launch_default_env_updates(self) -> Dict[str, str]:
        configured = self.cfg.get_value("launch.default_env", []) or []
        if hasattr(configured, "as_dict"):
            configured = configured.as_dict()
        if not isinstance(configured, list):
            configured = []
        current = {str(k): str(v) for k, v in (os.environ or {}).items()}
        default_updates: Dict[str, str] = {}
        for entry in configured:
            if hasattr(entry, "as_dict"):
                entry = entry.as_dict()
            if isinstance(entry, str):
                continue
            if not isinstance(entry, dict) or len(entry) != 1:
                continue
            key, raw = next(iter(entry.items()))
            key = str(key).strip()
            raw_value = str(raw).strip()
            if not key:
                continue
            match = raw_value.startswith("$")
            if match:
                ref_key = raw_value[1:].strip()
                ref_val = str(current.get(ref_key, "")).strip()
                if ref_val:
                    default_updates[key] = ref_val
                    current[key] = ref_val
                    warning(f"Launch default env: set '{key}' from reference '{ref_key}' with value '{_mask_secret(ref_val)}'")
                else:
                    warning(f"Launch default env: reference '{ref_key}' for key '{key}' is not set in environment; skipping")
                continue
            if raw_value:
                default_updates[key] = raw_value
                current[key] = raw_value
        return default_updates

    def _task_cmd_target(self, task, subpath):
        """Resolve both HTTP and Xpra against the exact same execution credentials."""
        if task.get("observed"):
            endpoint = self._single_endpoint(task)
            return endpoint.url + "/" + subpath.lstrip("/"), endpoint.password
        return self._cmd_proxy_url(task, subpath), task["cmd_api"].get("password", "")

    def _cmd_proxy_url(self, task: Dict[str, Any], subpath: str) -> str:
        self._refresh_task_runtime_info_from_agent(task)
        cmd_api = task.get("cmd_api") or {}
        base = self._task_service_base_url(task, cmd_api)
        if not base:
            raise ValueError("CMD API base URL not available")
        return f"{base}/{subpath.lstrip('/')}" if subpath else f"{base}/"

    def _terminal_proxy_url(self, task: Dict[str, Any], subpath: str) -> str:
        self._refresh_task_runtime_info_from_agent(task)
        terminal_api = task.get("terminal_api") or {}
        base = self._task_service_base_url(task, terminal_api)
        if not base:
            raise ValueError("Terminal API base URL not available")
        return f"{base}/{subpath.lstrip('/')}" if subpath else f"{base}/"

    def _web_console_proxy_url(self, task: Dict[str, Any], subpath: str) -> str:
        self._refresh_task_runtime_info_from_agent(task)
        web_console = task.get("web_console") or {}
        base = self._task_service_base_url(task, web_console)
        if not base:
            raise ValueError("Web console base URL not available")
        return f"{base}/{subpath.lstrip('/')}" if subpath else f"{base}/"

    def _agent_cmd_proxy_url(self, agent: Dict[str, Any], subpath: str) -> str:
        base = agent.get("cmd_api_tcp", "")
        if not base:
            raise HTTPException(status_code=503, detail="CMD API service is not available for this agent")
        if not base.startswith("http"):
            base = f"http://{base}"
        base = base.rstrip("/")
        return f"{base}/{subpath.lstrip('/')}" if subpath else f"{base}/"

    def _agent_terminal_proxy_url(self, agent: Dict[str, Any], subpath: str) -> str:
        terminal_api = agent.get("terminal_api", {})
        base = terminal_api.get("base_url_internal", "") or terminal_api.get("tcp_url", "")
        if not base:
            raise HTTPException(status_code=503, detail="Terminal API service is not available for this agent")
        if not base.startswith("http"):
            base = f"http://{base}"
        base = base.rstrip("/")
        return f"{base}/{subpath.lstrip('/')}" if subpath else f"{base}/"

    def _agent_web_console_proxy_url(self, agent: Dict[str, Any], subpath: str) -> str:
        web_console = agent.get("web_console", {})
        if not web_console.get("enabled", False):
            raise HTTPException(status_code=503, detail="Web console service is not available for this agent")

        # Get base URL from any possible field
        base = web_console.get("base_url_internal", "") or web_console.get("tcp_url", "")
        if not base and web_console.get("host") and web_console.get("port"):
            base = f"{web_console['host']}:{web_console['port']}"

        if not base:
            raise HTTPException(status_code=503, detail="Web console service address not found")

        if not base.startswith("http"):
            base = f"http://{base}"
        base = base.rstrip("/")
        return f"{base}/{subpath.lstrip('/')}" if subpath else f"{base}/"

    def _refresh_agent_presence(self):
        """Record offline transitions independently of task dispatch and persistence."""
        now = _now()
        with self._agents_lock:
            current_ids = set()
            for agent in self._agents.select(status="online"):
                aid = agent["id"]
                current_ids.add(aid)
                is_online = self._agent_is_online(agent)
                was_online = self._online_cache.get(aid, True)
                if was_online and not is_online:
                    if agent.get("client_exit"):
                        _master_log(
                            f"Agent '{aid}' is offline after exit "
                            f"(reason={agent.get('exit_reason') or 'exit'}, host={agent.get('host', '?')})"
                        )
                    else:
                        elapsed = int(now - agent["last_seen"])
                        _master_log(
                            f"Agent '{aid}' went offline (no heartbeat for {elapsed}s, host={agent.get('host', '?')})"
                        )
                self._online_cache[aid] = is_online
                if not is_online:
                    agent["monitor_offline"] = True
                    self._mark_dirty()
        for aid in list(self._online_cache):
            if aid not in current_ids:
                del self._online_cache[aid]

    def _monitor_loop(self) -> None:
        """Supervise independent operations and report progress only after a healthy cycle."""
        while not self._monitor_stop.wait(self.MONITOR_INTERVAL):
            healthy = True
            for operation in (self._refresh_agent_presence, self._discover_singles, self._refresh_task_states,
                              self._refresh_workflow_tasks, self._dispatch_waiting_tasks):
                try:
                    operation()
                except Exception:
                    healthy = False
                    logging.getLogger(__name__).exception("Master monitor failed during %s", operation.__name__)
            if healthy:
                self._monitor_progress = time.monotonic()

    def start(self, timeout=10) -> Tuple[bool, str]:
        """Start every requested listener and the monitor only after HTTP readiness."""
        with self._lifecycle_lock:
            if self._db_lease.stream.closed:
                self._db_lease = DirectoryLease(os.path.join(self._db_dir, "writer.lock"))
                self._lease_finalizer = weakref.finalize(self, self._db_lease.close)
                try:
                    self.store = TaskStore(self._db_dir)
                    self._load_db()
                except BaseException:
                    self._db_lease.close()
                    raise
            if self.is_ready:
                return True, "Master API server is already ready"
            ok, message = start_http_listeners(self, timeout=timeout, name="master")
            if not ok:
                self._db_lease.close()
                return ok, message
            self._monitor_stop.clear()
            self._monitor_progress = time.monotonic()
            self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True, name="master-monitor")
            try:
                self._monitor_thread.start()
            except Exception as error:
                self._monitor_stop.set()
                stopped, _ = stop_http_listeners(self, timeout=1)
                if stopped:
                    self._db_lease.close()
                return False, f"Master monitor failed to start: {error}"
            atomic_json(os.path.join(self._db_dir, "connection.json"), {
                "workspace": os.path.realpath(self.workspace), "host": self.host, "port": self.port,
                "password": self.password, "access_key": self.access_key,
            }, private=True)
            return True, message

    def stop(self, timeout=5) -> Tuple[bool, str]:
        """Drain listeners and retain the monitor until its current operation finishes."""
        deadline = time.monotonic() + lifecycle_timeout(timeout)
        with self._lifecycle_lock:
            if self.store.db._closed:
                return True, "Master API server stopped"
            self._monitor_stop.set()
            ok, message = stop_http_listeners(self, timeout=max(0, deadline - time.monotonic()))
            monitor = self._monitor_thread
            if monitor is not None and monitor.ident is not None and monitor is not threading.current_thread():
                monitor.join(max(0, deadline - time.monotonic()))
            if not ok or (monitor is not None and monitor.is_alive()):
                return False, "Master service is still stopping"
            self._monitor_thread = None
            self.history_viewers.close()
            # No listener or queue owner can admit preparation after this point.
            for job in self._preparation_jobs.values():
                job.cancelled.set()
            for job in self._preparation_jobs.values():
                job.thread.join(max(0, deadline - time.monotonic()))
            if any(not job.done.is_set() for job in self._preparation_jobs.values()):
                return False, "Workflow preparation is still draining"
            self._refresh_workflow_tasks()
            # Only unclaimed handles expire with this server. Failed tasks retain their source for retry.
            for upload in self._launch_uploads.values():
                self._release_upload(upload["name"], upload["path"], upload["id"])
            self._launch_uploads.clear()
            self._online_cache.clear()
            if self._dirty:
                self._save_db()
            scan = getattr(self, "_orphan_scan", None)
            if scan is not None:
                scan.close()
                self._orphan_scan = None
            self.store.db.close()
            self._db_lease.close()
            return True, "Master API server stopped"

    @property
    def is_running(self) -> bool:
        """Include startup, request draining and monitor shutdown in owned liveness."""
        return any(thread is not None and thread.is_alive()
                   for thread in (self._tcp_thread, self._sock_thread, self._monitor_thread))

    @property
    def is_ready(self) -> bool:
        """Publish endpoints only while every enabled listener is accepting requests."""
        if (not self._monitor_thread or not self._monitor_thread.is_alive()
                or time.monotonic() - self._monitor_progress > max(60, 5 * self.MONITOR_INTERVAL)):
            return False
        return self._running and not self._stop_requested and all(
            server is not None and server.started and thread is not None and thread.is_alive()
            for enabled, server, thread in ((self.tcp, self._tcp_server, self._tcp_thread),
                                            (bool(self.sock), self._sock_server, self._sock_thread)) if enabled)

    def url(self) -> str:
        parts = []
        if self.tcp:
            parts.append(f"http://{self.host}:{self.port}")
        if self.sock:
            parts.append(f"unix://{self.sock}")
        return " | ".join(parts) if parts else "(none)"

    def agent_count(self) -> Dict[str, int]:
        """Count indexed registrations without loading historical client payloads."""
        with self._agents_lock:
            online = sum(self._agent_is_online(row) for row in self._agents.select(status="online"))
            return {"online": online, "offline": len(self._agents) - online}
