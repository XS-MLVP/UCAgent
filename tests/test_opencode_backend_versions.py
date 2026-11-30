"""Verify OpenCode V1/V2 selection without starting a real client."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from jinja2 import Template

from ucagent.core.backends.opencode import OpenCodeSessionCommandBackend
from ucagent.util.config import load_yaml_with_env_vars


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


class ConfigStub:
    """Supply the backend's optional configuration lookups without a real Config."""

    def get_value(self, name, default=None):
        """Return the declared default for every unrelated setting."""
        return default


def make_backend(tmp_path, version):
    """Construct the backend without starting a real client process."""
    return OpenCodeSessionCommandBackend(
        SimpleNamespace(workspace=str(tmp_path)), ConfigStub(), version=version,
        executable="opencode", v1=V1, v2=V2,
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

    monkeypatch.setattr("ucagent.core.backends.opencode.subprocess.run", fake_run)
    backend = make_backend(tmp_path, "auto")
    backend._select_variant()
    assert calls == [["opencode", "--version"]]
    assert backend.new_args[0] == ("run" if expected == 1 else "--standalone")


def test_opencode_version_probe_failure_is_actionable(tmp_path, monkeypatch):
    """An unknown executable version must not silently choose a contract."""
    monkeypatch.setattr("ucagent.core.backends.opencode.subprocess.run",
                        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr=""))
    backend = make_backend(tmp_path, "auto")
    with pytest.raises(RuntimeError, match="Unable to determine OpenCode version"):
        backend._select_variant()


def test_v1_template_uses_legacy_mcp_and_agent_schema():
    """The V1 asset must keep the map-based config consumed by older clients."""
    path = Path(__file__).parents[1] / "ucagent/core/backends/assets/cli_opencode_config_v1.json.j2"
    config = json.loads(Template(path.read_text(encoding="utf-8")).render(
        inherited={"mcp": {"other_agent": {"enabled": True}}}, server_name="ucagent_test",
        mcp_url="http://127.0.0.1:1/mcp", tool_timeout=10, managed=True,
    ))
    assert config["mcp"]["other_agent"] == {"enabled": False}
    assert config["mcp"]["ucagent_test"]["enabled"] is True
    assert config["agent"]["ucagent_test"]["permission"] == {
        "*": "deny", "ucagent_test_*": "allow"}


def test_v1_prepare_renders_legacy_config_with_fixture_client(tmp_path):
    """The real prepare path must render V1 config and validate the successful probe."""
    helper = Path(__file__).parent / "helpers/session_cli.py"
    launcher = tmp_path / "fixture-cli"
    launcher.write_text(
        f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(helper)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    launcher.chmod(0o700)
    options = load_yaml_with_env_vars(Path(__file__).parents[1] / "ucagent/setting.yaml")["backend"]["opencode"]["args"]
    backend = OpenCodeSessionCommandBackend(
        SimpleNamespace(workspace=str(tmp_path), test_tools=(), is_break=lambda: False),
        ConfigStub(), **{**options, "version": 1, "executable": str(launcher)},
    )
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:1/mcp", "token": "fixture-token"}
    try:
        backend.prepare()
        name = "ucagent_" + backend.session_key
        config = json.loads((backend.directory / "mcp.json").read_text(encoding="utf-8"))
        assert config["mcp"]["other_agent"] == {"enabled": False}
        assert config["mcp"][name]["enabled"] is True
        assert config["agent"][name]["permission"] == {
            "bash": "deny", "external_directory": "deny"}
        assert backend.build_argv()[1:3] == ["--pure", "run"]
        assert "servers" not in config["mcp"]
    finally:
        backend.exit()
