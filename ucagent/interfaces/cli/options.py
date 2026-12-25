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
from ucagent.util.workspace_archive import is_workspace_archive_source
from ucagent.util.workspace_identity import read_workspace_identity, workspace_entry_path
from ucagent.core.agent.mode import GLOBAL_DUT_NAME, agent_role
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
    # Only --override accepts edit syntax. Dedicated options carry literal strings.
    result.append({key: value.replace("@", "@@") if isinstance(value, str) else value})
    return result


def parse_launch_options(args) -> dict:
    """Map parsed flags to shared launch data without preparing files or constructing an Agent."""
    agent_mode = getattr(args, "agent_mode", None)
    temporary_prefix = None
    create_workspace = False
    create_dut = False
    if args.emulate_config:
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
            raise ValueError("Internal Super launches must not specify --single or --multi")
        args.override = _append_override(args.override, "runtime_options.agent_mode", "multi")
        args.override = _append_override(args.override, "agent_run.agent_role", "super")
    elif agent_mode is not None:
        args.override = _append_override(args.override, "runtime_options.agent_mode", agent_mode)
    if temporary_prefix is None:
        if is_workspace_archive_source(args.workspace):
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
    if global_session:
        if not args.source:
            args.applications = []
        elif args.applications is None:
            args.applications = task_application_selectors(discovery, None)
    if args.standalone and not identity and not internal_super and args.applications is None:
        from ucagent.core.plugins import configured_application_selectors
        args.applications = configured_application_selectors(discovery, skip_default=True)
    configured_apps = task_application_selectors(discovery, args.applications, identity=identity,
                                                  config_file=args.config, global_session=global_session)
    applications = configured_apps if identity else args.applications
    has_startup_workflow = bool(configured_apps)
    if discovery.get_value("agent_run.agent_role", None) is not None and not internal_super and not global_session:
        raise ValueError("agent_run.agent_role is reserved for internal Super launches; use --multi")
    if internal_super and not all(discovery.get_value("agent_run." + key, None) for key in ("task_id", "workspace_id", "client_id", "result_path")):
        raise ValueError("Internal Super launches require agent_run.task_id/workspace_id/client_id and agent_run.result_path")
    agent_mode = discovery.get_value("runtime_options.agent_mode", "single")
    if args.task_name is not None:
        if not has_startup_workflow or args.dut is None or internal_super:
            raise ValueError("--name requires a DUT and a task workflow")
        from ucagent.util.workspace_identity import validate_task_name
        validate_task_name(args.task_name)
    if args.prepare_options is not None and (not has_startup_workflow or args.dut is None or internal_super):
        raise ValueError("--prepare requires a DUT and a task workflow")
    if args.source is not None and (internal_super):
        raise ValueError("SOURCE is for creating a new workflow task")
    if role == "super" and args.dut is None:
        raise ValueError("Multi executes one workflow and requires a DUT and SOURCE. Use ucagent global --root WORKSPACE for orchestration.")
    if args.dut is None and role == "global":
        if has_startup_workflow:
            raise ValueError("A startup application requires a DUT name")
        args.dut = GLOBAL_DUT_NAME
    if args.dut is None or (args.workspace is None and temporary_prefix is None):
        argparse.ArgumentParser(prog="ucagent").error("the following argument is required: dut")
    from ucagent.core.configuration.resolver import check_conflicts
    initial = {}
    if args.max_parallel_subs is not None:
        if not 1 <= args.max_parallel_subs <= 128 or (args.agent_mode or ("multi" if global_session else agent_mode)) != "multi":
            raise ValueError("--max-subs requires multi-agent execution and a value in 1..128")
        if global_session:
            initial["max_parallel_subs"] = args.max_parallel_subs
        else:
            args.override.append({"multi.super.delegation.max_parallel_subs": args.max_parallel_subs})
    if global_session and args.output is not None:
        initial["output"], args.output = args.output, None
    if args.extra_skill_path is not None:
        path = Path(args.extra_skill_path).expanduser().resolve()
        if not path.is_dir():
            raise ValueError(f"--skill-path requires a directory: {path}")
        args.extra_skill_path = str(path)
    for key, value in (("skill.enabled", args.use_skill), ("skill.extra_path", args.extra_skill_path)):
        if value is not None:
            if global_session:
                initial[key] = value
            else:
                args.override = _append_override(args.override, key, value)
    if args.extra_skill_path and args.use_skill is False:
        raise ValueError("--skill-path requires --skills when Skill support is disabled")
    if args.once:
        if not args.source and args.loop is False:
            raise ValueError("--once --message requires a model turn")
        if args.exit_on_completion is not None or args.icmd:
            raise ValueError("--once cannot be combined with completion policy or startup commands")
        if args.ui not in (None, "none"):
            raise ValueError("--once requires --ui none")
        args.ui = "none"
    for key, value in (("ui.mode", args.ui), ("ui.stream", args.stream_output),
                       ("tools.context_management", args.enable_context_manage_tools),
                       ("logging.enabled", args.log), ("logging.file", args.log_file),
                       ("logging.message_file", args.msg_file), ("history.enabled", args.history),
                       ("services.mcp.mode", args.mcp), ("services.mcp.port", args.mcp_server_port),
                       ("services.mcp.host", args.mcp_server_host), ("services.cmd.enabled", args.cmd_api),
                       ("services.web_terminal.enabled", args.terminal_enabled)):
        if value is not None:
            args.override = _append_override(args.override, key, value)
    for name, value in (("cmd", args.cmd_listen), ("web_terminal", args.terminal_listen)):
        if value:
            host, port = value.rsplit(":", 1)
            args.override.append({f"services.{name}.host": host, f"services.{name}.port": int(port)})
    discovery = get_config(config, discovery_overrides(args.override), args.workspace, discovery=True)
    get = discovery.get_value
    args.ui = get("ui.mode")
    if global_session and (args.ui == "web" or get("services.web_terminal.enabled", False)):
        raise ValueError("Global uses a local terminal. Choose --ui tui, console or none.")
    args.tui, args.human = args.ui == "tui", args.ui in ("console", "web")
    args.stream_output = get("ui.stream", False)
    args.no_history = not get("history.enabled", True)
    if args.no_history and (not args.standalone or identity or internal_super):
        raise ValueError("Managed workflows require history")
    args.log, args.log_file, args.msg_file = get("logging.enabled", False), get("logging.file"), get("logging.message_file")
    args.workspace_base = args.workspace_base or get("deployment.workspace_base.process", "/tmp/ucagent_workspace_base")
    mcp = get("services.mcp.mode", "off")
    args.mcp_server, args.mcp_server_no_file_tools = mcp == "full", mcp == "restricted"
    if args.mcp_server_port == -1:
        args.mcp_server_port = 0
    init_cmds = []
    def service(name, address, command):
        from ucagent.util.credentials import credential
        file = args.cmd_password_file if name == "cmd" else args.terminal_password_file
        if not get(f"services.{name}.enabled", False):
            if address or file:
                raise ValueError(f"{name} listener requires the service to be enabled")
            return None
        host, port = get(f"services.{name}.host", "127.0.0.1"), get(f"services.{name}.port", 0)
        suffix = " --no-browser" if name == "cmd" else ""
        password = credential(file) or os.environ.pop("UCAGENT_" + name.upper() + "_PASSWORD", "")
        if password:
            suffix += " --passwd " + shlex.quote(password)
        init_cmds.append(f"{command} {shlex.quote(host)} {port}{suffix}")
        return f"{host}:{port}" + (" " + password if password else "")
    args.web_terminal = service("web_terminal", args.terminal_listen, "terminal_api_start")
    args.export_cmd_api = service("cmd", args.cmd_listen, "cmd_api_start")
    if not global_session and scope != "single" and any(v is not None for v in (args.force_todo, args.use_todo_tools, args.interaction_mode)):
        raise ValueError("TODO and interaction options require Single execution")
    if global_session and any(v is not None for v in (args.force_todo, args.use_todo_tools, args.interaction_mode)):
        if not args.source or args.agent_mode != "single":
            raise ValueError("TODO and interaction options require --start SOURCE --single")
        for key in ("force_todo", "use_todo_tools", "interaction_mode"):
            if (value := getattr(args, key)) is not None:
                initial["single.direct." + key] = value
    if global_session and not (args.source or args.loop_msg or get("global.execution.loop_msg") or get("global.execution.exit_on_completion") or args.exit_on_completion or args.tui or args.human or args.icmd or
            args.export_cmd_api or args.web_terminal or mcp != "off" or sys.stdin.isatty()):
        raise ValueError("Non-interactive global requires --message, --start, an interface or a service")

    if args.backend:
        args.override = _append_override(args.override, scope + ".agent.backend.key_name", args.backend)
    if args.model is not None:
        if not args.model.strip():
            raise ValueError("--model requires a nonempty model name")
        args.override = _append_override(args.override, scope + ".agent.connection.model_name", args.model)

    template_cfg_overrides = {}
    if args.template_cfg_override:
        for cfg_file in args.template_cfg_override:
            assert os.path.isfile(cfg_file), f"Template config override file not found: {cfg_file}"
            with open(cfg_file, 'r') as f:
                cfg_data = yaml.safe_load(f)
                template_cfg_overrides.update(cfg_data)

    if args.connect_key_file:
        from ucagent.util.credentials import credential
        for endpoint, path in zip(args.master[-len(args.connect_key_file):], args.connect_key_file, strict=True):
            endpoint.append(credential(path))
    if private := os.environ.pop("UCAGENT_PARENT_ENDPOINT", ""):
        args.master.append(private.split())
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

    for key in ("loop", "loop_msg", "exit_on_completion", "embed_tools"):
        # The directory CLI sends Super guidance once as the resume instruction.
        if key == "loop_msg" and identity and identity["agent_mode"] == "multi":
            continue
        value = getattr(args, key)
        if value is not None:
            args.override = _append_override(args.override, f"{scope}.execution.{key}", value)

    if scope == "single":
        for key in ("interaction_mode", "force_todo", "use_todo_tools"):
            value = getattr(args, key)
            if value is not None:
                args.override = _append_override(args.override, f"single.direct.{key}", value)

    explicit = {key: value for key, value in (
        ("seed", args.seed), ("output", args.output), ("applications", args.applications),
        ("plugin.selectors", args.plugin)) if value is not None}
    check_conflicts([*args.override, explicit])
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
        applications=applications, initial_options=initial,
        task_name=args.task_name, preparation=args.prepare_options,
        source=str(Path(args.source).expanduser().resolve()) if args.source else None,
        switch_config=args.internal_switch_config,
        initial_instruction=args.loop_msg if role == "global" and has_startup_workflow else None,
        task_options=agent_options, plugin_selectors=tuple(args.plugin) if args.plugin is not None else None, workspace_base=args.workspace_base,
        temporary_prefix=temporary_prefix, create_workspace=create_workspace, create_dut=create_dut,
        global_session=global_session, once=args.once, initial_agent_mode=(args.agent_mode or "multi") if global_session else None,
        automatic_interface=role == "global" and args.ui is None and sys.stdin.isatty(),
        emulate_config=args.emulate_config, interface="tui" if args.tui else "console" if args.human else "none",
        services=services, service_commands=tuple(init_cmds[:service_command_count]),
        commands=tuple(init_cmds[service_command_count:]),
        mcp_host=args.mcp_server_host, mcp_port=args.mcp_server_port,
        mcp_no_file_tools=args.mcp_server_no_file_tools, log=args.log,
        log_file=args.log_file, msg_file=args.msg_file, web_console_session=web_console_session,
    )
