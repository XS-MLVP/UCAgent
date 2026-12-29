"""Normalized launch input and execution policy derived from the resolved task configuration."""

from dataclasses import dataclass, field
from typing import Any
import shlex

from ucagent.core.agent.mode import agent_role
from ucagent.runtime.control.commands import validate_backend_services, validate_model_startup


@dataclass(frozen=True)
class LaunchRequest:
    """Carry caller intent independently of its CLI or Python entrypoint."""

    task_options: dict[str, Any] = field(repr=False)
    plugin_selectors: tuple[str, ...] | None = None
    task_name: str | None = None
    preparation: dict[str, Any] | None = None
    source: str | None = None
    initial_options: dict = field(default_factory=dict, repr=False)
    initial_instruction: str | None = field(default=None, repr=False)
    workspace_base: str = "/tmp/ucagent_workspace_base"
    temporary_prefix: str | None = None
    create_workspace: bool = False
    create_dut: bool = False
    emulate_config: bool = False
    interface: str = "none"
    automatic_interface: bool = False
    once: bool = False
    services: tuple[str, ...] = ()
    service_commands: tuple[str, ...] = field(default=(), repr=False)
    commands: tuple[str, ...] = field(default=(), repr=False)
    mcp_host: str | None = None
    mcp_port: int | None = None
    mcp_no_file_tools: bool = False
    log: bool = False
    log_file: str | None = None
    msg_file: str | None = None
    web_console_session: dict | None = None
    applications: list[str] | None = None
    switch_config: bool = False
    global_session: bool = False
    initial_agent_mode: str | None = None
    managed_interface: str | None = None
    workflow_owner_url: str | None = None
    completion_nonce: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class LaunchPlan:
    """Describe startup choices without holding owners or mutable runtime state."""

    mode: str
    backend: str
    interface: str
    services: tuple[str, ...]
    service_commands: tuple[str, ...]
    commands: tuple[str, ...]
    default_model: bool
    model_requested: bool
    embedding: bool
    fail_suggestion: bool
    pass_suggestion: bool


def build_launch_plan(request: LaunchRequest, cfg) -> LaunchPlan:
    """Validate actual backend needs and derive startup policy without creating runtime owners."""
    from ucagent.core.agent.settings import execution_config, launch_settings
    from ucagent.core.configuration.resolver import embedding_enabled
    from ucagent.core.agent.stages import saved_stage_skips, validate_stage_selection
    from ucagent.util.progress import read_progress, runtime_progress_path
    from ucagent.util.functions import ucagent_info_path
    options = request.task_options
    saved_skips = None
    workspace = options.get("workspace")
    if workspace and not options.get("no_history") and options.get("force_stage_index") is not None:
        progress_file = cfg.get_value("vmanager.progress_file", None)
        path = ucagent_info_path(workspace, progress_file) if progress_file else runtime_progress_path(workspace)
        saved_skips = saved_stage_skips(read_progress(path))
    validate_stage_selection(cfg, options.get("stage_skip_list"), options.get("stage_unskip_list"),
                             options.get("force_stage_index"),
                             require_stages=request.emulate_config and not cfg.get_value("applications"),
                             saved_skips=saved_skips)
    cfg = execution_config(cfg)
    role = agent_role(cfg)
    start_mcp = "mcp" in request.services
    launch = launch_settings(cfg)
    interface = ("tui" if request.automatic_interface and not request.emulate_config
                 and not launch.exit_on_completion else request.interface)
    if request.managed_interface is not None:
        interface = request.managed_interface
    mode = ("console" if interface != "none"
            else "service" if request.services else "once")
    default_model = (mode == "once" and not request.emulate_config
                     and role != "global")
    startup_commands = list(request.commands)
    if role == "global" and not request.applications and not request.task_options.get("initial_workflow"):
        if request.once and not launch.loop:
            raise ValueError("--once --message requires a model turn. Enable it with --loop.")
        if launch.loop:
            message = launch.loop_msg or f"Verify {request.task_options.get('dut_name')} using an appropriate configured workflow."
            startup_commands.append("chat " + shlex.quote(message))
    elif role != "global" and launch.loop:
        startup_commands.append("loop" + (" " + shlex.quote(launch.loop_msg) if launch.loop_msg else ""))
    commands = [*startup_commands, *cfg.get_value("init_cmds", [])]
    model_requested = not request.emulate_config and validate_model_startup(
        cfg, commands, automatic=default_model, loop=role != "global" and launch.loop)
    validate_backend_services(cfg, model_requested, start_mcp)
    return LaunchPlan(mode, cfg.agent.backend.key_name, interface, request.services,
        request.service_commands, tuple(startup_commands), default_model, model_requested,
        embedding_enabled(cfg) if request.task_options.get("no_embed_tools") is None else not request.task_options["no_embed_tools"],
        cfg.get_value("vmanager.llm_suggestion.check_fail_refinement.enable", False),
        cfg.get_value("vmanager.llm_suggestion.check_pass_refinement.enable", False))
