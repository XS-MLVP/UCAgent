"""Build a child command from resolved task settings and executor-provided endpoints."""
import json
import os
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from ucagent.core.task.launch import LaunchConfiguration, TaskEnvironment, normalize_launch_mode as _normalize_launch_mode


def _split_master_spec(spec: str) -> Tuple[str, str]:
    parts = spec.strip().split()
    if not parts:
        return "", ""
    host_port = parts[0]
    access_key = parts[1] if len(parts) > 1 else ""
    return host_port, access_key


def _launch_env_reference_key(value: Any) -> str:
    match = re.match(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$", str(value or "").strip())
    return match.group(1) if match else ""


def _resolve_launch_env_references(values: Dict[str, Any], base_env: Dict[str, Any]) -> Dict[str, str]:
    raw_values = {
        str(key): str(value)
        for key, value in (values or {}).items()
        if str(key).strip()
    }
    base_values = {str(key): str(value) for key, value in (base_env or {}).items()}
    resolved: Dict[str, str] = {}

    def resolve_key(key: str, seen: set) -> Optional[str]:
        if key in resolved:
            return resolved[key]
        if key not in raw_values:
            return base_values.get(key)
        value = raw_values[key]
        ref_key = _launch_env_reference_key(value)
        if not ref_key:
            resolved[key] = value
            return value
        if ref_key in seen:
            resolved[key] = value
            return value
        ref_value = resolve_key(ref_key, seen | {key})
        if ref_value is None:
            resolved[key] = value
            return value
        resolved[key] = ref_value
        return ref_value

    for key in raw_values:
        resolve_key(key, set())
    return resolved


def launch_environment(req, defaults):
    """Resolve per-task substitutions for configuration preview and execution without changing Master."""
    env = os.environ.copy()
    env_updates = dict(defaults)
    overrides = TaskEnvironment(env=req.get("env", {})).env
    env_updates.update(_resolve_launch_env_references(overrides, {**env, **env_updates}))
    env.update({str(k): str(v) for k, v in env_updates.items()})
    if req.get("client_launch"):
        for name, value in req.get("task_environment", {}).items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        import ucagent
        package = str(pathlib.Path(ucagent.__file__).resolve().parents[1])
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys([package, *filter(None, env.get("PYTHONPATH", "").split(os.pathsep))]))
    return env


def environment_entries(cfg):
    """Resolve declarations in order for preview, process defaults and cluster export."""
    entries = cfg.get_value("launch.default_env", [])
    if isinstance(entries, list):
        entries = [item.as_dict() if hasattr(item, "as_dict") else item for item in entries]
    current = os.environ.copy()
    for entry in LaunchConfiguration(default_env=entries).default_env:
        if isinstance(entry, str):
            yield entry, None, "", current.get(entry, "")
            continue
        key, value = next(iter(entry.items()))
        raw = str(value)
        reference = _launch_env_reference_key(raw)
        resolved = current.get(reference, "").strip() if reference else raw.strip()
        if resolved:
            current[key] = resolved
        yield key, raw, reference, resolved


def default_environment(cfg) -> Dict[str, str]:
    """Apply only available defaults. Inherited names remain in the process environment."""
    return {key: resolved for key, raw, _, resolved in environment_entries(cfg)
            if raw is not None and resolved}


def build_command(
    req: Dict[str, Any],
    prepared: Dict[str, Any],
    cmd_api: Dict[str, Any],
    master_host: str, *, cli_path, archive_url, cluster_host, tcp, port, access_key, password, environment,
) -> Tuple[List[str], Dict[str, str]]:
    """Build the child Agent CLI command and resolve its environment from launch settings."""
    import ucagent
    cli_path = cli_path or os.path.join(os.path.dirname(ucagent.__file__), "__main__.py")
    workspace_dir = prepared["workspace_dir"]
    launch_mode = _normalize_launch_mode(req.get("launch_mode", "process"))
    if req.get("use_zip_workspace", True):
        archive_ref = str(req.get("task_id") or req.get("workspace_id") or "").strip()
        workspace_arg = archive_url(archive_ref, launch_mode, master_host)
    else:
        workspace_arg = workspace_dir
    argv = [sys.executable, cli_path, workspace_arg, prepared["dut_name"]]

    def add_flag(flag: str, enabled: Any) -> None:
        if enabled:
            argv.append(flag)

    def add_value(flag: str, value: Any) -> None:
        if value is None:
            return
        if isinstance(value, str) and not value.strip():
            return
        argv.extend([flag, str(value)])

    def add_list(flag: str, values: List[Any]) -> None:
        for value in values or []:
            add_value(flag, value)

    add_flag("--internal-super", req.get("agent_role") == "super")
    add_flag("--internal-switch-config", req.get("switch_config"))
    if req.get("agent_role") != "super":
        add_value("--agent-mode", req.get("agent_mode"))
        if req.get("agent_mode") == "multi":
            add_value("--task-name", req.get("task_name"))
            if "preparation" in req:
                add_value("--prepare-options", json.dumps(req["preparation"]))
    add_value("--config", req.get("config"))
    add_list("--plugin", req.get("plugin", []))
    add_list("--application", req.get("applications", []))
    add_value("--workspace-base", req.get("workspace_base"))
    add_value("--template-dir", req.get("template_dir"))
    add_flag("--template-overwrite", req.get("template_overwrite"))
    add_list("--template-cfg-override", req.get("template_cfg_override", []))
    add_value("--output", req.get("output"))

    override = req.get("override") or {}
    if override:
        override_str = ",".join(f"{k}={v!r}" for k, v in override.items())
        add_value("--override", override_str)
    if req.get("applications") == []:
        add_value("--override", "applications=[]")
    if req.get("plugin") == []:
        add_value("--override", "plugin.selectors=[]")

    add_flag("--stream-output", req.get("stream_output"))
    add_flag("--human", req.get("human"))
    add_value("--interaction-mode", req.get("interaction_mode"))
    if req.get("force_todo") is not None:
        argv.append("--force-todo" if req["force_todo"] else "--no-force-todo")
    if req.get("use_todo_tools") is not None:
        argv.append("--use-todo-tools" if req["use_todo_tools"] else "--no-use-todo-tools")
    add_flag("--emulate-config", req.get("emulate_config"))
    if req.get("use_skill") is True:
        argv.append("--use-skill")
    elif req.get("use_skill") is False:
        argv.append("--no-use-skill")
    if req.get("extra_skill_path"):
        add_value("--extra-skill-path", req.get("extra_skill_path"))
    add_value("--seed", req.get("seed"))
    add_flag("--tui", req.get("tui"))
    web_console = req.get("web_console")
    if web_console is True:
        # Use cmd_api password when web console is enabled without explicit config
        argv.append("--web-console")
    elif isinstance(web_console, str) and web_console.strip():
        # Check if password is already provided in the web_console spec (format: [ip[:port]] [password])
        web_console_spec = web_console.strip()
        if " " not in web_console_spec:  # no password provided, add cmd_api password
            web_console_spec = f"{web_console_spec} {cmd_api['password']}"
        add_value("--web-console", web_console_spec)
    web_terminal = req.get("web_terminal")
    if web_terminal is True:
        argv.append("--web-terminal")
    elif isinstance(web_terminal, str):
        add_value("--web-terminal", web_terminal)
    add_value("--sys-tips", req.get("sys_tips"))
    add_list("--ex-tools", req.get("ex_tools", []))
    if req.get("no_embed_tools") is not None:
        if req.get("no_embed_tools") is True:
            argv.append("--no-embed-tools")
        else:
            add_value("--no-embed-tools", "false")
    if req.get("loop") is not None:
        argv.append("--loop" if req["loop"] else "--no-loop")
    add_value("--loop-msg", req.get("loop_msg"))
    add_flag("--log", req.get("log"))
    add_value("--log-file", req.get("log_file"))
    add_value("--msg-file", req.get("msg_file"))
    add_flag("--mcp-server", req.get("mcp_server"))
    add_flag("--mcp-server-no-file-tools", req.get("mcp_server_no_file_tools"))
    add_value("--mcp-server-host", req.get("mcp_server_host"))
    if req.get("mcp_server_port") is not None:
        add_value("--mcp-server-port", req.get("mcp_server_port"))
    if req.get("force_stage_index") is not None:
        add_value("--force-stage-index", req.get("force_stage_index"))
    if req.get("no_write"):
        argv.append("--no-write")
        argv.extend([str(v) for v in req.get("no_write", [])])
    add_value("--gen-instruct-file", req.get("gen_instruct_file"))
    add_value("--backend", req.get("backend"))
    add_list("--append-py-path", req.get("append_py_path", []))
    add_list("--ref", req.get("ref", []))
    add_list("--skip", req.get("skip", []))
    add_list("--unskip", req.get("unskip", []))
    add_list("--icmd", req.get("icmd", []))
    add_flag("--no-history", req.get("no_history"))
    add_flag("--enable-context-manage-tools", req.get("enable_context_manage_tools"))
    if req.get("exit_on_completion") is not None:
        argv.append("--exit-on-completion" if req["exit_on_completion"] else "--no-exit-on-completion")
    add_value("--client-id", req.get("client_id"))
    raw_meta = req.get("meta") or {}
    if isinstance(raw_meta, dict):
        for key, value in raw_meta.items():
            meta_key = str(key or "").strip()
            if not meta_key:
                continue
            if isinstance(value, (dict, list, tuple)):
                meta_value = json.dumps(value, ensure_ascii=False)
            elif value is None:
                meta_value = ""
            else:
                meta_value = str(value)
            add_value("--meta", f"{meta_key}={meta_value}")
    elif isinstance(raw_meta, list):
        for item in raw_meta:
            text = str(item or "").strip()
            if "=" in text:
                add_value("--meta", text)

    master_spec = (req.get("master") or "").strip()
    if not master_spec and not req.get("worker"):
        if not tcp:
            raise ValueError("Current master has no TCP listener; cannot auto-connect launched task")
        launch_mode = _normalize_launch_mode(req.get("launch_mode", "process"))
        master_host_for_task = str(master_host or "").strip() or cluster_host(launch_mode)
        host_port = f"{master_host_for_task}:{port}"
        if access_key:
            master_spec = f"{host_port} {access_key}"
        else:
            master_spec = host_port
    host_port, key = _split_master_spec(master_spec)
    if host_port:
        argv.extend(["--master", host_port])
        if key:
            argv.append(key)

    export_cmd_spec = req.get("export_cmd_api")
    if not export_cmd_spec:
        export_cmd_spec = f"{cmd_api['host']}:{cmd_api['port']} {cmd_api['password']}"
    add_value("--export-cmd-api", export_cmd_spec)
    add_value("--web-console-capture-path", req.get("web_console_capture_path"))

    argv.extend([str(v) for v in req.get("extra_args", []) if str(v).strip()])

    env = environment(req)
    if req.get("application_sources"):
        from ucagent.core.plugins import load_plugins, pinned_application_sources
        from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
        sources = pinned_application_sources(env)
        for item in load_plugins(req["application_sources"], check_dependencies=False):
            sources[item.plugin.name] = str(pathlib.Path(item.source).resolve()) if item.python_import_root is not None else item.selector
        env[CONFIG_APPLICATION_SOURCES_ENV] = json.dumps(sources)
    if access_key and not req.get("worker"):
        env["UCAGENT_WORKSPACE_ARCHIVE_KEY"] = access_key
    if password and not req.get("worker"):
        env["UCAGENT_WORKSPACE_ARCHIVE_PASSWORD"] = password
    return argv, env
