"""Focused tests for local and Docker-backed child process execution."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from ucagent.core.execution.sandbox import (
    DockerProcessBackend, SandboxExecutor, bind_workspace_executor, get_sandbox_executor,
)
from ucagent.util.config import Config, _merge_config_file


class FakeContainer:
    """Model the lifecycle and attach stream of one Docker container."""

    short_id = "abc123"

    def __init__(self, *, exit_code=0, auto_exit=True, start_error=None):
        self.exit_code = exit_code
        self.auto_exit = auto_exit
        self.start_error = start_error
        self.attrs = {"State": {"Status": "created", "ExitCode": None}}
        self.started = False
        self.removed = False
        self.stopped = False
        self.killed = False

    def start(self):
        """Start the fake command unless configured to fail."""
        if self.start_error:
            raise self.start_error
        self.started = True
        self.attrs["State"]["Status"] = "running"

    def attach(self, **kwargs):
        """Yield deterministic stdout and stderr frames."""
        assert kwargs == {"stream": True, "logs": True, "demux": True}
        yield b"sandbox stdout\n", b"sandbox stderr\n"

    def reload(self):
        """Publish automatic or requested termination to the process wrapper."""
        if self.auto_exit and not self.stopped and not self.killed:
            self.attrs["State"].update(Status="exited", ExitCode=self.exit_code)

    def stop(self, timeout=2):
        """Stop the fake command and record the Docker API request."""
        self.stopped = True
        self.attrs["State"].update(Status="exited", ExitCode=143)

    def kill(self):
        """Kill the fake command and record the Docker API request."""
        self.killed = True
        self.attrs["State"].update(Status="exited", ExitCode=137)

    def remove(self, force=False):
        """Record container cleanup."""
        self.removed = True


class FakeContainers:
    """Capture Docker create options and return a configured fake container."""

    def __init__(self, container, create_error=None):
        self.container = container
        self.create_error = create_error
        self.options = None

    def create(self, **options):
        """Capture the requested image, command, mounts, environment, and limits."""
        self.options = options
        if self.create_error:
            raise self.create_error
        return self.container


class FakeDockerClient:
    """Provide the container collection expected by the Docker SDK backend."""

    def __init__(self, container, create_error=None):
        self.containers = FakeContainers(container, create_error)


def docker_executor(tmp_path, container, *, extra_settings=None, create_error=None):
    """Build an enabled executor backed by a fake Docker API client."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source_root = tmp_path / "ucagent-src"
    source_root.mkdir()
    settings = {
        "enabled": True,
        "backend": "docker",
        "image": "test/ucagent:latest",
        "container_path": "/usr/local/bin:/usr/bin",
    }
    settings.update(extra_settings or {})
    executor = SandboxExecutor(settings, workspace=workspace, python_roots=[source_root])
    client = FakeDockerClient(container, create_error)
    executor.backend._client = client
    return executor, client, workspace, source_root


def test_disabled_sandbox_uses_local_subprocess(tmp_path):
    """The default-off path retains normal host subprocess behavior."""
    executor = SandboxExecutor({"enabled": False}, workspace=tmp_path)

    result = executor.run(
        [sys.executable, "-c", "print('local execution')"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == "local execution\n"
    assert result.returncode == 0


def test_nested_workspace_execution_uses_host_policy(tmp_path):
    """Workspace snapshots cannot override or disable the live Agent's policy."""
    workspace = tmp_path / "workspace"
    runtime = workspace / ".ucagent"
    runtime.mkdir(parents=True)
    snapshot = runtime / "runtime_config.json"
    snapshot.write_text('{"sandbox": {"enabled": false}}')
    executor = SandboxExecutor({"enabled": True, "image": "test/ucagent:latest"}, workspace=workspace)
    scratch = runtime / "scratch" / "run"
    outside = tmp_path / "another-task"
    outside.mkdir()
    (workspace / "linked").symlink_to(outside, target_is_directory=True)

    with bind_workspace_executor(executor):
        assert get_sandbox_executor(scratch) is executor
        snapshot.unlink()
        assert get_sandbox_executor(scratch) is executor
        assert not get_sandbox_executor(outside).enabled
        assert get_sandbox_executor(workspace / "linked" / "run") is executor
    snapshot.write_text('{"sandbox": {"enabled": true, "image": "other"}}')
    assert not get_sandbox_executor(scratch).enabled


def test_workspace_yaml_cannot_declare_sandbox_policy_through_an_include(tmp_path):
    """Workspace settings can include workflow data but cannot set host policy."""
    settings = tmp_path / "setting.yaml"
    settings.write_text("include: options.yaml\n")
    (tmp_path / "options.yaml").write_text("sandbox:\n  enabled: false\n")

    with pytest.raises(ValueError, match="trusted user configuration"):
        _merge_config_file(Config(), settings, [], allow_sandbox=False)


def test_docker_backend_maps_workspace_command_environment_and_mounts(tmp_path):
    """The Docker request uses the mounted workspace and sanitized container paths."""
    container = FakeContainer()
    executor, client, workspace, source_root = docker_executor(
        tmp_path,
        container,
        extra_settings={"environment_allowlist": ["TASK_FLAG", "TASK_OUTPUT"]},
    )
    backend = executor.backend
    result = executor.run(
        ["python", str(workspace / "tests" / "test_task.py")],
        cwd=workspace,
        stdin=subprocess.DEVNULL,
        env={
            "PATH": f"/host/bin:{workspace / '.venv/bin'}",
            "HOME": "/host/home",
            "OPENAI_API_KEY": "not-forwarded",
            "DUT": "Block",
            "OUT": "output",
            "UCAGENT_SKILL_CONTEXT": '{"role":"sub"}',
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "TASK_FLAG": "enabled",
            "PYTHONPATH": f"{source_root}:{workspace / 'src'}:/unmounted/path",
            "TASK_OUTPUT": str(workspace / "results"),
        },
        capture_output=True,
        text=True,
    )

    options = client.containers.options
    assert options["image"] == "test/ucagent:latest"
    assert options["command"][-2:] == ["python3", str(workspace / "tests" / "test_task.py")]
    assert options["working_dir"] == str(workspace)
    assert options["mounts"] == [
        {"Type": "bind", "Source": str(workspace), "Target": str(workspace), "ReadOnly": False},
        {"Type": "bind", "Source": str(source_root), "Target": str(source_root), "ReadOnly": True},
    ]
    assert options["environment"]["PATH"] == f"{workspace / '.venv/bin'}:/usr/local/bin:/usr/bin"
    assert options["environment"]["HOME"] == "/tmp/ucagent/home"
    assert options["environment"]["TASK_FLAG"] == "enabled"
    assert options["environment"]["DUT"] == "Block"
    assert options["environment"]["OUT"] == "output"
    assert options["environment"]["UCAGENT_SKILL_CONTEXT"] == '{"role":"sub"}'
    assert options["environment"]["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert options["environment"]["TASK_OUTPUT"] == str(workspace / "results")
    assert "OPENAI_API_KEY" not in options["environment"]
    assert options["environment"]["PYTHONPATH"] == f"{source_root}:{workspace / 'src'}"
    assert options["network_mode"] == "bridge"
    assert options["read_only"] is True
    assert options["cap_drop"] == ["ALL"]
    assert options["security_opt"] == ["no-new-privileges:true"]
    assert container.removed is True
    assert result.returncode == 0
    assert result.stdout == "sandbox stdout\n"
    assert result.stderr == "sandbox stderr\n"
    assert backend.workspace == workspace


def test_workspace_tools_keep_standard_container_commands_on_path(tmp_path):
    """Workspace tool directories do not hide the image's standard executables."""
    container = FakeContainer()
    executor, client, workspace, _ = docker_executor(
        tmp_path, container, extra_settings={"container_path": ""}
    )
    executor.run(
        ["python3", "-m", "pytest", "-q"],
        cwd=workspace,
        env={"PATH": str(workspace / ".ucagent" / "tools" / "bin")},
        capture_output=True,
        text=True,
    )

    assert client.containers.options["environment"]["PATH"] == os.pathsep.join(
        [str(workspace / ".ucagent" / "tools" / "bin"), DockerProcessBackend.DEFAULT_CONTAINER_PATH]
    )


def test_docker_backend_preserves_nonzero_exit_and_collects_logs(tmp_path):
    """A completed verification command keeps its exit code and both log streams."""
    container = FakeContainer(exit_code=7)
    executor, _, _, _ = docker_executor(tmp_path, container)

    result = executor.run(["pytest", "-q"], capture_output=True, text=True)

    assert result.returncode == 7
    assert result.stdout == "sandbox stdout\n"
    assert result.stderr == "sandbox stderr\n"
    assert container.removed is True


def test_docker_timeout_kills_and_cleans_container(tmp_path):
    """Timeouts preserve collected output while killing and removing the container."""
    container = FakeContainer(auto_exit=False)
    executor, _, _, _ = docker_executor(tmp_path, container)

    with pytest.raises(subprocess.TimeoutExpired) as raised:
        executor.run(["pytest", "-q"], timeout=0.01, capture_output=True, text=True)

    assert container.killed is True
    assert container.removed is True
    assert raised.value.output == "sandbox stdout\n"
    assert raised.value.stderr == "sandbox stderr\n"


def test_docker_cancellation_terminates_and_cleans_container(tmp_path):
    """A caller can cancel a long-running command through the Popen-compatible API."""
    container = FakeContainer(auto_exit=False)
    executor, _, workspace, _ = docker_executor(tmp_path, container)
    process = executor.popen(
        ["pytest", "-q"], cwd=workspace, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )

    process.terminate()
    assert process.wait(timeout=1) == 143
    assert process.communicate() == (b"sandbox stdout\n", b"sandbox stderr\n")
    assert container.stopped is True
    assert container.removed is True


def test_docker_start_failure_cleans_up_without_host_fallback(tmp_path):
    """A Docker startup failure is surfaced and never executes the command locally."""
    container = FakeContainer(start_error=RuntimeError("image unavailable"))
    executor, _, workspace, _ = docker_executor(tmp_path, container)
    marker = workspace / "host-execution-marker"

    with pytest.raises(RuntimeError, match="Could not start Docker sandbox"):
        executor.run(
            [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"],
            cwd=workspace,
        )

    assert not marker.exists()
    assert container.removed is True


def test_docker_container_create_failure_does_not_run_command_locally(tmp_path):
    """A container creation failure is reported without falling back to the host."""
    container = FakeContainer()
    executor, _, workspace, _ = docker_executor(
        tmp_path, container, create_error=RuntimeError("daemon unavailable")
    )
    marker = workspace / "host-execution-marker"

    with pytest.raises(RuntimeError, match="Could not start Docker sandbox"):
        executor.run(
            [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"],
            cwd=workspace,
        )

    assert not marker.exists()


def test_unavailable_docker_daemon_does_not_run_command_locally(tmp_path, monkeypatch):
    """A missing Docker daemon is reported without falling back to the host."""
    executor, _, workspace, _ = docker_executor(tmp_path, FakeContainer())
    marker = workspace / "host-execution-marker"

    def unavailable():
        """Simulate a Docker SDK connection failure."""
        raise RuntimeError("Docker daemon unavailable")

    monkeypatch.setattr(executor.backend, "_docker_client", unavailable)
    with pytest.raises(RuntimeError, match="Could not start Docker sandbox"):
        executor.run(
            [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"],
            cwd=workspace,
        )

    assert not marker.exists()


def test_docker_rejects_working_directory_outside_workspace(tmp_path):
    """Enabled execution cannot use an unmounted host working directory."""
    container = FakeContainer()
    executor, _, _, _ = docker_executor(tmp_path, container)

    with pytest.raises(ValueError, match="inside the task workspace"):
        executor.run(["true"], cwd=tmp_path)

    assert not container.started
