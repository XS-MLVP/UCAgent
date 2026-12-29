"""Super resume policy shared by every management transport."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

import yaml

from ucagent.core.agent.settings import AgentSettings, launch_settings, resolve_agent_config, scope_declarations
from ucagent.core.agent.stages import stage_plan_digest
from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings
from ucagent.core.task.contracts import MAX_PARALLEL_SUBS, StageReceipt, StrictContract, SubConcurrency
from ucagent.core.task.result import validate_accepted_stages
from ucagent.util.config import Config, flatten_config_values, _merge_config_file
from ucagent.util.config_references import ConfigFileRender
from ucagent.util.progress import read_progress, runtime_progress_path


FIELDS = {
    "backend": "multi.super.agent.backend.key_name",
    "sub_backend": "multi.sub.agent.backend.key_name",
    "model": "multi.super.agent.connection.model_name",
    "sub_model": "multi.sub.agent.connection.model_name",
    "max_subs": "multi.super.delegation.max_parallel_subs",
    "loop": "multi.super.execution.loop",
    "exit_on_completion": "multi.super.execution.exit_on_completion",
    "embed_tools": "multi.super.execution.embed_tools",
}
_AGENT_FIELDS = {"backend.key_name", "model_type", "connection.model_name", "call_time_out", "cmd_timeout",
                 "recursion_limit", "cli_backend.context_size", "loop_settings.max_loop_retry",
                 "loop_settings.retry_delay_start", "loop_settings.retry_delay_end", "loop_settings.loop_alive_time"}
_AGENT_FIELDS.update(f"{provider}.{field}" for provider in ("openai", "anthropic", "google_genai")
                     for field in ("model_name", "temperature", "max_tokens", "top_p"))
_SCOPES = ("common.agent", "multi.super.agent", "multi.sub.agent")
ALLOWED = set(FIELDS.values()) | {
    f"{scope}.{field}" for scope in _SCOPES for field in _AGENT_FIELDS
    if scope != "multi.sub.agent" or not field.startswith("loop_settings.")
}

# Inheritance and edit permission are independent. Keep fixed execution values in
# private launch material and in the protected digest. Never replay credentials,
# endpoint definitions or arbitrary backend/plugin configuration as overrides.
_FIXED_FIELDS = flatten_config_values(AgentSettings().model_dump(include={
    "cli_backend", "session", "conversation_summary", "rate_limiter",
    "tool_block_log_count", "tool_block_log_min_interval", "tool_block_log_max_interval",
}))
_FIXED = {f"{scope}.{field}" for scope in _SCOPES for field in (
    *_FIXED_FIELDS, "openai.api_mode", "openai.reasoning_effort", "openai.responses_probe_timeout"
)} - ALLOWED
_INHERITED = ALLOWED | _FIXED


def _fingerprinted(key):
    # Fixed fields are explicitly non-secret, including numeric token limits.
    return key in _FIXED or not any(part in key.lower() for part in ("api_key", "password", "secret", "token", "credential"))


def resume_projection(state, patch):
    """Replay the verified snapshot on admission, dispatch and worker startup."""
    inherited = {**state["values"], **patch}
    # Clear undeclared role overrides so they cannot shadow inherited values.
    return sorted(_INHERITED - inherited.keys()), inherited


def pinned_execution_settings(cfg):
    """Compare queued restarts using the execution values that the worker will inherit."""
    return {key: cfg.get_value(key) for key in _INHERITED}


def validate_resume_settings(base, current):
    """Reject drift before replacing an execution, without exposing private arguments."""
    changed = sorted(key for key in _FIXED if base["unchanged"].get(key) != current["unchanged"].get(key))
    if changed:
        raise ValueError("Restore the original execution settings before resuming: " + ", ".join(changed))
    if current["protected"] != base["protected"] or current["plan"] != base["plan"]:
        raise ValueError("Business configuration changed. Restore the original inputs, stage plan and protected settings.")


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _merge_settings(patch, layer):
    """A new connection model supersedes older native names in that scope only."""
    for path in _SCOPES:
        scope = path + "."
        model = layer.get(scope + "connection.model_name")
        if model:
            for provider in ("openai", "anthropic", "google_genai"):
                key = f"{scope}{provider}.model_name"
                if key in patch and key not in layer:
                    patch[key] = model
    patch.update(layer)


def snapshot(cfg, req):
    """Pin reusable execution settings, keeping credentials and generated execution data out."""
    values = flatten_config_values(cfg.as_dict())
    patch = {key: value for key, value in values.items() if key in _FIXED}
    for scope in _SCOPES:
        for layer in scope_declarations(cfg, scope):
            fields = flatten_config_values(layer["values"], scope)
            _merge_settings(patch, {k: v for k, v in fields.items() if k in ALLOWED})
    patch["runtime_options.agent_model_enabled"] = values.get("runtime_options.agent_model_enabled", True)
    launch = launch_settings(cfg)
    for name in ("loop", "exit_on_completion", "embed_tools"):
        patch[FIELDS[name]] = getattr(launch, name)
    patch[FIELDS["max_subs"]] = cfg.get_value(FIELDS["max_subs"], DelegationSettings.model_fields["max_parallel_subs"].default)
    # The stage plan has its own fingerprint. Host and per-execution values are
    # resolved afresh. Clearing an optional leaf can leave an empty container.
    transient = ("agent.", "agent_run.", "global.", "single.", "deployment.", "management.", "services.", "ui.", "logging.",
                 "tui.", "_temp_cfg.", "plugin.search_paths", "multi.super.execution.loop_msg",
                 "stage.", "mission.prompt.")
    locked = {k: v for k, v in values.items() if k not in ALLOWED and not k.startswith(transient)
              and k not in {"stage", "include", "seed", "runtime_options.agent_model_enabled"}
              and not (v == {} and any(field.startswith(k + ".") for field in _INHERITED))}
    # Compare repeated declarations without publishing private values or fingerprinting secrets.
    unchanged = {k: _digest(v) for k, v in values.items() if k not in ALLOWED and not k.startswith(
        ("agent.", "agent_run.", "_temp_cfg.")) and _fingerprinted(k)}
    output = req.get("client_launch", {}).get("task_options", {}).get("output") or req.get("output")
    public = {name: patch[path] for name, path in FIELDS.items() if path in patch}
    client = req.get("client_launch", {})
    # Prepared Super log settings own the decision on every restart, including explicit off.
    if "output_logs" in req:
        public["log"] = bool(req["output_logs"])
    else:
        options = client or req
        public["log"] = bool(options.get("log") or options.get("log_file") or options.get("msg_file"))
    for prefix, resolved in (("", cfg), ("sub_", resolve_agent_config(cfg, "sub"))):
        provider = resolved.get_value("agent.model_type")
        public[prefix + "backend"] = resolved.get_value("agent.backend.key_name")
        public[prefix + "model"] = resolved.get_value(f"agent.{provider}.model_name")
    return {"values": patch, "protected": _digest(locked), "plan": stage_plan_digest(cfg),
            "unchanged": unchanged, "public": public, "output": output}


class _PublicSettings(StrictContract):
    """Only these effective settings can appear in a review or preview."""
    backend: str
    sub_backend: str
    model: str | None
    sub_model: str | None
    max_subs: SubConcurrency
    loop: bool
    exit_on_completion: bool
    embed_tools: Literal["auto", "on", "off"]
    log: bool


_Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class _ResumeState(StrictContract):
    values: dict[str, Any]
    protected: _Digest
    plan: _Digest
    unchanged: dict[str, _Digest]
    public: _PublicSettings
    output: str | None


def public_settings(state):
    """Validate saved settings before presenting or using them as a restart base."""
    snapshot = _ResumeState.model_validate(state)
    values = snapshot.values
    permission = "runtime_options.agent_model_enabled"
    public = snapshot.public.model_dump()
    if (values.keys() - _INHERITED - {permission} or type(values.get(permission)) is not bool
            or {key: _digest(values[key]) for key in values.keys() & _FIXED}
            != {key: snapshot.unchanged[key] for key in snapshot.unchanged.keys() & _FIXED}
            or any(path not in values or type(values[path]) is not type(public[name])
                   or values[path] != public[name]
                   for name, path in FIELDS.items() if name in {"max_subs", "loop", "exit_on_completion", "embed_tools"})):
        raise ValueError("Invalid effective Super settings. Restore the task launch record.")
    return public


def parent_id(task):
    """A rejected, cancelled or uninitialized execution must not become the next base."""
    if task and task.get("agent_role") == "super":
        if not task.get("resume_ready") and task.get("evidence_status") != "accepted":
            return task.get("cli_args_structured", {}).get("resume_parent")
        return None
    if task and task.get("task_outcome") == "cancelled":
        return task.get("resume_client_id")


def stage_choices(task, workspace):
    """Use the saved cursor and actual acceptances. Never authorize a forward jump."""
    saved = read_progress(runtime_progress_path(workspace))
    records = saved.get("stages_info", {})
    cursor = saved.get("stage_index", 0)
    if not isinstance(records, dict) or type(cursor) is not int or cursor < 0:
        raise ValueError("Invalid saved stage progress")
    multi = saved.get("multi_agent", {})
    if not isinstance(multi, dict) or type(saved.get("all_completed", False)) is not bool:
        raise ValueError("Invalid saved Super progress")
    completed = task.get("evidence_status") == "accepted" or (
        saved.get("all_completed") is True and not multi.get("pending_submission"))
    if records:
        if cursor > len(records) or set(records) != {str(i) for i in range(len(records))}:
            raise ValueError("Invalid saved stage history")
        allowed = []
        for i in range(len(records)):
            row = records[str(i)]
            if not isinstance(row, dict) or any(type(row.get(flag)) is not bool for flag in ("is_completed", "is_skipped")):
                raise ValueError("Invalid saved stage history")
            if not row["is_skipped"] and (i == cursor or (i < cursor and row["is_completed"])):
                allowed.append(i)
    else:
        if cursor or saved.get("all_completed"):
            raise ValueError("Missing saved stage history")
        if completed:
            rows = task.get("stages")
            if not isinstance(rows, list):
                raise ValueError("Missing accepted stage receipts")
            receipts = [StageReceipt.model_validate(row) for row in rows]
            validate_accepted_stages(receipts)
            allowed = [stage.index for stage in receipts if stage.completed and not stage.skipped]
        else:
            allowed = [0]
    return {"stage_required": completed, "stage_choices": allowed}


def _validate_changes(changes):
    errors = []
    for key, value in changes.items():
        if key not in ALLOWED:
            errors.append(key + " is not adjustable")
        elif key == FIELDS["max_subs"] and (type(value) is not int or not 1 <= value <= MAX_PARALLEL_SUBS):
            errors.append(f"max_subs must be an integer in 1..{MAX_PARALLEL_SUBS}")
        elif key == FIELDS["embed_tools"]:
            if value not in ("auto", "on", "off"):
                errors.append(key + " must be auto, on or off")
        elif ".execution." in key and type(value) is not bool:
            errors.append(key + " must be a boolean")
        elif key.endswith((".model_name", ".key_name", ".model_type")) and (
                not isinstance(value, str) or not value.strip() or value.startswith("@")):
            errors.append(key + " must be a nonempty name")
        elif key.endswith((".max_tokens", ".recursion_limit", ".context_size", ".max_loop_retry")):
            if type(value) is not int or value < 1:
                errors.append(key + " must be a positive integer")
        elif key.endswith(".call_time_out"):
            if type(value) is not int or value < 0:
                errors.append(key + " must be a nonnegative integer")
        elif key.endswith(".cmd_timeout") and value in ("off", "none", "disabled"):
            continue
        elif key.endswith((".temperature", ".top_p", ".cmd_timeout", ".retry_delay_start", ".retry_delay_end", ".loop_alive_time")):
            if (type(value) not in (int, float) or (type(value) is float and not isfinite(value))
                    or value < 0 or (key.endswith(".top_p") and value > 1)):
                errors.append(key + " is outside its numeric range")
    return errors


def _changed(fields, state):
    """Accept redundant declarations of the same immutable value without applying them."""
    return {k: v for k, v in fields.items() if k in ALLOWED or state["unchanged"].get(k) != _digest(v)}


def prepare_resume(body, original, workspace, environment, *, cfg):
    """Validate the entire proposed change before charging, archiving or acquiring a lease."""
    saved = original["cli_args_structured"]
    state = saved.get("resume_state")
    settings = public_settings(state)
    local = bool(body.get("client_launch"))
    initial = saved.get("client_launch", {}).get("task_options", {})
    fixed = saved.get("resume_fixed")
    if fixed is None:
        fixed = [{k: v for k, v in layer.items() if k not in ALLOWED and k not in {
            "multi.super.execution.loop_msg", "runtime_options.agent_mode", "plugin.search_paths"}}
            for layer in initial.get("cfg_override", ())]
    changes = {}
    errors = []
    log = body.pop("log", settings["log"])
    if local:
        client = body["client_launch"]
        opts = client["task_options"]
        if client.get("applications") != saved.get("applications"):
            errors.append("applications are not adjustable")
        if client.get("plugin_selectors") is not None and list(client["plugin_selectors"]) != saved.get("plugin", []):
            errors.append("plugins are not adjustable")
        if opts.get("output") is not None and opts["output"] != saved["effective_settings"]["output"]:
            errors.append("output is not adjustable")
        for key in ("stage_skip_list", "stage_unskip_list", "template_dir", "template_cfg", "reference_files",
                    "guide_doc_path", "no_write_targets", "ex_tools", "sys_tips"):
            if opts.get(key) and opts[key] != initial.get(key):
                errors.append(key + " is not adjustable")
        transport = []
        decoder = Config()
        for patch in opts.get("cfg_override") or []:
            for key, value in flatten_config_values(patch).items():
                if (key == "runtime_options.agent_mode" and value == "multi") or key == "plugin.search_paths":
                    continue
                if key.startswith(("ui.", "logging.", "services.mcp.", "services.web_terminal.")) or key in {
                        "services.cmd.enabled", "services.cmd.host", "services.cmd.port"}:
                    transport.append({key: value})
                else:
                    if isinstance(value, str) and "@@" in value and not value.startswith("@base64:"):
                        try:
                            value = decoder._unescape_override_string(value)
                        except ValueError:
                            pass
                    changes[key] = value
        opts["cfg_override"] = transport
    changes.update(flatten_config_values(body.pop("override", {})))
    for name, path in FIELDS.items():
        if name in body:
            changes[path] = body.pop(name)
    permission = "runtime_options.agent_model_enabled"
    if permission in changes and (changes[permission] is False or (
            changes[permission] is True and state["values"][permission] is True)):
        enabled = changes.pop(permission)
    else:
        enabled = state["values"][permission]
    changes = _changed(changes, state)
    errors.extend(_validate_changes(changes))
    choices = stage_choices(original, workspace)
    stage = body.get("force_stage_index")
    if stage is None and choices["stage_required"]:
        errors.append("Completed Super requires --from-stage (0 starts from the beginning)")
    elif stage is not None and stage not in choices["stage_choices"]:
        errors.append("force_stage_index must select the current or a completed stage")
    message = body.pop("instruction", None)
    reload = body.pop("reload_config", False)
    config = body.pop("config", None)
    if errors:
        raise ValueError(" / ".join(sorted(errors)))
    patch = {k: v for k, v in state["values"].items() if k in ALLOWED}
    source = saved.get("resume_config") or saved.get("config")
    if config or reload:
        source = config or source
        if not source:
            raise ValueError("No saved configuration file to reload")
        source = str((Path(workspace) / Path(source).expanduser()).resolve(strict=True))
        overlay = Config()
        renderer = ConfigFileRender(environment=environment, context={
            "WORKSPACE": str(workspace), "DUT": original["dut_name"], "OUT": saved["effective_settings"]["output"]})
        if saved.get("source_config") and Path(source).is_relative_to(Path(workspace)):
            renderer.staged_root = Path(workspace)
        try:
            _merge_config_file(overlay, source, [], renderer)
        except (yaml.YAMLError, ValueError, TypeError, AssertionError, AttributeError) as exc:
            raise ValueError("Invalid configuration file. Check its YAML and references.") from exc
        supplied = flatten_config_values(overlay.as_dict())
        # Re-reading the original source is also checked against the resolved protected digest.
        invalid = _changed(supplied, state).keys() - ALLOWED
        if source == saved.get("config"):
            invalid &= _FIXED
        if invalid:
            raise ValueError("Configuration fields are not adjustable: " + ", ".join(sorted(invalid)))
        supplied = {k: v for k, v in supplied.items() if k in ALLOWED}
        if errors := _validate_changes(supplied):
            raise ValueError(" / ".join(sorted(errors)))
        # Elide redundant names only after validating the supplied types.
        _merge_settings(patch, {k: v for k, v in supplied.items() if k not in patch or v != patch[k]})
    _merge_settings(patch, changes)
    patch[permission] = enabled
    if log:
        from ucagent.util.log_files import task_log_settings
        options = saved.get("client_launch") or saved
        if saved.get("submission_source") == "web" and not saved.get("output_logs"):
            # A disabled execution has no derived filenames. Re-enabling should
            # use the Web operator's names, even when the default switch is off.
            from ucagent.core.configuration.resolver import web_options
            options = web_options(cfg)
        body["output_logs"] = saved.get("output_logs") or task_log_settings(workspace, original["task_id"], options)
    else:
        body["output_logs"] = {}
    if state["output"]:
        body["output"] = state["output"]
    body.update(resume_fixed=[layer for layer in fixed if layer], resume_patch=patch,
                resume_parent=original["client_id"], resume_config=source, resume_message=message)
