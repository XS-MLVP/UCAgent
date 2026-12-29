"""Verify Master defaults reach child CLI service and file-tool policy independently."""

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.interfaces.server.api_master import MasterApiServer
from ucagent.interfaces.server.api_master.common import _merge_launch_default_args
from ucagent.util.config import Config, load_yaml_with_env_vars


@pytest.mark.parametrize("backend", ["codex", "opencode", "langchain"])
@pytest.mark.parametrize("disabled", [None, False, True])
def test_master_defaults_and_explicit_choices_reach_child_cli(tmp_path, backend, disabled):
    """The real defaults, merge and command builder must enable MCP without losing False."""
    settings = load_yaml_with_env_vars(str(Path(__file__).parents[1] / "ucagent/setting.yaml"))
    from ucagent.core.configuration.resolver import web_options
    defaults = web_options(Config(settings))
    assert defaults["mcp_server"] is True
    assert defaults["mcp_server_no_file_tools"] is False
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config(settings).freeze())
    response = TestClient(server._app).get("/api/launch/config")
    assert response.status_code == 200
    assert response.json()["default_args"]["mcp_server"] is True
    request = {"backend": backend, "use_zip_workspace": False, "launch_mode": "process",
               "workspace_base": str(tmp_path)}
    if disabled is not None:
        request["mcp_server_no_file_tools"] = disabled
    merged = _merge_launch_default_args(request, defaults)
    command, _ = server._build_ucagent_command(
        merged, {"workspace_dir": str(tmp_path), "dut_name": "Adder"},
        {"host": "127.0.0.1", "port": 8818, "password": ""},
    )
    assert command.count("--mcp") == 1
    assert command[command.index("--mcp") + 1] == ("restricted" if disabled else "full")
    with patch("sys.argv", ["ucagent", *command[2:]]):
        options = parse_launch_options(get_args())
    assert "mcp" in options["services"]
    assert options["mcp_no_file_tools"] is bool(disabled)


def test_explicit_false_overrides_a_disabled_file_tools_default():
    """Server default merging must respect the user's opt-in to full MCP tools."""
    merged = _merge_launch_default_args(
        {"mcp_server_no_file_tools": False},
        {"mcp_server": True, "mcp_server_no_file_tools": True},
    )
    assert merged == {"mcp_server": True, "mcp_server_no_file_tools": False}


@pytest.mark.parametrize("default", ["restricted", "full", "off"])
@pytest.mark.parametrize("requested", [None, False, True])
def test_web_service_selection_is_atomic(tmp_path, default, requested):
    """A disabled listener stays off during repeated normalization, including Global launch."""
    settings = {"management": {"web": {"services": {"mcp": {
        "mode": default, "host": "127.0.0.2", "port": 5001}}}}}
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config(settings).freeze())
    for owner in ({}, {"owner_session_id": "session"}):
        request = {} if requested is None else {"mcp_server": requested}
        req = server._normalized_launch_request({**owner, **request})
        req = server._normalized_launch_request(req)
        command, _ = server._build_ucagent_command(
            req, {"workspace_dir": str(tmp_path), "dut_name": "Adder"},
            {"host": "127.0.0.1", "port": 8818, "password": ""})
        expected = default if requested is None else (
            ("restricted" if default == "restricted" else "full") if requested else "off")
        assert command[command.index("--mcp") + 1] == expected
        assert command[command.index("--mcp-host") + 1] == "127.0.0.2"
        assert command[command.index("--mcp-port") + 1] == "5001"


def test_web_log_preferences_are_task_local_and_respect_explicit_off():
    from ucagent.core.configuration.resolver import web_options
    logging = {"enabled": True, "file": "local.log", "message_file": "messages.log"}
    defaults = web_options(Config({"management": {"web": {"logging": logging}}}))
    assert defaults["log_file"] == "log/local.log"
    assert defaults["msg_file"] == "log/messages.log"
    off = _merge_launch_default_args({"log": False}, defaults)
    assert off["log"] is False and not off.get("log_file") and not off.get("msg_file")
    for name in ("../shared.log", "/tmp/shared.log", "messages.log"):
        with pytest.raises(ValueError):
            web_options(Config({"management": {"web": {"logging": {**logging, "file": name}}}}))


def test_supplemental_logging_resolves_before_defaults(tmp_path):
    cfg = Config({"management": {"web": {"logging": {"enabled": True, "file": "trace.log"}}},
                  "deployment": {"use_zip_workspace": True}})
    server = MasterApiServer(workspace=str(tmp_path), cfg=cfg.freeze())
    off = server._normalized_launch_request({"extra_args": ["--no-log", "--seed", "8"]})
    assert off["log"] is False and not off.get("log_file") and off["extra_args"] == ["--seed", "8"]
    custom = server._normalized_launch_request({"extra_args": ["--log-file=custom.log", "--msg-file", "chat.log"]})
    assert custom["log_file"] == "custom.log" and custom["msg_file"] == "chat.log"
    assert custom["extra_args"] == []
    with pytest.raises(ValueError, match="Conflicting"):
        server._normalized_launch_request({"log": False, "extra_args": ["--log"]})
    assert not server._task_uses_zip_workspace({})
    assert server._task_uses_zip_workspace({"cli_args_structured": {"use_zip_workspace": True}})


def test_web_console_mode_requires_listener():
    from ucagent.core.configuration.resolver import web_options
    web = {"ui": {"mode": "web"}, "services": {"web_console": {"host": "127.0.0.2", "port": 4321}}}
    assert web_options(Config({"management": {"web": web}}))["web_console"] == "127.0.0.2:4321"
    web["services"]["web_console"]["enabled"] = False
    with pytest.raises(ValueError, match="Web Console"):
        web_options(Config({"management": {"web": web}}))
