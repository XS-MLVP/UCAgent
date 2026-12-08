"""Compatibility fingerprints exclude execution-provider and management-only settings."""
import hashlib
import json
from ucagent.util.config import get_config
from ucagent.util.config_references import ConfigFileRender


_RUNTIME_SETTINGS = {
    "common", "single", "multi", "agent", "agent_run", "tui", "launch",
    "master_api", "cmd_api", "mcp_server", "web_terminal", "web_console",
}


def business_configuration_digest(config, override, workspace, workflow_config_file, *,
                                  dut_name, template_context_factory, config_applications):
    """Fingerprint resolved workflow/configuration semantics while permitting provider changes."""
    renderer = ConfigFileRender(discover=True)
    cfg = get_config(config, override, workspace=workspace,
                     workflow_config_file=workflow_config_file, renderer=renderer).as_dict()
    if renderer.has_references:
        from ucagent.core.agent.configuration import resolve_task_configuration
        # Use the task resolver for reference/factory semantics, without starting workers.
        overrides = [override, {"runtime_options.agent_mode": "multi", "agent_run.role": "super",
                                "runtime_options.workflow_handoff_enabled": False}]
        cfg = resolve_task_configuration(
            workspace, dut_name, config_file=config, cfg_override=overrides,
            workflow_config_file=str(workflow_config_file) if workflow_config_file else None,
            template_context_factory=template_context_factory,
            config_applications=config_applications, seed=0,
        ).cfg.as_dict()
    data = {key: value for key, value in cfg.items() if key not in _RUNTIME_SETTINGS}
    # Moving the execution circuit beside the stage manager must not change
    # business identity or prevent recovery when its limit is adjusted.
    if isinstance(data.get("vmanager"), dict):
        data["vmanager"] = {key: value for key, value in data["vmanager"].items()
                            if key != "checker_repeat_failures"}
    options = dict(data.get("runtime_options", {}))
    for key in ("agent_mode", "workflow_handoff_enabled"):
        options.pop(key, None)
    data["runtime_options"] = options
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
