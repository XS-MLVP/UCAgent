"""Resolve the task configuration and workflow resource contract used by Agent construction."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import random
from typing import Callable

from ucagent.core.plugins import (
    collect_plugin_resources, configured_plugin_search_paths, load_plugin, load_plugins,
    load_pointer_workflow_plugin, resolve_application_workflow, resolve_plugin_workflow, validate_workflow_dependencies,
    resolve_guide_doc_copy_policy, resolve_plugin_guide_doc_copy_policy,
    resolve_workflow_template_context,
)
from ucagent.util.config import Config, get_config, resolve_workflow_pointer_path, discovery_overrides
from ucagent.util.config_references import (
    CONFIG_APPLICATION_SOURCES_ENV, ConfigFileRender, ConfigReferenceError, is_reference,
)
from ucagent.util.functions import render_config_value
from ucagent.version import __version__


@dataclass(frozen=True)
class TaskConfiguration:
    """Keep the final config, selected workflow and its resources together."""

    cfg: Config
    workspace: str
    dut_name: str
    output: str
    plugins: tuple
    workflow_config_file: str | None
    plugin_workflow: str | None
    guide_doc_paths: tuple[str, ...]
    skill_paths: tuple[tuple[str, str], ...]
    template_dir: str | None
    template_target: str | None
    template_context_factory: Callable | None
    template_context: dict
    runtime_config_keys: tuple[str, ...]
    initial_workflow: str | None = None
    project_root: str | None = None
    global_catalog: object | None = None


def resolve_task_configuration(workspace, dut_name, output=None, config_file=None, cfg_override=None,
        *, plugin_selectors=(), plugins=None, workflow_config_file=None, plugin_workflow=None,
        plugin_guide_doc_paths=(), plugin_skill_paths=(), template_dir=None, template_target=None,
        template_context_factory=None, plugin_runtime_config_keys=(), seed=None,
        configuration_workspace=None, application=None, config_applications=()):
    """Select a workflow once, then resolve configuration and the resource manifest."""
    workspace = os.path.abspath(workspace)
    configuration_workspace = configuration_workspace or workspace
    discovery = get_config(config_file, discovery_overrides(cfg_override), configuration_workspace, discovery=True)
    from ucagent.core.multi_agent.mode import agent_role
    role = agent_role(discovery)
    discovery.update_template({"WORKSPACE": configuration_workspace, "DUT": dut_name, "OUT": output or ""})
    if application:
        search_paths = configured_plugin_search_paths(discovery)
        check_dependencies = role != "global"
        plugins = [*(plugins or ()), *load_plugins(
            plugin_selectors, search_paths=search_paths, check_dependencies=check_dependencies,
        )]
        plugin_selectors = ()
        app = next((item for item in plugins if item.plugin.name == application), None)
        if app is None:
            app = load_plugin(application, search_paths=search_paths, check_dependencies=check_dependencies)
            plugins.append(app)
        workflow = resolve_application_workflow(app, plugin_workflow)
        plugin_workflow = f"{app.plugin.name}:{workflow.name}"
    initial_workflow = None
    global_catalog = None
    if role == "global":
        from ucagent.core.multi_agent.global_agent.catalog import GlobalWorkflowCatalog
        global_catalog = GlobalWorkflowCatalog(discovery, selectors=plugin_selectors, plugins=plugins or ())
        if plugin_workflow:
            initial_workflow = global_catalog.resolve(plugin_workflow).ref
        normalized = [str(Path(item.selector).resolve()) if Path(item.selector).exists() else item.selector
                      for item in global_catalog.plugins.values()]
        workflow_config_file = str(Path(__file__).resolve().parents[1] / "multi_agent" / "global_agent" / "workflow.yaml")
        cfg_override = list(cfg_override or []) if isinstance(cfg_override, list) else [cfg_override or {}]
        cfg_override.append({
            "multi.global.policy.plugin_selectors": normalized,
            "workflow": workflow_config_file,
            "stage": [], "manager_tools": [], "template": None,
            "output": "mission", "write_dirs": ["mission"],
            "skill.use_skill": False, "ex_tools": [],
            "runtime_options.required_mcp_tools": [],
        })
        plugins, plugin_selectors, plugin_workflow = (), (), None
        plugin_guide_doc_paths, plugin_skill_paths, plugin_runtime_config_keys = (), (), ()
        template_dir = template_target = template_context_factory = output = None
    loaded = list(plugins or ())
    if plugin_selectors:
        loaded.extend(load_plugins(plugin_selectors, search_paths=configured_plugin_search_paths(discovery)))
    if plugin_workflow and ":" in plugin_workflow:
        owner = plugin_workflow.strip().split(":", 1)[0]
        if owner and not any(item.plugin.name == owner for item in loaded):
            loaded.append(load_plugin(owner, search_paths=configured_plugin_search_paths(discovery)))
    selected = resolve_plugin_workflow(loaded, plugin_workflow) if plugin_workflow else None
    if selected is None:
        selector = workflow_config_file or discovery.get_value("workflow", None)
        if selector is not None:
            if not isinstance(selector, str) or not selector.strip():
                raise ValueError("workflow must be a non-empty selector or null")
            workflow_config_file = resolve_workflow_pointer_path(selector, discovery.get_value("lang", "zh"))
            if not Path(workflow_config_file).is_file():
                raise FileNotFoundError(f"Default workflow config file '{workflow_config_file}' was not found.")
            selected = load_pointer_workflow_plugin(workflow_config_file, loaded)
    keys = [key for item in loaded for key in item.plugin.runtime_config_keys]
    keys.extend(plugin_runtime_config_keys or ())
    if selected is not None:
        owner, workflow = selected
        validate_workflow_dependencies(owner.plugin.name, workflow)
        if workflow.template_dir is not None and template_dir is not None:
            expected = str(workflow.template_dir.parent.resolve())
            if os.path.realpath(template_dir) != expected:
                raise ValueError("plugin workflow template_dir and --template-dir are mutually exclusive")
        workflow_config_file = str(workflow.config_file)
        plugin_workflow = f"{owner.plugin.name}:{workflow.name}"
        keys.extend(workflow.runtime_config_keys)
        if workflow.template_dir is not None:
            template_dir = str(workflow.template_dir.parent)
            template_target = workflow.template_target
        template_context_factory = workflow.template_context_factory
    docs, skills = collect_plugin_resources(loaded, selected)
    docs = tuple(dict.fromkeys(os.path.realpath(p) for p in [*docs, *(plugin_guide_doc_paths or ())]))
    skills = tuple(dict.fromkeys((name, os.path.realpath(p)) for name, p in [*skills, *(plugin_skill_paths or ())]))
    # Catalog providers supply configuration data without activating runtime contributions.
    sources = {item.plugin.name: item for item in [*config_applications, *loaded]}
    pinned_sources = {}
    if discovery.get_value("agent_run.role") == "super":
        pinned_sources = json.loads(os.environ.get(CONFIG_APPLICATION_SOURCES_ENV, "{}"))

    def application_root(name):
        """Resolve data providers without activating their runtime contributions."""
        if name not in sources:
            sources[name] = load_plugin(pinned_sources.get(name, name), search_paths=configured_plugin_search_paths(discovery),
                                       check_dependencies=False)
        plugin = sources[name].plugin
        if plugin.name != name or plugin.kind != "application":
            raise ConfigReferenceError(f"{name!r} does not resolve to an application with that ID")
        return plugin.root

    # Read selection data without expanding fragments before their task context exists.
    bootstrap = ConfigFileRender(discover=True)
    overrides = cfg_override if isinstance(cfg_override, list) else [cfg_override or {}]
    template_inputs = [{key: val for key, val in item.items() if key == "output" or key.startswith("template_overwrite")}
                       for item in overrides]
    cfg = get_config(config_file, template_inputs, configuration_workspace,
                     workflow_config_file=workflow_config_file, renderer=bootstrap)
    if bootstrap.has_references:
        explicit_output = output
        output = cfg.get_value("output") if output is None else output
        values = {"DUT": dut_name, "Version": __version__, "WORKSPACE": workspace}
        if not is_reference(output):
            output_context = {**render_config_value(cfg.template_overwrite.as_dict(), values), **values}
            values["OUT"] = render_config_value(output, output_context) or "output"
        templates = {**render_config_value(cfg.template_overwrite.as_dict(), values), **values}
        preview = ConfigFileRender(templates, application_root=application_root, preview=True)
        # Resolve references that the workflow's template factory may consume.
        cfg = get_config(config_file, cfg_override, configuration_workspace,
                         workflow_config_file=workflow_config_file, renderer=preview)
        output = render_config_value(explicit_output, templates) if explicit_output is not None else cfg.get_value("output") or "output"
        if not isinstance(output, str) or is_reference(output) or "{" in output or "}" in output:
            raise ConfigReferenceError("output must resolve to a path before workflow template values are computed. Check for a dependency on {OUT} or a workflow template variable")
        if template_context_factory is not None and values.get("OUT") != output:
            preview = ConfigFileRender({**templates, "OUT": output}, application_root=application_root, preview=True)
            cfg = get_config(config_file, cfg_override, configuration_workspace,
                             workflow_config_file=workflow_config_file, renderer=preview)
        values["OUT"] = output
        cfg.update_template(values)
        try:
            context = resolve_workflow_template_context(template_context_factory, cfg, values)
        except Exception as error:
            if preview.pending:
                raise ConfigReferenceError("Workflow template values depend on unresolved references: " + "; ".join(preview.pending)) from error
            raise
        renderer = ConfigFileRender({**render_config_value(cfg.template_overwrite.as_dict(), {**context, **values}),
                                     **context, **values},
                                    application_root=application_root)
        cfg = get_config(config_file, cfg_override, configuration_workspace,
                         workflow_config_file=workflow_config_file, renderer=renderer)
    else:
        cfg = get_config(config_file, cfg_override, configuration_workspace, workflow_config_file=workflow_config_file)
        output = output if output is not None else cfg.get_value("output") or "output"
        values = {"OUT": output, "DUT": dut_name, "Version": __version__, "WORKSPACE": workspace}
        cfg.update_template(values)
        context = resolve_workflow_template_context(template_context_factory, cfg, values)
        resolved_values = cfg.template_overwrite.as_dict()
        resolved_values.update(context)
        cfg.update_template(resolved_values)
    from ucagent.core.agent.settings import resolve_agent_config, validate_scopes
    sections = tuple(name for item in [*loaded, *sources.values(),
                     *(global_catalog.plugins.values() if global_catalog is not None else ())]
                     for name in item.plugin.config_sections)
    object.__setattr__(cfg, "_plugin_config_sections", sections)
    validate_scopes(cfg, config_sections=sections)
    cfg = resolve_agent_config(cfg)
    cfg.un_freeze()
    cfg.seed = seed if seed is not None else random.randint(1, 999999)
    cfg._temp_cfg = values
    cfg.freeze()
    from ucagent.core.multi_agent.super_agent.contracts import load_settings
    load_settings(cfg, workspace)
    from ucagent.core.workflow.contracts import load_handoff_settings
    load_handoff_settings(cfg)
    from ucagent.core.multi_agent.global_agent.session_contracts import load_global_settings
    load_global_settings(cfg)
    resolve_guide_doc_copy_policy(cfg)
    resolve_plugin_guide_doc_copy_policy(cfg)
    return TaskConfiguration(cfg, workspace, dut_name, output, tuple(loaded), workflow_config_file,
        plugin_workflow, docs, skills, template_dir, template_target, template_context_factory,
        context, tuple(dict.fromkeys(keys)), initial_workflow,
        cfg.get_value("multi.global.policy.project_root") if agent_role(cfg) == "global" else None, global_catalog)

