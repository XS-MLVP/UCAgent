"""Coordinate local Master startup, private discovery and explicitly requested Web listeners."""
from __future__ import annotations

from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import threading
import tempfile
import time

from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.runtime.services import start_http_listeners
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.core.configuration.sources import owner_config, project_file
from ucagent.util.config import WORKER_FDS, Config, flatten_config_values, get_config
from ucagent.util.persistence import DirectoryLease
from ucagent.util.workspace_identity import read_workspace_identity, workspace_entry_path


def management_root(workspace):
    """Resolve a project, declared Global directory or numbered task to one management root."""
    root = workspace_entry_path(workspace)
    identity = read_workspace_identity(root)
    if identity and identity["kind"] == "workflow":
        return root.parent
    return root


def management_settings(request, cfg, *, management=False):
    """Pass only explicitly configured management sections to the root owner."""
    opts = request if management else request.task_options
    sections = ("services.master", "deployment", "services.cmd", "management", "plugin.search_paths")
    configured = set()
    selected = project_file(cfg)
    file_settings = Config()
    for layer in cfg.__dict__.get("_config_layers", ()):
        if layer["kind"] != "file":
            continue
        # Keep the mapping intact. Profile tasks contain dotted keys, target configs contain app:workflow.
        values = layer["values"]
        file_settings.merge_from_dict({key: values[key] for key in ("deployment", "management") if key in values})
        if selected and Path(layer["source"]).resolve() == Path(selected).resolve():
            configured.update(flatten_config_values(values))
    overrides = opts.get("cfg_override") or []
    for item in overrides if isinstance(overrides, list) else [overrides]:
        for field, value in flatten_config_values(item).items():
            if field == "management.workspace_roots" or field.startswith("management.workspace_roots["):
                file_settings.set_value(field, value)
                configured.add("management.workspace_roots")
            if not management and (field.startswith("management.profiles.")
                                       or field == "management.catalog.application_selectors"):
                # Session-specific provider selection and task flags do not reconfigure the root.
                continue
            configured.add(field)
    if not management:
        # Publish only requested root policy, before implicit source roots and Global flags.
        result = {}
        for key in ("management.resources", "management.max_parallel_supers", "management.max_runs_per_request",
                    "management.max_task_count", "management.workspace_roots", "management.catalog.allowed_workflows",
                    "management.catalog.application_selectors", "management.profiles", "management.target_configs"):
            if any(field == key or field.startswith(key + ".") for field in configured):
                source = file_settings if key in ("management.profiles", "management.catalog.application_selectors",
                                                   "management.workspace_roots") else cfg
                value = source.get_value(key)
                result[key] = value.as_dict() if hasattr(value, "as_dict") else value
        if selected:
            # Explicit task files seed a cold owner, but never reconfigure a running one.
            key = "_project_file" if request.global_session or not opts.get("config_file") else "_startup_project_file"
            result[key] = selected
        return result
    result = {"_project_file": selected}
    for key in sections:
        if any(field == key or field.startswith(key + ".") for field in configured):
            value = cfg.get_value(key)
            result[key] = value.as_dict() if hasattr(value, "as_dict") else value
    return result


def ensure_master(workspace, *, timeout=90, idle_seconds=60, settings=None):
    """Serialize cold starts separately from the lifetime writer lease."""
    root = management_root(workspace)
    directory = root / ".ucagent/master_db"
    from ucagent.runtime.task_store import TaskStore
    # Validate the root before creating startup.lock. Active owners have already checked it.
    manifest = directory / "connection.json"
    if not manifest.is_file():
        TaskStore.validate_workspace(root)
    deadline = time.monotonic() + timeout
    with closing(DirectoryLease(directory / "startup.lock", timeout=timeout)):
        process = None
        previous = manifest.read_bytes() if manifest.is_file() else None
        while time.monotonic() < deadline:
            # A restarting owner can reuse the port before publishing its fresh generation.
            if process is not None and process.poll() is None and (
                    not manifest.is_file() or manifest.read_bytes() == previous):
                time.sleep(.1)
                continue
            client = MasterTaskClient.discover(root)
            if client is not None:
                if settings and process is None:
                    client.local("check-settings", {k: v for k, v in settings.items() if k != "_startup_project_file"})
                return client
            if process is not None and process.poll() is not None:
                raise RuntimeError(f"Master startup failed. Inspect {directory / 'startup.log'}")
            if process is None:
                if previous is not None:
                    TaskStore.validate_workspace(root)
                try:
                    lease = DirectoryLease(directory / "writer.lock")
                except RuntimeError:
                    # An explicit host may already be recovering before publication.
                    time.sleep(.1)
                    continue
                lease.close()
                env = os.environ.copy()
                for name in (*WORKER_FDS, "UCAGENT_CLUSTER_WORKER"):
                    env.pop(name, None)
                env["PYTHONPATH"] = os.pathsep.join(filter(None, [
                    str(Path(__file__).resolve().parents[2]), env.get("PYTHONPATH")]))
                log = os.open(directory / "startup.log", os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
                with os.fdopen(log, "ab") as stream, tempfile.TemporaryFile() as policy:
                    startup = dict(settings or {})
                    if "_project_file" not in startup and "_startup_project_file" not in startup:
                        project = Path.cwd() / "config.yaml"
                        startup["_project_file"] = str(project.resolve()) if project.is_file() else None
                    policy.write(json.dumps(startup).encode("utf-8"))
                    policy.seek(0)
                    env["UCAGENT_MASTER_SETTINGS_FD"] = str(policy.fileno())
                    process = subprocess.Popen(
                        [sys.executable, "-m", "ucagent.launcher.master", str(root), str(idle_seconds)],
                        cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                        start_new_session=True, close_fds=True, pass_fds=(policy.fileno(),))
                threading.Thread(target=process.wait, daemon=True, name="master-reaper").start()
            time.sleep(.1)
    raise TimeoutError(f"Master did not become ready for {root}. Check the writer and startup.log before retrying.")


class LocalMaster:
    """Own the private transport, dispatch loop and optional public listener in one process."""

    def __init__(self, root, idle_seconds, *, settings=None):
        self.root = Path(root).resolve()
        self.idle_seconds = idle_seconds
        self.stop = threading.Event()
        self.web = None
        self.web_lease = None
        self.web_owner = None
        path = self.root / ".ucagent/master_db/connection.json"
        prior = json.loads(path.read_text()) if path.is_file() else {}
        if prior and (prior.get("workspace") != str(self.root) or prior.get("machine") != socket.gethostname()):
            raise ValueError("Master connection belongs to a different root or host")
        if not prior.get("automatic"):
            prior = {}
        cfg = owner_config(self.root, settings)
        self.server = MasterApiServer(
            workspace=str(self.root), cfg=cfg, host="127.0.0.1", port=prior.get("port", 0), sock="",
            password=prior.get("password") or secrets.token_urlsafe(32),
            access_key=prior.get("access_key") or secrets.token_urlsafe(32))
        self.server.local_host = self
        self.server.MONITOR_INTERVAL = .25
        self.last_use = time.monotonic()

    def _busy(self):
        owner = self.server.management
        controller = self.root / "global/.ucagent/controller.lock"
        if controller.is_file():
            with controller.open("rb") as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
        return (self.web is not None or owner.preparation_jobs or owner.uploads
                or next(owner.live_tasks(), None) is not None or bool(owner.store.waiting())
                or next(owner.store.tasks.select(evidence="pending", limit=1), None) is not None)

    def control(self, action, body):
        """Only the private local channel may create or release a public listener."""
        with self.server.management.admission_lock:
            if self.stop.is_set():
                raise RuntimeError("Master is draining")
            self.last_use = time.monotonic()
            if action == "ping":
                return {"ready": True}
            if action == "stop":
                if self._busy():
                    raise ValueError("Master still has a Web listener, active tasks, uploads or pending work")
                self.stop.set()
                return {"stopping": True}
            if action == "web-status":
                active = self.web if body.get("lease") == self.web_lease else None
                return {"running": bool(active and active.is_running), "ready": bool(active and active.is_ready)}
            if action == "web-open":
                owner = body.get("owner")
                if not owner or process_identity(owner["pid"]) != owner:
                    raise ValueError("Web listener owner is no longer active")
                if self.web is not None:
                    raise ValueError(f"A Web listener is already active at {self.web.url()}")
                options = {key: body[key] for key in ("host", "port", "tcp", "sock", "password",
                                                       "access_key", "offline_timeout") if key in body}
                web = MasterApiServer(management=self.server.management, **options)
                try:
                    ok, message = start_http_listeners(web, timeout=10, name="master-web")
                    if not ok:
                        raise RuntimeError(message)
                except BaseException:
                    web.stop()
                    raise
                self.web = web
                self.web_owner = owner
                self.web_lease = secrets.token_hex(16)
                return {"host": web.host, "port": web.port, "sock": web.sock, "lease": self.web_lease}
            if action == "web-close":
                if not self.web or body.get("lease") != self.web_lease:
                    raise ValueError("Web listener identity changed")
                web = self.web
            elif action != "stop-tasks":
                raise ValueError("Unknown management action")
        if action == "stop-tasks":
            return self.server.stop_verification_tasks(body.get("task_id"))
        # A listener may be draining a request which needs the launch lock.
        ok, message = web.stop()
        if not ok:
            raise RuntimeError(message)
        with self.server.management.admission_lock:
            if self.web is web:
                self.web = self.web_lease = self.web_owner = None
        return {"closed": True}

    def run(self):
        """Recheck activity under the admission lock before retiring an idle owner."""
        server = self.server
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        ok, message = server.start()
        if not ok:
            raise RuntimeError(message)
        try:
            while not self.stop.wait(.25):
                with server.management.admission_lock:
                    owner, lease = self.web_owner, self.web_lease
                try:
                    departed = owner and process_identity(owner["pid"]) != owner
                except OSError:
                    # Access to process state can fail transiently. Retry on the next tick.
                    continue
                if departed:
                    try:
                        self.control("web-close", {"lease": lease})
                    except ValueError:
                        pass  # The lease has already been released or replaced.
                with server.management.admission_lock:
                    if self._busy():
                        self.last_use = time.monotonic()
                    elif time.monotonic() - self.last_use >= self.idle_seconds:
                        self.stop.set()
        finally:
            if self.web:
                self.web.stop()
            ok, message = server.stop()
            if not ok:
                raise RuntimeError(message)


def process_identity(pid):
    """Identify a process without converting Linux boot ticks to wall-clock time."""
    if type(pid) is not int or pid < 1:
        raise ValueError("Invalid Web listener owner PID")
    if sys.platform.startswith("linux"):
        try:
            # comm can contain spaces and parentheses. Fields after its last ')' start at 3.
            fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[-1].split()
        except (FileNotFoundError, ProcessLookupError):
            return None
        if len(fields) < 20 or not fields[19].isdigit():
            raise OSError("Incomplete process identity")
        if fields[0] in (b"Z", b"X"):
            return None
        return {"pid": pid, "start_ticks": int(fields[19]),
                "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
    import psutil
    try:
        process = psutil.Process(pid)
        if process.status() != psutil.STATUS_ZOMBIE:
            return {"pid": pid, "created": process.create_time()}
    except psutil.NoSuchProcess:
        return None
    except psutil.AccessDenied as error:
        raise PermissionError("Cannot inspect Web listener owner") from error


class WebPublication:
    """Expose the existing Master through a listener owned by one explicit console."""

    def __init__(self, client, **options):
        self.client = client
        self.options = options
        self.tcp = options.get("tcp", True)
        self.password = options.get("password", "")
        self.access_key = options.get("access_key", "")
        self.lease = None
        self.started_at = None

    @property
    def is_running(self):
        return self._status("running")

    def _status(self, key):
        """Require confirmation from the owner of this exact listener lease."""
        if not self.lease:
            return False
        try:
            return self.client.local("web-status", {"lease": self.lease})[key]
        except (TaskUnavailable, OSError, ValueError):
            return False

    @property
    def is_ready(self):
        return self._status("ready")

    def start(self, timeout=10):
        status = self.client.local("web-open", {**self.options, "owner": process_identity(os.getpid())})
        self.host, self.port, self.sock, self.lease = (status[key] for key in ("host", "port", "sock", "lease"))
        self.started_at = time.time()
        return True, f"Web listener ready at {self.url()}"

    def url(self):
        return f"http://{self.host}:{self.port}" if self.tcp else f"unix://{self.sock}"

    def stop(self, timeout=5):
        if self.lease:
            self.client.local("web-close", {"lease": self.lease})
            self.lease = None
        return True, "Web listener closed"

    def stop_verification_tasks(self, task_id=None):
        return self.client.local("stop-tasks", {"task_id": task_id})

    def saved_task_status(self, path):
        from ucagent.runtime.task_contracts import TaskNotFound
        try:
            task = self.client.task(Path(path).name.partition("@")[0])
        except TaskNotFound:
            return None, None
        if task.get("workspace_dir") != str(path):
            return None, None
        return task.get("process_status"), task.get("finished_at")


if __name__ == "__main__":
    descriptor = os.environ.pop("UCAGENT_MASTER_SETTINGS_FD", None)
    settings = {}
    if descriptor is not None:
        with os.fdopen(int(descriptor), "rb") as stream:
            settings = json.load(stream)
    LocalMaster(sys.argv[1], float(sys.argv[2]), settings=settings).run()
