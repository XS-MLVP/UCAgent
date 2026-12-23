"""Prepare launch-wide workspace and logging, then resolve the Agent task contract."""

from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.launcher.plan import LaunchRequest, build_launch_plan
from ucagent.launcher.workspace import prepare_workspace, _is_workspace_archive_source
from ucagent.util.log import init_log_logger, init_msg_logger
from ucagent.util.config import resolve_user_config_file, get_config, discovery_overrides
from ucagent.core.agent.mode import agent_role
from ucagent.util.workspace_identity import (
    controller_lock, global_workspace, read_workspace_identity, source_roots,
    workspace_path, workspace_role, write_workspace_identity,
)
from pathlib import Path
import os


def prepare_launch(request: LaunchRequest, *, cleanup=None):
    """Resolve workspace, workflow, configuration and launch plan once for application assembly."""
    options = dict(request.task_options)
    ephemeral = bool(request.temporary_prefix or _is_workspace_archive_source(options.get("workspace")))
    options["workspace"] = prepare_workspace(
        options.get("workspace") or str(workspace_path()), options["dut_name"], request.workspace_base,
        temporary_prefix=request.temporary_prefix, create_workspace=request.create_workspace,
        create_dut=request.create_dut, cleanup=cleanup,
    )
    configuration_workspace = str(workspace_path(options["workspace"]))
    options["workspace"] = configuration_workspace
    discovery = get_config(options.get("config_file"), discovery_overrides(options.get("cfg_override")),
                           configuration_workspace, discovery=True)
    discovery.update_template({"WORKSPACE": configuration_workspace, "DUT": options["dut_name"],
                               "OUT": options.get("output") or ""})
    root = Path(configuration_workspace)
    role = agent_role(discovery)
    internal_super = discovery.get_value("agent_run.agent_role") == "super"
    if role == "global":
        from ucagent.runtime.task_store import TaskStore
        TaskStore.validate_workspace(root)
    identity = read_workspace_identity(root)
    application_selectors = None
    auxiliary = False
    if not request.emulate_config:
        workflow_task = False
        if role in {"single", "super"}:
            from ucagent.core.plugins import (
                configured_application_selectors,
                configured_plugin_search_paths,
                resolve_application_selection,
            )
            if role == "single" and identity and workspace_role(identity) == "super":
                raise ValueError("A Super directory cannot be a Single management root. Use a separate root and --source.")
            existing = identity and workspace_role(identity) == role
            if existing and identity.get("prepared") is not True:
                raise ValueError("Task preparation is incomplete. Retry preparation or create a new task.")
            selectors = request.applications
            if selectors is None:
                configured = configured_application_selectors(
                    discovery, skip_default=discovery.get_value("workflow_config_file") is not None)
                origin = discovery.__dict__.get("_config_sources", {}).get("applications")
                explicit_empty = role == "single" and configured == [] and origin == "startup override"
                if existing and role == "single" and options.get("config_file") and configured == []:
                    config = resolve_user_config_file(options["config_file"], os.path.expanduser("~"),
                                                      discovery.get_value("lang", "zh"))
                    explicit_empty = explicit_empty or origin == os.path.abspath(config)
                if existing and not explicit_empty:
                    selectors = identity.get("launch", {}).get("applications") or [identity["workflow"]]
                else:
                    selectors = configured
            application_selectors = selectors
            _, selected = resolve_application_selection(selectors, search_paths=configured_plugin_search_paths(discovery))
            workflow_task = selected is not None
            if not workflow_task and (request.source is not None or request.preparation is not None):
                raise ValueError("--source or --prepare-options requires an application workflow")
            if existing and selected:
                owner, workflow = selected
                selected_ref = f"{owner.plugin.name}:{workflow.name}"
                auxiliary = (role == "single" and request.applications is not None and
                             identity["workflow"] in {f"{owner.plugin.name}:{name}" for name in workflow.in_place_for})
                if selected_ref != identity["workflow"] and not auxiliary:
                    raise ValueError("Selected application workflow does not match the task directory")
        if role == "single" and ephemeral and workflow_task and not identity:
            # A disposable library/archive invocation has no persistent management root.
            from ucagent.runtime.task_workspaces import prepare_new_task
            owner, workflow = selected
            root = prepare_new_task(workspace_root=root, source=root / options["dut_name"],
                dut=options["dut_name"], workflow_ref=f"{owner.plugin.name}:{workflow.name}",
                workflow=workflow, task_name=request.task_name, options=request.preparation)
            identity = read_workspace_identity(root)
            configuration_workspace = options["workspace"] = str(root)
        elif role in {"single", "super"} and workflow_task:
            if identity is None or workspace_role(identity) != role:
                if role == "super":
                    raise ValueError("Internal Super requires its allocated task directory")
                raise ValueError("Workflow execution requires its allocated task directory. Submit it through Master.")
            if request.source is not None or request.preparation is not None:
                raise ValueError("Resume uses the existing task directory; omit source and preparation options")
            if request.task_name is not None and request.task_name != identity.get("task_name"):
                raise ValueError("Task name must match the existing task directory")
        if cleanup is not None:
            from ucagent.util.persistence import DirectoryLease
            lease = DirectoryLease(controller_lock(root, role))
            cleanup.callback(lease.close)
        if role in {"single", "super"} and workflow_task:
            write_workspace_identity(root, role, options["dut_name"], task_id=identity["task_id"],
                            workflow=identity["workflow"], task_name=identity.get("task_name"))
    if role == "global":
        roots = discovery.get_value("management.workspace_roots", [])
        manager = None
        if not request.emulate_config:
            from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
            manager = MasterTaskClient.discover(root)
        # A browser's file picker must not expand a configured orchestration boundary.
        allowed = source_roots(root, roots) if roots else ()
        if manager and manager.workspace_roots:
            allowed = source_roots(root, manager.workspace_roots)
        elif manager and not manager.automatic:
            allowed = manager.source_roots
        if roots == []:
            if allowed:
                roots = allowed[1:]
            else:
                saved = read_workspace_identity(root) or {}
                roots = saved.get("launch", {}).get("workspace_roots")
                roots = roots or [Path.cwd()]
        if request.source is not None:
            roots = [*roots, str(Path(request.source).resolve())]
        resolved = source_roots(root, roots)[1:]
        if allowed:
            outside = [str(path) for path in resolved
                       if not any(path.is_relative_to(base) for base in allowed)]
            if outside:
                raise ValueError(f"Global source roots are outside the Master's policy: {outside}. "
                                 "Configure management.workspace_roots for Master and restart it.")
        overrides = options.get("cfg_override")
        overrides = list(overrides) if isinstance(overrides, list) else [overrides or {}]
        if manager and manager.allowed_workflows:
            configured = discovery.get_value("launch.catalog.allowed_workflows", [])
            if configured and set(configured) != set(manager.allowed_workflows):
                raise ValueError("Running Master has different launch.catalog.allowed_workflows settings. "
                                 "Use global.policy.allowed_workflows to narrow this session.")
            overrides.append({"launch.catalog.allowed_workflows": manager.allowed_workflows})
        overrides.append({"management.workspace_roots": [str(path) for path in resolved]})
        options["cfg_override"] = overrides
    if role == "global":
        execution_root = global_workspace(root)
        execution_root.mkdir(parents=True, exist_ok=True)
        options["workspace"] = str(execution_root)
    # Resolve the workspace before opening log files inside it.
    if request.log_file or request.msg_file or request.log:
        log_dir = root / "log"
        if role == "global":
            log_dir /= "global"
        log_file = str((root / request.log_file).resolve() if request.log_file else log_dir / "ucagent-log.log")
        msg_file = str((root / request.msg_file).resolve() if request.msg_file else log_dir / "ucagent-msg.log")
        if log_file == msg_file:
            raise ValueError("System and message logs must use different files")
        multi = role in {"super", "global"}
        from ucagent.util.log import get_log_logger, get_msg_logger
        for initialize, get_logger, path in (
            (init_log_logger, get_log_logger, log_file), (init_msg_logger, get_msg_logger, msg_file),
        ):
            initialize(log_file=path, split_agents=multi)
            if cleanup is not None:
                for handler in get_logger().handlers:
                    cleanup.callback(handler.close)
                    cleanup.callback(get_logger().removeHandler, handler)

    if request.emulate_config:
        print(f"Check config file: {options['config_file']}")
        options["_run_backend_startup"] = False
    prepared = resolve_task_configuration(
        options["workspace"], options["dut_name"], options.get("output"),
        options.get("config_file"), options.get("cfg_override"),
        plugin_selectors=request.plugin_selectors, configuration_workspace=configuration_workspace,
        applications=(application_selectors if application_selectors is not None else
                      request.applications if request.applications is not None else options.get("applications")),
        **{key: options[key] for key in (
            "plugins", "workflow_config_file", "plugin_guide_doc_paths",
            "plugin_skill_paths", "template_dir", "template_target", "template_context_factory",
            "plugin_runtime_config_keys", "seed",
        ) if key in options},
    )
    if (not request.emulate_config and role in {"single", "super"}
            and identity and workflow_task and not auxiliary):
        if prepared.workflow_ref != identity["workflow"]:
            raise ValueError("Resolved application workflow does not match the task directory")
    if (not auxiliary and not internal_super
            and not request.emulate_config and (role == "global" or identity is not None)):
        config_path = resolve_user_config_file(
            options.get("config_file"), os.path.expanduser("~"), prepared.cfg.get_value("lang", "zh"))
        # The initial workflow belongs to its own task. Reopening Global must not resubmit it.
        selected = () if role == "global" else prepared.applications
        workspace_launch = {"backend": prepared.cfg.get_value("agent.backend.key_name"),
                          "applications": list(selected)}
        if config_path:
            workspace_launch["config"] = str(Path(config_path).resolve())
            if options.get("config_file"):
                # A later Web process resolves relative paths from a different working directory.
                options["config_file"] = workspace_launch["config"]
        if role == "global":
            workspace_launch["workspace_roots"] = [
                str((root / path).resolve()) for path in prepared.cfg.get_value("management.workspace_roots", [])]
            options["config_file"] = workspace_launch.get("config")
            write_workspace_identity(root, role, launch=workspace_launch)
        else:
            workspace_launch["output"] = prepared.output
            write_workspace_identity(root, role, options["dut_name"], task_id=identity["task_id"],
                                     workflow=identity["workflow"], task_name=identity.get("task_name"),
                                     launch=workspace_launch)
    from ucagent.core.agent.settings import launch_settings
    from ucagent.core.backends import get_backend_class
    launch = launch_settings(prepared.cfg)
    if options.get("no_embed_tools") is None:
        options["no_embed_tools"] = launch.no_embed_tools
    if options["no_embed_tools"] is None:
        options["no_embed_tools"] = (role == "single"
                                      or not get_backend_class(prepared.cfg).capabilities.model_rounds)
    from dataclasses import replace
    prepared = replace(prepared, launch_root=str(root))
    options["initial_workflow"] = prepared.initial_workflow
    request = replace(request, task_options=options)
    plan = build_launch_plan(request, prepared.cfg)
    if request.switch_config:
        if (request.emulate_config or internal_super
                or cleanup is None or not identity):
            raise ValueError("A configuration switch requires a task workspace and its controller lease")
        from ucagent.util.functions import ucagent_info_path
        from ucagent.util.progress import switch_progress_config
        info = ucagent_info_path(prepared.workspace, prepared.cfg.get_value("vmanager.progress_file"))
        switch_progress_config(info, options.get("config_file"), launch_root=root)

    options.update(
        template_dir=prepared.template_dir, plugins=list(prepared.plugins),
        plugin_guide_doc_paths=list(prepared.guide_doc_paths),
        plugin_skill_paths=list(prepared.skill_paths),
        workflow_config_file=prepared.workflow_config_file,
        applications=list(prepared.applications), template_target=prepared.template_target,
        template_context_factory=prepared.template_context_factory,
        plugin_runtime_config_keys=list(prepared.runtime_config_keys),
        _task_configuration=prepared,
    )
    options.pop("initial_workflow", None)
    return prepared, plan, options
