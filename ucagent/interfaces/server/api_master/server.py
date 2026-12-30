"""Master server lifecycle, persistence, task queue, and task coordination."""

from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import base64
import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import socket
import tempfile
import threading
import time
from ucagent.core.configuration.resolver import web_options
from ucagent.core.task.launch import DEFAULT_CMD_PORT, DEFAULT_MASTER_PORT, LaunchConfiguration
from ucagent.runtime.services import lifecycle_timeout, start_http_listeners, stop_http_listeners
import uuid
from ucagent.util.timing import slow
from ucagent.util.persistence import atomic_json
from ucagent.util.redaction import redact_config, secret_field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from ucagent.runtime.task_contracts import validate_launch_fields, WORKFLOW_MODES
from ucagent.runtime.agent_view import DISPLAY_FIELDS, super_display_name
from ucagent.util.config import Config, get_config, resolve_user_config_file
from ucagent.util.functions import find_available_port
from ucagent.util.workspace_archive import create_workspace_archive, extract_workspace_root_archive

from ucagent.interfaces.server.api_master.common import (
    HTTPException,
    _CONTAINER_LAUNCH_MODES,
    _K8S_JOB_STATUS_JSONPATH,
    _config_default_env_bool_literals,
    _is_pid_alive,
    _mask_secret,
    _master_log,
    _merge_launch_default_args,
    normalize_log_arguments,
    _merge_runtime_service_info,
    _normalize_launch_mode,
    _now,
    _parse_service_spec,
    _parse_web_terminal_spec,
    _plain_config_value,
    _resolve_web_console_spec,
    _safe_name,
    _task_logs_for_display,
    _workspace_sync_ignore_patterns_from_cfg,
)

from ucagent.interfaces.server.api_master.workspaces import WorkspaceMixin
from ucagent.interfaces.server.api_master.launch_runtime import LaunchRuntimeMixin
from ucagent.interfaces.server.api_master.relaunch import RelaunchMixin
from ucagent.interfaces.server.api_master.routes import RoutesMixin
from ucagent.interfaces.server.api_master.managed import ManagedWorkflowMixin
from ucagent.interfaces.server.api_master.manual_launch import ManualLaunchMixin
from ucagent.runtime.task_queue import ACTIVE_TASK_STATUSES, WAITING_TASK_STATUS
from ucagent.runtime.management import MasterManagement
from ucagent.runtime.management.command import build_command, default_environment, environment_entries, launch_environment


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
        port: int = DEFAULT_MASTER_PORT,
        sock: Optional[str] = None,
        tcp: bool = True,
        offline_timeout: float = 30.0,
        workspace: str = "",
        access_key: str = "",
        password: str = "",
        cfg: Any = None,
        *,
        management: Optional[MasterManagement] = None,
    ) -> None:
        """Validate Master configuration and initialize persistent records, runtimes, and routes."""

        self._auto_sock = sock is None
        if sock is None:
            sock = f"/tmp/ucagent_master_{port}.sock" if port else f"/tmp/ucagent_master_{os.getpid()}_{id(self):x}.sock"
        elif sock == "":
            sock = None
        if not tcp and not sock:
            raise ValueError("At least one of 'tcp' or 'sock' must be enabled.")
        self.local_host = None
        self.local_key = secrets.token_urlsafe(32)
        self.generation = uuid.uuid4().hex
        self._owns_management = management is None
        self._publication = None
        if management is not None:
            if workspace and os.path.realpath(workspace) != management.workspace:
                raise ValueError("Workspace does not match the management root")
            if cfg is not None and cfg is not management.cfg:
                raise ValueError("Use the configuration of the attached Master")
            if management.closed:
                raise RuntimeError("Cannot attach to a closed Master")
            workspace, cfg = management.workspace, management.cfg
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
        self.access_key = access_key
        self.password = password

        self.cfg = cfg if cfg is not None else get_config(workspace=self.workspace)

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
        self._online_cache: Dict[str, bool] = {}
        self._proxy_sessions = {}
        self._open_management(management)
        try:
            self._app = self._build_app()
        except BaseException:
            if self._owns_management:
                self.management.close()
            raise

    def _open_management(self, owner=None):
        """Bind a host-owned runtime or construct the default standalone Master."""
        if owner is None:
            roots = self._launch_roots if hasattr(self, "_launch_roots") else self._resolve_launch_roots()
            owner = MasterManagement(self.workspace, self.cfg, launch_roots=roots)
        self.management = owner
        self._launch_roots = owner.launch_roots
        self._db_dir, self._logs_dir = owner.db_dir, owner.logs_dir
        self._launch_lock = owner.launch_lock
        self._agents_lock, self._tasks_lock, self._workspaces_lock = owner.agents_lock, owner.tasks_lock, owner.workspaces_lock
        self._preparation_jobs, self._task_runtime = owner.preparation_jobs, owner.task_runtime
        self._dispatching, self._launch_uploads = owner.dispatching, owner.uploads
        try:
            self._bind_collections()
            if self._owns_management:
                self._discover_singles()
        except BaseException:
            if self._owns_management:
                owner.close()
            raise

    def _bind_collections(self):
        """Share indexed collections with existing heartbeat, log and proxy handlers."""
        self.store = self.management.store
        self.queue, self.views, self.evidence = self.management.queue, self.management.views, self.management.evidence
        self._agents, self._tasks = self.store.agents, self.store.tasks
        self._workspaces, self._removed = self.store.workspaces, self.store.removed

    def _resolve_launch_roots(self) -> List[Dict[str, str]]:
        """Browse configured roots or the repository examples directory by default."""
        configured = _plain_config_value(self.cfg.get_value("management.file_browser_roots", None))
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

    def _load_db(self):
        """Refresh indexed collections and discover existing external executions."""
        self.management.reconcile()
        self._bind_collections()
        self._discover_singles()

    def _save_db(self):
        self.management.flush()

    def _mark_dirty(self):
        self.management.mark_dirty()

    def _live_tasks(self):
        return self.management.live_tasks()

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
        return self.cfg.get_value("deployment.use_zip_workspace", LaunchConfiguration.model_fields["use_zip_workspace"].default)

    def _task_uses_zip_workspace(self, task: Dict[str, Any]) -> bool:
        structured = task.get("cli_args_structured") or {}
        # The host may allow archives while an individual task uses a shared directory.
        return isinstance(structured, dict) and structured.get("use_zip_workspace") is True

    def _resolve_workspace_sync_target(self, agent_id: str) -> Dict[str, Any]:
        agent_id = str(agent_id or "").strip()
        if not agent_id:
            raise ValueError("'agent_id' is required")
        with self._agents_lock:
            agent = self._agents.get(agent_id)
            if agent and (agent.get("client_exit") or agent.get("monitor_offline")):
                agent = None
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
            data["reason"] = "Disabled because deployment.use_zip_workspace is false"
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
            raise ValueError("Workspace sync-back is disabled because deployment.use_zip_workspace is false")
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

    def _create_task_record(self, data):
        return self.management.create_task_record(data)

    def _build_ucagent_command(self, req, prepared, cmd_api, master_host=""):
        return build_command(req, prepared, cmd_api, master_host, cli_path=self._master_source_cli_path(),
            archive_url=self._workspace_archive_download_url, cluster_host=self._cluster_master_ip,
            tcp=self.tcp, port=self.port, access_key=self.access_key, password=self.password,
            environment=self._launch_environment)

    def _close_task_runtime(self, task_id: str, join_timeout: float = 5.0) -> None:
        self.management.close_task_runtime(task_id, join_timeout)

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

    def _mark_task_services_stopped(self, task):
        self.management.retire_services(task)

    def _drain_finished_task_runtime(self, task):
        self.management.drain_execution(task)

    def _probe_child_service(self, svc: Dict[str, Any], task: Optional[Dict[str, Any]] = None) -> bool:
        if not svc.get("enabled"):
            return False
        import requests

        started = time.monotonic()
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
        except requests.RequestException as error:
            slow("Master child probe", time.monotonic() - started, threshold=.5,
                 reason=type(error).__name__)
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
        if task.get("receipt_required") and task.get("client_id") == agent.get("id"):
            snapshot = (agent.get("extra") or {}).get("runtime", {}).get("snapshot", {})
            awaiting = bool(snapshot.get("awaiting_finalization") and task.get("process_status") == "running")
            if awaiting != task.get("awaiting_finalization", False):
                task["awaiting_finalization"] = awaiting
                changed = True
        if task.get("agent_role") == "single" and task.get("client_id") == agent.get("id"):
            runtime = (agent.get("extra") or {}).get("runtime", {})
            execution = runtime.get("execution")
            # Keep the bounded review facts for managed Single tasks. The outer
            # execution state still owns admission and process transitions.
            snapshot = runtime.get("snapshot") or {}
            if (task.get("receipt_required") and snapshot.get("task_id") == task.get("task_id")
                    and snapshot.get("client_id") == task.get("client_id")):
                facts = {key: copy.deepcopy(snapshot[key]) for key in
                         ("task_id", "client_id", "stage_index", "stage_count", "recovery") if key in snapshot}
                if task.get("runtime_snapshot") != facts:
                    task["runtime_snapshot"] = facts
                    changed = True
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

    def _probe_execution(self, target):
        """Run blocking network and cluster checks on detached service descriptions."""
        cluster = self._cluster_alive_status(target) if target["launch_mode"] in _CONTAINER_LAUNCH_MODES else None
        services = {}
        for name in ("cmd_api", "terminal_api", "web_console"):
            service = target[name]
            if name != "web_console" or (service.get("enabled") and service.get("port")):
                services[name] = self._probe_child_service(service, target)
        return cluster, services

    def _refresh_task_states(self) -> None:
        """Merge registrations, probe without locks, then discard results from replaced executions."""
        agents = self._snapshot_agents()
        remembered_launch_agents: List[Tuple[str, str]] = []
        targets = []
        with self._tasks_lock:
            for task in list(self._live_tasks()):
                task_id = task["task_id"]
                if task_id in self.management._slots or task.get("process_status") in {WAITING_TASK_STATUS, "preparing"}:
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

                if task.get("process_status") not in {"starting", "running", "stopping", "unknown"}:
                    continue
                target = {key: copy.deepcopy(task.get(key, {})) for key in
                          ("task_id", "client_id", "pid", "process_status", "cluster", "cmd_api", "terminal_api", "web_console")}
                target.update(launch_mode=launch_mode, pid=pid)
                targets.append((task, target, runtime, matched_agent_online, matched_agent_exited))

        if targets:
            with ThreadPoolExecutor(max_workers=8, thread_name_prefix="master-probe") as pool:
                observations = list(pool.map(self._probe_execution, (item[1] for item in targets)))
        else:
            observations = []
        now = _now()
        for item, (cluster, services) in zip(targets, observations):
            task, target, runtime, matched_agent_online, matched_agent_exited = item
            task_id = target["task_id"]
            # Termination, log draining and port forwarding can block. Fence this
            # execution only, then discard probes whose target changed in flight.
            with self.management.execution_lock(task_id):
                defaults = {"launch_mode": "process", "pid": None}
                if (self._tasks.get(task_id) is not task or self._task_runtime.get(task_id) is not runtime
                        or any(task.get(key, defaults.get(key, {})) != value for key, value in target.items())):
                    continue
                launch_mode, pid = target["launch_mode"], target["pid"]
                alive = False
                runtime_exit_detected = False
                cluster_state_unknown = False
                exit_code = task.get("exit_code")
                if launch_mode in _CONTAINER_LAUNCH_MODES:
                    alive, cluster_exit_code, _cluster_detail = cluster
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

                if runtime_exit_detected and launch_mode == "process" and self.management.process_group_alive(pid):
                    alive, runtime_exit_detected = True, False

                if task["process_status"] in {"starting", "running", "stopping", "unknown"}:
                    cmd_ok = services["cmd_api"]
                    term_ok = services["terminal_api"]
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
                        if launch_mode == "docker_swarm" and not task.get("cluster_debug_logged"):
                            cluster_name = str((task.get("cluster") or {}).get("name") or "").strip()
                            detail = self._docker_swarm_task_detail(cluster_name)
                            if detail:
                                self._append_task_log(
                                    task["stderr_log_path"],
                                    f"Docker Swarm task detail for {cluster_name}:\n{detail}",
                                )
                            task["cluster_debug_logged"] = True
                        self.management.record_exit(task, exit_code)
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
                            status = "running" if services["web_console"] else "unavailable"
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
        active tasks already fill ``management.max_task_count`` slots, or earlier
        submissions are still waiting, the validated request is stored as a
        ``waiting`` task and started automatically in submission order once a
        slot frees up.
        """
        req = self._normalized_launch_request(req)
        if req.get("agent_role") in {"single", "super"} and not req.get("workspace_id"):
            return self.management.submit(req)
        with self.management.admission_lock:
            ws, prepared = self._validated_launch_context(req)
            task_id = ws.get("task_id") or ws["workspace_id"]
            with self.management.execution_lock(task_id):
                if not self._owns_management or self._waiting_tasks():
                    return self._enqueue_waiting_task(req, ws, prepared)
                with self.management.reserve_slot(task_id, req) as reserved:
                    if not reserved:
                        return self._enqueue_waiting_task(req, ws, prepared)
                    return self._launch_validated_task(req, ws, prepared)

    def _normalized_launch_request(self, req: Dict[str, Any]) -> Dict[str, Any]:
        """Merge launch defaults and validate explicit settings without probing compilation tools."""
        req = dict(req)
        normalize_log_arguments(req)
        default_args = web_options(self.cfg)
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
        if not req.get("client_launch"):
            if req.get("owner_session_id"):
                # A session supplies its business settings. Retain deployment and service defaults.
                default_args = {key: value for key, value in default_args.items() if key in {
                    "web_console", "web_terminal", "mcp_server", "mcp_server_no_file_tools", "mcp_server_host", "mcp_server_port",
                    "stream_output", "human", "tui", "workspace_base", "force_stage_index"}}
                if self.local_host and default_args.get("web_console"):
                    default_args["web_console"] = "127.0.0.1:0"
            default_args.pop("launch_mode", None)
            req = _merge_launch_default_args(req, default_args)
        validate_launch_fields(req, internal=True)
        if "workflow" in req and not req.get("applications"):
            from ucagent.runtime.workspace_preparation import resolve_task_workflow
            resolve_task_workflow(req)
        if "applications" in req:
            from ucagent.core.plugins import configured_plugin_search_paths, load_plugin, resolve_application_selection
            application_cfg = self.cfg
            if workspace.get("agent_role") == "single":
                root = pathlib.Path(workspace["workspace_dir"])
                config_path = resolve_user_config_file(req["config"], cwd=root) if req.get("config") else None
                if config_path:
                    req["config"] = str(pathlib.Path(config_path).resolve())
                elif req.get("config"):
                    raise ValueError("Configuration file not found. Select an existing task or operator configuration.")
                from ucagent.util.config import discovery_overrides
                application_cfg = get_config(req.get("config"), discovery_overrides(req.get("override")), str(root), discovery=True, config_cwd=root, auto_config=False)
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
        launch_mode = _normalize_launch_mode(req["launch_mode"]) if "launch_mode" in req else self._default_launch_mode()
        if launch_mode not in enabled_launch_modes:
            raise ValueError(
                f"Launch mode '{launch_mode}' is not enabled. Enabled launch modes: {', '.join(enabled_launch_modes)}"
        )
        req["launch_mode"] = launch_mode
        workspace_base = req.get("workspace_base")
        if isinstance(workspace_base, dict):
            req["workspace_base"] = workspace_base.get(launch_mode, workspace_base.get("*", ""))
        self._ensure_launch_mode_supported(launch_mode)
        if not req.get("workflow") and not str(req.get("client_id") or "").strip():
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
        return self._workflow_launch_context(req, ws)

    def _max_task_count(self):
        return self.management.max_task_count()

    def _active_task_count(self):
        return self.management.active_task_count()

    def _waiting_tasks(self):
        return self.management.waiting_tasks()

    def _waiting_queue_positions(self):
        return self.management.waiting_queue_positions()

    def _enqueue_waiting_task(self, req, ws, prepared):
        return self.management.enqueue(req, ws, prepared)

    def _dispatch_waiting_tasks(self):
        """Supply the concrete launch adapter to the runtime queue."""
        self.management.dispatch(self._launch_queued)

    def _launch_queued(self, req):
        """Validate the prepared workspace and start the reserved execution."""
        if self.local_host and req.get("launch_mode", "process") != "process":
            listener = self.local_host.web
            if listener is None or not listener.is_ready:
                raise ValueError("Cluster launch requires a reachable Master listener. Reopen the Web service.")
            return listener._launch_queued(req)
        dispatched = self._normalized_launch_request(req)
        ws, prepared = self._validated_launch_context(dispatched)
        self._launch_validated_task(dispatched, ws, prepared)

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
        if "launch_config" in req and not req.get("client_launch"):
            prompt = self.cfg.get_value("management.web.services.mcp.init_prompt")
            if prompt is not None:
                req["launch_config"]["overrides"].append({"services.mcp.init_prompt": prompt.replace("@", "@@")})
        if req.get("client_launch"):
            req.update(human=False, tui=False, web_console=False)
        launch_mode = _normalize_launch_mode(req.get("launch_mode", "process"))
        scheduled = req.get("agent_role") in {"single", "super"}
        if scheduled:
            req["child_access_key"] = secrets.token_hex(32)
            owner_endpoint = f"{self._cluster_master_ip(launch_mode)}:{self.port} {req['child_access_key']}"
        automatic_bind = launch_mode == "process" and req.get("agent_role") in {"single", "super"}
        workspace_id = str(req.get("workspace_id") or "")
        req["service_requests"] = self.management.service_requests(req)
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
        explicit_cli = bool(req.get("client_launch")) and req.get("export_cmd_api") is not None
        cmd_explicit = explicit_cli or ":" in cmd_spec.partition(" ")[0]
        # Bind automatic Super services in the child to avoid a race across independent Masters.
        cmd_default_port = self.cfg.get_value("services.cmd.port", DEFAULT_CMD_PORT)
        if not explicit_cli:
            cmd_default_port = 0 if automatic_bind else find_available_port(start_port=cmd_default_port)
        cmd_host = self.cfg.get_value("services.cmd.host", "127.0.0.1") if explicit_cli else "127.0.0.1"
        cmd_api_host, cmd_api_port, cmd_api_password = _parse_service_spec(cmd_spec, cmd_host, cmd_default_port)
        if cmd_api_port:
            cmd_api_port = reserve_port(cmd_api_port, explicit=cmd_explicit, service="CMD API")
        cmd_api = {
            "enabled": True,
            "host": self._launch_bind_host(launch_mode, cmd_api_host),
            "port": cmd_api_port,
            "password": cmd_api_password if explicit_cli else cmd_api_password or secrets.token_hex(8),
            "base_url_internal": self._service_base_url(launch_mode, cmd_api_host, cmd_api_port) if cmd_api_port else "",
            "status": "starting",
        }
        req["export_cmd_api"] = f"{cmd_api['host']}:{cmd_api['port']} {cmd_api['password']}"

        terminal_api = {"enabled": False, "status": "stopped"}
        web_terminal_spec = req.get("web_terminal")
        if web_terminal_spec is not None and web_terminal_spec is not False:
            # A bare enable requests the default binding, just like an empty address.
            address = "" if web_terminal_spec is True else web_terminal_spec
            term_host, term_port, term_password = _parse_web_terminal_spec(address)
            term_explicit = ":" in address.partition(" ")[0]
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
            wc_explicit = ":" in wc_address and not wc_address.endswith(":0")
            if wc_port:
                wc_port = reserve_port(wc_port, explicit=wc_explicit, service="Web console")
            # Use cmd_api password if web console password is not provided
            if not wc_password:
                wc_password = cmd_api["password"]
            # Build command line argument with space-separated format
            req["web_console"] = f"{self._launch_bind_host(launch_mode, wc_host)}:{wc_port} {wc_password}"
            web_console = {
                "enabled": True,
                "host": self._launch_bind_host(launch_mode, wc_host),
                "port": wc_port,
                "password": wc_password,
                "base_url_internal": self._service_base_url(launch_mode, wc_host, wc_port) if wc_port else "",
                "status": "starting",
            }

        if scheduled:
            from ucagent.runtime.management.settings import MANAGED_OPTIONS
            req["worker"] = {
                "task_options": {option: req.get(key) for key, option in MANAGED_OPTIONS.items()},
                "task_id": ws["task_id"], "client_id": req["client_id"], "agent_role": req["agent_role"],
                "workspace": prepared["workspace_dir"], "dut_name": prepared["dut_name"],
                "master": owner_endpoint, "cmd_api": req["export_cmd_api"],
                "launch": req.get("client_launch"), "switch_config": req.get("switch_config", False)}
        task = self._create_task_record({
            "task_id": str(ws.get("task_id") or workspace_id).strip(),
            "task_name": req.get("task_name") or prepared["dut_name"],
            "client_id": req.get("client_id", ""),
            "workspace_id": workspace_id,
            "launch_mode": launch_mode,
            "workspace_dir": prepared["workspace_dir"],
            "dut_name": prepared["dut_name"],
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

        if scheduled and launch_mode != "process":
            if master_host_for_task:
                req["worker"]["master"] = f"{master_host_for_task}:{self.port} {req['child_access_key']}"
            if req.get("launch_config"):
                req["worker"]["launch_config"] = req["launch_config"]
            # The cluster executor cannot inherit host file descriptors. The deployment
            # environment carries one task-scoped grant, verified through the same claim route.
            task["cli_args_structured"]["worker"] = req["worker"]
        resolved_command, env = self._build_ucagent_command(req, prepared, cmd_api, master_host_for_task)
        task["resolved_command"] = resolved_command
        # A local task stays pending until the process actually exists. Readers
        # must never observe "starting" without a process identity.
        if launch_mode != "process":
            task["process_status"] = "starting"
        try:
            if launch_mode == "process":
                proc = self._start_task_process(task, env)
                task.update(pid=proc.pid, started_at=_now(), process_status="starting")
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
            from ucagent.runtime.transcript import record_failure
            detail = record_failure(task, "startup", exc, "Check the executor and launch settings before resuming.")
            if task.get("agent_role") == "super":
                task["launch_error"] = detail
            else:
                self._append_task_log(task["stderr_log_path"], f"Launch failed in {launch_mode} mode: {detail}")
            self._mark_dirty()
            raise
        if proc is None:
            task["started_at"] = _now()
        code = proc.poll() if proc is not None else None
        if proc is not None and code is not None and not self.management.process_group_alive(task.get("pid")):
            self.management.record_exit(task, code)
        else:
            task["cmd_api"]["status"] = "starting"
            if not task["terminal_api"].get("enabled"):
                task["terminal_api"]["status"] = "stopped"
        self.management.mark_workspace_launched(workspace_id, task["task_id"])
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
            fields = DISPLAY_FIELDS | {"instance", "execution", "stop_reason", "pause_operation_id",
                                       "stage_index", "stage_count", "recovery",
                                       "workflow", "stages", "status", "readonly", "historical", "connected"}
            public["runtime_snapshot"] = redact_config({
                key: value for key, value in task.get("runtime_snapshot", {}).items() if key in fields})
        public["cli_args_structured"] = {key: value for key, value in request.items()
                                         if key in {"workflow", "plugin", "config", "backend", "output",
                                                    "dut_name", "launch_mode"}}
        data = json.loads(json.dumps(public))
        data.update(super_display_name(task))
        if request.get("resume_parent"):
            state = request.get("resume_state")
            values = state.get("values") if isinstance(state, dict) else None
            if isinstance(values, dict) and type(values.get("multi.super.execution.loop")) is bool:
                data["resume_loop"] = values["multi.super.execution.loop"]
        from ucagent.runtime.agent_view import task_summary
        summary = task_summary(task)
        if "deleting" in task:
            data["deleting"] = True
        data.update({key: summary[key] for key in ("status", "execution", "progress", "subs_drained", "recovery", "agent_model_enabled",
                                                   "awaiting_finalization") if key in summary})
        data["management_root"] = self.workspace
        if mode := WORKFLOW_MODES.get(task.get("agent_role")):
            data["agent_mode"] = mode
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
        """Show the child defaults without revealing credentials through reference chains."""
        loaded_config_files = getattr(self.cfg, "__dict__", {}).get("_loaded_config_files", [])
        bool_literals = _config_default_env_bool_literals(loaded_config_files)
        masked_keys = set()
        items = []
        for key, raw, reference_key, resolved_value in environment_entries(self.cfg):
            mode = "required" if raw is None else "reference" if reference_key else "literal"
            raw_value = raw or ""
            masked = any(
                name in masked_keys or secret_field(name)
                or any(marker in name.upper() for marker in ("KEY", "TOKEN", "SECRET", "PASSWORD"))
                for name in (key, reference_key)
            )
            if masked:
                masked_keys.add(key)
            items.append({
                "key": key,
                "mode": mode,
                "reference_key": reference_key,
                "raw_value": (raw_value if (not masked or mode == "reference") else ""),
                "raw_literal": "" if masked else bool_literals.get(key, ""),
                "present": "yes" if resolved_value else "no",
                "value": _mask_secret(resolved_value) if (resolved_value and masked) else resolved_value,
                "masked": masked,
                "source": "config" if mode in {"literal", "reference"} else "environment",
            })
        return items

    def _launch_environment(self, req):
        return launch_environment(req, self._launch_default_env_updates())

    def _launch_default_env_updates(self):
        return default_environment(self.cfg)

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

    def start(self, timeout=10) -> Tuple[bool, str]:
        """Publish one endpoint set. Only a standalone server owns the monitor."""
        with self._lifecycle_lock:
            if self.management.closed:
                if not self._owns_management:
                    return False, "The attached Master is closed"
                self._open_management()
            if self.is_ready:
                return True, "Master API server is already ready"
            if not self._owns_management and not self.management.monitor.healthy:
                return False, "Start the attached Master's monitor before publishing it"
            try:
                self._publication = self.management.acquire_publication()
            except RuntimeError as error:
                return False, str(error)
            try:
                ok, message = start_http_listeners(self, timeout=timeout, name="master")
                if not ok:
                    self.stop(timeout=timeout)
                    return ok, message
                if self._owns_management:
                    self.management.start_monitor(self._launch_queued, interval=self.MONITOR_INTERVAL,
                        probes=(self._refresh_agent_presence, self._discover_singles, self._refresh_task_states))
                atomic_json(os.path.join(self._db_dir, "connection.json"), {
                    "workspace": self.workspace, "host": self.host, "port": self.port,
                    "protocol": 1, "generation": self.generation, "machine": socket.gethostname(),
                    "local_key": self.local_key, "automatic": self.local_host is not None,
                    "password": self.password, "access_key": self.access_key,
                }, private=True)
            except (OSError, RuntimeError, ValueError) as error:
                stopped, detail = self.stop(timeout=timeout)
                suffix = "" if stopped else f" ({detail})"
                return False, f"Failed to publish Master service: {error}{suffix}"
            except BaseException:
                self.stop(timeout=timeout)
                raise
            return True, message

    def stop(self, timeout=5) -> Tuple[bool, str]:
        """Drain this adapter's listeners and release only resources it owns."""
        deadline = time.monotonic() + lifecycle_timeout(timeout)
        with self._lifecycle_lock:
            if self.management.closed:
                return True, "Master API server stopped"
            if self._owns_management:
                self.management.monitor.request_stop()
            ok, message = stop_http_listeners(self, timeout=max(0, deadline - time.monotonic()))
            if not ok:
                return False, message
            self.history_viewers.close()
            if self._publication is not None:
                self.management.release_publication(self._publication)
                self._publication = None
            if self._owns_management and not self.management.close(timeout=max(0, deadline - time.monotonic())):
                return False, "Master monitor or workflow preparation is still draining"
            self._online_cache.clear()
            scan = getattr(self, "_orphan_scan", None)
            if scan is not None:
                scan.close()
                self._orphan_scan = None
            return True, "Master API server stopped"

    @property
    def is_running(self) -> bool:
        """A runtime owned by another host can outlive every listener."""
        threads = [self._tcp_thread, self._sock_thread]
        if self._owns_management:
            threads.append(self.management.monitor.thread)
        return any(thread is not None and thread.is_alive() for thread in threads)

    @property
    def is_ready(self) -> bool:
        """Publish endpoints only while every enabled listener is accepting requests."""
        if not self.management.monitor.healthy:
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
