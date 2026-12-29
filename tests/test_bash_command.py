"""Compatibility checks for the Bash tool's local and injected execution paths."""

import sys
from unittest.mock import Mock

import pytest

from ucagent.core.process import ExecutionRequest, ExecutionResult, LocalExecutor, ProcessDispatcher
from ucagent.core.tools.bash import RunBashCommand
from ucagent.core.tools.uctool import to_mcp_tool


def test_local_executor_literal_arguments(tmp_path):
    """Only callers explicitly invoking a shell should get shell expansion."""
    argument = "$HOME; echo unexpected"
    request = ExecutionRequest(
        argv=(sys.executable, "-c", "import sys; print(sys.argv[1]); sys.exit(3)", argument),
        cwd=str(tmp_path),
    )
    assert LocalExecutor().run(request) == ExecutionResult(3, argument + "\n", "")


def test_process_profile_per_call():
    """A named call must not affect the executor selected for the next call."""
    default, simulation = Mock(), Mock()
    processes = ProcessDispatcher({"default": default, "simulation": simulation})
    request = ExecutionRequest(("simulate",))
    assert processes.resolve("simulation") is simulation
    assert processes.run(request, profile="simulation") is simulation.run.return_value
    assert processes.run(request) is default.run.return_value
    simulation.run.assert_called_once_with(request)
    default.run.assert_called_once_with(request)


def test_missing_process_profile():
    """An explicit mapping must never silently reroute an unmapped call."""
    backend = Mock()
    processes = ProcessDispatcher({"default": backend})
    with pytest.raises(ValueError, match="simulation"):
        processes.run(ExecutionRequest(("simulate",)), profile="simulation")
    with pytest.raises(ValueError, match="default"):
        ProcessDispatcher({}).resolve()
    backend.run.assert_not_called()


def test_bash_workspace_and_environment(tmp_path, monkeypatch):
    """Run Bash in a spaced path without leaking environment overrides."""
    workspace = tmp_path / "test bench"
    workspace.mkdir()
    monkeypatch.setenv("UCA_TEST_VALUE", "parent")
    tool = RunBashCommand(str(workspace))
    result = tool.invoke({
        "command": '[[ -n "$BASH_VERSION" ]] && printf "%s" "$UCA_TEST_VALUE" | tee "result file"',
        "env_vars": {"UCA_TEST_VALUE": "a b"},
        "timeout": None,
    })
    assert result == "[RETURN]\nCommand executed successfully.\nSTDOUT:\na b"
    assert (workspace / "result file").read_text() == "a b"
    assert tool.invoke({"command": 'printf "%s" "$UCA_TEST_VALUE"'}) == (
        "[RETURN]\nCommand executed successfully.\nSTDOUT:\nparent"
    )


@pytest.mark.parametrize("command, expected", [
    ("true", "[RETURN]\nCommand executed successfully."),
    ("printf out; printf err >&2; exit 7",
     "[ERROR] Command failed with return code 7.\nSTDOUT:\nout\nSTDERR:\nerr"),
    ("printf warning >&2", "[RETURN]\nCommand executed successfully.\nSTDERR:\nwarning"),
])
def test_bash_output(tmp_path, command, expected):
    """Preserve response text and separate streams regardless of exit status."""
    assert RunBashCommand(str(tmp_path)).invoke({"command": command}) == expected


def test_bash_zero_timeout(tmp_path):
    """Keep zero as an immediate timeout."""
    tool = RunBashCommand(str(tmp_path))
    assert tool.invoke({"command": "exec sleep 2", "timeout": 0}) == (
        "[ERROR] Command timed out after 0 seconds."
    )


def test_bash_mcp_schema(tmp_path):
    """Keep backend selection outside the model's arguments."""
    schema = to_mcp_tool(RunBashCommand(str(tmp_path))).parameters
    assert set(schema["properties"]) == {"command", "timeout", "env_vars"}
    assert schema["required"] == ["command"]
    assert schema["properties"]["timeout"]["default"] == 60


def test_bash_injected_executor(tmp_path, monkeypatch):
    """Pass one Bash invocation and only explicit overrides to the backend."""
    monkeypatch.setenv("UCA_TEST_HOST_ONLY", "private")
    backend = Mock()
    backend.run.return_value = ExecutionResult(returncode=0, stdout="simulated", stderr="")
    tool = RunBashCommand(str(tmp_path), processes=ProcessDispatcher({"default": backend}))
    command = 'printf "%s" "$VALUE" | cat'
    result = tool.invoke({"command": command, "env_vars": {"VALUE": "two words"}})
    assert result == "[RETURN]\nCommand executed successfully.\nSTDOUT:\nsimulated"
    backend.run.assert_called_once()
    request = backend.run.call_args.args[0]
    assert request.argv == ("/bin/bash", "-c", command)
    assert request.cwd == str(tmp_path)
    assert request.timeout_s == 60
    assert request.env_overrides == {"VALUE": "two words"}


def test_bash_rejects_before_dispatch(tmp_path):
    """Prohibited commands and missing workspaces must not reach the backend."""
    backend = Mock()
    processes = ProcessDispatcher({"default": backend})
    tool = RunBashCommand(str(tmp_path), processes=processes)
    assert tool.invoke({"command": "sudo true"}).startswith("[ERROR] Command contains prohibited")
    missing = tmp_path / "missing"
    tool = RunBashCommand(str(missing), processes=processes)
    assert tool.invoke({"command": "true"}) == f"[ERROR] Working directory '{missing}' does not exist."
    backend.run.assert_not_called()


def test_bash_backend_failure(tmp_path):
    """Report the backend error without retrying the command locally."""
    backend = Mock()
    backend.run.side_effect = OSError("backend unavailable")
    tool = RunBashCommand(str(tmp_path), processes=ProcessDispatcher({"default": backend}))
    assert tool.invoke({"command": "touch marker"}) == "[ERROR] Execution failed: backend unavailable"
    backend.run.assert_called_once()
    assert not (tmp_path / "marker").exists()
