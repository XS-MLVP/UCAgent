"""Compatibility fingerprints exclude execution-provider and management-only settings."""
import hashlib
import json
from ucagent.util.config import get_config
from ucagent.util.config_references import ConfigFileRender


_RUNTIME_SETTINGS = {
    "common", "global", "management", "single", "multi", "agent", "agent_run", "tui", "launch",
    "master_api", "cmd_api", "mcp_server", "web_terminal", "web_console",
}


def business_configuration_digest(config, override, workspace, workflow_config_file, *,
                                  agent_mode, dut_name, template_context_factory, config_applications, applications, plugin_selectors=(),
                                  config_cwd=None, environment=None):
    """Fingerprint resolved workflow/configuration semantics while permitting provider changes."""
    config_applications = tuple(config_applications)
    selection = {"applications": list(applications), "plugin.selectors": list(plugin_selectors)}
    overrides = [override, selection]
    renderer = ConfigFileRender(discover=True, environment=environment)
    cfg = get_config(config, overrides, workspace=workspace, config_cwd=config_cwd,
                     workflow_config_file=workflow_config_file, renderer=renderer).as_dict()
    if renderer.has_references:
        from ucagent.core.agent.configuration import resolve_task_configuration
        # Use the task resolver for reference/factory semantics, without starting subs.
        overrides.append({"runtime_options.agent_mode": agent_mode})
        names = {selector.split(":", 1)[0] for selector in applications}
        cfg = resolve_task_configuration(
            workspace, dut_name, config_file=config, cfg_override=overrides, config_cwd=config_cwd,
            applications=applications, plugin_selectors=plugin_selectors,
            plugins=[item for item in config_applications if item.plugin.name in names],
            workflow_config_file=str(workflow_config_file) if workflow_config_file else None,
            template_context_factory=template_context_factory,
            config_applications=config_applications, seed=0, environment=environment,
        ).cfg.as_dict()
    return resolved_business_digest(cfg)


def resolved_business_digest(cfg):
    """Fingerprint a resolved configuration without provider or management settings."""
    data = {key: value for key, value in cfg.items() if key not in _RUNTIME_SETTINGS}
    # Moving the execution circuit beside the stage manager must not change
    # business identity or prevent recovery when its limit is adjusted.
    if isinstance(data.get("vmanager"), dict):
        data["vmanager"] = {key: value for key, value in data["vmanager"].items()
                            if key != "checker_repeat_failures"}
    options = dict(data.get("runtime_options", {}))
    options.pop("agent_mode", None)
    data["runtime_options"] = options
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
