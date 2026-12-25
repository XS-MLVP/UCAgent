"""Decisions shared by the local launcher, Web submissions and worker admission."""
from pydantic import Field
from ucagent.core.agent.settings import (
    FrameworkSettings, InterfaceSettings, LaunchSettings, LogSettings, StrictSettings,
    TerminalSettings, McpSettings, agent_scope, launch_settings, plain,
)
from ucagent.util.config import flatten_config_values


class WebServices(StrictSettings):
    web_console: TerminalSettings = Field(default_factory=TerminalSettings)
    web_terminal: TerminalSettings = Field(default_factory=TerminalSettings)
    mcp: McpSettings = Field(default_factory=McpSettings)


class WebDefaults(StrictSettings):
    ui: InterfaceSettings = Field(default_factory=InterfaceSettings)
    services: WebServices = Field(default_factory=WebServices)
    logging: LogSettings = Field(default_factory=LogSettings)


def validate_defaults(policy):
    """Management defaults are sparse declarations, never arbitrary command text."""
    WebDefaults.model_validate(policy.web)
    from ucagent.core.agent.settings import AgentSettings, DirectSettings
    from ucagent.core.task.launch import BrowseRoot
    for item in policy.file_browser_roots:
        try:
            BrowseRoot.model_validate({"path": item} if isinstance(item, str) else item)
        except ValueError as error:
            raise ValueError(f"management.file_browser_roots: {error}") from None
    defaults = policy.task_defaults
    known = set(FrameworkSettings.model_fields) - {"deployment", "services", "init_cmds", "plugin", "history"}
    extra = defaults.keys() - known - {"common", "single", "multi", "output", "applications"}
    if extra:
        raise ValueError("Unknown management.task_defaults fields: " + ", ".join(sorted(extra)))
    FrameworkSettings.model_validate({k: v for k, v in defaults.items() if k in known})
    for name in ("common", "single", "multi"):
        if name not in defaults:
            continue
        value = defaults[name]
        if not isinstance(value, dict) or (name == "multi" and value.keys() - {"super", "sub"}):
            raise ValueError(f"Invalid management.task_defaults.{name}")
        for role, patch in (value.items() if name == "multi" else [(name, value)]):
            models = {"agent": AgentSettings}
            if role in ("single", "super"):
                models["execution"] = LaunchSettings
            if role == "single":
                models["direct"] = DirectSettings
            if not isinstance(patch, dict) or patch.keys() - models.keys():
                raise ValueError(f"Invalid defaults for {role}")
            for key, data in patch.items():
                models[key].model_validate(data)


def embedding_enabled(cfg):
    """Resolve the capability once for planning and construction."""
    from ucagent.core.backends import get_backend_class
    mode = launch_settings(cfg).embed_tools
    if mode == "off" or (mode == "auto" and agent_scope(cfg) == "single"):
        return False
    supported = get_backend_class(cfg).capabilities.model_rounds
    if mode == "on" and not supported:
        raise ValueError("The selected backend does not support embedding tools")
    return supported


def check_conflicts(patches):
    """A request may edit lists in order, but cannot contradict a scalar assignment."""
    seen = {}
    for patch in patches:
        for path, value in flatten_config_values(patch).items():
            if "[" in path or isinstance(value, (dict, list)) or (
                    isinstance(value, str) and (value.startswith("+") or value == "@delete")):
                continue
            if path in seen and (type(value) is not type(seen[path]) or value != seen[path]):
                raise ValueError(f"Conflicting explicit values for {path}")
            seen[path] = value


def web_options(cfg):
    """Project typed transport preferences into the worker request without task overrides."""
    settings = WebDefaults.model_validate(plain(cfg.get_value("management.web", {})))
    fields = {}
    ui = settings.ui
    if ui.mode is not None:
        fields.update(tui=ui.mode == "tui", human=ui.mode == "console")
    if "stream" in ui.model_fields_set:
        fields["stream_output"] = ui.stream
    if "enabled" in settings.logging.model_fields_set:
        fields["log"] = settings.logging.enabled
    for name in ("web_console", "web_terminal"):
        spec = getattr(settings.services, name)
        if name in settings.services.model_fields_set:
            fields[name] = f"{spec.host}:{spec.port}" if spec.enabled else False
    mcp = settings.services.mcp
    if "mcp" in settings.services.model_fields_set:
        fields.update(mcp_server=mcp.mode != "off", mcp_server_no_file_tools=mcp.mode == "restricted",
                      mcp_server_port=mcp.port, mcp_server_host=mcp.host)
    for key in ("workspace_base", "use_zip_workspace", "launch_mode"):
        if (value := cfg.get_value("deployment." + key)) is not None:
            fields[key] = plain(value)
    applications = cfg.get_value("management.task_defaults.applications")
    if applications is not None:
        fields["applications"] = plain(applications)
    return fields


def validate_skill_request(cfg, patches):
    """A stored directory may be dormant. A directory supplied for this run must be usable."""
    if not any("skill.extra_path" in flatten_config_values(item or {}) for item in patches):
        return
    from pathlib import Path
    if not cfg.get_value("skill.enabled", True):
        raise ValueError("--skill-path requires --skills when Skill support is disabled")
    path = cfg.get_value("skill.extra_path")
    if path and not Path(path).is_dir():
        raise ValueError("Select an existing Skill directory")
