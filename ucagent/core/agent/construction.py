"""Construct Agent-owned stages, tools and backends without depending on application startup."""

from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import copy
import os
import random
import time

from langfuse import Langfuse
from langfuse.langchain import CallbackHandler

import ucagent.core.tools
import ucagent.util.functions as fc
from ucagent.core.agent.settings import execution_config, resolve_agent_config, DirectSettings, launch_settings
from ucagent.util.config import Config
from ucagent.core.backends import get_backend, run_backend_startup
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.workspace.assets import prepare_resources
from ucagent.core.workspace.permissions import apply_file_protection
from ucagent.core.interaction.enhanced import EnhancedInteractionLogic
from ucagent.core.interaction.advanced import AdvancedInteractionLogic
from ucagent.core.plugins import (
    PluginContext, create_plugin_checker_registry, create_plugin_manager_tools_registry,
    create_plugin_runtime_hooks, create_plugin_tools,
)
from ucagent.core.stage.vmanager import StageManager
from ucagent.core.tools.fileops import (
    ReadTextFile,
    PathList,
    SearchText,
    GetFileInfo,
    FindFiles,
    DeleteFile,
    EditTextFile,
    DeleteTextLines,
    ReplaceStringInFile,
    CopyFile,
    MoveFile,
    CreateDirectory,
)
from ucagent.core.tools.uctool import (
    RoleInfo,
)
from ucagent.core.tools.memory import (
    SemanticSearchInGuideDoc,
    MemoryPut,
    MemoryGet,
)
from ucagent.core.tools.workdiff import (
    WorkDiff,
    WorkCommit,
)
from ucagent.core.tools.bash import (
    RunBashCommand,
)
from ucagent.core.tools.skill import (
    RunSkillScript,
)
from ucagent.core.tools.context import ArbitContextSummary
from ucagent.core.tools.planning import (
    ToDoPanel, CreateToDo, CompleteToDoSteps, UndoToDoSteps, ResetToDo,
    GetToDoSummary, ToDoState,
)
from ucagent.core.tools.skill import ListSkill
from ucagent.util.functions import import_and_instance_tools
from ucagent.util.log import info, warning
from ucagent.version import __version__



def close_agent_resource(agent, label, callback):
    """Expose the current cleanup owner without importing runtime or interrupting cleanup."""
    agent._cleanup_activity = label
    try:
        callback()
    finally:
        agent._cleanup_activity = None


def initialize_agent(agent, parameters):
    """Use the same task preparation for CLI and direct construction, cleaning failures."""
    options = SimpleNamespace(**parameters)
    agent._startup_cleanup = ExitStack()
    try:
        history = prepare_task(agent, options)
        assemble_stage_tools(agent, options, history)
        assemble_tools(agent, options)
        initialize_execution(agent, options)
        agent.generate_instruction_file(options.gen_instruct_file)
        assemble_backend(agent, options)
    except BaseException:
        agent._startup_cleanup.close()
        raise


def prepare_task(agent, options):
    """Resolve task resources and history before constructing stage or tool instances."""
    agent.workspace = os.path.abspath(options.workspace)
    agent.__version__ = __version__
    agent.config_file = '' if options.config_file is None else str(options.config_file)
    agent.workflow_config_file = '' if options.workflow_config_file is None else str(options.workflow_config_file)
    agent.workflow_ref = ''
    agent.applications = ()
    agent.template_target = options.template_target
    prepared = options._task_configuration or resolve_task_configuration(
        options.workspace, options.dut_name, options.output, options.config_file,
        options.cfg_override, plugins=options.plugins,
        workflow_config_file=options.workflow_config_file, applications=options.applications,
        plugin_guide_doc_paths=options.plugin_guide_doc_paths, plugin_skill_paths=options.plugin_skill_paths,
        template_dir=options.template_dir, template_target=options.template_target,
        template_context_factory=options.template_context_factory,
        plugin_runtime_config_keys=options.plugin_runtime_config_keys, seed=options.seed,
    )
    agent.cfg = resolve_agent_config(prepared.cfg)
    from ucagent.core.agent.settings import agent_scope, scope_path
    scope = scope_path(agent_scope(agent.cfg))
    agent.cfg.un_freeze()
    for name in ("no_embed_tools", "exit_on_completion"):
        if getattr(options, name) is not None:
            agent.cfg.set_value(f"{scope}.launch.{name}", getattr(options, name))
    if scope == "single":
        for name in ("interaction_mode", "force_todo", "use_todo_tools"):
            if getattr(options, name) is not None:
                agent.cfg.set_value(f"single.direct.{name}", getattr(options, name))
    agent.cfg.freeze()
    direct = (DirectSettings.model_validate(agent.cfg.get_value("single.direct", Config()).as_dict())
              if scope == "single" else DirectSettings())
    agent.direct_settings = direct
    for name in ("interaction_mode", "force_todo", "use_todo_tools"):
        if getattr(options, name) is None:
            setattr(options, name, getattr(direct, name))
    launch = launch_settings(agent.cfg)
    for name in ("no_embed_tools", "exit_on_completion"):
        if getattr(options, name) is None:
            setattr(options, name, getattr(launch, name))
    progress_file = agent.cfg.get_value('vmanager.progress_file', None)
    state_dir = Path(agent.workspace) / ".ucagent"
    obsolete = [state_dir / "multi_checkpoint.json", *state_dir.glob("batch_checkpoint_*.json")]
    if any(path.exists() for path in obsolete):
        raise ValueError("Task recovery requires unified workflow progress. Use the UCAgent version "
                         "that created this workspace or start a new task workspace; "
                         "separate recovery files are not imported or overwritten.")
    saved_info = {} if options.no_history else fc.load_ucagent_info(agent.workspace, file_name=progress_file)
    saved_workflow = saved_info.get("workflow_ref")
    if saved_workflow and saved_workflow != prepared.workflow_ref:
        raise ValueError(
            f"Workspace progress belongs to {saved_workflow!r}, but this launch selected "
            f"{prepared.workflow_ref or prepared.workflow_config_file or 'no application workflow'!r}. "
            "Use a separate workspace for new work, or reopen this workspace with the workflow and UCAgent version that created it."
        )
    force_stage_index_explicit = options.force_stage_index is not None
    if not force_stage_index_explicit:
        options.force_stage_index = saved_info.get('stage_index', 0)
        if options.force_stage_index > 0:
            warning(f'Resuming from saved stage index: {options.force_stage_index}')
    saved_meta = saved_info.get('meta') if isinstance(saved_info.get('meta'), dict) else {}
    agent.meta = copy.deepcopy(saved_meta)
    if options.meta:
        agent.meta.update(copy.deepcopy(options.meta))
    agent.global_catalog = prepared.global_catalog
    from ucagent.core.multi_agent.super_agent.contracts import load_settings
    agent.multi_agent_settings = load_settings(agent.cfg, agent.workspace)
    from ucagent.core.multi_agent.global_agent.session_contracts import load_global_settings
    agent.global_agent_settings = load_global_settings(agent.cfg)
    agent_run_id = agent.cfg.get_value("agent_run.task_id", None)
    if agent.global_agent_settings is not None:
        agent.message_sender = "Global"
    elif agent.multi_agent_settings is not None:
        super_name = str(agent_run_id or options.dut_name or "DUT")
        agent.message_sender = f"Super:{super_name}"
    else:
        agent.message_sender = "Agent"
    agent.plugins = list(prepared.plugins)
    agent.workflow_config_file = prepared.workflow_config_file or ''
    agent.workflow_ref = prepared.workflow_ref or ''
    agent.applications = prepared.applications
    agent.template_target = prepared.template_target
    agent.workflow_template_context = prepared.template_context
    agent.plugin_checker_registry = create_plugin_checker_registry(agent.plugins)
    agent.plugin_manager_tool_registry = create_plugin_manager_tools_registry(agent.plugins)
    agent.plugin_runtime_hooks = create_plugin_runtime_hooks(agent.plugins)
    plugin_python_import_roots = [
        str(import_root)
        for loaded in agent.plugins
        for import_root in (
            (loaded.python_import_root, *loaded.extra_python_import_roots)
            if loaded.python_import_root is not None else loaded.extra_python_import_roots
        )
    ]
    resources = prepare_resources(
        prepared, runtime_hooks=agent.plugin_runtime_hooks,
        plugin_python_import_roots=plugin_python_import_roots, config_file=agent.config_file,
        guide_doc_path=options.guide_doc_path, template_cfg=options.template_cfg,
        tmp_overwrite=options.tmp_overwrite,
    )
    agent.prepared_resources = resources
    agent._startup_cleanup.callback(resources.permissions.restore)
    agent.runtime_config_path = resources.runtime_config_path
    agent.output_dir = resources.output_dir
    agent.template = resources.template
    return (saved_info, force_stage_index_explicit, plugin_python_import_roots)


def assemble_stage_tools(agent, options, history):
    """Bind stage history and inspection tools after workflow resources are available."""
    saved_info, force_stage_index_explicit, plugin_python_import_roots = history
    agent.tool_skill = []
    if agent.cfg.skill.use_skill:
        agent.tool_skill = [ListSkill(agent.workspace).bind(agent), RunSkillScript(agent.workspace).bind(agent)]
    agent.thread_id = options.thread_id if options.thread_id is not None else random.randint(100000, 999999)
    agent.dut_name = options.dut_name
    agent.seed = agent.cfg.seed
    agent.tool_read_text = ReadTextFile(agent.workspace)
    agent.tool_list_dir = PathList(agent.workspace)
    agent.tool_search_text = SearchText(agent.workspace)
    agent.todo_panel = ToDoPanel()
    agent.stage_manager = StageManager(
        agent.workspace,
        agent.cfg,
        agent,
        agent.tool_read_text,
        saved_info,
        options.force_stage_index,
        force_stage_index_explicit=force_stage_index_explicit,
        force_todo=options.force_todo,
        todo_panel=agent.todo_panel,
        stage_skip_list=options.stage_skip_list,
        stage_unskip_list=options.stage_unskip_list,
        tool_inspect_file=[
            agent.tool_read_text,
            agent.tool_list_dir,
            agent.tool_search_text,
        ],
        reference_files=options.reference_files,
        checker_registry=agent.plugin_checker_registry,
        test_python_import_roots=plugin_python_import_roots,
        manager_tool_registry=agent.plugin_manager_tool_registry,
        runtime_hooks=agent.plugin_runtime_hooks,
    )
    agent._default_system_prompt = options.sys_tips if options.sys_tips else agent.get_default_system_prompt()
    agent._business_system_prompt = agent._default_system_prompt
    if agent.multi_agent_settings is not None:
        agent._default_system_prompt = agent.cfg.get_value("multi.super.prompt", "")
    if getattr(agent, "global_agent_settings", None) is not None:
        agent._default_system_prompt = agent.cfg.get_value(
            "multi.global.prompts.system",
            "You are a persistent Global Agent. Start trusted workflows on demand and report verified results.",
        )
    agent.tool_list_base = [agent.tool_read_text, RoleInfo(agent._default_system_prompt)]
    if not options.no_embed_tools:
        from ucagent.core.backends import get_backend_class
        if agent.multi_agent_settings is not None and not get_backend_class(agent.cfg).capabilities.model_rounds:
            raise ValueError("Managed external backends do not implement internal embedding tools; "
                             "pass --no-embed-tools to select an all-external execution path")
        agent.tool_reference = SemanticSearchInGuideDoc(agent.cfg.agent.embed, workspace=agent.workspace, doc_path='guide_doc')
        agent.tool_memory_put = MemoryPut().set_store(agent.cfg.agent.embed)
        agent.tool_memory_get = MemoryGet().set_store(store=agent.tool_memory_put.get_store())
        agent.tool_list_base += [agent.tool_reference, agent.tool_memory_put, agent.tool_memory_get]
    agent.cwd_read_only_files = apply_file_protection(agent.cfg, agent.workspace, options.no_write_targets, agent.prepared_resources.permissions)


def assemble_tools(agent, options):
    """Assemble plugin, file, task and planning tools under the resolved file policy."""
    agent.tool_list_plugin = create_plugin_tools(agent.plugins, PluginContext(workspace=Path(agent.workspace), output_dir=os.path.relpath(agent.output_dir, agent.workspace), write_dirs=tuple(agent.cfg.write_dirs), un_write_dirs=tuple(agent.cfg.un_write_dirs), cfg=agent.cfg, plugin_root=Path(agent.workspace), dut_name=agent.dut_name))
    agent.tool_waveinfo = next((tool for tool in agent.tool_list_plugin if getattr(tool, 'name', '') == 'WaveInfo'), None)
    heading_companions = tuple(agent.cfg.get_value('markdown.heading_companions', []))
    agent.tool_list_file = [
        # Directory and file listing tools
        agent.tool_list_dir,
        GetFileInfo(agent.workspace),
        # File reading tools
        # ReadBinFile(agent.workspace), # ignore Binary file read
        # File searching tools
        agent.tool_search_text,
        FindFiles(agent.workspace),
        # File writing and editing tools (require permissions)
        DeleteFile(
            agent.workspace,
            write_dirs=agent.cfg.write_dirs,
            un_write_dirs=agent.cfg.un_write_dirs,
        ),
        EditTextFile(
            agent.workspace,
            write_dirs=agent.cfg.write_dirs,
            un_write_dirs=agent.cfg.un_write_dirs,
            heading_companions=heading_companions,
        ),
        DeleteTextLines(
            agent.workspace,
            write_dirs=agent.cfg.write_dirs,
            un_write_dirs=agent.cfg.un_write_dirs,
            heading_companions=heading_companions,
        ),
        ReplaceStringInFile(
            agent.workspace,
            write_dirs=agent.cfg.write_dirs,
            un_write_dirs=agent.cfg.un_write_dirs,
            heading_companions=heading_companions,
        ),
        # File management tools (require permissions)
        CopyFile(
            agent.workspace,
            write_dirs=agent.cfg.write_dirs,
            un_write_dirs=agent.cfg.un_write_dirs,
        ),
        MoveFile(
            agent.workspace,
            write_dirs=agent.cfg.write_dirs,
            un_write_dirs=agent.cfg.un_write_dirs,
        ),
        CreateDirectory(
            agent.workspace,
            write_dirs=agent.cfg.write_dirs,
            un_write_dirs=agent.cfg.un_write_dirs,
        ),
        # Workspace git management tools
        WorkDiff(agent.workspace),
        WorkCommit(agent.workspace),
        # bash tool
        RunBashCommand(agent.workspace),
    ]
    agent.tool_list_task = agent.stage_manager.new_tools()
    agent.tool_list_ext = import_and_instance_tools(agent.cfg.get_value('ex_tools', []), ucagent.core.tools) + import_and_instance_tools(options.ex_tools, ucagent.core.tools) + agent.tool_skill
    non_plugin_tools = agent.tool_list_base + agent.tool_list_file + agent.tool_list_task + agent.tool_list_ext
    from ucagent.core.tools.fileops import BaseReadWrite
    from ucagent.util.file_policy import normalize_relative_path, write_entry_has_wildcards
    agent.managed_artifacts = {}
    for tool in [*non_plugin_tools, *agent.tool_list_plugin]:
        for path, action in getattr(tool, "managed_artifacts", {}).items():
            if normalize_relative_path(path) != path or write_entry_has_wildcards(path) or not action.strip():
                raise ValueError(f"Invalid managed artifact declaration for {tool.name}: {path}")
            if path in agent.managed_artifacts and agent.managed_artifacts[path] != action:
                raise ValueError(f"Conflicting managed artifact actions for {path}")
            agent.managed_artifacts[path] = action
    for tool in non_plugin_tools:
        if isinstance(tool, BaseReadWrite):
            tool.protected_artifacts = dict(agent.managed_artifacts)
    non_plugin_names = {tool.name for tool in non_plugin_tools}
    conflicting_plugin_names = sorted((tool.name for tool in agent.tool_list_plugin if tool.name in non_plugin_names))
    if conflicting_plugin_names:
        raise ValueError(f'Plugin tool names conflict with registered UCAgent tools: {conflicting_plugin_names}')
    os.environ['UCAGENT_WORKSPACE'] = agent.workspace
    agent.planning_tools = []
    agent.force_todo = options.force_todo
    if options.interaction_mode == 'standard' and options.force_todo or options.use_todo_tools:
        agent.planning_tools = [CreateToDo(agent.todo_panel), CompleteToDoSteps(agent.todo_panel), UndoToDoSteps(agent.todo_panel), ResetToDo(agent.todo_panel), GetToDoSummary(agent.todo_panel), ToDoState(agent.todo_panel)]


def initialize_execution(agent, options):
    """Initialize task execution state and interaction strategy before backend binding."""
    agent.max_token = agent.cfg.get_value('agent.conversation_summary.max_tokens', None)
    if agent.max_token is None:
        agent.max_token = agent.cfg.get_value('agent.conversation_summary.model_context_size', 204800)
    agent.max_summary_tokens = agent.cfg.get_value('agent.conversation_summary.max_summary_tokens', 8 * 1024)
    agent.context_management_strategy = agent.cfg.get_value('agent.conversation_summary.context_management_strategy', 'TrimAndSummaryMiddleware')
    agent.max_keep_msgs = agent.cfg.get_value('agent.conversation_summary.max_keep_msgs', 200)
    agent.tail_keep_msgs = agent.cfg.get_value('agent.conversation_summary.tail_keep_msgs', 20)
    agent.message_echo_handler = None
    agent.update_handler = None
    agent._time_start = time.time()
    agent._time_end = None
    agent._system_message = agent._default_system_prompt
    agent.stream_output = options.stream_output
    agent.invoke_round = 0
    agent._tool__call_error = []
    agent._is_exit = False
    agent._sync_workspace_back_on_exit_done = False
    agent._tip_index = 0
    agent._need_break = False
    agent._need_human = False
    agent._max_stalled_rounds = agent._validated_max_stalled_rounds(agent.direct_settings.max_stalled_rounds)
    agent._stalled_rounds = 0
    agent._last_stall_signature = None
    agent._continue_msg = None
    agent._mcps_logger = None
    agent._exit_on_completion = options.exit_on_completion
    agent._is_work_busy = False
    agent.interaction_mode = options.interaction_mode
    agent.enhanced_logic = None
    agent.advanced_logic = None
    if options.interaction_mode == 'enhanced':
        agent.enhanced_logic = EnhancedInteractionLogic(agent)
        info('Using enhanced interaction mode with planning and memory management')
    elif options.interaction_mode == 'advanced':
        agent.advanced_logic = AdvancedInteractionLogic(agent)
        info('Using advanced interaction mode with adaptive strategies')
    else:
        info('Using standard interaction mode')


def assemble_backend(agent, options):
    """Bind the backend and context tools before initializing the active stage and telemetry."""
    backend_config = execution_config(agent.cfg)
    agent.backend = get_backend(agent, backend_config)
    agent._startup_cleanup.callback(close_agent_resource, agent, "model connections", agent.backend.close)
    agent.message_manage_node = agent.backend.get_message_manage_node()
    agent.context_tools = []
    if options.enable_context_manage_tools:
        if agent.message_manage_node is not None:
            agent.context_tools = [ArbitContextSummary().bind(agent.message_manage_node)]
        else:
            warning('Context management tools are enabled but no message management node is available.')
    tools = (agent.tool_list_base + agent.tool_list_plugin + agent.tool_list_file + agent.tool_list_task
             + agent.tool_list_ext + agent.planning_tools + agent.context_tools)
    # Only declared manager tools join this task; compare against the actual tool set.
    if agent.stage_manager.plugin_manager_tools:
        counts = Counter(tool.name for tool in tools)
        conflicts = sorted({tool.name for tool in agent.stage_manager.plugin_manager_tools if counts[tool.name] > 1})
        if conflicts:
            raise ValueError(f'Manager tool names conflict with registered UCAgent tools: {conflicts}')
    agent.test_tools = fc.get_tools_from_cfg(tools, agent.cfg.tools.as_dict())
    # ExitStack must drain workers before shutting down their shared trace exporter.
    agent.session_id = uuid4()
    langfuse_cfg = agent.cfg.get_value('agent.langfuse', {})
    trace_models = agent.backend.capabilities.model_rounds
    startup_configs = [backend_config]
    if agent.multi_agent_settings is not None:
        from ucagent.core.multi_agent.super_agent.contracts import profile_backend_config
        for profile in agent.multi_agent_settings.profiles.values():
            if not profile.command:
                profile_config = profile_backend_config(agent.cfg, profile)
                if all(profile_config.agent.as_dict() != item.agent.as_dict() for item in startup_configs):
                    startup_configs.append(profile_config)
    if options._run_backend_startup:
        for startup_config in startup_configs:
            run_backend_startup(agent.workspace, startup_config)
    agent.langfuse_enable = langfuse_cfg.get_value('enable', False) is True and trace_models
    if agent.langfuse_enable:
        public_key = langfuse_cfg.get_value('public_key', '')
        secret_key = langfuse_cfg.get_value('secret_key', '')
        base_url = langfuse_cfg.get_value('base_url', '')
        from ucagent.core.agent.telemetry import acquire_trace_client
        agent.langfuse, release_trace = acquire_trace_client(Langfuse, public_key=public_key, secret_key=secret_key, base_url=base_url)
        agent._startup_cleanup.callback(close_agent_resource, agent, "Langfuse shutdown", release_trace)
        agent.langfuse_handler = CallbackHandler(public_key=public_key)

    from ucagent.core.agent.session import AgentSession
    from ucagent.core.backends.blank import BlankBackend
    from ucagent.core.tools.budget import ToolBudgetGovernor, resolve_tool_budget_config
    from ucagent.core.tools.ledger import ToolLedger, resolve_tool_ledger_config
    if getattr(agent, "global_agent_settings", None) is not None:
        from ucagent.core.multi_agent.global_agent.service import GlobalAgentService
        from ucagent.core.tools.global_agent import global_tools
        agent.global_service = GlobalAgentService(agent, agent.global_agent_settings, catalog=agent.global_catalog)
        agent.test_tools = global_tools(agent)
    elif agent.multi_agent_settings is not None:
        from ucagent.core.multi_agent.super_agent.service import MultiAgentService
        from ucagent.core.tools.delegation import supervisor_tools
        agent.multi_agent_business_tools = list(agent.test_tools)
        agent.multi_agent_business_names = {tool.name for tool in agent.test_tools}
        agent.multi_agent = MultiAgentService(agent, agent.multi_agent_settings)
        agent._startup_cleanup.callback(close_agent_resource, agent, "Sub-Agent shutdown", agent.multi_agent.drain)
        agent.test_tools = supervisor_tools(agent)
    ledger_enabled, record_args_sha = resolve_tool_ledger_config(agent.cfg)
    if ledger_enabled:
        owner_label = (
            getattr(agent, "message_sender", None)
            or (
                "Global"
                if agent.global_agent_settings is not None
                else "Super"
                if agent.multi_agent_settings is not None
                else "Agent"
            )
        )
        backend_name = backend_config.get_value(
            "backend.key_name",
            agent.cfg.get_value(
                "agent.backend.key_name",
                agent.cfg.get_value("backend.key_name", "unknown"),
            ),
        )
        agent.tool_ledger = ToolLedger(
            agent.workspace,
            agent.session_id.hex,
            owner=owner_label,
            backend=backend_name,
            stage_manager=getattr(agent, "stage_manager", None),
            record_args_sha=record_args_sha,
        )
        for tool in agent.test_tools:
            if hasattr(tool, "set_tool_ledger"):
                tool.set_tool_ledger(agent.tool_ledger)
    else:
        agent.tool_ledger = None
    if resolve_tool_budget_config(agent.cfg)["enable"]:
        agent.tool_governor = ToolBudgetGovernor.from_config(
            agent.cfg, stage_manager=getattr(agent, "stage_manager", None)
        )
        for tool in agent.test_tools:
            if hasattr(tool, "set_tool_governor"):
                tool.set_tool_governor(agent.tool_governor)
    else:
        agent.tool_governor = None
    if agent.multi_agent_settings is not None:
        AgentSession(agent, directory=Path(agent.workspace) / ".ucagent" / "multi_agent" / agent.session_id.hex / "super",
                     before_turn=agent.multi_agent.before_backend_turn, before_model=agent.multi_agent.before_model,
                     yielded=agent.multi_agent.yielded, endpoint_factory=lambda: agent.multi_agent.endpoint_factory,
                     yield_timeout_seconds=agent.cfg.agent.session.yield_timeout_seconds,
                     tool_ledger=agent.tool_ledger,
                     tool_governor=agent.tool_governor)
    if agent.multi_agent_settings is None and not isinstance(agent.backend, BlankBackend):
        from ucagent.core.agent.settings import SessionSettings
        cli = agent.cfg.get_value("agent.session", {})
        settings = SessionSettings.model_validate(cli.as_dict() if hasattr(cli, "as_dict") else cli)
        role = "global" if agent.global_agent_settings is not None else "super"
        AgentSession(agent, directory=Path(agent.workspace) / ".ucagent" / "multi_agent" / agent.session_id.hex / role,
                     yield_timeout_seconds=settings.yield_timeout_seconds,
                     tool_ledger=agent.tool_ledger,
                     tool_governor=agent.tool_governor)
    agent.backend.init()
    agent.backend.set_debug(options.debug)
    agent.set_tool_call_time_out(agent.cfg.get_value('agent.call_time_out', 300))
    agent.set_tool_block_log_count(agent.cfg.get_value('agent.tool_block_log_count', 100))
    agent.set_tool_block_log_intervals(agent.cfg.get_value('agent.tool_block_log_min_interval', 10), agent.cfg.get_value('agent.tool_block_log_max_interval', 0))
    if getattr(agent, "multi_agent", None) is not None:
        with agent.stage_manager.progress_update(), agent.multi_agent.driver.ownership():
            agent.stage_manager.load_stages()
            agent.multi_agent.restore_state()
            # A paused task compares its saved files before checker initialization can write.
            if agent.multi_agent.issue is None:
                agent.stage_manager.init_current_stage()
            agent.multi_agent.save_state()
    else:
        agent.stage_manager.init_stage()
