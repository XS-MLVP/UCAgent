"""Local and Docker-backed execution for UCAgent-managed subprocesses.

The sandbox is opt-in.  The default backend delegates to ``subprocess`` so
existing installations keep their current execution behavior.  Enabled Docker
execution mounts only the task workspace as writable and mounts Python source
roots read-only.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping, Protocol
import io
import os
import re
import signal
import subprocess
import sys
import threading
import time


class SandboxBackend(Protocol):
    """Backend contract used by the stable ``SandboxExecutor`` facade."""

    def popen(self, command, **kwargs):
        """Start a command and return a Popen-compatible process handle."""
        ...

    def run(self, command, **kwargs):
        """Run a command and return ``subprocess.CompletedProcess``."""
        ...


class LocalProcessBackend:
    """Compatibility backend for commands that are not sandboxed."""

    def popen(self, command, **kwargs):
        return subprocess.Popen(command, **kwargs)

    def run(self, command, **kwargs):
        return subprocess.run(command, **kwargs)


def terminate_process(process, *, force=False):
    """Signal a local process group or stop the Docker container that owns it."""
    if isinstance(process.pid, int) and os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
        except ProcessLookupError:
            pass
    elif force:
        process.kill()
    else:
        process.terminate()


class _StreamBuffer:
    """Small thread-safe byte buffer with the read methods used by checkers."""

    def __init__(self):
        self._buffer = io.BytesIO()
        self._lock = threading.Lock()

    def write(self, data):
        with self._lock:
            self._buffer.write(data)

    def read(self, *args):
        with self._lock:
            return self._buffer.read(*args)

    def readlines(self, *args):
        with self._lock:
            return self._buffer.readlines(*args)

    def getvalue(self):
        with self._lock:
            return self._buffer.getvalue()


class _DockerProcess:
    """Popen-like handle around one short-lived Docker container."""

    def __init__(self, container, command, stdout_target, stderr_target, *,
                 text=False, encoding=None, errors=None, stderr_merged=False):
        self.container = container
        self.args = command
        self.pid = container.short_id
        self.returncode = None
        self.stdout = stdout_target if isinstance(stdout_target, _StreamBuffer) else None
        self.stderr = stderr_target if isinstance(stderr_target, _StreamBuffer) else None
        self._stdout_target = stdout_target
        self._stderr_target = stderr_target
        self._text = text
        self._encoding = encoding or "utf-8"
        self._errors = errors or "replace"
        self._stderr_merged = stderr_merged
        self._finished = threading.Event()
        self._reader_error = None
        self._reader = threading.Thread(target=self._read_output, name=f"ucagent-docker-{self.pid}", daemon=True)
        self._reader.start()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self.poll() is None:
            self.terminate()
        try:
            self.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.kill()
            self.wait()
        self._finished.wait(timeout=2)
        return False

    def _write(self, target, chunk):
        if target is None or not chunk:
            return
        try:
            target.write(chunk)
        except TypeError:
            target.write(chunk.decode("utf-8", errors="replace"))
        flush = getattr(target, "flush", None)
        if callable(flush):
            flush()

    def _read_output(self):
        try:
            # demux=True keeps stdout and stderr separate while the command runs.
            for stdout, stderr in self.container.attach(stream=True, logs=True, demux=True):
                self._write(self._stdout_target, stdout)
                self._write(self._stderr_target, stderr)
        except Exception as exc:  # surfaced if the container exits without an attach stream
            self._reader_error = exc
        finally:
            self._finished.set()

    def _remove(self):
        try:
            self.container.remove(force=True)
        except Exception:
            pass

    def _refresh(self):
        if self.returncode is not None:
            return self.returncode
        try:
            self.container.reload()
            state = self.container.attrs.get("State", {})
            if state.get("Status") in {"exited", "dead", "removing"}:
                self.returncode = state.get("ExitCode", 1)
                self._finished.wait(timeout=2)
                self._remove()
        except Exception:
            # A removed container has already completed.  Keep its last known
            # return code when possible; otherwise report a backend failure.
            if self.returncode is None:
                raise
        return self.returncode

    def poll(self):
        return self._refresh()

    def wait(self, timeout=None):
        started = time.monotonic()
        while self._refresh() is None:
            if timeout is not None and time.monotonic() - started >= timeout:
                raise subprocess.TimeoutExpired(self.args, timeout)
            time.sleep(0.05)
        return self.returncode

    def terminate(self):
        if self.poll() is not None:
            return
        try:
            self.container.stop(timeout=2)
        except Exception:
            self.kill()

    def kill(self):
        if self.poll() is not None:
            return
        try:
            self.container.kill()
        except Exception:
            self._refresh()

    def communicate(self, input=None, timeout=None):
        if input is not None:
            raise ValueError("Docker sandbox processes do not accept stdin input")
        self.wait(timeout=timeout)
        self._finished.wait(timeout=2)
        stdout = self._stdout_target.getvalue() if isinstance(self._stdout_target, _StreamBuffer) else None
        stderr = self._stderr_target.getvalue() if isinstance(self._stderr_target, _StreamBuffer) else None
        if self._stderr_merged:
            stderr = None
        if self._text:
            stdout = stdout.decode(self._encoding, errors=self._errors) if stdout is not None else None
            stderr = stderr.decode(self._encoding, errors=self._errors) if stderr is not None else None
        if self._reader_error is not None and self.returncode == 0:
            raise RuntimeError(f"Could not collect Docker command output: {self._reader_error}")
        return stdout, stderr


class DockerProcessBackend:
    """Docker implementation that runs each command in a disposable container."""

    DEFAULT_CONTAINER_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    WORKFLOW_ENV = frozenset({
        "UCAGENT_SKILL_CONTEXT",
        "DUT", "OUT", "LANG", "TZ",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD", "PYTHONPATH", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
    })

    def __init__(self, settings: Mapping[str, Any], workspace: str | Path, python_roots=()):
        self.settings = dict(settings)
        self.workspace = Path(workspace).resolve()
        self.python_roots = tuple(dict.fromkeys(
            Path(path).resolve() for path in python_roots if path and Path(path).is_dir()
        ))
        self.image = str(self.settings.get("image") or "").strip()
        if not self.image:
            raise ValueError("sandbox.image must name a Docker image")
        self._client = None

    def _docker_client(self):
        if self._client is None:
            try:
                import docker
                self._client = docker.from_env()
            except Exception as exc:
                raise RuntimeError(f"Docker sandbox is enabled but the Docker daemon is unavailable: {exc}") from exc
        return self._client

    def _mounts(self):
        """Build structured bind mounts and fail if a source path is missing."""
        # Keep the absolute workspace path stable so runtime snapshots and
        # verification reports continue to refer to the same files in-container.
        mounts = {str(self.workspace): {"bind": str(self.workspace), "mode": "rw"}}
        for root in self.python_roots:
            if root == self.workspace or root.is_relative_to(self.workspace):
                continue
            mounts[str(root)] = {"bind": str(root), "mode": "ro"}
        for item in self.settings.get("extra_mounts", ()) or ():
            if not isinstance(item, Mapping):
                raise ValueError("sandbox.extra_mounts entries must be mappings")
            source = Path(str(item.get("source", ""))).expanduser().resolve()
            target = str(item.get("target", "")).strip()
            if not source.exists() or not target.startswith("/"):
                raise ValueError("Each sandbox.extra_mounts entry needs an existing source and absolute target")
            mode = "ro" if item.get("read_only", True) else "rw"
            mounts[str(source)] = {"bind": target, "mode": mode}
        return [
            {"Type": "bind", "Source": source, "Target": mount["bind"], "ReadOnly": mount["mode"] == "ro"}
            for source, mount in mounts.items()
        ]

    def _path_mappings(self):
        mappings = [(self.workspace, self.workspace)]
        mappings.extend((root, root) for root in self.python_roots
                        if root != self.workspace and not root.is_relative_to(self.workspace))
        for item in self.settings.get("extra_mounts", ()) or ():
            if isinstance(item, Mapping):
                source = Path(str(item.get("source", ""))).expanduser().resolve()
                target = str(item.get("target", "")).strip()
                if source.exists() and target.startswith("/"):
                    mappings.append((source, Path(target)))
        return mappings

    def _map_text(self, value):
        text = str(value)
        if sys.executable:
            text = text.replace(sys.executable, str(self.settings.get("python_executable", "python3")))
        for source, target in sorted(self._path_mappings(), key=lambda row: len(str(row[0])), reverse=True):
            source_text = str(source)
            pattern = re.escape(source_text) + r"(?=$|[/\\:'\"\s])"
            text = re.sub(pattern, lambda _: str(target), text)
        return text

    def _map_path_argument(self, value):
        text = str(value)
        try:
            candidate = Path(text)
            if candidate.is_absolute():
                resolved = candidate.resolve(strict=False)
                for source, target in sorted(self._path_mappings(), key=lambda row: len(str(row[0])), reverse=True):
                    if resolved == source or resolved.is_relative_to(source):
                        relative = resolved.relative_to(source)
                        return str(target / relative)
        except (OSError, ValueError):
            pass
        return self._map_text(text)

    def _map_command(self, command, *, shell, executable=None):
        if shell:
            if isinstance(command, str):
                return [str(executable or "bash"), "-lc", self._map_text(command)]
            return [str(executable or "bash"), "-lc", self._map_text(" ".join(map(str, command)))]
        if isinstance(command, str):
            values = [command]
        else:
            values = [str(value) for value in command]
        if values and (values[0] == sys.executable or Path(values[0]).name in {"python", "python3"}):
            values[0] = str(self.settings.get("python_executable", "python3"))
        elif values and Path(values[0]).is_absolute():
            executable_path = Path(values[0]).resolve(strict=False)
            is_mounted = any(
                executable_path == source or executable_path.is_relative_to(source)
                for source, _ in self._path_mappings()
            )
            if not is_mounted:
                # Resolve host-discovered tools by name inside the selected
                # image; the host executable itself is never mounted or run.
                values[0] = executable_path.name
        return [self._map_path_argument(value) for value in values]

    def _container_environment(self, environment):
        env = {}
        allowlist = self.settings.get("environment_allowlist", ()) or ()
        if not isinstance(allowlist, (list, tuple)) or any(not isinstance(key, str) for key in allowlist):
            raise ValueError("sandbox.environment_allowlist must be a list of environment variable names")
        allowlist = set(allowlist)
        workspace_paths = []
        for key, value in (environment or {}).items():
            if key == "PATH":
                for part in str(value).split(os.pathsep):
                    if not part:
                        continue
                    path = Path(part).expanduser().resolve(strict=False)
                    if any(path == source or path.is_relative_to(source)
                           for source, _ in self._path_mappings()):
                        mapped = self._map_path_argument(str(path))
                        if mapped not in workspace_paths:
                            workspace_paths.append(mapped)
                continue
            if key in {"HOME", "VIRTUAL_ENV", "PYTHONHOME", "CONDA_PREFIX", "CONDA_DEFAULT_ENV"}:
                continue
            if key not in allowlist and key not in self.WORKFLOW_ENV and not key.startswith("LC_"):
                continue
            if key == "PYTHONPATH":
                paths = [part for part in str(value).split(os.pathsep) if part]
                mounted = []
                for part in paths:
                    resolved = Path(part).resolve(strict=False)
                    if any(resolved == source or resolved.is_relative_to(source)
                           for source, _ in self._path_mappings()):
                        mounted.append(self._map_text(part))
                if mounted:
                    env[key] = os.pathsep.join(mounted)
                continue
            if key in {"TMPDIR", "TMP", "TEMP", "PYTHONPYCACHEPREFIX", "XDG_CACHE_HOME"}:
                env[key] = "/tmp/ucagent"
            else:
                env[key] = self._map_text(value)
        configured_path = str(self.settings.get("container_path", "") or self.DEFAULT_CONTAINER_PATH)
        container_paths = [part for part in configured_path.split(os.pathsep) if part]
        combined_path = list(dict.fromkeys([*workspace_paths, *container_paths]))
        if combined_path:
            env["PATH"] = os.pathsep.join(combined_path)
        env.update({
            "HOME": "/tmp/ucagent/home",
            "TMPDIR": "/tmp/ucagent",
            "XDG_CACHE_HOME": "/tmp/ucagent/cache",
        })
        return env

    def popen(self, command, **kwargs):
        if kwargs.pop("stdin", None) not in (None, subprocess.DEVNULL):
            raise ValueError("Docker sandbox processes do not accept stdin")
        cwd_value = Path(kwargs.pop("cwd", None) or self.workspace).expanduser()
        if cwd_value.is_symlink():
            raise ValueError("Docker sandbox working directory must not be a symlink")
        cwd = cwd_value.resolve()
        if not cwd.is_relative_to(self.workspace):
            raise ValueError(f"Docker sandbox working directory must be inside the task workspace: {cwd}")
        environment = kwargs.pop("env", None)
        if environment is None:
            environment = os.environ
        shell = bool(kwargs.pop("shell", False))
        executable = kwargs.pop("executable", None)
        stdout = kwargs.pop("stdout", None)
        stderr = kwargs.pop("stderr", None)
        text = bool(kwargs.pop("text", False))
        encoding = kwargs.pop("encoding", None)
        errors = kwargs.pop("errors", None)
        universal_newlines = bool(kwargs.pop("universal_newlines", False))
        text = text or universal_newlines
        kwargs.pop("start_new_session", None)
        kwargs.pop("close_fds", None)
        if kwargs:
            unknown = ", ".join(sorted(kwargs))
            raise TypeError(f"Unsupported Docker sandbox Popen options: {unknown}")
        stdout_target = _StreamBuffer() if stdout == subprocess.PIPE else stdout
        stderr_target = _StreamBuffer() if stderr == subprocess.PIPE else stderr
        if stdout == subprocess.DEVNULL:
            stdout_target = None
        if stderr == subprocess.DEVNULL:
            stderr_target = None
        stderr_merged = stderr == subprocess.STDOUT
        if stderr_merged:
            stderr_target = stdout_target
        mapped_command = self._map_command(command, shell=shell, executable=executable)
        docker_command = [
            "/bin/sh", "-c",
            'mkdir -p "$HOME" "$TMPDIR" "$XDG_CACHE_HOME" "${PYTHONPYCACHEPREFIX:-/tmp/ucagent/pycache}"; exec "$@"',
            "ucagent", *mapped_command,
        ]
        env = self._container_environment(environment)
        options = {
            "image": self.image,
            "command": docker_command,
            "detach": True,
            "working_dir": self._map_path_argument(str(cwd)),
            "environment": env,
            "mounts": self._mounts(),
            "network_mode": str(self.settings.get("network_mode") or "bridge"),
            "read_only": bool(self.settings.get("read_only_rootfs", True)),
            "tmpfs": {"/tmp": str(self.settings.get("tmpfs_options", "rw,nosuid,nodev,size=4g,mode=1777"))},
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "pids_limit": int(self.settings.get("pids_limit", 512)),
            "auto_remove": False,
        }
        memory = self.settings.get("memory_limit")
        if memory:
            options["mem_limit"] = str(memory)
        cpu_limit = self.settings.get("cpu_limit")
        if cpu_limit:
            options["nano_cpus"] = int(float(cpu_limit) * 1_000_000_000)
        user = str(self.settings.get("user", "host")).strip()
        if user == "host" and hasattr(os, "getuid") and hasattr(os, "getgid"):
            options["user"] = f"{os.getuid()}:{os.getgid()}"
        elif user:
            options["user"] = user
        container = None
        try:
            container = self._docker_client().containers.create(**options)
            container.start()
            return _DockerProcess(container, command, stdout_target, stderr_target, text=text,
                                  encoding=encoding, errors=errors,
                                  stderr_merged=stderr_merged)
        except Exception as exc:
            if container is not None:
                try:
                    container.remove(force=True)
                except Exception:
                    pass
            raise RuntimeError(f"Could not start Docker sandbox container from image {self.image!r}: {exc}") from exc

    def run(self, command, **kwargs):
        check = bool(kwargs.pop("check", False))
        timeout = kwargs.pop("timeout", None)
        if kwargs.get("input") is not None:
            raise ValueError("Docker sandbox run does not accept stdin input")
        capture_output = bool(kwargs.pop("capture_output", False))
        text = bool(kwargs.get("text", False))
        if capture_output:
            if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
                raise ValueError("stdout and stderr arguments may not be used with capture_output")
            kwargs["stdout"] = subprocess.PIPE
            kwargs["stderr"] = subprocess.PIPE
        process = self.popen(command, **kwargs)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            stdout, stderr = process.communicate()
            raise subprocess.TimeoutExpired(command, timeout, output=stdout, stderr=stderr) from exc
        result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
        if check and result.returncode:
            raise subprocess.CalledProcessError(result.returncode, command, output=stdout, stderr=stderr)
        return result


_BACKENDS: dict[str, type[SandboxBackend]] = {"docker": DockerProcessBackend}
_WORKSPACE_EXECUTORS: dict[Path, list[SandboxExecutor]] = {}
_WORKSPACE_EXECUTORS_LOCK = threading.Lock()


def register_sandbox_backend(name: str, backend: type[SandboxBackend]) -> None:
    """Register a backend class for ``sandbox.backend``.

    The class is initialized with ``(settings, workspace, python_roots)`` and
    implements the ``SandboxBackend`` ``popen`` and ``run`` methods.
    """
    key = str(name).strip().lower()
    if not key:
        raise ValueError("Sandbox backend name must not be empty")
    _BACKENDS[key] = backend


class SandboxExecutor:
    """Backend-neutral executor for UCAgent-owned child processes.

    ``enabled=False`` selects the local subprocess backend.  When enabled, the
    configured backend is used and errors are returned to the caller; there is
    deliberately no silent fallback to host execution.
    """

    def __init__(self, settings: Mapping[str, Any] | None = None, *, workspace: str | Path = ".",
                 python_roots=()):
        if hasattr(settings, "as_dict"):
            settings = settings.as_dict()
        self.settings = deepcopy(dict(settings or {}))
        self.workspace = Path(workspace).resolve()
        self.python_roots = tuple(Path(path).resolve() for path in python_roots if path)
        self.enabled = bool(self.settings.get("enabled", False))
        backend_name = str(self.settings.get("backend", "docker") if self.enabled else "local").lower()
        backend_type = _BACKENDS.get(backend_name) if self.enabled else LocalProcessBackend
        if backend_type is None:
            raise ValueError(f"Unknown sandbox backend {backend_name!r}; available backends: {', '.join(sorted(_BACKENDS))}")
        if backend_type is LocalProcessBackend:
            self.backend = backend_type()
        else:
            self.backend = backend_type(self.settings, self.workspace, self.python_roots)

    def popen(self, command, **kwargs):
        return self.backend.popen(command, **kwargs)

    def run(self, command, **kwargs):
        return self.backend.run(command, **kwargs)

    @classmethod
    def for_workspace(cls, workspace: str | Path):
        """Find an active host-owned policy, or run in the current environment."""
        path = Path(os.path.abspath(workspace))
        root = path.resolve()
        with _WORKSPACE_EXECUTORS_LOCK:
            # Check the original ancestors first: a symlink inside a task must
            # still be sent to its executor, which validates the resolved cwd.
            for candidate in (path, *path.parents, root, *root.parents):
                if executors := _WORKSPACE_EXECUTORS.get(candidate):
                    return executors[0]
        return cls(workspace=root)


@contextmanager
def bind_workspace_executor(executor: SandboxExecutor):
    """Expose the Agent's executor to application code for its lifetime."""
    workspace = executor.workspace
    with _WORKSPACE_EXECUTORS_LOCK:
        active = _WORKSPACE_EXECUTORS.setdefault(workspace, [])
        if active and (active[0].enabled or executor.enabled) and (
            active[0].settings != executor.settings or active[0].python_roots != executor.python_roots
        ):
            raise ValueError(f"Concurrent agents must use the same sandbox policy for {workspace}")
        active.append(executor)
    try:
        yield executor
    finally:
        with _WORKSPACE_EXECUTORS_LOCK:
            active.remove(executor)
            if not active:
                del _WORKSPACE_EXECUTORS[workspace]


def get_sandbox_executor(workspace: str | Path) -> SandboxExecutor:
    """Resolve the sandbox executor for an application or task workspace."""
    return SandboxExecutor.for_workspace(workspace)
