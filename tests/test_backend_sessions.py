"""Focused backend contract, inheritance and session lifecycle regressions."""

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from ucagent.core.backends.base import AgentBackendBase
from test_multi_agent import make_agent


@pytest.mark.parametrize('backend', ['langchain', 'claude', 'codex', 'copilot', 'kilo', 'opencode', 'qwen'])
def test_sub_inherits_selected_backend_without_initializing_models(tmp_path, backend):
    """One resolved backend key controls both profiles before model or CLI startup."""
    agent = make_agent(tmp_path, config_overrides={'common.agent.backend.key_name': backend})
    try:
        assert agent.multi_agent.settings.profiles['default'].backend == backend
        assert not agent.multi_agent.records
    finally:
        agent._startup_cleanup.close()


def test_super_and_sub_can_use_different_backends(tmp_path):
    """Role configuration can select either an internal model or an external CLI."""
    from ucagent.core.backends import get_backend_class
    from ucagent.core.multi_agent.super_agent.contracts import profile_backend_config

    agent = make_agent(tmp_path, config_overrides={"common.agent.backend.key_name": "codex"}, profiles={'default': {'agent': {'backend': {'key_name': 'langchain'}}, 'system': 'Work'}, 'reviewer': {'agent': {'backend': {'key_name': 'claude'}}, 'system': 'Review'}, 'inherited': {'system': 'Follow Super configuration'}})
    try:
        profiles = agent.multi_agent.settings.profiles
        assert agent.backend is None
        assert agent.require_backend().executable == "codex"
        assert get_backend_class(profile_backend_config(agent.cfg, profiles["default"])).capabilities.model_rounds
        assert profile_backend_config(agent.cfg, profiles["reviewer"]).agent.backend.key_name == "claude"
        assert profiles["inherited"].backend == "codex"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("mode,role,subs,expected", [
    ("multi", "global", 1, "global"),
    ("multi", None, 1, "super"),
    ("multi", "super", 2, "super"),
    ("single", None, 1, "single"),
])
def test_agent_construction_selects_layer_model(tmp_path, monkeypatch, mode, role, subs, expected):
    """Global and both Super entry points resolve the model used by their backend."""
    for layer in ("single", "global", "super", "sub"):
        monkeypatch.setenv(f"{layer.upper()}_MODEL_NAME", f"{layer}-model")
        monkeypatch.setenv(f"{layer.upper()}_API_BASE", f"https://{layer}.example.invalid/v1")
        monkeypatch.setenv(f"{layer.upper()}_API_KEY", f"{layer}-fixture-key")
    monkeypatch.setenv("OPENAI_MODEL", "common-model")
    agent = make_agent(tmp_path, config_overrides={"common.agent.backend.key_name": "opencode",
        "runtime_options.agent_mode": mode, "agent_run.agent_role": role, "multi.super.delegation.max_parallel_subs": subs})
    try:
        assert agent.backend is None
        assert agent.require_backend().model_name() == f"{expected}-model"
        assert agent.backend.config.agent.openai.openai_api_base == f"https://{expected}.example.invalid/v1"
        assert agent.cfg.common.agent.openai.model_name == "common-model"
        assert "fixture-key" not in Path(agent.runtime_config_path).read_text()
    finally:
        agent._startup_cleanup.close()


def test_sub_roles_resolve_connections_independently(tmp_path, monkeypatch):
    """Omitted fields inherit common settings and typed role fields outrank the Sub defaults."""
    from ucagent.core.multi_agent.super_agent.contracts import TaskSpec, profile_backend_config
    from ucagent.core.multi_agent.super_agent.service import TaskRecord
    from ucagent.core.multi_agent.super_agent.sub import SubSession

    monkeypatch.setenv("OPENAI_MODEL", "common-model")
    monkeypatch.setenv("OPENAI_API_BASE", "https://common.example.invalid/v1")
    monkeypatch.setenv("OPENAI_API_KEY", 'common-"@-fixture-key')
    monkeypatch.setenv("SUPER_API_BASE", "https://super.example.invalid/v1")
    monkeypatch.setenv("SUPER_API_KEY", "super-fixture-key")
    monkeypatch.setenv("SUB_MODEL_NAME", "sub-model")
    monkeypatch.setenv("SUB_API_BASE", "")
    monkeypatch.delenv("SUB_API_KEY", raising=False)
    agent = make_agent(tmp_path, config_overrides={"common.agent.backend.key_name": "opencode"}, profiles={'default': {'agent': {'backend': {'key_name': 'langchain'}}, 'system': 'Work'}, 'reviewer': {'agent': {'backend': {'key_name': 'codex'}, 'connection': {'model_name': 'review-model', 'api_key': 'review-fixture-key'}}, 'system': 'Review'}})
    service = agent.multi_agent
    lease = service.driver.acquire("stage")
    try:
        profiles = service.settings.profiles
        record = TaskRecord("p/t", TaskSpec(task_ref="t", instruction="work"), "p", lease, False, profiles["default"])
        sub = SubSession(service, record)
        reviewer = profile_backend_config(agent.cfg, profiles["reviewer"])
        assert sub.cfg.agent.openai.model_name == "sub-model"
        assert sub.cfg.agent.openai.openai_api_base == "https://super.example.invalid/v1"
        assert sub.cfg.agent.openai.openai_api_key == "super-fixture-key"
        assert reviewer.agent.backend.key_name == "codex"
        assert reviewer.agent.openai.model_name == "review-model"
        assert reviewer.agent.openai.openai_api_key == "review-fixture-key"
        assert agent.require_backend().config.agent.openai.openai_api_key == "super-fixture-key"
        assert agent.cfg.common.agent.openai.openai_api_key == 'common-"@-fixture-key'
    finally:
        service.driver.release(lease)
        agent._startup_cleanup.close()


@pytest.mark.parametrize("provider", ["anthropic", "google_genai"])
def test_sub_langchain_provider_connection_and_overrides(provider):
    """Apply Sub defaults to the selected native provider before LangChain role overrides."""
    from ucagent.core.multi_agent.super_agent.contracts import SubProfile, profile_backend_config
    from ucagent.util.config import Config

    cfg = Config({"common": {"agent": {"backend": {"key_name": "langchain"},
                                     provider: {"model_name": "common", "api_key": "common"}}},
                  "multi": {"sub": {"agent": {"connection": {"model_name": "sub",
                          "api_base": "https://api.example.invalid", "api_key": "sub-fixture-key"}}}}})
    role = SubProfile(agent={"model_type": provider, "connection": {"model_name": "role"}}, system="Work")
    resolved = profile_backend_config(cfg, role)
    assert resolved.get_value("agent." + provider).as_dict() == {
        "model_name": "role", "base_url": "https://api.example.invalid", "api_key": "sub-fixture-key"}
    assert cfg.get_value("common.agent." + provider).model_name == "common"


def test_backend_turn_keeps_ownership_until_execution_returns():
    """Cancellation does not release a still-running synchronous backend turn."""
    entered, release = threading.Event(), threading.Event()

    class HeldBackend(AgentBackendBase):
        """Represent a backend that cannot stop its synchronous request immediately."""

        def do_work_values(self, instructions, config):
            """Retain execution until the external request actually finishes."""
            entered.set()
            assert release.wait(3)

    backend = HeldBackend(SimpleNamespace(is_break=lambda: False), None)
    thread = threading.Thread(target=backend.run_turn, args=({},))
    thread.start()
    try:
        assert entered.wait(2)
        backend.cancel()
        assert not backend.wait_idle(0)
        assert not backend.close(0)
        with pytest.raises(RuntimeError, match='already executing'):
            backend.run_turn({})
    finally:
        release.set()
        thread.join(3)
    assert backend.wait_idle(0)


def test_managed_backend_launch_does_not_depend_on_interface():
    """The same backend works with or without a public MCP service or TUI selection."""
    from ucagent.launcher.plan import LaunchRequest, build_launch_plan
    from ucagent.util.config import Config
    cfg = Config({'common': {'agent': {'backend': {'key_name': 'external', 'external': {'clss': 'ucagent.core.backends.cmdline.UCAgentCmdLineBackend', 'args': {'argv': ['adapter']}}}}}, 'runtime_options': {'agent_mode': 'multi'}, 'agent_run': {"agent_role": 'super'}, 'vmanager': {'llm_suggestion': {'check_fail_refinement': {'enable': False}, 'check_pass_refinement': {'enable': False}}}})
    for interface, services in [("none", ()), ("tui", ()), ("tui", ("mcp",))]:
        plan = build_launch_plan(LaunchRequest(task_options={}, interface=interface, services=services, commands=("loop",)), cfg)
        assert plan.backend == "external" and plan.model_requested
    cfg.set_value("runtime_options.agent_mode", "single")
    cfg.set_value("agent_run.agent_role", None)
    assert build_launch_plan(LaunchRequest(task_options={}), cfg).model_requested


def test_single_cli_endpoint_uses_ready_service_url(tmp_path, monkeypatch):
    """Single CLI keeps the existing public-service contract and adds the MCP route once."""
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.util.config import Config
    owner = SimpleNamespace(workspace=str(tmp_path), is_break=lambda: False, services=SimpleNamespace(
        require_endpoint=lambda name: {"url": "http://127.0.0.1:12345", "port": 12345}))
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable])
    backend.init()
    try:
        backend.prepare()
        assert backend.endpoint["url"] == "http://127.0.0.1:12345/mcp"
        assert not hasattr(owner, "execution_session")
    finally:
        backend.close()
    from ucagent.core.backends import get_backend
    from ucagent.util.config import load_yaml_with_env_vars
    from pathlib import Path
    cfg = Config(load_yaml_with_env_vars(Path(__file__).parents[1] / "ucagent/setting.yaml"))
    cfg.set_value("common.agent.backend.key_name", "codex")
    cfg.set_value("common.agent.backend.codex.args.executable", sys.executable)
    backend = get_backend(owner, cfg)
    monkeypatch.setattr(backend, "_capture", lambda argv, env:
        [{"name": "ucagent_" + backend.session_key[:12], "enabled": True}]
        if any("mcp_servers." in arg for arg in argv) else [])
    backend.init()
    try:
        backend.prepare()
        argv = backend.build_argv()
        assert 'sandbox_mode="workspace-write"' in argv
        assert 'features.shell_tool=false' not in argv
    finally:
        backend.close()
