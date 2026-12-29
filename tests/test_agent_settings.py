"""Exercise scope inheritance, sparse transport and explicit launch configuration."""

from master_workspace_fixture import yaml_worker_args
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ucagent.core.agent.settings import (
    child_launch_config, explain_agent_config,
    resolve_agent_config, validate_scopes,
)
from ucagent.core.task.profiles import WorkflowLaunchProfile
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch
from ucagent.util.config import Config, build_runtime_config, get_config, LAUNCH_CONFIG


def config_with_scopes():
    """Use deliberately different values so defaults cannot conceal lost overrides."""
    return Config({
        "common": {"agent": {"backend": {"key_name": "langchain"},
            "connection": {"model_name": "shared", "api_key": "test-only-shared"},
            "cmd_timeout": 20, "conversation_summary": {"max_keep_msgs": 60}}},
        "single": {"agent": {"connection": {"model_name": "single"}, "cmd_timeout": 3}},
        "global": {"agent": {"connection": {"model_name": "global"},
                                  "conversation_summary": {"max_keep_msgs": 40}}},
        "multi": {
            "super": {"agent": {"openai": {"model_name": "super"},
                                 "cmd_timeout": 7, "session": {"yield_timeout_seconds": 2}}},
            "sub": {"agent": {"conversation_summary": {"max_keep_msgs": 0},
                               "rate_limiter": {"enabled": True}}},
        },
    })


def test_scopes_inherit_by_field_without_sharing_mutable_values():
    """A scope overrides only its fields; Single and sibling role instances stay independent."""
    cfg = config_with_scopes()
    single, global_cfg, super_cfg, sub = [resolve_agent_config(cfg, scope)
                                       for scope in ("single", "global", "super", "sub")]
    assert [c.agent.openai.model_name for c in (single, global_cfg, super_cfg, sub)] == [
        "single", "global", "super", "super"]
    assert [c.agent.cmd_timeout for c in (single, global_cfg, super_cfg, sub)] == [3, 20, 7, 7]
    assert sub.agent.conversation_summary.max_keep_msgs == 0
    assert sub.agent.session.yield_timeout_seconds == 2
    assert single.agent.conversation_summary.max_keep_msgs == 60
    assert not super_cfg.agent.rate_limiter.enabled
    sub.un_freeze()
    sub.agent.openai.model_name = "changed"
    assert super_cfg.agent.openai.model_name == "super"
    assert cfg.get_value("multi.super.agent.openai.model_name") == "super"


def test_resolved_template_values_survive_execution_scope_changes():
    """Agent construction and sub profiles must preserve independent, usable task paths."""
    cfg = config_with_scopes()
    cfg._temp_cfg = {"DUT": "Block", "OUT": "design"}
    parent = resolve_agent_config(cfg, "super")
    child = resolve_agent_config(parent, "sub")
    for resolved in (parent, child):
        snapshot = build_runtime_config(resolved)
        assert (snapshot["DUT"], snapshot["OUT"]) == ("Block", "design")
    child.get_value("_temp_cfg")["OUT"] = "scratch"
    assert parent.get_value("_temp_cfg") == cfg._temp_cfg == {"DUT": "Block", "OUT": "design"}


def test_profile_and_child_process_preserve_sparse_parent_overrides(tmp_path, monkeypatch):
    """Child files override inherited declarations while untouched descendant values survive."""
    monkeypatch.setenv("HOME", str(tmp_path))
    parent = resolve_agent_config(config_with_scopes(), "global")
    context = json.loads(json.dumps(child_launch_config(parent, "multi")))
    child = tmp_path / "child.yaml"
    child.write_text("applications: []\ncommon:\n  agent:\n    cmd_timeout: 35\nmulti:\n  super:\n    agent:\n      session: {yield_timeout_seconds: 4}\n")
    token = LAUNCH_CONFIG.set(context)
    try:
        resolved = resolve_agent_config(get_config(str(child), workspace=str(tmp_path)), "super")
    finally:
        LAUNCH_CONFIG.reset(token)
    assert resolved.agent.openai.model_name == "super"
    assert resolved.agent.cmd_timeout == 7  # The Super scope remains more specific than common.
    assert resolved.agent.conversation_summary.max_keep_msgs == 60
    sub = resolve_agent_config(resolved, "sub", profile_agent={
        "openai": {"model_name": "reviewer"}, "rate_limiter": {"enabled": False}})
    assert sub.agent.openai.model_name == "reviewer"
    assert sub.agent.openai.openai_api_key == "test-only-shared"
    assert sub.agent.session.yield_timeout_seconds == 4
    assert not sub.agent.rate_limiter.enabled
    assert sub.agent.conversation_summary.max_keep_msgs == 0


@pytest.mark.parametrize("scope", ["single", "global", "super", "sub"])
def test_empty_connection_defaults_do_not_erase_provider_fields(scope):
    """Empty environment-backed connection defaults mean inherit at every layer."""
    cfg = config_with_scopes()
    path = scope if scope in {"single", "global"} else f"multi.{scope}"
    cfg.set_value(f"{path}.agent.connection", {"model_name": "", "api_base": None})
    cfg.set_value(f"{path}.agent.openai.model_name", "explicit")
    assert resolve_agent_config(cfg, scope).agent.openai.model_name == "explicit"


def test_connection_and_provider_override_in_layer_order():
    """A later native provider field wins over an earlier generic connection shorthand."""
    cfg = config_with_scopes()
    cfg.set_value("global.agent.connection.api_base", "https://global.invalid/v1")
    cfg.set_value("multi.super.agent.openai.openai_api_base", "https://super.invalid/v1")
    parent = resolve_agent_config(cfg, "super")
    assert parent.agent.openai.openai_api_base == "https://super.invalid/v1"
    assert resolve_agent_config(parent, "sub").agent.openai.openai_api_base == "https://super.invalid/v1"
    cfg.set_value("multi.sub.agent.model_type", "anthropic")
    cfg.set_value("multi.sub.agent.connection", {"model_name": "sub", "api_base": "https://sub.invalid"})
    sub = resolve_agent_config(cfg, "sub")
    assert sub.agent.anthropic.model_name == "sub"
    assert sub.agent.anthropic.base_url == "https://sub.invalid"


@pytest.mark.parametrize("field,value", [
    ("cmd_timeout", -1), ("cmd_timeout", True), ("cmd_timeout", float("inf")),
    ("session.yield_timeout_seconds", 61), ("rate_limiter.enabled", "false"),
    ("conversation_summary.max_keep_msgs", -1), ("unknown", 1),
])
def test_invalid_execution_fields_fail_before_runtime(field, value):
    """Wrong types, invalid ranges and misspelled fields fail at the config boundary."""
    cfg = Config({"common": {"agent": {}}})
    cfg.set_value("common.agent." + field, value)
    with pytest.raises(ValueError):
        resolve_agent_config(cfg, "single")


@pytest.mark.parametrize("scope,patch", [
    ("single", {"policy": {}}), ("multi.super", {"unknown": True}),
    ("multi.sub", {"delegation": {"max_parallel_subs": 2}}),
    ("global", {"policy": {"unknown": 1}}), ("global", {"unknown_section": {}}),
])
def test_scope_ownership_is_validated_even_when_inactive(scope, patch):
    """An inactive scope cannot hide an invalid field until much later in the run."""
    cfg = Config({})
    cfg.set_value(scope, patch)
    with pytest.raises(ValueError):
        validate_scopes(cfg)


def test_environment_is_a_file_default_and_never_reread(monkeypatch, tmp_path):
    """UC_ENV_CMD_BACKEND_EX_ARGS substitutes the package layer before YAML and CLI overrides."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS", "-m deepseek-flash")
    config = tmp_path / "launch.yaml"
    config.write_text("applications: []\n")
    cfg = get_config(str(config), workspace=str(tmp_path))
    assert resolve_agent_config(cfg, "single").agent.cli_backend.extra_args == "-m deepseek-flash"
    monkeypatch.setenv("UC_ENV_CMD_BACKEND_EX_ARGS", "-m later")
    assert resolve_agent_config(cfg, "single").agent.cli_backend.extra_args == "-m deepseek-flash"
    config.write_text("applications: []\ncommon:\n  agent:\n    cli_backend:\n      extra_args: '-m file'\n")
    cfg = get_config(str(config), [{"single.agent.cli_backend.extra_args": ""}], str(tmp_path))
    assert resolve_agent_config(cfg, "single").agent.cli_backend.extra_args == ""
    assert resolve_agent_config(cfg, "global").agent.cli_backend.extra_args == "-m file"


def test_explain_retains_source_and_redacts_backend_and_provider_arguments(monkeypatch, tmp_path):
    """Inspection attributes overrides without leaking keys, custom headers or arbitrary argv."""
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / "launch.yaml"
    config.write_text("applications: []\n")
    cfg = get_config(str(config), [{"single.agent.cmd_timeout": 0},
        {"common.agent.openai.default_headers": {"X-Custom": "secret-header"}},
        {"common.agent.cli_backend.extra_args": "--password secret-argument"},
        {"single.agent.connection.api_key": "secret-key"}], str(tmp_path))
    report = explain_agent_config(cfg, "single")
    rows = {row["field"]: row for row in report["fields"]}
    assert rows["agent.cmd_timeout"]["value"] == 0
    assert rows["agent.cmd_timeout"]["scope"] == "single.agent"
    assert "override" in rows["agent.cmd_timeout"]["source"].lower()
    assert not any(value in json.dumps(report) for value in ("secret-header", "secret-argument", "secret-key"))


def test_profile_transport_keeps_omitted_values_and_targeted_child_settings():
    """Master command preparation preserves inherited defaults and explicit false/zero values."""
    from ucagent.interfaces.server.api_master.managed import ManagedWorkflowMixin
    profile = WorkflowLaunchProfile.model_validate({"super": {"agent": {"cmd_timeout": 0},
        "execution": {"loop": False, "exit_on_completion": False}}, "task": {"skill.enabled": False}})
    assert profile.config_overrides("multi") == {"multi.super.agent.cmd_timeout": 0,
        "multi.super.execution.loop": False, "multi.super.execution.exit_on_completion": False,
        "skill.enabled": False}
    assert profile.describe()["backend"] is None
    assert profile.describe()["max_parallel_subs"] is None
    req = {"agent_role": "super", "profile": profile.model_dump(exclude_unset=True),
           "task_id": "task", "client_id": "client", "workspace_id": "ws", "instruction": "work",
           "backend": "opencode", "loop": True, "embed_tools": "on",
           "execution_config": {"layers": [{"source": "parent.yaml", "kind": "file",
               "values": {"common": {"agent": {"cli_backend": {"extra_args": "-m inherited"}}}}}],
               "overrides": [{"multi.sub.agent.cmd_timeout": 5}]}}
    result = ManagedWorkflowMixin._managed_launch_request(SimpleNamespace(_db_dir="/tmp/test-db"), req)
    assert "backend" not in result and "embed_tools" not in result
    assert result["use_skill"] is False
    assert "override" not in result
    context = result["launch_config"]
    assert context["overrides"][0]["multi.super.execution.loop"] is False
    assert context["overrides"][1]["multi.sub.agent.cmd_timeout"] == 5
    assert context["layers"][0]["values"]["common"]["agent"]["cli_backend"]["extra_args"] == "-m inherited"


def test_global_explicit_scope_overrides_survive_child_selection(monkeypatch, tmp_path):
    """Overrides targeted at descendants cross the process boundary without copying task fields."""
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = get_config(None, [{"multi.sub.agent.cmd_timeout": 9},
        {"common.agent.cli_backend.extra_args": "-m shared"}, {"output": "out"}], str(tmp_path))
    assert child_launch_config(resolve_agent_config(cfg, "global"), "multi")["overrides"] == [
        {"multi.sub.agent.cmd_timeout": 9}, {"common.agent.cli_backend.extra_args": "-m shared"}]


def test_cli_false_values_override_yaml_and_final_plan(tmp_path, monkeypatch):
    """Explicit negative launch flags take effect after the workflow and file layers."""
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / "launch.yaml"
    config.write_text("applications: []\nsingle:\n  execution:\n    loop: true\n    exit_on_completion: true\n"
                      "  direct:\n    force_todo: true\n    use_todo_tools: true\n")
    request = LaunchRequest(**parse_launch_options(get_args([*yaml_worker_args(tmp_path), "--config", str(config),
        "--no-loop", "--no-exit-on-completion", "--no-force-todo", "--no-todo-tools"])))
    prepared, plan, _ = prepare_launch(request)
    assert not any(cmd.startswith("loop") for cmd in plan.commands)
    assert prepared.cfg.get_value("single.execution.exit_on_completion") is False
    assert prepared.cfg.get_value("single.direct.force_todo") is False
    assert prepared.cfg.get_value("single.direct.use_todo_tools") is False


def test_sub_roles_own_trace_clients_and_tool_limits(tmp_path, monkeypatch):
    """Sub tracing is independent; a parent without model rounds never opens an exporter."""
    from unittest.mock import Mock
    from test_multi_agent import parallel_agent, finish, tool

    clients, subs = {}, []

    def client_factory(**options):
        """Record independent exporters without connecting to a tracing service."""
        assert options["public_key"] in {"author", "reviewer"}
        client = Mock()
        client.auth_check.return_value = True
        clients[options["public_key"]] = client
        return client

    monkeypatch.setattr("langfuse.Langfuse", client_factory)
    monkeypatch.setattr("ucagent.core.agent.construction.Langfuse", client_factory)
    monkeypatch.setattr("langfuse.langchain.CallbackHandler", Mock())
    profiles = {name: {"system": name, "agent": {"backend": {"key_name": "langchain"}, "langfuse": {"public_key": name}}}
             for name in ("author", "reviewer")}
    agent = parallel_agent(tmp_path, count=2, profiles=profiles, config_overrides={
        "common.agent.langfuse.enable": True,
        "multi.sub.agent.langfuse": {"enable": True, "secret_key": "fixture-only", "base_url": "https://trace.invalid"},
        "multi.sub.agent.call_time_out": 37, "multi.sub.agent.tool_block_log_count": 4})

    def work(sub):
        """Initialize tracing at the role's first model use, then exercise its bound tools."""
        assert sub.backend is None and sub._release_trace is None
        sub.execution_session.acquire()
        subs.append(sub)
        tool(sub, "EditTextFile", path=sub.record.spec.outputs[0], content="evidence")
        tool(sub, "SubmitTaskResult", summary="Wrote required evidence")

    agent.multi_agent.runner_factory = work
    try:
        assert not agent.langfuse_enable
        agent.multi_agent.submit({"plan_id": "tracing", "scope": "task", "tasks": [
            {"instruction": "write", "profile": role, "outputs": [f"out/{i}.txt"], "contract": f"c{i}"}
            for i, role in enumerate(("author", "reviewer"))]})
        result = finish(agent.multi_agent, "tracing")
        assert result["plans"]["tracing"]["state"] == "completed", result
        assert set(clients) == {"author", "reviewer"}
        assert len(subs) == 2
        for sub in subs:
            edit = next(t.delegate for t in sub.test_tools if t.name == "EditTextFile")
            assert edit.call_time_out == 37
            assert edit.block_log_count == 4
            assert all(t.call_time_out == 37 and t.block_log_count == 4 for t in sub.test_tools)
        for client in clients.values():
            client.shutdown.assert_called_once()
    finally:
        agent._startup_cleanup.close()


def test_explain_cli_does_not_create_runtime_resources(tmp_path, monkeypatch):
    """The public inspection entrypoint prints a safe projection and exits before startup."""
    from unittest.mock import Mock
    from ucagent.launcher.entry import run

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config = tmp_path / "launch.yaml"
    config.write_text("applications: []\nsingle:\n  agent:\n    connection:\n      api_key: fixture-cli-secret\n")
    construct = Mock(side_effect=AssertionError("inspection must not construct an Agent"))
    output = Mock()
    monkeypatch.setattr("ucagent.core.agent.execution.VerifyAgent", construct)
    monkeypatch.setattr("ucagent.core.configuration.explain.print", output, raising=False)
    assert run(["config", "explain", "--root", str(tmp_path), "--config", str(config)]) is True
    construct.assert_not_called()
    report = json.loads(output.call_args.args[0])
    assert report["scope"] == "single"
    assert "fixture-cli-secret" not in json.dumps(report)
    assert not (tmp_path / ".ucagent").exists()


def test_target_config_inherits_parent_common_without_masking_child_workflow(tmp_path, monkeypatch):
    """A distinct child config still inherits model defaults; its own task timeout can override."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    parent_file = tmp_path / "parent.yaml"
    parent_file.write_text("common:\n  agent:\n    backend: {key_name: codex}\n"
                           "    openai: {model_name: parent-model}\n    cmd_timeout: 17\n")
    parent = resolve_agent_config(get_config(str(parent_file), workspace=str(tmp_path)), "global")
    child_file = tmp_path / "child.yaml"
    child_file.write_text("common:\n  agent:\n    cmd_timeout: 31\n")
    token = LAUNCH_CONFIG.set(child_launch_config(parent, "multi"))
    try:
        child = get_config(str(child_file), workspace=str(tmp_path))
    finally:
        LAUNCH_CONFIG.reset(token)
    super_cfg = resolve_agent_config(child, "super")
    assert super_cfg.agent.backend.key_name == "codex"
    assert super_cfg.agent.openai.model_name == "parent-model"
    assert super_cfg.agent.cmd_timeout == 31
    sub = resolve_agent_config(super_cfg, "sub")
    assert sub.agent.openai.model_name == "parent-model"
    assert sub.agent.cmd_timeout == 31
    row = next(row for row in explain_agent_config(super_cfg)["fields"] if row["field"] == "agent.openai.model_name")
    assert row["source"] == str(parent_file)


@pytest.mark.parametrize("threshold", [0, -1, 101, True, "8", None])
def test_shared_checker_circuit_rejects_invalid_startup_limits(threshold):
    """The shared circuit retains the strict range previously enforced for delegation."""
    with pytest.raises(ValueError, match="checker_repeat_failures"):
        validate_scopes(Config({"vmanager": {"checker_repeat_failures": threshold}}))


@pytest.mark.parametrize("path,value", [
    ("multi.sub.unrecognized", {}),
    ("multi.super.delegation.unknown", True),
    ("multi.super.misspelled", "bad"),
    ("agent_run.invalid", "super"),
])
def test_unknown_scope_names_fail(path, value):
    """Reject unknown fields before the controller executes."""
    cfg = config_with_scopes()
    cfg.set_value(path, value)
    with pytest.raises(ValueError):
        validate_scopes(cfg)


@pytest.mark.parametrize("path, invalid", [
    ("skill.enabled", "false"), ("plugin.unknown_probe", []), ("tools.unknown_probe", {}),
    ("services.cmd.xpra.presets", [{"label": "test", "command": "bash", "unknown_probe": True}]),
    ("services.cmd.xpra.max_sessions", True), ("services.cmd.waveform_viewers", {"bad": {"kind": "web", "url": "//foreign/"}}),
    ("guide_doc.enable", 1), ("tui.unknown_probe", 4), ("services.cmd.unknown_probe", "value"),
    ("vmanager.llm_suggestion.check_pass_refinement.enable", "false"),
    ("services.mcp.port", True), ("stage[0].ignore", 0), ("stage[0].skip", "false"),
    ("stage[0].checker[0].unknown_probe", False), ("stage[0].stage[0].force_use_skill", "false"),
])
def test_task_declaration_precedes_runtime_side_effects(tmp_path, path, invalid):
    """A misspelled nested option or ambiguous flag must fail at admission."""
    from ucagent.core.agent.configuration import resolve_task_configuration

    config = tmp_path / "job.yaml"
    config.write_text("""applications: []
stage:
  - name: group
    desc: Group
    task: []
    stage: [{name: leaf, desc: Leaf, task: []}]
    checker: [{name: sample, clss: Sample}]
""")
    with pytest.raises(ValueError, match=path.rsplit(".", 1)[1]):
        resolve_task_configuration(tmp_path, "DUT", config_file=config, cfg_override={path: invalid})
    assert not (tmp_path / ".ucagent").exists()


@pytest.mark.parametrize("key, value, valid", [
    ("skill.enabled", "false", False), ("stage[0].skip", "true", False),
    ("services.cmd.xpra.max_sessions", False, 3), ("services.master.port", -1, 8800),
    ("single.execution.loop", "false", False), ("single.direct.use_todo_tools", "true", True),
    ("multi.super.agent.rate_limiter.enabled", 1, False), ("common.agent.cmd_timeout", -1, 10),
    ("runtime_options.agent_mode", "unknown", "single"), ("runtime_options.required_mcp_tools", False, []),
    ("management.max_task_count", 0, 1), ("global.policy.max_parallel_supers", False, 3),
    ("management.web.ui.stream", "false", False), ("multi.super.delegation.max_parallel_subs", True, 2),
])
def test_invalid_layer_cannot_be_hidden_by_an_override(tmp_path, key, value, valid):
    """A newer valid declaration must not erase a malformed earlier user setting."""
    from ucagent.core.agent.configuration import resolve_task_configuration

    source = tmp_path / "job.yaml"
    source.write_text("applications: []\nstage: [{name: test, desc: Test, task: []}]\n")
    with pytest.raises(ValueError, match=key.split(".")[-1]):
        resolve_task_configuration(tmp_path, "DUT", config_file=source, cfg_override=[{key: value}, {key: valid}])
    assert not (tmp_path / ".ucagent").exists()


def test_stage_requirements_apply_to_the_resolved_declaration(tmp_path):
    """Sparse layers can complete a stage, but every executed stage needs its own task."""
    from ucagent.core.agent.configuration import resolve_task_configuration

    source = tmp_path / "job.yaml"
    source.write_text("applications: []\nstage: [{name: job, desc: Job}]\n")
    with pytest.raises(ValueError, match=r"stage\.0\.task"):
        resolve_task_configuration(tmp_path, "DUT", config_file=source)
    prepared = resolve_task_configuration(tmp_path, "DUT", config_file=source, cfg_override={"stage[0].task": []})
    assert prepared.cfg.stage[0].task == []
    with pytest.raises(ValueError, match="skip"):
        resolve_task_configuration(tmp_path, "DUT", config_file=source, cfg_override=[
            {"stage": [{"name": "job", "skip": "false"}]}, {"stage": []},
        ])
    assert not (tmp_path / ".ucagent").exists()
