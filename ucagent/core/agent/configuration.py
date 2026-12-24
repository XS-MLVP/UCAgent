"""Resolve the task configuration and workflow resource contract used by Agent construction."""

from dataclasses import dataclass
import os
from pathlib import Path
import random
from typing import Callable

from ucagent.core.plugins import (
    collect_plugin_resources, configured_application_selectors, configured_plugin_search_paths, load_plugin, load_plugins,
    load_pointer_workflow_plugin, pinned_application_sources, resolve_application_selection, validate_workflow_dependencies,
    resolve_guide_doc_copy_policy, resolve_plugin_guide_doc_copy_policy,
    resolve_workflow_template_context,
)
from ucagent.util.config import Config, get_config, resolve_workflow_pointer_path, discovery_overrides
from ucagent.util.config_references import (
    ConfigFileRender, ConfigReferenceError, is_reference,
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
    workflow_ref: str | None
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
    applications: tuple[str, ...] = ()
    initial_applications: tuple[str, ...] = ()
    initial_plugins: tuple[str, ...] = ()


def resolve_task_configuration(workspace, dut_name, output=None, config_file=None, cfg_override=None,
        *, plugin_selectors=None, plugins=None, workflow_config_file=None, applications=None,
        plugin_guide_doc_paths=(), plugin_skill_paths=(), template_dir=None, template_target=None,
        template_context_factory=None, plugin_runtime_config_keys=(), seed=None,
        configuration_workspace=None, config_applications=()):
    """Select a workflow once, then resolve configuration and the resource manifest."""
    workspace = os.path.abspath(workspace)
    configuration_workspace = configuration_workspace or workspace
    discovery = get_config(config_file, discovery_overrides(cfg_override), configuration_workspace, discovery=True)
    from ucagent.core.multi_agent.mode import agent_role
    role = agent_role(discovery)
    discovery.update_template({"WORKSPACE": configuration_workspace, "DUT": dut_name, "OUT": output or ""})
    search_paths = configured_plugin_search_paths(discovery)
    loaded = list(plugins or ())
    workflow_config_file = workflow_config_file or discovery.get_value("workflow_config_file", None)
    configured_apps = configured_application_selectors(
        discovery, skip_default=workflow_config_file is not None or role == "global")
    app_selectors = applications if applications is not None else configured_apps
    selectors = plugin_selectors if plugin_selectors is not None else discovery.get_value("plugin.selectors", [])
    selector_source = discovery.__dict__.get("_config_sources", {}).get("plugin.selectors")
    if (plugin_selectors is None and not app_selectors
            and selector_source == str(Path(__file__).resolve().parents[2] / "setting.yaml")):
        selectors = []
    if not isinstance(selectors, (list, tuple)):
        raise ValueError("plugin.selectors must be a list of plugin IDs or project paths")
    for item in load_plugins(selectors, search_paths=search_paths, check_dependencies=role != "global"):
        if item.plugin.kind != "plugin":
            raise ValueError(f"{item.plugin.name!r} is an application; select it with --application {item.plugin.name}")
        if any(previous.plugin.name == item.plugin.name for previous in loaded):
            raise ValueError(f"Extension {item.plugin.name!r} was selected more than once")
        loaded.append(item)
    # Global's discovered catalog is not a request to run its default business application.
    global_catalog = None
    candidates = loaded
    if role == "global":
        from ucagent.core.multi_agent.global_agent.catalog import GlobalWorkflowCatalog
        global_catalog = GlobalWorkflowCatalog(discovery, plugins=loaded)
        candidates = list(global_catalog.plugins.values())
    app_loaded, selected = resolve_application_selection(
        app_selectors, candidates, search_paths=search_paths, check_dependencies=role != "global")
    loaded.extend(item for item in app_loaded if not any(existing.plugin.name == item.plugin.name for existing in loaded))
    workflow_ref = f"{selected[0].plugin.name}:{selected[1].name}" if selected else None
    canonical_applications = tuple(workflow_ref if selected and item.plugin.name == selected[0].plugin.name
                                   else item.plugin.name for item in app_loaded)
    initial_workflow = None
    initial_applications, initial_plugins = (), ()
    if role == "global":
        initial_applications = canonical_applications
        initial_plugins = tuple(str(Path(item.source).resolve()) if item.python_import_root is not None else item.selector
                                for item in loaded if item.plugin.kind == "plugin")
        if workflow_ref:
            initial_workflow = global_catalog.resolve(workflow_ref).ref
        normalized = [str(Path(item.selector).resolve()) if Path(item.selector).exists() else item.selector
                      for item in global_catalog.plugins.values()]
        workflow_config_file = str(Path(__file__).resolve().parents[1] / "multi_agent" / "global_agent" / "workflow.yaml")
        cfg_override = list(cfg_override or []) if isinstance(cfg_override, list) else [cfg_override or {}]
        cfg_override.append({
            "multi.global.policy.application_selectors": normalized,
            "applications": [],
            "stage": [], "manager_tools": [], "template": None,
            "output": "mission", "write_dirs": ["mission"],
            "skill.use_skill": False, "ex_tools": [],
            "runtime_options.required_mcp_tools": [],
        })
        loaded, selected, workflow_ref, canonical_applications = [], None, None, ()
        plugin_guide_doc_paths, plugin_skill_paths, plugin_runtime_config_keys = (), (), ()
        template_dir = template_target = template_context_factory = output = None
    elif workflow_config_file is not None:
        workflow_config_file = resolve_workflow_pointer_path(workflow_config_file, discovery.get_value("lang", "zh"))
        if selected is not None and Path(workflow_config_file).resolve() != selected[1].config_file.resolve():
            raise ValueError("workflow_config_file conflicts with the selected application workflow")
        if selected is None:
            selected = load_pointer_workflow_plugin(workflow_config_file, loaded)
            if selected:
                canonical_applications = (f"{selected[0].plugin.name}:{selected[1].name}",)
    keys = [key for item in loaded for key in item.plugin.runtime_config_keys]
    keys.extend(plugin_runtime_config_keys or ())
    if selected is not None:
        owner, workflow = selected
        validate_workflow_dependencies(owner.plugin.name, workflow)
        if workflow.template_dir is not None and template_dir is not None:
            expected = str(workflow.template_dir.parent.resolve())
            if os.path.realpath(template_dir) != expected:
                raise ValueError("application workflow template_dir and --template-dir are mutually exclusive")
        workflow_config_file = str(workflow.config_file)
        workflow_ref = f"{owner.plugin.name}:{workflow.name}"
        keys.extend(workflow.runtime_config_keys)
        if workflow.template_dir is not None:
            template_dir = str(workflow.template_dir.parent)
            template_target = workflow.template_target
        template_context_factory = workflow.template_context_factory
    # Catalog providers supply configuration data without activating runtime contributions.
    sources = {item.plugin.name: item for item in [*config_applications, *loaded]}
    pinned_sources = pinned_application_sources()

    def application_root(name):
        """Resolve data providers without activating their runtime contributions."""
        if name not in sources:
            sources[name] = load_plugin(pinned_sources.get(name, name),
                search_paths=() if name in pinned_sources else configured_plugin_search_paths(discovery),
                check_dependencies=False)
        plugin = sources[name].plugin
        if plugin.name != name or plugin.kind != "application":
            raise ConfigReferenceError(f"{name!r} does not resolve to an application with that ID")
        return plugin.root

    cfg_override = list(cfg_override or []) if isinstance(cfg_override, list) else [cfg_override or {}]
    cfg_override.append({"applications": list(canonical_applications),
                         "plugin.selectors": [item.selector for item in loaded if item.plugin.kind == "plugin"]})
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
    docs, skills = collect_plugin_resources(loaded, selected, include_package_skills=cfg.skill.use_skill)
    docs = tuple(dict.fromkeys(os.path.realpath(p) for p in [*docs, *(plugin_guide_doc_paths or ())]))
    skills = tuple(dict.fromkeys((name, os.path.realpath(p)) for name, p in [*skills, *(plugin_skill_paths or ())]))
    cfg.un_freeze()
    cfg.applications = list(canonical_applications)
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
        workflow_ref, docs, skills, template_dir, template_target, template_context_factory,
        context, tuple(dict.fromkeys(keys)), initial_workflow,
        cfg.get_value("multi.global.policy.project_root") if agent_role(cfg) == "global" else None, global_catalog, canonical_applications, initial_applications, initial_plugins)

