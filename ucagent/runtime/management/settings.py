"""Read-only workflow configuration resolution shared by submission adapters."""
from copy import deepcopy
from pathlib import Path
import os

import yaml

from ucagent.core.agent.settings import worker_scopes
from ucagent.core.task.catalog import CatalogEntry
from ucagent.core.task.profiles import WorkflowLaunchProfile
from ucagent.runtime.task_contracts import workflow_mode
from ucagent.core.plugins import load_plugin, pinned_application_sources
from ucagent.runtime.management.command import default_environment, launch_environment
from ucagent.util.config import LAUNCH_CONFIG, flatten_config_values, get_config, validate_launch_config
from ucagent.util.functions import render_config_value
from ucagent.version import __version__


def submission_settings(workspace, cfg, req, workflow):
    """Resolve only the public business choices without constructing an Agent or running launch hooks."""
    environment = launch_environment(req, default_environment(cfg))
    sources = req.get("application_sources", [])
    providers = {}
    for source in dict.fromkeys(sources):
        item = load_plugin(source, check_dependencies=False)
        providers[item.plugin.name] = item
    name = req["workflow"].split(":")[0]
    owner = providers.get(name) or load_plugin(name)
    providers[name] = owner
    entry = CatalogEntry(req["workflow"], owner, workflow)
    names, resolved = resolve_child_settings(workspace, providers, entry, req, environment)
    from ucagent.core.agent.settings import launch_settings
    from ucagent.runtime.control.commands import validate_model_startup
    client = req.get("client_launch")
    commands = list(resolved.get_value("init_cmds", []))
    loop = launch_settings(resolved).loop
    if client:
        commands.extend(client.get("commands", ()))
        automatic = loop or (client["interface"] == "none" and not client["services"])
    else:
        commands.extend(req.get("icmd") or ())
        # Super executes its profile. The generic Web defaults may also contain
        # Single flags, which are removed when the worker command is built.
        automatic = req.get("loop", True) if req["agent_role"] == "single" else loop
    validate_model_startup(resolved, commands, automatic=automatic)
    return effective_settings(resolved, names)


def child_launch_context(req, *, result_path=None):
    """Apply the profile, explicit worker settings and authoritative identity in that order."""
    mode = workflow_mode(req["agent_role"], requested=req.get("agent_mode"))
    context = deepcopy(validate_launch_config(req.get("execution_config", {"layers": [], "overrides": []})))
    # Only worker declarations may cross the session boundary. Generated identity comes last.
    scopes = worker_scopes(mode)
    for values in [*(layer["values"] for layer in context["layers"]), *context["overrides"]]:
        for path in flatten_config_values(values):
            if not any(path == scope or path.startswith(scope + ".") for scope in scopes):
                raise ValueError("Invalid private launch settings. Only worker declarations can be inherited.")
    if mode == "multi" or req.get("owner_session_id"):
        profile = WorkflowLaunchProfile.model_validate(req["profile"])
        patch = profile.config_overrides(mode)
        if mode == "single":
            patch.update({"single.launch.loop": True, "single.launch.exit_on_completion": True})
        context["overrides"].insert(0, patch)
    identity = {"runtime_options.agent_mode": mode}
    if mode == "multi":
        identity["agent_run.agent_role"] = "super"
    if result_path is not None:
        identity.update({"agent_run.task_id": req["task_id"], "agent_run.client_id": req["client_id"],
                         "agent_run.workspace_id": req["workspace_id"], "agent_run.result_path": str(result_path)})
    context["overrides"].append(identity)
    return context


def effective_settings(resolved, names):
    """Validate the effective role's backend before any caller can reserve a task."""
    backend = resolved.get_value("agent.backend.key_name")
    if backend not in names:
        raise ValueError(f"Unknown backend {backend!r}. Select a backend declared in the task configuration.")
    return {"backend": backend,
            "agent_model_enabled": resolved.get_value("runtime_options.agent_model_enabled", True),
            "output": resolved.get_value("output") or "output",
            "use_skill": resolved.get_value("skill.use_skill", False)}


def resolve_child_settings(workspace, providers, entry, req, environment):
    """Resolve backend choices and the child settings used by the workflow validators."""
    token = LAUNCH_CONFIG.set(child_launch_context(req))
    try:
        return _resolve_child_settings(workspace, providers, entry, req, environment)
    finally:
        LAUNCH_CONFIG.reset(token)


def _resolve_child_settings(workspace, providers, entry, req, environment):
    from ucagent.core.agent.settings import resolve_agent_config
    from ucagent.util.config_references import ConfigFileRender, is_reference, reference_templates
    def application_root(name):
        if name in providers:
            return providers[name].plugin.root
        pinned = pinned_application_sources(environment)
        if name not in pinned:
            raise ValueError(f"Configuration references an unavailable application: {name}")
        return load_plugin(pinned[name], check_dependencies=False).plugin.root

    try:
        client = req.get("client_launch", {}).get("task_options", {})
        task = {} if "profile" in req else dict(req.get("override") or {})
        if req.get("backend") and req["agent_role"] == "single":
            task["single.agent.backend.key_name"] = req["backend"]
        if req.get("use_skill") is not None:
            task["skill.use_skill"] = req["use_skill"]
        output = client.get("output") or req.get("output")
        if output:
            task = {**task, "output": output}
        options = dict(config_file=req.get("config"), workspace=workspace, config_cwd=workspace,
                       cfg_override=[task, *(client.get("cfg_override") or [])], workflow_config_file=entry.workflow.config_file if entry else None)
        local_configs = {Path(req["config"])} if req.get("source_config") else set()

        def check_local_path(parent, reference):
            """Resolve copied YAML only from selected Config files, before any lookup fallback."""
            if parent not in local_configs:
                return
            source = Path(req["source_workspace"])
            candidate = parent.parent / reference
            path = candidate.resolve()
            if (not path.is_relative_to(source) or path != Path(os.path.abspath(candidate)) or not candidate.is_file()
                    or req["source_categories"].get(path.relative_to(source).as_posix()) != "config"):
                raise RuntimeError(f"Select {reference} referenced by {parent.name} as Config in the DUT directory "
                                   "or add it to files.config.")
            local_configs.add(path)

        discovery = ConfigFileRender(discover=True, environment=environment, check_local_path=check_local_path)
        cfg = get_config(**options, renderer=discovery)
        context = {"Version": __version__}
        if req.get("dut_name"):
            context["DUT"] = req["dut_name"]
        output = cfg.get_value("output") or "output"
        if not is_reference(output):
            context["OUT"] = render_config_value(output, reference_templates(cfg.template_overwrite.as_dict(), context))
        if discovery.has_references:
            # A reference may supply OUT or another selector needed by the final pass.
            for _ in range(2):
                templates = reference_templates(cfg.template_overwrite.as_dict(), context)
                preview = ConfigFileRender(templates, preview=True, environment=environment,
                                           check_local_path=check_local_path,
                                           application_root=application_root)
                cfg = get_config(**options, renderer=preview)
                resolved_output = cfg.get_value("output") or "output"
                if not preview.pending and context.get("OUT") == resolved_output:
                    break
                if not is_reference(resolved_output):
                    context["OUT"] = resolved_output
            if preview.pending and local_configs and "workflow" in req:
                raise RuntimeError("Resolve the YAML file and key templates in the selected Config files "
                                   "before launching. Check the DUT, Output and template_overwrite values.")
        if local_configs:
            req["source_config_files"] = sorted(
                path.relative_to(req["source_workspace"]).as_posix() for path in local_configs
                if path != Path(req["config"])
            )
        cfg.update_template(context)
        # Match the child's scope validation without running workspace-dependent template factories.
        if entry:
            object.__setattr__(cfg, "_plugin_config_sections", entry.owner.plugin.config_sections)
        resolved = resolve_agent_config(cfg, req["agent_role"])
    except (AssertionError, TypeError, ValueError, OSError, yaml.YAMLError) as error:
        raise ValueError("Cannot resolve child settings. Check the task configuration and profile.") from error
    if entry and entry.workflow.validate_launch_settings and "workflow" in req:
        entry.workflow.validate_launch_settings(resolved)
    declarations = resolved.get_value("agent.backend").as_dict()
    names = [name for name, spec in declarations.items()
             if isinstance(spec, dict) and spec.get("clss")]
    return names, resolved
