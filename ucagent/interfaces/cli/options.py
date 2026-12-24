"""Translate CLI syntax into normalized task options and launch intent."""

import argparse
import os
import shlex
import sys
from pathlib import Path
from typing import Any, List, Optional
import yaml

from ucagent.interfaces.cli.arguments import OverrideDict, OverrideValues, get_list_from_str, parse_reference_files
from ucagent.util.functions import append_python_path
from ucagent.util.config import LAUNCH_CONFIG, discovery_overrides, flatten_config_values, get_config
from ucagent.util.workspace_identity import read_workspace_identity, workspace_entry_path
from ucagent.core.agent.mode import agent_role
from ucagent.core.plugins import task_application_selectors
from ucagent.core.agent.settings import agent_scope, scope_path


def _append_override(overrides: Optional[OverrideValues], key: str, value: Any) -> List[OverrideDict]:
    """Append one explicit override without changing earlier precedence."""
    if overrides is None:
        result: List[OverrideDict] = []
    elif isinstance(overrides, list):
        result = list(overrides)
    else:
        result = [overrides]
    result.append({key: value})
    return result


def parse_launch_options(args) -> dict:
    """Map parsed flags to shared launch data without preparing files or constructing an Agent."""
    agent_mode = getattr(args, "agent_mode", None)
    task_overrides = list(args.override or [])
    if any(key == "agent_run" or key.startswith("agent_run.") for item in task_overrides for key in item):
        raise ValueError("agent_run is reserved for internal launches. Select the workflow with --agent-mode.")
    temporary_prefix = None
    create_workspace = False
    create_dut = False
    if args.emulate_config:
        if args.config is None:
            print("Error: --emulate-config requires --config argument")
            sys.exit(1)
        temporary_prefix = "ucagent_emulate_"
        args.workspace = None
        args.dut = "DUT_TEST"
        create_dut = True
    internal_super = getattr(args, "internal_super", False)
    global_session = getattr(args, "global_session", False)
    if global_session:
        if internal_super:
            raise ValueError("Global cannot run as an internal worker")
        args.override = _append_override(args.override, "agent_run.agent_role", "global")
    elif internal_super:
        if agent_mode is not None:
            raise ValueError("Internal Super launches must not specify --agent-mode")
        args.override = _append_override(args.override, "runtime_options.agent_mode", "multi")
        args.override = _append_override(args.override, "agent_run.agent_role", "super")
    elif agent_mode is not None:
        args.override = _append_override(args.override, "runtime_options.agent_mode", agent_mode)
    if temporary_prefix is None:
        if args.workspace and (args.workspace.endswith(".tar.gz") or args.workspace.startswith(("http://", "https://"))):
            create_workspace = False
        else:
            args.workspace = str(workspace_entry_path(args.workspace))
            create_workspace = True
    # Role-scoped flags must be decoded against the task being resumed. A granted
    # worker already carries its own authoritative identity and configuration.
    identity = None
    roots = []
    config = args.config
    if create_workspace and not global_session and not internal_super and LAUNCH_CONFIG.get() is None:
        candidate = read_workspace_identity(args.workspace)
        if candidate and candidate["kind"] == "workflow":
            identity = candidate
            if not identity.get("prepared"):
                raise ValueError("Task preparation is incomplete. Retry preparation or create a new task.")
            mode = identity["agent_mode"]
            explicit = [flatten_config_values(item) for item in args.override or ()]
            if args.dut != identity["dut"] or any(
                    item.get("runtime_options.agent_mode", mode) != mode for item in explicit):
                raise ValueError("The task mode and DUT must match the existing workspace")
            saved = identity.get("launch", {})
            config = config or saved.get("config")
            args.override = _append_override(args.override, "runtime_options.agent_mode", mode)
            roots = [str(Path(source).parent) for source in saved.get("application_sources", ())
                     if Path(source).is_absolute()]
    discovery = get_config(config, discovery_overrides(args.override), args.workspace, discovery=True)
    if identity and roots:
        from ucagent.core.plugins import configured_plugin_search_paths
        paths = list(dict.fromkeys([*roots, *map(str, configured_plugin_search_paths(discovery))]))
        args.override = _append_override(args.override, "plugin.search_paths", paths)
        discovery = get_config(config, discovery_overrides(args.override), args.workspace, discovery=True)
    role = agent_role(discovery)
    scope = scope_path(agent_scope(discovery))
    configured_apps = task_application_selectors(discovery, args.applications, identity=identity,
                                                  config_file=args.config, global_session=global_session)
    applications = configured_apps if identity else args.applications
    has_startup_workflow = bool(configured_apps)
    if discovery.get_value("agent_run.agent_role", None) is not None and not internal_super and not global_session:
        raise ValueError("agent_run.agent_role is reserved for internal Super launches; use --agent-mode multi")
    if internal_super and not all(discovery.get_value("agent_run." + key, None) for key in ("task_id", "workspace_id", "client_id", "result_path")):
        raise ValueError("Internal Super launches require agent_run.task_id/workspace_id/client_id and agent_run.result_path")
    agent_mode = discovery.get_value("runtime_options.agent_mode", "single")
    if args.task_name is not None:
        if not has_startup_workflow or args.dut is None or internal_super:
            raise ValueError("--task-name requires a DUT and a task workflow")
        from ucagent.util.workspace_identity import validate_task_name
        validate_task_name(args.task_name)
    if args.prepare_options is not None and (not has_startup_workflow or args.dut is None or internal_super):
        raise ValueError("--prepare-options requires a DUT and a task workflow")
    if args.source is not None and (internal_super):
        raise ValueError("--source is for creating a new workflow task")
    if role == "super" and args.dut is None:
        raise ValueError("Multi executes one workflow and requires a DUT and --source. Use ucagent global WORKSPACE for orchestration.")
    if args.dut is None and role == "global":
        if has_startup_workflow:
            raise ValueError("A startup application requires a DUT name")
        args.dut = "mission"
    if args.dut is None or (args.workspace is None and temporary_prefix is None):
        argparse.ArgumentParser(prog="ucagent").error("the following argument is required: dut")
    # Prepare initial commands
    init_cmds = []
    if getattr(args, 'web_terminal', None) is not None:
        extra_web_term_opts = ""
        addr_part = args.web_terminal.strip()
        passwd_part = ""
        if " " in addr_part:
            addr_part, passwd_part = addr_part.split(" ", 1)
            passwd_part = passwd_part.strip()
        if passwd_part:
            extra_web_term_opts += f" --passwd {shlex.quote(passwd_part)}"
        if addr_part == "":
            init_cmds += [f"terminal_api_start{extra_web_term_opts}".strip()]
        elif ":" in addr_part:
            t_host, t_port = addr_part.rsplit(":", 1)
            init_cmds += [f"terminal_api_start {t_host} {t_port}{extra_web_term_opts}"]
        else:
            init_cmds += [f"terminal_api_start {addr_part}{extra_web_term_opts}"]

    profiles = discovery.get_value("launch.profiles", {})
    profile_names = profiles.as_dict() if hasattr(profiles, "as_dict") else profiles
    max_parallel_subs = getattr(args, "max_parallel_subs", None)
    if max_parallel_subs is not None:
        if not 1 <= max_parallel_subs <= 128:
            raise ValueError("--max-subs requires an integer in 1..128")
        if (args.agent_mode if global_session else agent_mode) == "single":
            raise ValueError("--max-subs requires multi-agent execution")
        if role == "global":
            for name in profile_names:
                args.override = _append_override(args.override, f"launch.profiles.{name}.super.delegation.max_parallel_subs", max_parallel_subs)
        else:
            args.override = _append_override(args.override, "multi.super.delegation.max_parallel_subs", max_parallel_subs)
    if role == "global":
        child_no_embed_tools = args.no_embed_tools
        from ucagent.core.task.profiles import is_protected_override
        # Explicit profile settings belong to the workflow. The controller's
        # own model permission must never be copied into those profiles.
        inherited = {key: value for item in task_overrides for key, value in item.items()
                     if not is_protected_override(key)
                     and key != "runtime_options.agent_model_enabled"
                     and key.partition(".")[0] not in {"agent", "common", "single", "multi"}}
        if args.output is not None:
            inherited["output"] = args.output
            args.output = None
        if args._use_skill_explicit:
            inherited["skill.use_skill"] = args.use_skill
        if args.extra_skill_path:
            inherited["skill.extra_skill_path"] = str(Path(args.extra_skill_path).resolve())
            if not args._use_skill_explicit:
                inherited["skill.use_skill"] = True
        for name, profile in profile_names.items():
            if inherited:
                values = {**profile.get("task", {}), **inherited}
                args.override = _append_override(args.override, f"launch.profiles.{name}.task", values)
            if args._no_embed_tools_explicit:
                args.override = _append_override(args.override, f"launch.profiles.{name}.super.launch.no_embed_tools", child_no_embed_tools)
    # Handle MCP server commands
    args.override = args.override or []
    if args.mcp_server_port == -1:
        # Let the listener reserve its port atomically; probing first races parallel launches.
        args.mcp_server_port = 0
    if args.mcp_server_port is not None:
        args.override = _append_override(args.override, "mcp_server.port", args.mcp_server_port)
    if args.mcp_server_host is not None:
        args.override = _append_override(args.override, "mcp_server.host", args.mcp_server_host)

    if args.backend:
        args.override = _append_override(args.override, scope + ".agent.backend.key_name", args.backend)

    if args.extra_skill_path and args.use_skill is False:
        raise ValueError("--extra-skill-path cannot be used with --no-use-skill")

    if args.extra_skill_path and not os.path.exists(args.extra_skill_path):
        raise ValueError(f"--extra-skill-path does not exist: {args.extra_skill_path}")

    if args._use_skill_explicit:
        args.override = _append_override(args.override, "skill.use_skill", args.use_skill)
    if args.extra_skill_path:
        if not args._use_skill_explicit:
            args.override = _append_override(args.override, "skill.use_skill", True)
        args.override = _append_override(args.override, "skill.extra_skill_path", args.extra_skill_path)

    template_cfg_overrides = {}
    if args.template_cfg_override:
        for cfg_file in args.template_cfg_override:
            assert os.path.isfile(cfg_file), f"Template config override file not found: {cfg_file}"
            with open(cfg_file, 'r') as f:
                cfg_data = yaml.safe_load(f)
                template_cfg_overrides.update(cfg_data)

    # Handle --export-cmd-api: start the CMD API server
    if args.export_cmd_api is not None:
        extra_cmd_api_opts = " --no-browser"
        addr_part = args.export_cmd_api.strip()
        passwd_part = ""
        # Allow embedded password after a space: "host[:port] passwd" or just "passwd"
        if " " in addr_part:
            addr_part, passwd_part = addr_part.split(" ", 1)
            passwd_part = passwd_part.strip()
        if passwd_part:
            extra_cmd_api_opts += f" --passwd {shlex.quote(passwd_part)}"
        if addr_part == "":
            init_cmds += [f"cmd_api_start{extra_cmd_api_opts}".strip()]
        elif ":" in addr_part:
            c_host, c_port = addr_part.rsplit(":", 1)
            init_cmds += [f"cmd_api_start {c_host} {c_port}{extra_cmd_api_opts}"]
        else:
            init_cmds += [f"cmd_api_start {addr_part}{extra_cmd_api_opts}"]

    # Handle --master: connect to one or more Master API servers
    # Each entry is a list: [host[:port]] or [host[:port], access_key]
    for master_tokens in args.master:
        master_addr = master_tokens[0]
        access_key = master_tokens[1] if len(master_tokens) > 1 else ""
        extra_client_opts = f" --key {shlex.quote(str(access_key))}" if access_key else ""
        if args.client_id:
            extra_client_opts += f" --id {shlex.quote(str(args.client_id))}"
        if ":" in master_addr:
            m_host, m_port = master_addr.rsplit(":", 1)
            master_cmd = f"connect_master_to {m_host} {m_port}{extra_client_opts}"
        else:
            master_cmd = f"connect_master_to {master_addr}{extra_client_opts}"
        init_cmds += [master_cmd]

    service_command_count = len(init_cmds)
    init_cmds.append("logo_and_version")
    if args.icmd:
        init_cmds += args.icmd

    for key in ("loop", "loop_msg", "exit_on_completion", "no_embed_tools"):
        # The directory CLI sends Super guidance once as the resume instruction.
        if key == "loop_msg" and identity and identity["agent_mode"] == "multi":
            continue
        value = getattr(args, key)
        if value is not None:
            args.override = _append_override(args.override, f"{scope}.launch.{key}", value)

    if scope == "single":
        for key in ("interaction_mode", "force_todo", "use_todo_tools"):
            value = getattr(args, key)
            if value is not None:
                args.override = _append_override(args.override, f"single.direct.{key}", value)

    if args.append_py_path:
        append_python_path(args.append_py_path)

    ex_tools = []
    if args.ex_tools:
        for tool_str in args.ex_tools:
            ex_tools.extend(get_list_from_str(tool_str))

    agent_options = dict(
        workspace=args.workspace,
        dut_name=args.dut,
        output=args.output,
        config_file=config,
        cfg_override=args.override,
        tmp_overwrite=args.template_overwrite,
        template_dir=args.template_dir,
        template_cfg=template_cfg_overrides,
        guide_doc_path=args.guide_doc_path,
        stream_output=args.stream_output,
        seed=args.seed,
        sys_tips=args.sys_tips,
        ex_tools=ex_tools,
        force_stage_index=args.force_stage_index,
        no_write_targets=args.no_write,
        gen_instruct_file=args.gen_instruct_file,
        stage_skip_list=args.skip,
        stage_unskip_list=args.unskip,
        reference_files=parse_reference_files(args.ref),
        no_history=args.no_history,
        enable_context_manage_tools=args.enable_context_manage_tools,
        meta=args.meta,
        applications=applications,
    )
    services = tuple(name for name, enabled in (
        ("mcp", args.mcp_server or args.mcp_server_no_file_tools),
        ("http", args.export_cmd_api is not None),
        ("terminal", args.web_terminal is not None),
    ) if enabled)
    web_console_session = None
    if args.web_console_session_host is not None or args.web_console_session_port is not None:
        web_console_session = {"host": args.web_console_session_host, "port": args.web_console_session_port}
    return dict(
        applications=applications,
        task_name=args.task_name, preparation=args.prepare_options,
        source=str(Path(args.source).expanduser().resolve()) if args.source else None,
        switch_config=args.internal_switch_config,
        initial_instruction=args.loop_msg if role == "global" and has_startup_workflow else None,
        task_options=agent_options, plugin_selectors=tuple(args.plugin) if args.plugin is not None else None, workspace_base=args.workspace_base,
        temporary_prefix=temporary_prefix, create_workspace=create_workspace, create_dut=create_dut,
        global_session=global_session, initial_agent_mode=(args.agent_mode or "multi") if global_session else None,
        automatic_interface=role == "global" and not args.human and not args.tui,
        emulate_config=args.emulate_config, interface="tui" if args.tui else "console" if args.human else "none",
        services=services, service_commands=tuple(init_cmds[:service_command_count]),
        commands=tuple(init_cmds[service_command_count:]),
        mcp_host=args.mcp_server_host, mcp_port=args.mcp_server_port,
        mcp_no_file_tools=args.mcp_server_no_file_tools, log=args.log,
        log_file=args.log_file, msg_file=args.msg_file, web_console_session=web_console_session,
    )
