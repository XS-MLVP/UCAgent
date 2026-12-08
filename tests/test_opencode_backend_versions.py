"""Verify OpenCode V1/V2 selection without starting a real client."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
from ucagent.util.config import Config


V1 = {
    "argv": ["opencode", "--pure"],
    "new_args": ["run", "--format", "json"],
    "resume_args": ["run", "--format", "json", "--session", "{{ session_id }}"],
    "inspect": ["opencode", "--pure", "debug", "config"],
    "validate": {"argv": ["opencode", "--pure", "debug", "config"], "expect": "true"},
    "files": {"mcp.json": "v1"},
    "output": {"format": "jsonl", "events": [{"match": {"type": "error"}, "error": "error.data.message"}]},
}
V2 = {
    "argv": ["opencode", "run"],
    "new_args": ["--standalone", "--format", "json"],
    "resume_args": ["--standalone", "--format", "json", "--session", "{{ session_id }}"],
    "inspect": ["opencode", "debug", "config"],
    "files": {"mcp.json": "v2"},
    "output": {"format": "jsonl", "events": [{"match": {"type": "error"}, "error": "error.message"}]},
}


def make_backend(tmp_path, version):
    """Construct the backend without starting a real client process."""
    return UCAgentCmdLineBackend(
        SimpleNamespace(workspace=str(tmp_path)), Config({}), version=version,
        executable="opencode", **V1, versions={"1": {}, "2": {**V2, "validate": None}},
    )


@pytest.mark.parametrize("version,expected", [(1, ["opencode", "--pure", "run", "--format", "json"]),
                                              (2, ["opencode", "run", "--standalone", "--format", "json"])])
def test_explicit_opencode_version_selects_cli_contract(tmp_path, version, expected):
    """An explicit version override must select the matching argv and template."""
    backend = make_backend(tmp_path, version)
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:1/mcp", "token": ""}
    try:
        assert backend.build_argv() == expected
        assert backend.files == {"mcp.json": f"v{version}"}
        assert backend.output["events"][0]["error"] == ("error.data.message" if version == 1 else "error.message")
    finally:
        backend.exit()


@pytest.mark.parametrize("release,expected", [("opencode v1.18.26", 1), ("opencode v2.4.2", 2)])
def test_opencode_version_is_detected_from_release(tmp_path, monkeypatch, release, expected):
    """Auto mode must parse the installed release and select its major contract."""
    calls = []

    def fake_run(argv, **kwargs):
        """Return one deterministic version response."""
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout=release + "\n", stderr="")

    monkeypatch.setattr("ucagent.core.backends.cmdline.subprocess.run", fake_run)
    backend = make_backend(tmp_path, "auto")
    backend._select_cli_version()
    assert calls == [["opencode", "--version"]]
    assert backend.new_args[0] == ("run" if expected == 1 else "--standalone")


def test_opencode_version_probe_failure_is_actionable(tmp_path, monkeypatch):
    """An unknown executable version must not silently choose a contract."""
    monkeypatch.setattr("ucagent.core.backends.cmdline.subprocess.run",
                        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr=""))
    backend = make_backend(tmp_path, "auto")
    with pytest.raises(RuntimeError, match="Unable to determine opencode version; run --version or set its backend version"):
        backend._select_cli_version()


def test_v1_template_uses_legacy_mcp_and_agent_schema():
    """The V1 asset must keep the map-based config consumed by older clients."""
    backend = UCAgentCmdLineBackend(None, Config({}), client_config="config_opencode.yaml", version=1)
    config = json.loads(backend.templates.from_string(backend.files["mcp.json"]).render(
        inherited={"mcp": {"other_agent": {"enabled": True}}}, server_name="ucagent_test",
        mcp_url="http://127.0.0.1:1/mcp", tool_timeout=10, managed=True, mcp_only=False,
        workspace="/workspace", mcp_token="test-token", vars=backend.template_vars,
    ))
    assert config["mcp"]["other_agent"] == {"enabled": False}
    assert config["mcp"]["ucagent_test"]["enabled"] is True
    assert config["agent"]["ucagent_test"]["permission"] == {
        "*": "deny", "ucagent_test_*": "allow"}


@pytest.mark.parametrize("major", [1, 2])
def test_prepare_renders_detected_config_with_fixture_client(tmp_path, monkeypatch, major):
    """Auto-detection selects the matching launch flags, MCP config and model configuration."""
    monkeypatch.setenv("UCAGENT_TEST_OPENCODE_VERSION", f"{major}.0.1")
    helper = Path(__file__).parent / "helpers/session_cli.py"
    launcher = tmp_path / "fixture-cli"
    launcher.write_text(
        f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(helper)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    launcher.chmod(0o700)
    backend = UCAgentCmdLineBackend(
        SimpleNamespace(workspace=str(tmp_path), test_tools=(), is_break=lambda: False),
        Config({"openai": {"model_name": "fixture-model", "openai_api_base": "https://example.invalid/v1",
                           "openai_api_key": "fixture-secret"}}),
        client_config="config_opencode.yaml", executable=str(launcher),
    )
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:1/mcp", "token": "fixture-token"}
    try:
        env = backend.prepare()
        name = "ucagent_" + backend.session_key[:12]
        raw = Path(env["OPENCODE_CONFIG"]).read_text(encoding="utf-8")
        config = json.loads(raw)
        argv = backend.build_argv()
        assert config["model"] == "ucagent/fixture-model"
        assert "fixture-secret" not in raw and env["OPENAI_API_KEY"] == "fixture-secret"
        assert "--thinking" in argv
        if major == 1:
            assert argv[1:3] == ["--pure", "run"]
            assert config["mcp"]["other_agent"] == {"enabled": False}
            assert config["mcp"][name]["enabled"] is True
            assert config["agent"][name]["permission"]["edit"][".ucagent/**"] == "deny"
            assert "servers" not in config["mcp"]
        else:
            assert argv[1:3] == ["run", "--standalone"]
            servers = config["mcp"]["servers"]
            assert servers["other_agent"] == {"disabled": True}
            assert servers[name]["url"] == backend.endpoint["url"]
            assert config["providers"]["ucagent"]["settings"] == {
                "baseURL": "https://example.invalid/v1", "apiKey": "{env:OPENAI_API_KEY}",
            }
    finally:
        backend.exit()
