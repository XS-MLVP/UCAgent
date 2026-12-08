"""Exercise the shared CLI runner and the installed client configurations."""

import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from ucagent.core.backends import get_backend
from ucagent.core.backends.base import NonRetryableBackendError
from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
from ucagent.core.agent.settings import resolve_agent_config
from ucagent.util.config import Config, load_yaml_with_env_vars


CLIENTS = ("claude", "codex", "copilot", "kilo", "opencode", "qwen")


@pytest.fixture
def owner(tmp_path):
    """Provide the CLI runner with an isolated workspace and a ready endpoint."""
    return SimpleNamespace(
        workspace=str(tmp_path), message_echo=[].append, is_break=lambda: False,
        test_tools=[SimpleNamespace(name="Check")],
        services=SimpleNamespace(require_endpoint=lambda name: {"port": 5678, "token": "test-token"}),
    )


def test_command_backend_attributes_multi_agent_text(owner):
    """Messages identify the Sub that received them."""
    messages = []
    owner.message_echo = messages.append
    owner.message_sender = "Sub:Super/task"
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable])
    backend.process_output("ready")
    assert messages == ["[Sub:Super/task] ready"]


@pytest.mark.parametrize("name", CLIENTS)
@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("model_override", [None, "common", "scoped"])
def test_client_configs_render_private_connection_and_explicit_resume(owner, name, managed, model_override, monkeypatch):
    """All shipped assets use the same endpoint and explicit-session contract."""
    variables = {"OPENAI_MODEL": "fixture-model", "OPENAI_API_BASE": "http://fixture.invalid/v1",
                 "OPENAI_API_KEY": "fixture-model-secret", "OPENAI_CONTEXT_SIZE": "64000",
                 "OPENAI_OUTPUT_SIZE": "8000", "OPENAI_API_MODE": "responses"}
    for key, value in variables.items():
        if model_override:
            monkeypatch.setenv(key, value if model_override == "common" or key in (
                "OPENAI_CONTEXT_SIZE", "OPENAI_OUTPUT_SIZE", "OPENAI_API_MODE") else "common-" + value)
        else:
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS", '--common "two words"')
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS_N", "--new-only")
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS_C", "--resume-only")
    scoped = {"SUB_MODEL_NAME": "OPENAI_MODEL", "SUB_API_BASE": "OPENAI_API_BASE",
              "SUB_API_KEY": "OPENAI_API_KEY"}
    for key, common in scoped.items():
        if model_override == "scoped":
            monkeypatch.setenv(key, variables[common])
        else:
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SINGLE_API_KEY", "fixture-super-secret")
    cfg = Config(load_yaml_with_env_vars(Path(__file__).parents[1] / "ucagent/setting.yaml"))
    monkeypatch.setenv("OPENAI_CONTEXT_SIZE", "99999")
    monkeypatch.setenv("OPENAI_OUTPUT_SIZE", "9999")
    monkeypatch.setenv("OPENAI_API_MODE", "chat_completions")
    cfg.set_value("common.agent.backend.key_name", name)
    cfg.set_value(f"common.agent.backend.{name}.args.executable", sys.executable)
    if name == "opencode":
        cfg.set_value("common.agent.backend.opencode.args.version", 1)
    if managed:
        owner.execution_session = SimpleNamespace(directory=Path(owner.workspace) / "session")
        cfg.set_value(f"common.agent.backend.{name}.args.extra_new_args", "--client-specific")
    owner.test_tools = [SimpleNamespace(name=tool) for tool in
                        ("Check", "SetCurrentStageJournal", "ReviewWaveInfoEvidenceBatch",
                         "A" * 37, "A" * 36 + "B", "Tool-1_v2")]
    backend = get_backend(owner, resolve_agent_config(cfg, "sub"))
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:5678/mcp", "token": "test-token"}

    def probe(argv, env):
        """Provide the native CLI's resolved-config probe result."""
        owned = "ucagent_" + backend.session_key[:12]
        if name == "codex":
            if any("mcp_servers." in arg for arg in argv):
                assert "--common" in argv
                return [{"name": owned, "enabled": True}]
            return []
        return {"mcp": {owned: {"enabled": True}}}

    monkeypatch.setattr(backend, "_capture", probe)
    try:
        env = backend.prepare()
        assert env["UCAGENT_WORKER_MCP_URL"] == backend.endpoint["url"]
        assert not (set(scoped) | {"SINGLE_API_KEY"}) & env.keys()
        context = backend._context()
        assert len(backend.session_key) == 32
        assert context["tools"] == [tool.name for tool in owner.test_tools]
        assert all(len(tool) <= 64 for tool in context["mcp_tool_names"])
        assert context["mcp_tool_names"] == [
            f"mcp__{context['server_name']}__{tool.name}" for tool in owner.test_tools]
        assert context["copilot_tool_names"] == [
            f"{context['server_name']}/{tool.name}" for tool in owner.test_tools]
        assert len(context["mcp_tool_names"][3]) == 64
        assert len(set(context["mcp_tool_names"])) == len(owner.test_tools)
        first = backend.build_argv()
        backend.cli_session_id = "recorded-agent-session"
        backend._call_count = 1
        continuation = backend.build_argv()
        assert backend._context()["mcp_tool_names"] == context["mcp_tool_names"]
        assert backend.directory.name == ("session" if managed else backend.session_key)
        assert continuation[0] == first[0] == sys.executable
        assert any("recorded-agent-session" in arg for arg in continuation)
        if name in {"opencode", "kilo"}:
            assert "--thinking" in first and "--thinking" in continuation
        assert "--common" in first and "--common" in continuation
        assert "two words" in first and "two words" in continuation
        first_arg = "--client-specific" if managed else "--new-only"
        assert first_arg in first and first_arg not in continuation
        assert "--resume-only" in continuation and "--resume-only" not in first
        rendered_files = []
        for filename in backend.files:
            config = backend.directory / filename
            assert config.stat().st_mode & 0o777 == 0o600
            rendered = config.read_text()
            rendered_files.append(rendered)
            assert backend.endpoint["url"] in rendered
            assert json.loads(rendered)
        if name == "codex":
            assert any(backend.endpoint["url"] in arg for arg in first)
        rendered = " ".join(first + rendered_files)
        assert variables["OPENAI_API_KEY"] not in rendered
        if model_override:
            assert env["OPENAI_API_KEY"] == variables["OPENAI_API_KEY"]
            assert env["OPENAI_BASE_URL"] == variables["OPENAI_API_BASE"]
            assert backend.model_name() == variables["OPENAI_MODEL"]
            if name == "claude":
                assert env["ANTHROPIC_MODEL"] == variables["OPENAI_MODEL"]
                assert env["ANTHROPIC_BASE_URL"] == variables["OPENAI_API_BASE"].removesuffix("/v1")
                assert env["ANTHROPIC_AUTH_TOKEN"] == variables["OPENAI_API_KEY"]
            elif name == "copilot":
                assert env["COPILOT_MODEL"] == variables["OPENAI_MODEL"]
                assert env["COPILOT_PROVIDER_BASE_URL"] == variables["OPENAI_API_BASE"]
                assert env["COPILOT_PROVIDER_API_KEY"] == variables["OPENAI_API_KEY"]
            else:
                assert all(variables[key] in rendered for key in
                           ("OPENAI_MODEL", "OPENAI_API_BASE", "OPENAI_CONTEXT_SIZE"))
                if name != "codex":
                    assert variables["OPENAI_OUTPUT_SIZE"] in rendered
        else:
            assert "OPENAI_API_KEY" not in env
            assert not any(value in rendered for value in (variables["OPENAI_MODEL"], variables["OPENAI_API_BASE"]))
        if name == "opencode" and not managed:
            permission = json.loads((backend.directory / "mcp.json").read_text())["agent"]
            rule = next(iter(permission.values()))["permission"]
            assert rule["edit"][".ucagent/**"] == "deny"
    finally:
        backend.close()


@pytest.mark.parametrize("name", ("claude", "qwen", "codex", "opencode", "kilo"))
def test_command_backend_displays_only_public_reasoning_text(owner, name):
    """A thinking event reaches the message sink without exposing its envelope."""
    from ucagent.util.output import OUTPUT_METADATA

    messages = []
    owner.message_sender = "Super:verify"
    owner.message_echo = lambda text: messages.append((text, OUTPUT_METADATA.get()["kind"]))
    backend = UCAgentCmdLineBackend(owner, Config({}), client_config=f"config_{name}.yaml")
    backend.init()
    try:
        if name in {"claude", "qwen"}:
            events = [{"type": "assistant", "message": {"content": [
                {"type": "redacted_thinking", "data": "opaque"},
                {"type": "thinking", "thinking": "Inspect the timing.", "signature": "opaque"},
                {"type": "text", "text": "Ready."},
            ]}}]
        elif name == "codex":
            events = [
                {"type": "item.updated", "item": {"type": "reasoning", "text": "Inspect the"}},
                {"type": "item.completed", "item": {"type": "reasoning", "text": "Inspect the timing."}},
                {"type": "item.completed", "item": {"type": "agent_message", "text": "Ready."}},
            ]
        else:
            events = [
                {"type": "reasoning", "sessionID": "test-session", "part": {"text": "Inspect the timing."}},
                {"type": "text", "sessionID": "test-session", "part": {"text": "Ready."}},
            ]
        for event in events:
            backend.process_output(json.dumps(event))
        assert messages == [
            ("[Super:verify] [Thinking] Inspect the timing.", "reasoning"),
            ("[Super:verify] Ready.", "message"),
        ]
        assert backend.get_statistics()["message_out"] == 1
    finally:
        backend.close()


@pytest.mark.parametrize("enabled", [False, True])
def test_setup_commands_bracket_rendering_once_per_session(owner, enabled):
    """Prepare workspace paths first and enable the post-render step at launch."""
    root = Path(owner.workspace) / "workspace with spaces"
    root.mkdir()
    owner.workspace = str(root)
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable],
        pre_bash_cmd=["mkdir -p {CWD}/setup", "echo pre >> {CWD}/setup/steps"],
        cfg_bash_enable=enabled,
        cfg_bash_cmd=['cp "${UCAGENT_WORKER_SESSION_DIR}/fixture" {CWD}/setup/copy',
                      "echo cfg >> {CWD}/setup/steps"],
        files={"fixture": "{{ workspace }}"})
    backend.init()
    try:
        backend.prepare()
        backend.prepare()
        assert (root / "setup/steps").read_text().splitlines() == (["pre", "cfg"] if enabled else ["pre"])
        copied = root / "setup/copy"
        if enabled:
            assert copied.read_text() == str(root)
        else:
            assert not copied.exists()
    finally:
        backend.close()


def test_failed_setup_reports_command_and_blocks_model(owner):
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable],
        new_args=["-c", "from pathlib import Path; Path('model-started').touch()"],
        cfg_bash_enable=True, cfg_bash_cmd=["exit 17"])
    backend.init()
    try:
        with pytest.raises(RuntimeError, match=r"cfg_bash_cmd\[1\] exited with status 17"):
            backend.run_turn({"messages": ["work"]})
        assert not (Path(owner.workspace) / "model-started").exists()
    finally:
        backend.close()


def test_text_output_keeps_split_utf8_characters(owner):
    """A temporary EOF between bytes of a code point must not corrupt streamed output."""
    messages = []
    owner.message_echo = messages.append
    script = "import os, time; data = '完成'.encode(); os.write(1, data[:1]); time.sleep(.2); os.write(1, data[1:])"
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable, "-c", script])
    backend.init()
    try:
        backend.run_turn({"messages": ["work"]})
        assert messages == ["完成"]
        assert backend.get_statistics()["message_out"] == 1
    finally:
        backend.close()


def test_failed_first_process_can_retry_without_an_unrelated_session(owner):
    """A startup failure without a CLI session ID preserves the initial launch path."""
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable],
        new_args=["-c", "raise SystemExit(7)"], resume_args=["{{ session_id }}"])
    backend.init()
    try:
        for _ in range(2):
            with pytest.raises(RuntimeError, match="exited with status 7"):
                backend.run_turn({"messages": ["work"]})
    finally:
        backend.close()


@pytest.mark.parametrize("busy", [False, True])
def test_cli_idle_deadline_observes_tool_and_file_activity(owner, busy):
    """A silent client times out only when its tools and workspace are idle."""
    seen = []
    owner.message_echo = seen.append
    owner.test_tools = [SimpleNamespace(name="Check", is_busy=lambda: busy)]
    backend = UCAgentCmdLineBackend(owner, Config({'common': {'agent': {'cmd_timeout': 0.12}}}),
        argv=[sys.executable, "-c", "import time; time.sleep(0.3); print('done')"])
    backend.init()
    try:
        if busy:
            backend.run_turn({"messages": ["work"]})
            assert seen == ["done"]
        else:
            with pytest.raises(RuntimeError, match="idle timeout"):
                backend.run_turn({"messages": ["work"]})
    finally:
        backend.close()


def test_cancelled_cli_releases_its_process_group(owner):
    """Cancelling a silent subprocess reaps it before releasing the session lock."""
    ready = threading.Event()
    owner.message_echo = lambda text: ready.set() if text == "ready" else None
    backend = UCAgentCmdLineBackend(owner, Config({}),
        argv=[sys.executable, "-u", "-c", "import time; print('ready'); time.sleep(30)"])
    backend.init()
    results = []
    thread = threading.Thread(target=lambda: results.append(backend.run_turn({"messages": ["work"]})))
    thread.start()
    try:
        assert ready.wait(3)
        backend.cancel()
        assert backend.wait_idle(3)
    finally:
        backend.cancel()
        thread.join(3)
        backend.close()
    assert results[0].reason == "cancelled"


@pytest.mark.parametrize("prompt_arg", [None, "--prompt="])
def test_cli_input_preview_keeps_exact_client_context_and_per_message_identity(owner, prompt_arg):
    """stdin/argv keep full inputs while events use each prompt's own explicit preview."""
    from copy import deepcopy
    from ucagent.runtime.events import EventBuffer
    from ucagent.util.output import OUTPUT_SINK

    script = ("import sys; from pathlib import Path; "
              "Path('received.txt').write_text(sys.argv[1].removeprefix('--prompt=') "
              "if len(sys.argv)>1 else sys.stdin.read())")
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable, "-c", script],
                                   prompt_arg=prompt_arg, resume_args=[])
    backend.init()
    events = EventBuffer()
    token = OUTPUT_SINK.set(events.append)
    raw = json.dumps({"planning_token": "private-coordination", "budget": {"turns": 8}})
    plain_json = '{"literal": "keep this user-authored JSON"}'
    try:
        system = backend.get_system_message("system rules")
        messages = [system, backend.get_human_message(raw, display_text="First task\nDetails"),
                    backend.get_human_message(raw, display_text="Second task"),
                    backend.get_human_message(plain_json), backend.get_human_message(raw, display_text="")]
        backend.run_turn({"messages": deepcopy(messages)})
        expected = "\n\n".join([system, "[Human]: " + raw, "[Human]: " + raw,
                                "[Human]: " + plain_json, "[Human]: " + raw])
        assert (Path(owner.workspace) / "received.txt").read_text() == expected
        assert backend.prompt_file.read_text() == expected
        users = [row for row in events.read("activity")["data"] if row.get("message_role") == "user"]
        assert [row["text"] for row in users] == ["[Human]: First task\nDetails\n", "[Human]: Second task\n",
                                                "[Human]: " + plain_json + "\n", "[Human]: \n"]
        assert [row["content"] for row in users] == ["[Human]: " + raw, "[Human]: " + raw,
                                                   "[Human]: " + plain_json, "[Human]: " + raw]
        backend.run_turn({"messages": [backend.get_human_message(raw, display_text="Continue the task")]})
        assert (Path(owner.workspace) / "received.txt").read_text() == "[Human]: " + raw
        latest = events.read("activity")["data"][-1]
        assert latest["text"] == "[Human]: Continue the task\n"
        assert latest["content"] == "[Human]: " + raw
    finally:
        OUTPUT_SINK.reset(token)
        backend.close()


@pytest.mark.parametrize("client", (*CLIENTS, None), ids=[*CLIENTS, "custom"])
@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("names,error", [
    (["Check", "Check"], "unique names"),
    ([""], "nonempty"),
    ([None], "nonempty"),
    (["A" * 38], "length=65, max_length=64"),
    (["Tool.With.Dot"], "without truncation or normalization"),
    (["Tool/Name"], "without truncation or normalization"),
    (["Tool Name"], "without truncation or normalization"),
])
def test_cli_rejects_unsupported_tool_names_before_startup(owner, monkeypatch, client, managed, names, error):
    """Every CLI rejects invalid names before version probes, setup, config inspection or execution."""
    owner.test_tools = [SimpleNamespace(name=name) for name in names]
    if managed:
        owner.execution_session = SimpleNamespace(directory=Path(owner.workspace) / "session")
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable],
                                   client_config=f"config_{client}.yaml" if client else None)
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:5678/mcp", "token": "test-token"}

    def forbidden(*args, **kwargs):
        """A rejected catalog must never reach external execution."""
        pytest.fail("invalid tool names reached external execution")

    monkeypatch.setattr("ucagent.core.backends.cmdline.subprocess.run", forbidden)
    monkeypatch.setattr(backend, "_capture", forbidden)
    monkeypatch.setattr(backend, "_run_setup_commands", forbidden)
    try:
        for resuming in (False, True):
            backend._call_count = int(resuming)
            backend.cli_session_id = "recorded-agent-session" if resuming else None
            with pytest.raises(NonRetryableBackendError, match=error):
                backend.prepare()
            with pytest.raises(NonRetryableBackendError, match=error):
                backend.build_argv()
        assert backend.process is None and not backend.prompt_file.exists()
    finally:
        backend.close()


@pytest.mark.parametrize("names", [[], ["Check", "A" * 37, "A" * 36 + "B", "Tool-1_v2"]])
def test_custom_cli_preserves_tool_names_at_shared_limit(owner, names):
    """A custom CLI needs no naming settings, keeps the boundary names exact, and can resume."""
    owner.test_tools = [SimpleNamespace(name=name) for name in names]
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable], resume_args=["{{ session_id }}"])
    backend.init()
    try:
        backend.prepare()
        context = backend._context()
        assert context["tools"] == names
        assert context["mcp_tool_names"] == [f"mcp__{context['server_name']}__{name}" for name in names]
        assert len(set(context["mcp_tool_names"])) == len(names)
        backend.cli_session_id = "recorded-agent-session"
        backend._call_count = 1
        backend.prepare()
        assert backend.build_argv() == [sys.executable, "recorded-agent-session"]
        assert backend._context()["mcp_tool_names"] == context["mcp_tool_names"]
    finally:
        backend.close()
