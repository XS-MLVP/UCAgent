"""Resolve the task configuration and workflow resource contract used by Agent construction."""

from dataclasses import dataclass
from functools import partial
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
    ConfigFileRender, ConfigReferenceError, is_reference, reference_templates,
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
    launch_root: str | None = None
    global_catalog: object | None = None
    applications: tuple[str, ...] = ()
    initial_applications: tuple[str, ...] = ()
    initial_plugins: tuple[str, ...] = ()


def selected_extensions(discovery, plugin_selectors, loaded, *, check_dependencies, skip_default=False):
    """Resolve the task's ordinary plugins for both preview and execution."""
    selectors = plugin_selectors if plugin_selectors is not None else discovery.get_value("plugin.selectors", [])
    selector_source = discovery.__dict__.get("_config_sources", {}).get("plugin.selectors")
    if (plugin_selectors is None and skip_default
            and selector_source == str(Path(__file__).resolve().parents[2] / "setting.yaml")):
        selectors = []
    if not isinstance(selectors, (list, tuple)):
        raise ValueError("plugin.selectors must be a list of plugin IDs or project paths")
    extensions = load_plugins(selectors, search_paths=configured_plugin_search_paths(discovery),
                              check_dependencies=check_dependencies)
    for item in extensions:
        if item.plugin.kind != "plugin":
            raise ValueError(f"{item.plugin.name!r} is an application; select it with --app {item.plugin.name}")
        if any(previous.plugin.name == item.plugin.name for previous in loaded):
            raise ValueError(f"Extension {item.plugin.name!r} was selected more than once")
    return extensions


def config_application_resolver(sources, catalog, discovery, environment):
    """Register only referenced data providers in the task-local source map."""
    pinned = pinned_application_sources(environment)

    def application_root(name):
        if name not in sources:
            sources[name] = catalog.get(name) or load_plugin(pinned.get(name, name),
                search_paths=() if name in pinned else configured_plugin_search_paths(discovery),
                check_dependencies=False)
        plugin = sources[name].plugin
        if plugin.name != name or plugin.kind != "application":
            raise ConfigReferenceError(f"{name!r} does not resolve to an application with that ID")
        return plugin.root

    return application_root


def render_task_values(read, renderer, overrides, application_root, workspace, dut, output, factory, *, dependencies_only=False):
    """Resolve references, output and workflow context identically for admission and execution."""
    from ucagent.core.agent.settings import validate_task_fields, validate_task_layer
    bootstrap = renderer(discover=True)
    renderer = partial(renderer, validate_layer=validate_task_layer)
    inputs = [{key: val for key, val in item.items() if key == "output" or key.startswith("template_overwrite")}
              for item in overrides]
    cfg = read(inputs, renderer=bootstrap)
    values = {"Version": __version__, "WORKSPACE": str(workspace)}
    if dut is not None:
        values["DUT"] = dut
    explicit = output
    if bootstrap.has_references:
        raw = explicit if explicit is not None else cfg.get_value("output", "output")
        if not is_reference(raw):
            values["OUT"] = render_config_value(raw, reference_templates(cfg.template_overwrite.as_dict(), values))
        templates = reference_templates(cfg.template_overwrite.as_dict(), values)
        active = renderer(templates, application_root=application_root, preview=True)
    else:
        active = renderer()
    cfg = read(overrides, renderer=active)
    raw = explicit if explicit is not None else cfg.get_value("output", "output")
    base = {key: value for key, value in values.items() if key != "OUT"}
    output = render_config_value(raw, reference_templates(cfg.template_overwrite.as_dict(), base))
    if (not isinstance(output, str) or not output.strip() or is_reference(output)
            or "{" in output or "}" in output):
        raise ConfigReferenceError("output must resolve to a path before workflow template values are computed. "
                                   "Check for a dependency on {OUT} or a workflow template variable")
    if bootstrap.has_references and (values.get("OUT") != output or active.pending):
        values["OUT"] = output
        active = renderer(reference_templates(cfg.template_overwrite.as_dict(), values),
                          application_root=application_root, preview=True)
        cfg = read(overrides, renderer=active)
    values["OUT"] = output
    cfg.update_template(values)
    cfg.un_freeze()
    cfg.output = output
    cfg.freeze()
    if dependencies_only and active.pending:
        return cfg, values, {}, active

    def derive(current):
        """Apply the workflow's read-only projection to this configuration instance."""
        if not active.pending:
            validate_task_fields(current)
        options = current.get_value("runtime_options")
        if not isinstance(options, Config):
            raise ValueError("runtime_options must be a mapping")
        supplied = set(options.as_dict())
        enabled = options.get_value("agent_model_enabled")
        result = resolve_workflow_template_context(factory, current, values)
        if current.get_value("runtime_options.agent_model_enabled") is not enabled:
            raise ValueError("Workflow context cannot change runtime_options.agent_model_enabled")
        current.__dict__["_runtime_option_names"].update(set(current.runtime_options.as_dict()) - supplied)
        return result

    try:
        context = derive(cfg)
    except Exception as error:
        if active.pending:
            raise ConfigReferenceError("Workflow template values depend on unresolved references: "
                                       + "; ".join(active.pending)) from error
        raise
    templates = reference_templates(cfg.template_overwrite.as_dict(), {**context, **values})
    if active.pending:
        active = renderer(templates, application_root=application_root)
        cfg = read(overrides, renderer=active)
        cfg.un_freeze()
        cfg.output = output
        cfg.freeze()
        if derive(cfg) != context:
            raise ConfigReferenceError("Workflow context changed after resolving dependent references")
    cfg.update_template(templates)
    return cfg, values, context, active


def resolve_task_configuration(workspace, dut_name, output=None, config_file=None, cfg_override=None,
        *, plugin_selectors=None, plugins=None, workflow_config_file=None, applications=None,
        plugin_guide_doc_paths=(), plugin_skill_paths=(), template_dir=None, template_target=None,
        template_context_factory=None, plugin_runtime_config_keys=(), seed=None,
        configuration_workspace=None, config_applications=(), config_cwd=None, environment=None, used_keys=None, validate_executor=True,
        dependencies_only=False):
    """Select a workflow once, then resolve configuration and the resource manifest."""
    workspace = os.path.abspath(workspace)
    configuration_workspace = configuration_workspace or workspace
    read_config = partial(get_config, config_file, workspace=configuration_workspace, config_cwd=config_cwd)
    new_renderer = partial(ConfigFileRender, environment=environment, used_keys=used_keys, cache={})
    discovery = read_config(discovery_overrides(cfg_override), renderer=new_renderer(discover=True))
    from ucagent.core.agent.mode import agent_role
    role = agent_role(discovery)
    discovery.update_template({"WORKSPACE": configuration_workspace, "DUT": dut_name, "OUT": output or ""})
    search_paths = configured_plugin_search_paths(discovery)
    loaded = list(plugins or ())
    workflow_config_file = workflow_config_file or discovery.get_value("workflow_config_file", None)
    configured_apps = configured_application_selectors(
        discovery, skip_default=workflow_config_file is not None or role == "global")
    app_selectors = applications if applications is not None else configured_apps
    loaded.extend(selected_extensions(
        discovery, plugin_selectors, loaded,
        check_dependencies=role != "global", skip_default=not app_selectors))
    # Global's discovered catalog is not a request to run its default business application.
    global_catalog = None
    candidates = loaded
    if role == "global":
        from ucagent.core.task.catalog import WorkflowCatalog
        from ucagent.core.agent.settings import plain
        from ucagent.core.orchestration.session_contracts import GlobalPolicy
        policy = GlobalPolicy.model_validate(plain(discovery.get_value("global.policy", {})))
        global_catalog = WorkflowCatalog(discovery, plugins=loaded, allowed_workflows=policy.allowed_workflows)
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
        workflow_config_file = str(Path(__file__).resolve().parents[1] / "orchestration" / "global.yaml")
        cfg_override = list(cfg_override or []) if isinstance(cfg_override, list) else [cfg_override or {}]
        cfg_override.append({
            "management.catalog.application_selectors": normalized,
            "applications": [],
            "stage": [], "manager_tools": [], "template": None,
            "output": "mission", "write_dirs": ["mission"],
            "skill.enabled": False, "ex_tools": [],
            "runtime_options.required_mcp_tools": [],
        })
        loaded, selected, workflow_ref, canonical_applications = [], None, None, ()
        plugin_guide_doc_paths, plugin_skill_paths, plugin_runtime_config_keys = (), (), ()
        template_dir = template_target = template_context_factory = output = None
    elif workflow_config_file is not None:
        workflow_config_file = resolve_workflow_pointer_path(workflow_config_file)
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
    sources = {item.plugin.name: item for item in loaded}
    catalog = {item.plugin.name: item for item in config_applications}

    application_root = config_application_resolver(sources, catalog, discovery, environment)

    cfg_override = list(cfg_override or []) if isinstance(cfg_override, list) else [cfg_override or {}]
    cfg_override.append({"applications": list(canonical_applications),
                         "plugin.selectors": [item.selector for item in loaded if item.plugin.kind == "plugin"]})
    factory = template_context_factory
    if dependencies_only:
        factory = None
    cfg, values, context, _ = render_task_values(
        partial(read_config, workflow_config_file=workflow_config_file), new_renderer,
        cfg_override, application_root, workspace, dut_name, output, factory, dependencies_only=dependencies_only)
    if dependencies_only:
        return
    output = values["OUT"]
    from ucagent.core.agent.settings import resolve_agent_config, validate_scopes
    sections = tuple(name for item in [*sources.values(),
                     *(global_catalog.plugins.values() if global_catalog is not None else ())]
                     for name in item.plugin.config_sections)
    object.__setattr__(cfg, "_plugin_config_sections", sections)
    plugin_runtime_options = {
        key.split(".", 1)[1] for key in keys
        if isinstance(key, str) and key.startswith("runtime_options.") and "." not in key.split(".", 1)[1]
    }
    if plugin_runtime_options:
        declared = set(cfg.__dict__.get("_runtime_option_names", {"agent_mode", "agent_model_enabled", "required_mcp_tools"}))
        object.__setattr__(cfg, "_runtime_option_names", declared | plugin_runtime_options)
    validate_scopes(cfg, config_sections=sections)
    cfg = resolve_agent_config(cfg)
    from ucagent.core.configuration.resolver import validate_skill_request
    if role != "global":
        validate_skill_request(cfg, cfg_override if isinstance(cfg_override, list) else [cfg_override])
    docs, skills = collect_plugin_resources(loaded, selected, include_package_skills=cfg.skill.enabled)
    docs = tuple(dict.fromkeys(os.path.realpath(p) for p in [*docs, *(plugin_guide_doc_paths or ())]))
    skills = tuple(dict.fromkeys((name, os.path.realpath(p)) for name, p in [*skills, *(plugin_skill_paths or ())]))
    cfg.un_freeze()
    cfg.applications = list(canonical_applications)
    effective_seed = seed if seed is not None else cfg.get_value("seed")
    if effective_seed is not None and type(effective_seed) is not int:
        raise ValueError("seed must be an integer")
    cfg.seed = effective_seed if effective_seed is not None else random.randint(1, 999999)
    cfg._temp_cfg = values
    cfg.freeze()
    if validate_executor and role == "super":
        from ucagent.core.multi_agent.super_agent.contracts import load_settings
        load_settings(cfg, workspace)
    elif role == "global":
        from ucagent.core.orchestration.session_contracts import load_global_settings
        load_global_settings(cfg)
    resolve_guide_doc_copy_policy(cfg)
    resolve_plugin_guide_doc_copy_policy(cfg)
    return TaskConfiguration(cfg, workspace, dut_name, output, tuple(loaded), workflow_config_file,
        workflow_ref, docs, skills, template_dir, template_target, template_context_factory,
        context, tuple(dict.fromkeys(keys)), initial_workflow,
        configuration_workspace if role == "global" else None, global_catalog, canonical_applications, initial_applications, initial_plugins)

