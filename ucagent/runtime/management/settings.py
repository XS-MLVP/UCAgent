"""Read-only workflow configuration resolution shared by submission adapters."""
from copy import deepcopy
from functools import partial
from pathlib import Path
import os

import yaml

from ucagent.core.agent.settings import skills_enabled, worker_scopes
from ucagent.core.task.catalog import CatalogEntry
from ucagent.core.task.contracts import YAML_WORKFLOW
from ucagent.core.task.launch import ExecutionOptions, SingleLaunchOptions, mcp_mode
from ucagent.core.task.profiles import WorkflowLaunchProfile
from ucagent.runtime.task_contracts import workflow_mode
from ucagent.core.plugins import load_plugin
from ucagent.runtime.management.command import default_environment, launch_environment
from ucagent.util.config import LAUNCH_CONFIG, flatten_config_values, get_config, validate_launch_config
from ucagent.util.workspace_identity import read_workspace_identity


# These fields have exactly one owner during admission, queueing and resume.
# Translate to the Agent constructor only when granting an execution.
MANAGED_OPTIONS = {"config": "config_file", "force_stage_index": "force_stage_index"}


def validate_managed_options(req):
    """Protect managed history and identity at every admission and execution boundary."""
    client = (req.get("client_launch") or {}).get("task_options", {})
    if set(client).intersection(MANAGED_OPTIONS.values()):
        raise ValueError("Supply managed options only in the launch request")
    mode = workflow_mode(req["agent_role"], requested=req.get("agent_mode"))
    for patch in [req.get("override") or {}, *(client.get("cfg_override") or [])]:
        values = flatten_config_values(patch)
        if any(key == "agent_run" or key.startswith("agent_run.") for key in values):
            raise ValueError("agent_run is assigned by Master")
        if values.get("runtime_options.agent_mode", mode) != mode:
            raise ValueError("The task mode must match the workspace executor")
    rewind = req.get("force_stage_index")
    if rewind is not None and (type(rewind) is not int or rewind < 0):
        raise ValueError("force_stage_index must be a non-negative integer")


def check_execution_settings(workspace, cfg, req, *, dispatch=False):
    """Preflight the actual selected workflow before replacing an execution or dispatching it."""
    from ucagent.runtime.workspace_preparation import resolve_task_workflow
    effective = dict(req)
    if ref := req.get("auxiliary_workflow"):
        effective = {**req, "workflow": ref, "applications": req["client_launch"]["applications"]}
    workflow = resolve_task_workflow(effective)
    settings = submission_settings(workspace, cfg, effective, workflow)
    if dispatch and req.get("effective_settings") and (
            req["effective_settings"] != settings or req.get("settings_digest") != effective.get("settings_digest")):
        raise ValueError("Task settings changed while queued. Review the configuration and submit again.")
    req.update(effective_settings=settings, settings_digest=effective["settings_digest"],
               managed_defaults=effective["managed_defaults"])
    if "config_mounts" in effective:
        req["config_mounts"] = effective["config_mounts"]
    if "resume_state" in effective:
        req["resume_state"] = effective["resume_state"]


def submission_settings(workspace, cfg, req, workflow):
    """Resolve only the public business choices without constructing an Agent or running launch hooks."""
    validate_managed_options(req)
    from ucagent.core.agent.settings import plain
    req["managed_defaults"] = plain(cfg.get_value("management.task_defaults", {}))
    environment = launch_environment(req, default_environment(cfg))
    sources = req.get("application_sources", [])
    providers = {}
    for source in dict.fromkeys(sources):
        item = load_plugin(source, check_dependencies=False)
        providers[item.plugin.name] = item
    entry = None
    if req["applications"]:
        name = req["workflow"].split(":")[0]
        owner = providers.get(name) or load_plugin(name)
        providers[name] = owner
        entry = CatalogEntry(req["workflow"], owner, workflow)
    names, resolved = resolve_child_settings(workspace, providers, entry, req, environment)
    settings = effective_settings(resolved, names)
    from ucagent.core.configuration.resolver import validate_skill_request
    validate_skill_request(resolved, [req.get("override", {}), req.get("profile", {}).get("task", {}),
                                      *req.get("client_launch", {}).get("task_options", {}).get("cfg_override", [])])
    from ucagent.core.agent.settings import launch_settings
    from ucagent.runtime.control.commands import validate_model_startup, validate_backend_services
    client = req.get("client_launch")
    commands = list(resolved.get_value("init_cmds", []))
    loop = launch_settings(resolved).loop
    if client:
        # The original CLI only saw the management root. Rebuild presentation
        # preferences from the admitted task, including its explicit CLI overrides.
        if not req.get("resume_parent"):
            client.update(log=resolved.get_value("logging.enabled", False),
                          log_file=resolved.get_value("logging.file"),
                          msg_file=resolved.get_value("logging.message_file"))
        client["task_options"]["stream_output"] = resolved.get_value("ui.stream", False)
        commands.extend(client.get("commands", ()))
        automatic = client["interface"] == "none" and not client["services"]
        mcp = "mcp" in client["services"]
    else:
        commands.extend(req.get("icmd") or ())
        # Super executes its profile. The generic Web defaults may also contain
        # Single flags, which are removed when the worker command is built.
        automatic = False
        mcp = mcp_mode(req) != "off"
    requested = validate_model_startup(resolved, commands, automatic=automatic, loop=loop)
    if req["agent_role"] == "super":
        from ucagent.core.multi_agent.super_agent.contracts import load_settings
        load_settings(resolved, workspace)
        from ucagent.runtime.management.resume import snapshot, validate_resume_settings
        state = snapshot(resolved, req)
        if req.get("resume_patch") is not None:
            validate_resume_settings(req["resume_state"], state)
        req["resume_state"] = state
    validate_backend_services(resolved, requested, mcp, environment=environment if client else None)
    from ucagent.core.agent.stages import saved_stage_skips, validate_stage_selection
    from ucagent.util.functions import ucagent_info_path
    from ucagent.util.progress import read_progress, runtime_progress_path
    options = (client or {}).get("task_options", {})
    saved_skips = None
    if req.get("force_stage_index") is not None:
        progress_file = resolved.get_value("vmanager.progress_file", None)
        path = ucagent_info_path(workspace, progress_file) if progress_file else runtime_progress_path(workspace)
        saved_skips = saved_stage_skips(read_progress(path))
    validate_stage_selection(resolved, options.get("stage_skip_list", req.get("skip")),
                             options.get("stage_unskip_list", req.get("unskip")), req.get("force_stage_index"),
                             require_stages=req.get("workflow") == YAML_WORKFLOW, saved_skips=saved_skips)
    return settings


def child_launch_context(req, *, result_path=None):
    """Apply the profile, explicit worker settings and authoritative identity in that order."""
    mode = workflow_mode(req["agent_role"], requested=req.get("agent_mode"))
    context = deepcopy(validate_launch_config(req.get("execution_config", {"layers": [], "overrides": []})))
    if "clear" in context:
        raise ValueError("Only Master may reset inherited settings")
    # Only worker declarations may cross the session boundary. Generated identity comes last.
    scopes = worker_scopes(mode)
    for values in [*(layer["values"] for layer in context["layers"]), *context["overrides"]]:
        for path in flatten_config_values(values):
            if not any(path == scope or path.startswith(scope + ".") for scope in scopes):
                raise ValueError("Invalid private launch settings. Only worker declarations can be inherited.")
    if defaults := req.get("managed_defaults"):
        from ucagent.core.configuration.resolver import validate_defaults
        from ucagent.core.task.profiles import ManagementPolicy
        validate_defaults(ManagementPolicy(task_defaults=defaults))
        context["layers"].insert(0, {"source": "management.task_defaults", "kind": "file", "values": defaults})
    if mode == "multi" or req.get("owner_session_id"):
        profile = WorkflowLaunchProfile.model_validate(req["profile"])
        patch = profile.config_overrides(mode)
        if mode == "single":
            if any(patch.get("single.execution." + name) is False for name in ("loop", "exit_on_completion")):
                raise ValueError("Unattended execution requires loop and exit_on_completion")
            patch.update({"single.execution.loop": True, "single.execution.exit_on_completion": True})
        context["overrides"].insert(0, patch)
    if req.get("resume_patch") is not None:
        from ucagent.runtime.management.resume import resume_projection
        context["clear"], inherited = resume_projection(req["resume_state"], req["resume_patch"])
        context["overrides"].extend(deepcopy(req["resume_fixed"]))
        # Config overrides reserve '@'. These values are already decoded.
        context["overrides"].append({key: value.replace("@", "@@") if isinstance(value, str) else value
                                     for key, value in inherited.items()})
        context["overrides"].append({"multi.super.execution.loop_msg": None})
    identity = {"runtime_options.agent_mode": mode}
    if mode == "multi":
        identity["agent_run.agent_role"] = "super"
    if result_path is not None:
        if req.get("resume_parent"):
            identity["agent_run.resume"] = {"goal": req["instruction"], "guidance": req.get("resume_message"),
                                            "deferred": bool(req.get("submission_request", {}).get("owner_session_id"))}
        identity.update({"agent_run.task_id": req["task_id"], "agent_run.client_id": req["client_id"],
                         "agent_run.workspace_id": req["workspace_id"], "agent_run.result_path": str(result_path)})
    context["overrides"].append(identity)
    return context


def effective_settings(resolved, names):
    """Validate the effective role's backend before any caller can reserve a task."""
    backend = resolved.get_value("agent.backend.key_name")
    if backend not in names:
        raise ValueError(f"Unknown backend {backend!r}. Select a backend declared in the task configuration.")
    return child_choices(resolved)


def child_choices(resolved):
    """Public defaults for the child form, including a backend that may still need correction."""
    return {"backend": resolved.get_value("agent.backend.key_name"),
            "agent_model_enabled": resolved.get_value("runtime_options.agent_model_enabled", True),
            "output": resolved.get_value("output") or "output",
            "use_skill": skills_enabled(resolved)}


def resolve_child_settings(workspace, providers, entry, req, environment):
    """Resolve backend choices and the child settings used by the workflow validators."""
    token = LAUNCH_CONFIG.set(child_launch_context(req))
    try:
        return _resolve_child_settings(workspace, providers, entry, req, environment)
    finally:
        LAUNCH_CONFIG.reset(token)


def single_overrides(req):
    """Translate managed Single settings consistently for preflight and resumed workers."""
    task = {} if "profile" in req else dict(req.get("override") or {})
    if req.get("backend") and req["agent_role"] == "single" and not req.get("owner_session_id"):
        task["single.agent.backend.key_name"] = req["backend"]
    if "profile" not in req:
        if req.get("use_skill") is not None:
            task["skill.enabled"] = req["use_skill"]
        if req.get("log") is not None:
            task["logging.enabled"] = req["log"]
            if req["log"] is False:
                task["logging.file"] = None
                task["logging.message_file"] = None
        for key in ExecutionOptions.__annotations__:
            if req.get(key) is not None:
                task[f"single.execution.{key}"] = req[key]
        for key in SingleLaunchOptions.__annotations__:
            if req.get(key) is not None:
                task[f"single.direct.{key}"] = req[key]
    return task


def _resolve_child_settings(workspace, providers, entry, req, environment):
    from ucagent.core.agent.settings import resolve_agent_config
    from ucagent.util.config_references import ConfigFileRender
    from ucagent.core.agent.configuration import config_application_resolver, selected_extensions, render_task_values
    from ucagent.runtime.transcript import failure_message
    try:
        client = req.get("client_launch", {}).get("task_options", {})
        task = single_overrides(req)
        output = client.get("output")
        if output is None:
            output = req.get("output")
        # A submission has no task workspace until allocation. Never merge the owner's
        # local settings into the child or hash them as workflow inputs.
        identity = read_workspace_identity(workspace) if workspace else None
        task_workspace = workspace if identity and identity["kind"] == "workflow" else None
        options = dict(config_file=req.get("config"), workspace=task_workspace, auto_config=False,
                       cfg_override=[task, *(client.get("cfg_override") or [])], workflow_config_file=entry.workflow.config_file if entry else None)
        local_configs = ({Path(req["config"])} if req.get("source_config") and
                         Path(req["config"]).resolve() == Path(req["source_workspace"]) / req["source_config"] else set())

        external_configs = ({Path(req["config"]).resolve()} if req.get("config") and not req.get("source_config")
                            else set())

        def check_local_path(parent, reference):
            """Keep each YAML dependency inside its selected input boundary."""
            if parent in external_configs:
                path = (parent.parent / reference).resolve()
                if req.get("config_root") and not path.is_relative_to(req["config_root"]):
                    raise ValueError("Referenced configuration must stay within the selected browse root")
                external_configs.add(path)
                return
            if parent not in local_configs:
                return
            source = Path(req["source_workspace"])
            candidate = parent.parent / reference
            path = candidate.resolve()
            if (reference.is_absolute() or not path.is_relative_to(source) or path != Path(os.path.abspath(candidate)) or not candidate.is_file()
                    or req["source_categories"].get(path.relative_to(source).as_posix()) != "config"):
                raise RuntimeError(f"Select {reference} referenced by {parent.name} as Config in the DUT directory "
                                   "or add it to files.config.")
            local_configs.add(path)

        cache = {}
        discovery = ConfigFileRender(discover=True, environment=environment, check_local_path=check_local_path, cache=cache)
        cfg = get_config(**options, renderer=discovery)
        selected = {ref.split(":", 1)[0] for ref in req.get("applications", ())}
        sources = {name: item for name, item in providers.items() if name in selected}
        if entry:
            sources[entry.owner.plugin.name] = entry.owner
        client_launch = req.get("client_launch")
        selectors = client_launch.get("plugin_selectors") if client_launch else req.get("plugin")
        extensions = selected_extensions(cfg, selectors, sources.values(), check_dependencies=False)
        sources.update((item.plugin.name, item) for item in extensions)
        application_root = config_application_resolver(sources, providers, cfg, environment)
        factory = None
        if entry and "workflow" in req:
            if req.get("workspace_id") and read_workspace_identity(workspace):
                factory = entry.workflow.template_context_factory
            elif req.get("source_workspace") and entry.workflow.preview_context_factory:
                factory = partial(entry.workflow.preview_context_factory, source=Path(req["source_workspace"]),
                                  files=req.get("source_manifest", req.get("source_files")),
                                  categories=req.get("source_categories") or {})
        overrides = options.pop("cfg_override")
        cfg, _, _, renderer = render_task_values(
            partial(get_config, options.pop("config_file"), **options), partial(ConfigFileRender, environment=environment, cache=cache,
                                                   check_local_path=check_local_path),
            overrides, application_root, workspace, req.get("dut_name"), output, factory)
        if local_configs:
            req["source_config_files"] = sorted(
                path.relative_to(req["source_workspace"]).as_posix() for path in local_configs
                if path != Path(req["config"])
            )
        # Only providers used by this invocation may declare workflow-specific fields.
        if entry or client_launch:
            sections = tuple(section for plugin in sources.values() for section in plugin.plugin.config_sections)
            object.__setattr__(cfg, "_plugin_config_sections", sections)
        plugin_keys = [key for plugin in sources.values() for key in plugin.plugin.runtime_config_keys]
        if entry is not None:
            plugin_keys.extend(entry.workflow.runtime_config_keys)
        plugin_runtime_options = {
            key.split(".", 1)[1] for key in plugin_keys
            if isinstance(key, str) and key.startswith("runtime_options.") and "." not in key.split(".", 1)[1]
        }
        if plugin_runtime_options:
            declared = set(cfg.__dict__.get("_runtime_option_names", {"agent_mode", "agent_model_enabled", "required_mcp_tools"}))
            object.__setattr__(cfg, "_runtime_option_names", declared | plugin_runtime_options)
        resolved = resolve_agent_config(cfg, req["agent_role"])
        if req.get("launch_mode") in {"docker", "docker_swarm", "k8s"}:
            req["config_mounts"] = sorted(map(str, external_configs))
        pinned = None
        if req.get("resume_patch") is not None:
            from ucagent.runtime.management.resume import pinned_execution_settings
            pinned = pinned_execution_settings(resolved)
        req["settings_digest"] = renderer.input_digest(pinned=pinned)
    except (AssertionError, TypeError, ValueError, OSError, yaml.YAMLError) as error:
        raise ValueError(failure_message(error)) from error
    if entry and entry.workflow.validate_launch_settings and "workflow" in req:
        entry.workflow.validate_launch_settings(resolved)
    declarations = resolved.get_value("agent.backend").as_dict()
    names = [name for name, spec in declarations.items()
             if isinstance(spec, dict) and spec.get("clss")]
    return names, resolved
