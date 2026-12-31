"""Resolve independent Agent execution settings from shared, mode and role scopes.

Only this module folds execution scopes. Task/workflow and host configuration
remain in their own namespaces. ``cfg.agent`` is the private resolved projection
consumed by runtime code; user files declare ``common.agent`` and scope patches.
"""
from copy import deepcopy
from math import isfinite
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ucagent.core.task.launch import DEFAULT_CMD_PORT, DEFAULT_MCP_PORT, MasterApiSettings, LaunchConfiguration
from ucagent.util.asset_cache import guide_cache_path
from ucagent.util.config import CONFIG_METADATA, Config, flatten_config_values
from ucagent.util.viewer_settings import XpraSettings, validate_viewers


CONFIG_SECTIONS = frozenset({
    "agent_run", "services", "logging", "ui", "common", "guide_doc", "hist_ignore_pattern", "hooks", "init_cmds",
    "lang", "global", "management", "deployment", "markdown", "multi", "plugin", "runtime_options",
    "single", "skill", "template", "template_overwrite", "tools", "tui", "un_write_dirs", "vibe_coding",
    "vmanager", "write_dirs", "mission", "applications", "workflow_config_file", "output", "stage", "manager_tools", "include",
    "seed", "_temp_cfg", "ex_tools", "tool_ledger", "tool_budget",
})


class StrictSettings(BaseModel):
    """Validate framework settings without printing credential-bearing input."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class SkillSettings(StrictSettings):
    """Skill availability and optional stage-independent guidance."""

    enabled: bool = True
    extra_path: str = ""
    max_skill_list_count: int = Field(default=15, ge=0)
    enable_skill_list: list[str] = Field(default_factory=list)
    disable_skill_list: list[str] = Field(default_factory=list)
    general_skill_list: list[str] = Field(default_factory=list)


def skills_enabled(cfg):
    """Resolve sparse settings consistently with a fully initialized Agent."""
    return cfg.get_value("skill.enabled", SkillSettings.model_fields["enabled"].default)


class PluginSettings(StrictSettings):
    """Explicit plugin selection and discovery roots."""

    selectors: list[str] = Field(default_factory=list)
    search_paths: list[str] = Field(default_factory=list)


class ReviewSettings(StrictSettings):
    """A reviewer has a closed policy and its own implementation arguments."""

    enable: bool = False
    clss: str = ""
    args: dict[str, Any] = Field(default_factory=dict)
    system_prompt: str = ""
    suggestion_prompt: str = ""
    bypass_stages: list[str] = Field(default_factory=list)
    target_stages: list[str] = Field(default_factory=list)
    default_apply_all_stages: bool = True


class Suggestions(StrictSettings):
    """Keep passing-stage approval separate from optional failure advice."""

    check_pass_refinement: ReviewSettings = Field(default_factory=ReviewSettings)
    check_fail_refinement: ReviewSettings = Field(default_factory=ReviewSettings)


class ManagerSettings(StrictSettings):
    """Progress location and stage review policy."""

    progress_file: str | None = None
    checker_repeat_failures: int = Field(default=8, ge=1, le=100)
    llm_suggestion: Suggestions = Field(default_factory=Suggestions)


class McpSettings(StrictSettings):
    """MCP startup declarations."""

    host: str = ""
    mode: Literal["full", "restricted", "off"] = "off"
    port: int = Field(default=DEFAULT_MCP_PORT, ge=-1, le=65535)
    init_prompt: str = ""


class GeneratedTool(StrictSettings):
    """One explicitly registered generated tool."""

    name: str = Field(min_length=1)
    spec: str = Field(min_length=1)
    file: str = Field(min_length=1)
    enabled: bool = True


class ToolSettings(StrictSettings):
    """Framework-owned tool filters and generated registrations."""

    context_management: bool = False
    selected_tools: list[str] = Field(default_factory=list)
    ignore_tools: list[str] = Field(default_factory=list)
    mcp_only: bool = False
    GeneratedTools: list[GeneratedTool] = Field(default_factory=list)


class GuideCopySettings(StrictSettings):
    """Declare how workflow guidance is selected."""

    default_action: str = "retain"
    retain: list[str] = Field(default_factory=list)
    override: list[str] = Field(default_factory=list)
    ignore: list[str] = Field(default_factory=list)


class GuideSettings(StrictSettings):
    """Guide copy policies remain optional for sparse configuration layers."""

    path: str = ""
    enable: bool = True
    core_copy_policy: GuideCopySettings = Field(default_factory=GuideCopySettings)
    plugin_copy_policy: GuideCopySettings = Field(default_factory=GuideCopySettings)

    _validate_path = field_validator("path")(guide_cache_path)


class DisplaySettings(StrictSettings):
    """Terminal demo commands, independent of live pane dimensions."""

    demo_cmds: list[str] = Field(default_factory=list)


class MarkdownSettings(StrictSettings):
    """Application-specific markers adjacent to Markdown headings."""

    heading_companions: list[str] = Field(default_factory=list)


class MissionSettings(StrictSettings):
    """Prompt groups are defined by the active workflow."""

    name: str = ""
    prompt: dict[str, Any] = Field(default_factory=dict)


class VibeSettings(StrictSettings):
    """Short prompt names belong to the configuration author."""

    short_prompts: dict[str, str] = Field(default_factory=dict)


class CommandServiceSettings(StrictSettings):
    """Validate service options before starting any network listeners."""

    host: str = ""
    enabled: bool = False
    port: int = Field(default=DEFAULT_CMD_PORT, ge=0, le=65535)
    waveform_viewers: dict[str, dict[str, Any]] = Field(default_factory=dict)
    xpra: XpraSettings = Field(default_factory=XpraSettings)

    @field_validator("waveform_viewers")
    @classmethod
    def check_viewers(cls, value):
        """Validate the resolved viewer table using the same rules as HTTP launch."""
        validate_viewers(value)
        return value


class TerminalSettings(StrictSettings):
    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = Field(default=0, ge=0, le=65535)


class ServiceSettings(StrictSettings):
    cmd: CommandServiceSettings = Field(default_factory=CommandServiceSettings)
    mcp: McpSettings = Field(default_factory=McpSettings)
    master: MasterApiSettings = Field(default_factory=MasterApiSettings)
    web_console: TerminalSettings = Field(default_factory=TerminalSettings)
    web_terminal: TerminalSettings = Field(default_factory=TerminalSettings)


class InterfaceSettings(StrictSettings):
    mode: Literal["none", "console", "tui", "web"] | None = None
    stream: bool = False


class LogSettings(StrictSettings):
    enabled: bool = False
    file: str | None = None
    message_file: str | None = None


class FrameworkSettings(StrictSettings):
    """Check framework-owned subtrees without inserting defaults into sparse patches."""

    guide_doc: GuideSettings = Field(default_factory=GuideSettings)
    tui: DisplaySettings = Field(default_factory=DisplaySettings)
    services: ServiceSettings = Field(default_factory=ServiceSettings)
    ui: InterfaceSettings = Field(default_factory=InterfaceSettings)
    logging: LogSettings = Field(default_factory=LogSettings)
    deployment: LaunchConfiguration = Field(default_factory=LaunchConfiguration)
    markdown: MarkdownSettings = Field(default_factory=MarkdownSettings)
    mission: MissionSettings = Field(default_factory=MissionSettings)
    vibe_coding: VibeSettings = Field(default_factory=VibeSettings)
    hist_ignore_pattern: list[str] = Field(default_factory=list)
    skill: SkillSettings = Field(default_factory=SkillSettings)
    plugin: PluginSettings = Field(default_factory=PluginSettings)
    vmanager: ManagerSettings = Field(default_factory=ManagerSettings)
    tools: ToolSettings = Field(default_factory=ToolSettings)
    seed: int | None = None
    manager_tools: list[str] = Field(default_factory=list)
    write_dirs: list[str] = Field(default_factory=list)
    un_write_dirs: list[str] = Field(default_factory=list)
    init_cmds: list[str] = Field(default_factory=list)


def validate_task_layer(cfg, patch, origin):
    """Check touched values after decoding, before later layers can hide invalid input."""
    from ucagent.core.agent.stages import stage_declarations
    touched = {name.split(".", 1)[0].split("[", 1)[0] for name in patch}
    fields = FrameworkSettings.model_fields.keys() & touched
    values = {key: plain(cfg.get_value(key)) for key in fields if cfg.has_attr(key)}
    # Tool extensions become known only once workflow selection has finished.
    if isinstance(values.get("tools"), dict):
        values["tools"] = {k: v for k, v in values["tools"].items() if k in ToolSettings.model_fields}
    try:
        if values:
            FrameworkSettings.model_validate(values)
        if "runtime_options" in touched:
            runtime = cfg.get_value("runtime_options")
            if not isinstance(runtime, Config):
                raise ValueError("runtime_options must be a mapping")
            if type(runtime.get_value("agent_model_enabled", True)) is not bool:
                raise ValueError("runtime_options.agent_model_enabled must be a boolean")
        validate_domains(cfg, touched)
        if "stage" in touched and cfg.has_attr("stage"):
            stage_declarations(cfg.stage, partial=True)
    except ValueError as exc:
        raise ValueError(f"{origin}: {exc}") from None


def validate_task_fields(cfg):
    """Check stage flags and framework settings before any workflow can act on them."""
    from ucagent.core.agent.stages import stage_declarations
    values = {key: plain(cfg.get_value(key)) for key in FrameworkSettings.model_fields if cfg.has_attr(key)}
    tools = values.get("tools")
    if isinstance(tools, dict):
        for key in cfg.__dict__.get("_tool_option_names", set()) - ToolSettings.model_fields.keys():
            tools.pop(key, None)
    FrameworkSettings.model_validate(values)
    if cfg.has_attr("stage"):
        stage_declarations(cfg.stage)


class Connection(StrictSettings):
    """Optional cross-provider connection; null/empty fields leave provider values intact."""

    model_name: str | None = None
    api_base: str | None = None
    api_key: str | None = Field(default=None, repr=False)


class SessionSettings(StrictSettings):
    """Bound the CLI yield handshake, independently of the selected Agent role."""

    yield_timeout_seconds: float = Field(default=5, ge=0, le=60)


class CLISettings(StrictSettings):
    """Shared command-client arguments and context capacity."""

    context_size: int | None = Field(default=None, gt=0)
    extra_args: str = ""
    extra_new_args: str = ""
    extra_resume_args: str = ""


class SummarySettings(StrictSettings):
    """Independent token and message limits for conversation compression."""

    max_tokens: int | None = Field(default=None, ge=0)
    model_context_size: int = Field(default=204800, gt=0)
    max_summary_tokens: int = Field(default=8192, gt=0)
    max_keep_msgs: int = Field(default=100, ge=0)
    tail_keep_msgs: int = Field(default=1, ge=0)

    def limits(self):
        """Validate the combined role/profile values after all sparse patches are merged."""
        if self.max_keep_msgs and self.tail_keep_msgs > self.max_keep_msgs:
            raise ValueError("tail_keep_msgs cannot exceed an enabled max_keep_msgs limit")
        return {"max_tokens": self.model_context_size if self.max_tokens is None else self.max_tokens,
                "max_summary_tokens": self.max_summary_tokens, "max_keep_msgs": self.max_keep_msgs,
                "tail_keep_msgs": self.tail_keep_msgs}


def initialize_message_limits(agent):
    """Use the same resolved execution limits in a primary Agent and every Sub."""
    settings = SummarySettings.model_validate(plain(agent.cfg.get_value("agent.conversation_summary", {})))
    for key, value in settings.limits().items():
        setattr(agent, key, value)


class RateSettings(StrictSettings):
    """Per-Agent model request pacing."""

    enabled: bool = False
    requests_per_second: float = Field(default=10, gt=0)
    check_every_n_seconds: float = Field(default=0.1, gt=0)
    max_bucket_size: int = Field(default=1, gt=0)


class TraceSettings(StrictSettings):
    """Per-Agent tracing destination and credential selection."""

    enable: bool = False
    public_key: str = Field(default="", repr=False)
    secret_key: str = Field(default="", repr=False)
    base_url: str = ""


class LoopSettings(StrictSettings):
    """Retry and liveness policy for the owning execution loop."""

    max_loop_retry: int = Field(default=10, ge=1)
    retry_delay_start: float = Field(default=5, ge=0, allow_inf_nan=False)
    retry_delay_end: float = Field(default=10, ge=0, allow_inf_nan=False)
    loop_alive_time: float = Field(default=120, ge=0, allow_inf_nan=False)


class AgentSettings(StrictSettings):
    """One field definition for complete settings and sparse scope patches."""

    backend: dict[str, Any] = Field(default_factory=dict)
    model_type: str = "openai"
    connection: Connection = Field(default_factory=Connection, repr=False)
    openai: dict[str, Any] = Field(default_factory=dict, repr=False)
    anthropic: dict[str, Any] = Field(default_factory=dict, repr=False)
    google_genai: dict[str, Any] = Field(default_factory=dict, repr=False)
    embed: dict[str, Any] = Field(default_factory=dict, repr=False)
    cli_backend: CLISettings = Field(default_factory=CLISettings)
    session: SessionSettings = Field(default_factory=SessionSettings)
    loop_settings: LoopSettings = Field(default_factory=LoopSettings)
    conversation_summary: SummarySettings = Field(default_factory=SummarySettings)
    rate_limiter: RateSettings = Field(default_factory=RateSettings)
    langfuse: TraceSettings = Field(default_factory=TraceSettings, repr=False)
    recursion_limit: int = Field(default=100000, gt=0)
    cmd_timeout: float | Literal["off", "none", "disabled"] = 1200.0
    call_time_out: int = Field(default=300, ge=0)
    tool_block_log_count: int = Field(default=100, ge=0)
    tool_block_log_min_interval: int = Field(default=10, ge=0)
    tool_block_log_max_interval: int = Field(default=0, ge=0)

    @field_validator("backend")
    @classmethod
    def backend_shape(cls, value):
        """Keep backend extension arguments open, but validate their framework envelope."""
        for name, spec in value.items():
            if name == "key_name":
                if not isinstance(spec, str) or not spec.strip():
                    raise ValueError("backend.key_name must be a nonempty registered backend name")
            elif not isinstance(spec, dict) or set(spec) - {"clss", "args"}:
                raise ValueError("Backend declarations contain clss and args mappings")
            elif ("clss" in spec and not isinstance(spec["clss"], str)) or ("args" in spec and not isinstance(spec["args"], dict)):
                raise ValueError("Backend clss must be a string and args must be a mapping")
        return value

    @field_validator("cmd_timeout")
    @classmethod
    def command_timeout(cls, value):
        """Reject negative or non-finite idle budgets without coercing booleans."""
        if isinstance(value, (int, float)) and (not isfinite(value) or value < 0):
            raise ValueError("cmd_timeout must be nonnegative or off")
        return value


class DirectSettings(StrictSettings):
    """Execution strategies available to a directly running single Agent."""

    interaction_mode: Literal["standard", "enhanced", "advanced"] = "standard"
    force_todo: bool = False
    use_todo_tools: bool = False
    autonomous_stage_work: bool = False
    max_stalled_rounds: int = Field(default=0, ge=0)


class LaunchSettings(StrictSettings):
    """Optional startup choices resolved after workflow selection."""

    embed_tools: Literal["auto", "on", "off"] = "auto"
    loop: bool = False
    loop_msg: str | None = None
    exit_on_completion: bool = False


def validate_domains(cfg, touched):
    """Check each updated domain before the next file or override is merged."""
    from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings, SubProfile
    from ucagent.core.orchestration.session_contracts import GlobalPolicy
    from ucagent.core.task.profiles import ManagementPolicy, WorkflowLaunchProfile
    from ucagent.core.task.catalog import CatalogSettings

    if "tool_ledger" in touched:
        from ucagent.core.tools.ledger import resolve_tool_ledger_config
        resolve_tool_ledger_config(cfg)
    if "tool_budget" in touched:
        from ucagent.core.tools.budget import resolve_tool_budget_config
        resolve_tool_budget_config(cfg)
    if "runtime_options" in touched:
        agent_scope(cfg)
        required = cfg.get_value("runtime_options.required_mcp_tools", [])
        if not isinstance(required, list) or not all(isinstance(item, str) and item.strip() for item in required):
            raise ValueError("runtime_options.required_mcp_tools must be a list of tool names")
    if "management" in touched:
        policy = ManagementPolicy.from_config(cfg)
        CatalogSettings.model_validate(policy.catalog)
        for profile in policy.profiles.values():
            WorkflowLaunchProfile.model_validate(profile)
        from ucagent.core.configuration.resolver import validate_defaults
        validate_defaults(policy)
    if "global" in touched:
        GlobalPolicy.model_validate(plain(cfg.get_value("global.policy", {})))
    for scope in ("single", "global", "common", "multi.super", "multi.sub"):
        if scope.split(".")[0] not in touched:
            continue
        agent_patch(cfg.get_value(scope + ".agent", {}))
        LaunchSettings.model_validate(plain(cfg.get_value(scope + ".execution", {})))
    if "single" in touched:
        DirectSettings.model_validate(plain(cfg.get_value("single.direct", {})))
    if "multi" in touched:
        if cfg.get_value("multi.super.delegation") is not None:
            DelegationSettings.model_validate(plain(cfg.get_value("multi.super.delegation")))
        for profile in plain(cfg.get_value("multi.sub.profiles", {})).values():
            SubProfile.model_validate(profile)


def validate_scopes(cfg, *, config_sections=()):
    """Validate declared scope shapes, including inactive layers, without starting backends."""
    allowed = CONFIG_SECTIONS | set(config_sections) | set(cfg.__dict__.get("_plugin_config_sections", ()))
    if cfg.__dict__.get("_execution_resolved"):
        allowed = allowed | {"agent"}
    unknown = set(cfg.as_dict()) - allowed
    if unknown:
        raise ValueError("Unknown configuration sections: " + ", ".join(sorted(unknown))
                         + ". Declare Agent settings under common.agent, single, global or multi; "
                           "plugin business sections must be declared by the plugin.")
    from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings, SubProfile
    from ucagent.core.task.catalog import CatalogSettings
    from ucagent.core.task.profiles import ManagementPolicy, WorkflowLaunchSettings
    scopes = {
        "common": {"agent"}, "single": {"agent", "direct", "execution"},
        "multi": {"super", "sub"},
        "global": {"agent", "policy", "prompts", "execution"},
        "global.policy": {"allowed_workflows", "max_parallel_supers", "max_runs_per_request"},
        "multi.super": {"agent", "delegation", "prompt", "execution"},
        "multi.sub": {"agent", "profiles", "prompt"},
        "agent_run": {"agent_role", "task_id", "workspace_id", "client_id", "result_path", "resume"},
    }
    runtime = plain(cfg.get_value("runtime_options", {}))
    declared = cfg.__dict__.get("_runtime_option_names", {"agent_mode", "agent_model_enabled", "required_mcp_tools"})
    if not isinstance(runtime, dict):
        raise ValueError("runtime_options must be a mapping")
    if type(runtime.get("agent_model_enabled", True)) is not bool:
        raise ValueError("runtime_options.agent_model_enabled must be a boolean")
    unknown_options = set(runtime) - declared
    if unknown_options:
        raise ValueError("Unknown runtime_options fields: " + ", ".join(sorted(unknown_options)))
    validate_domains(cfg, set(cfg.as_dict()))
    for path, fields in scopes.items():
        value = plain(cfg.get_value(path, {}))
        if not isinstance(value, dict):
            raise ValueError(f"{path} must be a mapping")
        if unknown := set(value) - fields:
            raise ValueError(f"Unknown {path} fields: {', '.join(sorted(unknown))}")
        if "agent" in value:
            agent_patch(value["agent"])
        if "execution" in value:
            LaunchSettings.model_validate(value["execution"])
    DirectSettings.model_validate(plain(cfg.get_value("single.direct", {})))
    threshold = cfg.get_value("vmanager.checker_repeat_failures", 8)
    if type(threshold) is not int or not 1 <= threshold <= 100:
        raise ValueError("vmanager.checker_repeat_failures must be an integer in 1..100")
    validate_task_fields(cfg)
    if cfg.get_value("multi.super.delegation") is not None:
        DelegationSettings.model_validate(plain(cfg.get_value("multi.super.delegation")))
    sub = plain(cfg.get_value("multi.sub.agent", {}))
    unsupported = {"loop_settings", "embed"}
    if unsupported & sub.keys():
        raise ValueError("multi.sub.agent does not support loop_settings or embed; use Super delegation limits for Sub execution")
    for value in plain(cfg.get_value("multi.sub.profiles", {})).values():
        SubProfile.model_validate(value)
        if unsupported & value.get("agent", {}).keys():
            raise ValueError("Sub profile agent settings do not support loop_settings or embed")
    CatalogSettings.model_validate(plain(cfg.get_value("management.catalog", {})))
    policy = ManagementPolicy.from_config(cfg)
    from ucagent.core.configuration.resolver import validate_defaults
    validate_defaults(policy)
    if cfg.get_value("management.profiles") is not None:
        WorkflowLaunchSettings.from_config(cfg, policy)


def plain(value):
    """Copy mappings at configuration ownership boundaries."""
    return value.as_dict() if isinstance(value, Config) else deepcopy(value)


def merge_settings(base, patch):
    """Merge mappings while replacing lists/scalars, including explicit false/zero/empty."""
    result = deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_settings(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def agent_scope(cfg):
    """Select a configuration scope independently of shared execution classes."""
    from ucagent.core.agent.mode import agent_role
    return agent_role(cfg)


def scope_path(scope):
    """Locate a mode or multi role in the declarative configuration."""
    return scope if scope in {"single", "global"} else f"multi.{scope}"


def launch_settings(cfg):
    """Read launch policy from the selected scope after configuration loading."""
    scope = cfg.__dict__.get("_execution_scope") or agent_scope(cfg)
    path = scope_path(scope) + ".execution"
    values = plain(cfg.get_value(path, {}))
    default_source = str(Path(__file__).resolve().parents[2] / "setting.yaml")
    explicit_loop = any("loop" in layer["values"] and layer["source"] != default_source
                        for layer in scope_declarations(cfg, path))
    if scope == "global" and values.get("loop_msg") and not explicit_loop:
        values["loop"] = True
    return LaunchSettings.model_validate(values)


def agent_patch(value):
    """Validate without filling defaults: only explicit fields participate in inheritance."""
    return AgentSettings.model_validate(plain(value)).model_dump(exclude_unset=True)


def worker_scopes(agent_mode):
    """Limit inherited settings to the roles that can execute this workflow."""
    if agent_mode == "single":
        return ("common.agent", "single.agent", "single.direct", "single.execution")
    if agent_mode == "multi":
        return ("common.agent", "multi.super", "multi.sub")
    raise ValueError("Choose single or multi for a workflow worker")


def child_launch_config(cfg, agent_mode):
    """Carry only applicable declarations and ordered startup overrides to a child process."""
    layers = []
    scopes = worker_scopes(agent_mode)
    # Single loads its own file. A distinct target inherits only common defaults,
    # plus operator overrides explicitly addressed to Single.
    paths = scopes if agent_mode == "multi" else ("common.agent",)
    for layer in cfg.__dict__.get("_config_layers", [{"source": "programmatic configuration", "kind": "file", "values": cfg.as_dict()}]):
        source = Path(layer["source"])
        package = Path(__file__).resolve().parents[2]
        if (layer["kind"] == "override" or source == package / "setting.yaml"
                or source == Path.home() / ".ucagent/setting.yaml" or source.parent == package / "core/locales"):
            continue
        values = Config()
        original = Config(layer["values"])
        for path in paths:
            value = original.get_value(path)
            if value is not None:
                values.set_value(path, plain(value))
        if values.as_dict():
            layers.append({**deepcopy(layer), "values": values.as_dict()})
    overrides = []
    for item in cfg.__dict__.get("_explicit_overrides", []):
        selected = {key: deepcopy(value) for key, value in flatten_config_values(item).items()
                    if any(key == scope or key.startswith(scope + ".") for scope in scopes)}
        if selected:
            overrides.append(selected)
    return {"layers": layers, "overrides": overrides}


def scope_declarations(cfg, path):
    """Keep source order within one scope, including direct programmatic configuration edits."""
    layers = cfg.__dict__.get("_config_layers", [])
    current = plain(cfg.get_value(path, {}))
    if not layers:
        return [{"source": path, "values": current}]
    def retained(value, final):
        """Discard keys removed by an explicit replacement or deletion before resolving aliases."""
        return {key: retained(item, final[key]) if isinstance(item, dict) and isinstance(final[key], dict) else item
                for key, item in value.items() if key in final}

    declarations, combined = [], {}
    for layer in layers:
        value = Config(layer["values"]).get_value(path)
        if value is not None:
            patch = retained(plain(value), current)
            combined = merge_settings(combined, patch)
            declarations.append({"source": layer["source"], "values": patch})
    # Library callers may mutate a loaded configuration before resolving it.
    if combined != current:
        changed = {key: value for key, value in flatten_config_values(current).items()
                   if flatten_config_values(combined).get(key) != value}
        patch = Config()
        for key, value in changed.items():
            from ucagent.util.config import _set_config_path_value
            _set_config_path_value(patch, key, value)
        declarations.append({"source": "programmatic configuration", "values": patch.as_dict()})
    return declarations


def agent_paths(scope):
    """Ordered YAML declaration paths for a role's effective agent settings."""
    paths = ["common.agent"]
    if scope == "sub":
        paths.append("multi.super.agent")
    paths.append(scope_path(scope) + ".agent")
    return paths


def resolve_agent_config(cfg, scope=None, *, profile_agent=None):
    """Resolve ordered declarations into one independent runtime execution projection."""
    validate_scopes(cfg)
    scope = scope or agent_scope(cfg)
    if scope not in {"single", "global", "super", "sub"}:
        raise ValueError("Unknown Agent configuration scope")
    if scope == "sub" and {"loop_settings", "embed"} & (plain(cfg.get_value("multi.sub.agent", {})) | (profile_agent or {})).keys():
        raise ValueError("Sub agent settings do not support loop_settings or embed")
    data = cfg.as_dict()
    data.pop("agent", None)
    if scope == "sub":
        data.setdefault("runtime_options", {})["agent_model_enabled"] = True
    if scope == "global":
        data.get("runtime_options", {}).pop("agent_mode", None)
    # Resolved template values are a plain mapping consumed by checkers and runtime snapshots.
    templates = data.pop("_temp_cfg", None)
    result = Config(deepcopy(data))
    if templates is not None:
        result._temp_cfg = deepcopy(templates)
    declarations = [{**layer, "path": path} for path in agent_paths(scope)
                    for layer in scope_declarations(cfg, path)]
    if profile_agent is not None:
        declarations.append({"path": "profile.agent", "source": "profile.agent", "values": profile_agent})
    provider = next((layer["values"]["model_type"] for layer in reversed(declarations)
                     if "model_type" in layer["values"]), "openai")
    effective, origins = {}, {}
    for layer in declarations:
        patch = agent_patch(layer["values"])
        mapped = {}
        connection = patch.pop("connection", {})
        for name in {"openai", provider} & {"openai", "anthropic", "google_genai"}:
            fields = ({"api_base": "openai_api_base", "api_key": "openai_api_key"} if name == "openai"
                      else {"api_base": "base_url"})
            for key, value in connection.items():
                if value not in (None, ""):
                    mapped.setdefault(name, {})[fields.get(key, key)] = value
        # Native fields win a tie in a single input layer; later layers always win.
        patch = merge_settings(mapped, patch)
        effective = merge_settings(effective, patch)
        origins.update({key: {"scope": layer["path"], "source": layer["source"]}
                        for key in flatten_config_values(patch)})
    settings = AgentSettings.model_validate(effective)
    settings.conversation_summary.limits()
    values = settings.model_dump(exclude={"connection"})
    if values["loop_settings"]["retry_delay_end"] < values["loop_settings"]["retry_delay_start"]:
        raise ValueError("loop_settings.retry_delay_end must not be below retry_delay_start")
    result.set_value("agent", values)
    for key in CONFIG_METADATA:
        if key in cfg.__dict__:
            object.__setattr__(result, key, deepcopy(cfg.__dict__[key]))
    object.__setattr__(result, "_execution_scope", scope)
    object.__setattr__(result, "_execution_origins", origins)
    object.__setattr__(result, "_execution_resolved", True)
    return result.freeze()


def execution_config(cfg):
    """Resolve raw launch data once; accept the private runtime projection unchanged."""
    return cfg if cfg.__dict__.get("_execution_resolved") else resolve_agent_config(cfg)


def _command_argument_source(resolved, declarations, key, value):
    """Describe command argument precedence without exposing the command or reading the environment."""
    field = key.split(".", 1)[1]
    backend = resolved.get_value("agent.backend.key_name")
    specific = f"backend.{backend}.args.{field}"
    origins = resolved.__dict__.get("_execution_origins", {})
    winner = specific if specific in origins else key
    selected = resolved.get_value("agent." + winner, value)
    detail = {"cleared": selected == "", "overridden": winner != key}
    if winner != key:
        detail["overridden_by"] = {"field": "agent." + winner, **origins[winner]}
    history = []
    environment = resolved.__dict__.get("_config_environment", {})
    for target in dict.fromkeys([key, winner]):
        for path in agent_paths(resolved.__dict__["_execution_scope"]):
            name = path + "." + target
            for source in declarations.get(name, ()):
                variables = environment.get(source, {}).get(name, {})
                history.append({"field": name, "source": source, "environment": variables})
    if history:
        detail["declarations"] = history
        detail["overridden"] = len(history) > 1 or winner != key
    return detail


def execution_rows(resolved):
    """Describe effective execution values without exposing provider or arbitrary client secrets."""
    origins = resolved.__dict__.get("_execution_origins", {})
    scope = resolved.__dict__.get("_execution_scope")
    declarations = {}
    for layer in resolved.__dict__.get("_config_layers", ()):
        for path in flatten_config_values(layer["values"]):
            if ".agent.cli_backend." in path or ".agent.backend." in path:
                declarations.setdefault(path, []).append(layer["source"])
    rows = []
    for key, value in flatten_config_values(resolved.agent.as_dict()).items():
        group, _, field = key.partition(".")
        safe_provider_fields = {"model_name", "max_tokens", "api_mode", "responses_probe_timeout",
                                "reasoning_effort", "temperature", "top_p", "dims"}
        sensitive = (group in {"connection", "openai", "anthropic", "google_genai", "embed"} and field not in safe_provider_fields
                     or group == "langfuse" and field != "enable"
                     or group == "backend" and key != "backend.key_name"
                     or group == "cli_backend" and field != "context_size")
        applicable = scope != "sub" or group not in {"embed", "loop_settings"}
        details = (_command_argument_source(resolved, declarations, key, value)
                   if group == "cli_backend" and field in {"extra_args", "extra_new_args", "extra_resume_args"} else {})
        rows.append({"field": "agent." + key, "value": "<redacted>" if sensitive else value, **details,
                     "applicable": applicable,
                     **({"reason": "Not consumed by Sub execution"} if not applicable else {}),
                     **origins.get(key, {"scope": "schema default", "source": "schema default"})})
    return rows


def explain_agent_config(cfg, scope=None):
    """Explain execution, launch and owned policy, without constructing models or predicting tasks."""
    resolved = resolve_agent_config(cfg, scope) if scope else execution_config(cfg)
    selected = resolved.__dict__["_execution_scope"]
    base = scope_path(selected)
    report = {"scope": selected, "fields": execution_rows(resolved), "settings": []}
    sections = [base + ".execution"] if selected != "sub" else []
    if selected == "single":
        sections.append("single.direct")
    elif selected == "global":
        sections.append("global.policy")
        report["child_configuration"] = "Resolved when a workflow, target config and profile are selected"
    elif selected == "super":
        sections.append("multi.super.delegation")
    for section in sections:
        values = (launch_settings(resolved).model_dump() if section.endswith(".execution")
                  else plain(resolved.get_value(section, {})))
        for key, value in flatten_config_values(values).items():
            derived = (section.endswith(".execution") and key == "loop" and value
                       and not resolved.get_value(section + ".loop", False))
            source_key = "loop_msg" if derived else key
            source = next((layer["source"] for layer in reversed(scope_declarations(resolved, section))
                           if source_key in flatten_config_values(layer["values"])), "schema default")
            report["settings"].append({"field": section + "." + key,
                "value": "<redacted>" if key == "loop_msg" or key.startswith("task_contracts") else value,
                "scope": section, "source": source,
                **({"derived_from": section + ".loop_msg"} if derived else {})})
    if selected in {"super", "sub"}:
        report["profiles"] = {name: execution_rows(resolve_agent_config(resolved, "sub", profile_agent=profile.get("agent", {})))
                           for name, profile in plain(resolved.get_value("multi.sub.profiles", {})).items()}
    return report
