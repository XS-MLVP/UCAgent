"""Management admission, listener lifecycle and the operator command boundary."""
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

from ucagent.interfaces.cli.arguments import get_args
from ucagent.launcher.management import management_request, run_management
from ucagent.runtime.control.commands import CommandSession
from ucagent.runtime.control.controller import ControlError
from ucagent.runtime.management.console import ManagementConsole
from ucagent.version import banner


@pytest.mark.parametrize("flag", ["--loop", "--start=inputs", "--name=demo", "--connect-master=localhost",
                                  "--multi", "--app=toffee-ut:ut", "--prepare={}"])
def test_management_rejects_task_options_before_io(tmp_path, flag):
    root = tmp_path / "new"
    with pytest.raises(SystemExit):
        get_args(["master", str(root), flag])
    assert not root.exists()


def test_management_root_and_separator(tmp_path):
    """A single positional root is allowed, while task argument data stays opaque."""
    with pytest.raises(SystemExit):
        get_args(["master", str(tmp_path), str(tmp_path / "other")])
    assert get_args(["run", "DUT", "--root=--example"]).workspace == "--example"
    assert get_args(["run", "DUT", "--override", "note=--example"]).dut == "DUT"


@pytest.mark.parametrize("host, socket_path", [("127.0.0.1", None), ("0.0.0.0", "/tmp/master.sock")])
def test_master_has_no_task_or_model_lifecycle(tmp_path, capsys, host, socket_path):
    """Show the public listener and workspace once without starting an Agent or leaking credentials."""
    key, password = tmp_path / "key", tmp_path / "password"
    key.write_text("demo-key")
    password.write_text("demo-password")
    request = management_request(get_args(["master", str(tmp_path), "--listen", f"{host}:0",
        "--key-file", str(key), "--password-file", str(password), "--default-backend", "codex"]))
    assert request.settings["management"]["task_defaults"]["common"]["agent"]["backend"]["key_name"] == "codex"
    assert "demo-password" not in repr(request)
    client = Mock()
    client.task_page.return_value = {"tasks": [], "has_more": False, "watermark": 0}
    client.changes.return_value = {"changes": [], "has_more": False}
    client.local.return_value = {"host": host, "port": 9900, "sock": socket_path, "lease": "test",
                                 "running": True, "ready": True}

    def check_console(console):
        """A second read at the prompt must not replay the already displayed startup text."""
        assert console.frontend.drain_output() == ""
        console.execute_line("quit")

    with patch("ucagent.launcher.management.ensure_master", return_value=client), \
         patch("ucagent.core.agent.execution.VerifyAgent", side_effect=AssertionError("unexpected task")), \
         patch("ucagent.core.agent.session.get_backend", side_effect=AssertionError("unexpected model")), \
         patch("sys.stdin.isatty", return_value=True), \
         patch("ucagent.interfaces.terminal.console.Console.run", autospec=True,
               side_effect=check_console):
        assert run_management(request) == 0
    captured = capsys.readouterr()
    assert "No verification tasks are running." in captured.err
    output = captured.out
    assert output.count(banner) == 1
    assert f"Workspace: {tmp_path}" in output
    assert output.count("master ready at http://127.0.0.1:9900") == 1
    if socket_path:
        assert f"unix://{socket_path}" in output and f"listening on {host}:9900" in output
    assert "started at" in output and "help" in output
    assert "demo-password" not in output and "demo-key" not in output
    start, *polls, stop = client.local.call_args_list
    assert all(poll.args == ("web-status", {"lease": "test"}) for poll in polls)
    assert start.args[0] == "web-open" and start.args[1]["password"] == "demo-password"
    assert stop.args == ("web-close", {"lease": "test"})
    assert set(tmp_path.iterdir()) == {key, password}


def test_management_terminal_confirms_delete_against_the_displayed_execution(tmp_path):
    """Two-step confirmation binds deletion to the execution that the operator reviewed."""
    client = Mock()
    client.task.return_value = {"client_id": "first", "workspace_dir": str(tmp_path / "task-2@Example")}
    client.control_task.return_value = {"status": "ok"}
    host = ManagementConsole(tmp_path, None, client, listeners={}, web_factory=None, terminal_factory=None)
    session = CommandSession(tmp_path)
    try:
        prompt = host.registry.execute("delete_task task-2", session)
        assert "delete_task task-2 first" in prompt.data and "task-2@Example" in prompt.data
        client.control_task.assert_not_called()
        client.task.return_value["client_id"] = "second"
        host.registry.execute("delete_task task-2 first", session)
        client.control_task.assert_called_once_with("delete", "task-2", expected_client_id="first")
        for action in ("pause", "continue", "cancel"):
            host.registry.execute(action + "_task task-2", session)
            client.control_task.assert_called_with(action, "task-2", expected_client_id="second")
    finally:
        host.close()


def test_cli_delete_needs_explicit_confirmation_and_exact_selector(tmp_path, monkeypatch, capsys):
    """A noninteractive command cannot delete by accident or match another task directory."""
    from ucagent.launcher.entry import run

    client = Mock()
    client.task.return_value = {"client_id": "shown", "workspace_dir": str(tmp_path / "task-2@Foo@a@b")}
    client.control_task.return_value = {"status": "ok", "deleted": "task-2"}
    monkeypatch.setattr("ucagent.launcher.management.ensure_master", lambda root: client)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert run(["delete", "--root", str(tmp_path), "task-2"]) == 1
    assert run(["delete", "--root", str(tmp_path), "task-2@Bar@a@b", "--yes"]) == 1
    client.control_task.assert_not_called()
    assert run(["delete", "--root", str(tmp_path), "task-2@Foo@a@b", "--yes"]) == 0
    client.control_task.assert_called_once_with("delete", "task-2", expected_client_id="shown")
    assert "Traceback" not in capsys.readouterr().err


def test_console_without_web_can_query_and_stop_tasks(tmp_path):
    client = Mock()
    client.task_page.return_value = {"tasks": []}
    client.local.return_value = {"stopping": True}
    host = ManagementConsole(tmp_path, None, client, listeners={}, web_factory=None, terminal_factory=None)
    session = CommandSession(tmp_path)
    try:
        assert host.registry.execute("master_api_list --tasks", session).data == {"tasks": []}
        assert host.registry.execute("stop_tasks task-2", session).data["stopping"]
        client.local.assert_called_once_with("stop-tasks", {"task_id": "task-2"})
        with pytest.raises(ControlError):
            host.registry.execute("nr", session)
        assert not host.stopping.is_set()
    finally:
        host.close()


@pytest.mark.parametrize("section,field,invalid", [
    ("services.master", "unknown_limit", 1),
    ("services.master.sync_workspace", "unknown_flag", True),
    ("deployment", "unknown_action", True),
    ("deployment", "launch_mode", ["process", "mistyped"]),
    ("deployment", "launch_mode", []),
    ("deployment", "launch_mode", False),
    ("single.execution", "loop", "false"),
    ("single.direct", "interaction_mode", "mistyped"),
    ("services.master", "port", 65536),
    ("services.master", "display_snapshot_interval", 0),
    ("services.master", "display_snapshot_interval", False),
    ("services.master", "display_snapshot_interval", "30"),
    ("services.master.sync_workspace", "on_exit", "false"),
    ("deployment", "default_env", [{"ONE": 1, "TWO": 2}]),
    ("deployment", "default_env", [{"": "value"}]),
    ("deployment", "default_env", [{"KEY": None}]),
    ("deployment", "default_env", ["NOT=VALID"]),
    ("deployment", "default_env", [{"KEY": "bad\0value"}]),
    ("management", "file_browser_roots", [{"name": "missing directory"}]),
    ("deployment.cluster", "master_ip", [{"mistyped": "runner"}]),
    ("deployment.cluster", "unknown_option", "value"),
    ("multi", "unexpected_scope", {}),
    ("runtime_options", "unexpected_flag", True),
    ("management", "max_task_count", 0),
])
def test_invalid_management_config_fails_before_storage(tmp_path, section, field, invalid):
    """An invalid setting must fail at every entry before the writer creates a root."""
    import yaml
    from ucagent.core.agent.settings import validate_scopes
    from ucagent.runtime.management import MasterManagement
    from ucagent.util.config import get_config

    values = {field: invalid}
    for name in reversed(section.split(".")):
        values = {name: values}
    path = tmp_path / "settings.yaml"
    path.write_text(yaml.safe_dump(values))
    root = tmp_path / "new"
    cfg = get_config(str(path), workspace=str(root), discovery=True)
    with pytest.raises(ValueError, match=field):
        management_request(get_args(["master", str(root), "--config", str(path)]))
    with pytest.raises(ValueError, match=field):
        validate_scopes(cfg)
    with pytest.raises(ValueError, match=field):
        MasterManagement(root, cfg)
    assert not root.exists()


def test_management_overrides_and_executor_order(tmp_path):
    """Scalar and list selections have the same ordering in Launch and in admission."""
    from fastapi.testclient import TestClient
    from ucagent.interfaces.server.api_master import MasterApiServer

    root = tmp_path / "managed"
    for key in ("services.master.unexpected_flag", "deployment.unknown_option", "multi.unknown"):
        with pytest.raises(ValueError, match=key.split(".")[-1]):
            management_request(get_args(["master", str(root), "--override", key + "=1"]))
    assert not root.exists()
    for value, expected in [('["docker","process"]', ["docker", "process"]), ("process", ["process"])]:
        request = management_request(get_args(["master", str(root), "--override",
            "deployment.launch_mode=" + value, "--override", "management.max_task_count=1"]))
        server = MasterApiServer(workspace=str(root), cfg=request.cfg)
        try:
            with TestClient(server._app) as client, \
                 patch.object(server, "_docker_available", return_value=(False, "offline")), \
                 patch.object(server, "_k8s_available", return_value=(False, "offline")):
                config = client.get("/api/launch/config").raise_for_status().json()
                assert config["default_args"]["launch_mode"] == server._enabled_launch_modes() == expected
                assert config["default_launch_mode"] == "process"
                assert client.get("/api/tasks").json()["max_task_count"] == 1
        finally:
            server.stop()


def test_launch_executor_preference_and_unavailable_modes(tmp_path):
    """Unconfigured process execution cannot be re-enabled by an unavailable cluster."""
    from fastapi.testclient import TestClient
    from ucagent.interfaces.server.api_master import MasterApiServer
    from ucagent.util.config import Config

    cfg = Config({'deployment': {'launch_mode': ['docker', 'k8s']}})
    server = MasterApiServer(workspace=str(tmp_path), cfg=cfg)
    try:
        with TestClient(server._app) as client, \
             patch.object(server, "_docker_available", return_value=(False, "offline")), \
             patch.object(server, "_k8s_available", return_value=(False, "offline")) as k8s:
            data = client.get("/api/launch/config").raise_for_status().json()
            assert data["default_launch_mode"] == "docker"
            assert not any(item["enabled"] for item in data["launch_modes"])
            with pytest.raises(ValueError, match="not available"):
                server._normalized_launch_request({})
            with pytest.raises(ValueError, match="not enabled"):
                server._normalized_launch_request({"launch_mode": "process"})
            k8s.return_value = (True, "ready")
            assert server._normalized_launch_request({})["launch_mode"] == "k8s"
            assert client.get("/api/launch/config").json()["default_launch_mode"] == "k8s"
            for value in (None, "", [], ["k8s"], True, "unknown"):
                with pytest.raises(ValueError, match="launch_mode"):
                    server._normalized_launch_request({"launch_mode": value})
    finally:
        server.stop()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux process lifetime")
def test_listener_identity_ignores_wall_clock_and_detects_reuse(monkeypatch):
    """An owner survives clock changes but never PID reuse or a zombie."""
    from ucagent.launcher.master import process_identity
    import time

    values = [b"S", *([b"0"] * 18), b"136"]
    monkeypatch.setattr(Path, "read_bytes", lambda path: b"41 (x ) y) " + b" ".join(values))
    monkeypatch.setattr(Path, "read_text", lambda path: "boot-1")
    owner = process_identity(41)
    monkeypatch.setattr(time, "time", lambda: 100000.0)
    assert process_identity(41) == owner == {"pid": 41, "boot": "boot-1", "start_ticks": 136}
    values[19] = b"137"
    assert process_identity(41) != owner
    values[0] = b"Z"
    assert process_identity(41) is None
