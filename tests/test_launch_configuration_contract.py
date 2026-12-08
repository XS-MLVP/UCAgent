"""Verify configuration precedence and private launch transport across actual ownership boundaries."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ucagent.core.agent.settings import (
    child_launch_config, explain_agent_config, resolve_agent_config, validate_scopes,
)
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.interfaces.server.api_master.managed import ManagedWorkflowMixin
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch
from ucagent.runtime.task_store import TaskStore
from ucagent.util.config import Config, LAUNCH_CONFIG, get_config


@pytest.mark.parametrize("scope", ["single", "multi.global", "multi.super", "multi.sub"])
@pytest.mark.parametrize("native_last", [True, False])
def test_connection_and_provider_preserve_source_order(tmp_path, monkeypatch, scope, native_last):
    """A later source wins even when it uses a different spelling of the same model setting."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    first = "connection" if native_last else "openai"
    last = "openai" if native_last else "connection"
    file = tmp_path / "settings.yaml"
    data = Config({"workflow": None})
    data.set_value(f"{scope}.agent.{first}.model_name", "file-model")
    file.write_text(data.dump_str())
    cfg = get_config(str(file), [{f"{scope}.agent.{last}.model_name": "cli-model"}], str(tmp_path))
    resolved = resolve_agent_config(cfg, scope.rsplit(".", 1)[-1])
    assert resolved.agent.openai.model_name == "cli-model"
    row = next(row for row in explain_agent_config(resolved)["fields"] if row["field"] == "agent.openai.model_name")
    assert row["source"] == "startup override"


@pytest.mark.parametrize("override", [{"single.agent.openai.model_name": "@delete"},
                                      {"single.agent": {"cmd_timeout": 11}}])
def test_deleted_or_replaced_declarations_do_not_reappear(tmp_path, monkeypatch, override):
    """Ordered source tracking cannot resurrect a field deleted by a startup override."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    file = tmp_path / "settings.yaml"
    file.write_text("workflow: null\nsingle:\n  agent:\n    openai: {model_name: removed}\n")
    cfg = resolve_agent_config(get_config(str(file), [override], str(tmp_path)), "single")
    assert cfg.agent.openai.model_name != "removed"


def test_same_source_native_field_wins_and_descendant_provider_changes(tmp_path, monkeypatch):
    """A source-local native override wins while inherited generic connection reaches a new provider."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    file = tmp_path / "settings.yaml"
    file.write_text("workflow: null\nmulti:\n  global:\n    agent:\n      connection: {model_name: generic}\n      openai: {model_name: native}\n  sub:\n    agent: {model_type: anthropic}\n")
    cfg = get_config(str(file), workspace=str(tmp_path))
    assert resolve_agent_config(cfg, "global").agent.openai.model_name == "native"
    sub = resolve_agent_config(cfg, "sub")
    assert sub.agent.anthropic.model_name == "generic"
    assert sub.agent.openai.model_name == "native"


@pytest.mark.parametrize("child_override", [False, True])
def test_target_file_retains_descendant_declarations(tmp_path, monkeypatch, child_override):
    """Different target files inherit Super/Sub policy and preserve explicit target precedence."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GLOBAL_MODEL_NAME", "global-environment-model")
    parent_file = tmp_path / "parent.yaml"
    parent_file.write_text("workflow: null\nmulti:\n  super:\n    agent: {cmd_timeout: 17}\n    delegation: {max_subagents: 2}\n    launch: {loop: false}\n  sub:\n    agent: {cmd_timeout: 31}\n    prompts: {worker: parent-prompt}\n")
    parent = resolve_agent_config(get_config(str(parent_file), workspace=str(tmp_path)), "global")
    child_file = tmp_path / "child.yaml"
    child_file.write_text("workflow: null\n" + ("multi:\n  super:\n    agent: {cmd_timeout: 19}\n" if child_override else ""))
    monkeypatch.setenv("GLOBAL_MODEL_NAME", "changed-after-parent-loaded")
    token = LAUNCH_CONFIG.set(child_launch_config(parent))
    try:
        cfg = resolve_agent_config(get_config(str(child_file), workspace=str(tmp_path)), "super")
    finally:
        LAUNCH_CONFIG.reset(token)
    assert cfg.agent.cmd_timeout == (19 if child_override else 17)
    assert cfg.agent.openai.model_name == "global-environment-model"
    assert cfg.get_value("multi.super.delegation.max_subagents") == 2
    assert cfg.get_value("multi.super.launch.loop") is False
    sub = resolve_agent_config(cfg, "sub")
    assert sub.agent.cmd_timeout == 31
    assert sub.get_value("multi.sub.prompts.worker") == "parent-prompt"


def test_profile_and_targeted_startup_overrides_follow_child_file(tmp_path, monkeypatch):
    """Profile wins over a child file, while an explicitly targeted startup override wins over profile."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    parent = resolve_agent_config(get_config(None, [{"multi.super.agent.cmd_timeout": 23}], str(tmp_path)), "global")
    child = tmp_path / "child.yaml"
    child.write_text("workflow: null\nmulti:\n  super:\n    agent: {cmd_timeout: 17}\n")
    request = {"role": "super", "profile": {"super": {"agent": {"cmd_timeout": 19}}},
               "task_id": "task", "client_id": "client", "workspace_id": "ws", "instruction": "work",
               "execution_config": child_launch_config(parent)}
    request = ManagedWorkflowMixin._managed_launch_request(SimpleNamespace(_db_dir=str(tmp_path)), request)
    token = LAUNCH_CONFIG.set(request["launch_config"])
    try:
        cfg = resolve_agent_config(get_config(str(child), workspace=str(tmp_path)), "super")
    finally:
        LAUNCH_CONFIG.reset(token)
    assert cfg.agent.cmd_timeout == 23


@pytest.mark.parametrize("field", ["backend", "agent_models", "global_agent", "multi_agent", "model_type",
    "openai", "anthropic", "google_genai", "embed", "cli_backend", "conversation_summary", "loop_settings",
    "rate_limiter", "langfuse", "call_time_out", "cmd_timeout", "tool_block_log_count", "multi_agent_prompts",
    "global_agent_prompts", "tool_block_log_min_interval", "tool_block_log_max_interval"])
def test_removed_root_contracts_are_rejected(field):
    """Superseded input is rejected through the current schema without production migration aliases."""
    with pytest.raises(ValueError, match="Unknown configuration sections"):
        resolve_agent_config(Config({field: {}}), "single")


def test_declared_plugin_business_sections_are_accepted():
    """Strict framework ownership keeps an explicit extension boundary for business config."""
    cfg = Config({"application_business": {"mode": "test"}})
    with pytest.raises(ValueError, match="Unknown configuration sections"):
        validate_scopes(cfg)
    validate_scopes(cfg, config_sections=("application_business",))


@pytest.mark.parametrize("field", ["embed", "loop_settings"])
def test_sub_explicit_unsupported_settings_fail_and_shared_defaults_are_explained(field):
    """Sub cannot silently accept an execution capability it never consumes."""
    cfg = Config({"multi": {"sub": {"agent": {field: {}}}}})
    with pytest.raises(ValueError, match="does not support|do not support"):
        resolve_agent_config(cfg, "sub")
    cfg = Config({"common": {"agent": {field: {}}}})
    report = explain_agent_config(cfg, "sub")
    assert all(not row["applicable"] for row in report["fields"] if row["field"].startswith("agent." + field))


@pytest.mark.parametrize("source", ["file", "cli"])
def test_global_exit_setting_selects_same_interface(tmp_path, monkeypatch, source):
    """Interface selection consumes resolved launch settings for both file and CLI input."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    file = tmp_path / "config.yaml"
    file.write_text("workflow: null\n" + ("multi:\n  global:\n    launch: {exit_on_completion: true}\n" if source == "file" else ""))
    args = [str(tmp_path), "--agent-mode", "multi", "--config", str(file)]
    if source == "cli":
        args.append("--exit-on-completion")
    _, plan, _ = prepare_launch(LaunchRequest(**parse_launch_options(get_args(args))))
    assert plan.interface == "none"


@pytest.mark.parametrize("choice, starts", [(None, True), ("--loop", True), ("--no-loop", False)])
def test_global_message_respects_explicit_loop_choice(tmp_path, monkeypatch, choice, starts):
    """Message-triggered work remains available unless an operator explicitly disables it."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    file = tmp_path / "config.yaml"
    file.write_text("workflow: null\nmulti:\n  global:\n    launch: {loop_msg: configured-work}\n")
    args = [str(tmp_path), "--agent-mode", "multi", "--config", str(file), "--exit-on-completion"]
    if choice:
        args.append(choice)
    _, plan, _ = prepare_launch(LaunchRequest(**parse_launch_options(get_args(args))))
    assert ("chat configured-work" in plan.commands) is starts


def test_unprepared_langchain_status_reads_resolved_provider():
    """Status queries report configured values without preparing or contacting a model."""
    from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
    cfg = resolve_agent_config(Config({"single": {"agent": {"openai": {"model_name": "audit-model", "temperature": 0.4}}}}), "single")
    backend = object.__new__(UCAgentLangChainBackend)
    backend.config, backend.model = cfg, None
    assert backend.model_name() == "audit-model"
    assert backend.temperature() == 0.4


def test_private_task_storage_survives_recovery_without_public_credentials(tmp_path):
    """Task commits and archives reference protected launch inputs and fail if those inputs disappear."""
    marker = "fixture-private-launch-marker"
    task = {"role": "super", "task_id": "task", "client_id": "client", "created_at": 1,
            "cli_args_structured": {"execution_config": {"layers": [], "overrides": [{"common.agent.connection.api_key": marker}]}},
            "waiting_request": {"profile": {"super": {"agent": {"backend": {"custom": {"args": {"header": marker}}}}}}},
            "env": {"CUSTOM_CREDENTIAL": marker}, "resolved_command": ["ucagent", "--internal-super"]}
    store = TaskStore(tmp_path)
    store.save(agents={}, tasks={"tasks": {"task": task}}, workspaces={})
    store.archive(task)
    for path in [tmp_path / "tasks.json", tmp_path / "task_history/task/client/task.json"]:
        assert marker not in path.read_text()
    blobs = list((tmp_path / "private_launch").glob("*.json"))
    assert len(blobs) == 1
    assert blobs[0].stat().st_mode & 0o777 == 0o600
    assert blobs[0].parent.stat().st_mode & 0o777 == 0o700
    reopened = TaskStore(tmp_path)
    assert reopened.read("tasks.json", {})["tasks"]["task"] == task
    assert reopened.read("task_history/task/client/task.json", {}) == task
    blobs[0].unlink()
    with pytest.raises(ValueError, match="private launch configuration"):
        reopened.read("tasks.json", {})


def test_superseded_private_material_is_pruned_but_history_is_retained(tmp_path):
    """Cleanup follows committed references, preserving archived execution recovery."""
    store = TaskStore(tmp_path)
    task = {"role": "super", "task_id": "task", "client_id": "first", "cli_args_structured": {"value": 1}}
    store.save(agents={}, tasks={"tasks": {"task": task}}, workspaces={})
    store.archive(task)
    task = {**task, "client_id": "second", "cli_args_structured": {"value": 2}}
    store.save(agents={}, tasks={"tasks": {"task": task}}, workspaces={})
    assert len(list((tmp_path / "private_launch").glob("*.json"))) == 2
    store.save(agents={}, tasks={"tasks": {}}, workspaces={})
    assert len(list((tmp_path / "private_launch").glob("*.json"))) == 1
    assert store.read("task_history/task/first/task.json", {})["cli_args_structured"] == {"value": 1}


@pytest.mark.parametrize("context", [None, {"layers": [], "overrides": {}, "private": "fixture-secret"},
    {"layers": [{"source": "test", "kind": "file", "values": "fixture-secret"}], "overrides": []},
    {"layers": [], "overrides": ["fixture-secret"]}])
def test_private_launch_transport_rejects_malformed_material_without_echo(context):
    """Malformed private transport fails at the boundary without including credential-bearing input."""
    from ucagent.util.config import validate_launch_config
    with pytest.raises(ValueError, match="Invalid private launch") as error:
        validate_launch_config(context)
    assert "fixture-secret" not in str(error.value)


def test_explanation_reports_effective_message_triggered_loop(tmp_path, monkeypatch):
    """Explanation and actual Global startup agree when a message implicitly requests work."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    file = tmp_path / "config.yaml"
    file.write_text("multi:\n  global:\n    launch: {loop_msg: private-test-message}\n")
    report = explain_agent_config(get_config(str(file), workspace=str(tmp_path)), "global")
    rows = {row["field"]: row for row in report["settings"]}
    assert rows["multi.global.launch.loop"]["value"] is True
    assert rows["multi.global.launch.loop"]["source"] == str(file)
    assert rows["multi.global.launch.loop"]["derived_from"] == "multi.global.launch.loop_msg"
    assert rows["multi.global.launch.loop_msg"]["value"] == "<redacted>"
