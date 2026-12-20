"""Prepare launch-wide workspace and logging, then resolve the Agent task contract."""

from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.launcher.plan import LaunchRequest, build_launch_plan
from ucagent.launcher.workspace import prepare_workspace
from ucagent.util.log import init_log_logger, init_msg_logger
from ucagent.util.config import resolve_user_config_file, get_config, discovery_overrides
from ucagent.core.multi_agent.mode import agent_role
from ucagent.util.workspace_identity import workspace_path, write_workspace_identity, read_workspace_identity, controller_lock, global_workspace, source_roots
from pathlib import Path
import os


def prepare_launch(request: LaunchRequest, *, cleanup=None):
    """Resolve workspace, workflow, configuration and launch plan once for application assembly."""
    options = dict(request.task_options)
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
    mode = "multi" if role == "global" else "super" if internal_super else "single"
    identity = read_workspace_identity(root)
    application_selectors = None
    auxiliary = False
    if not request.master and not request.emulate_config:
        workflow_task = False
        if mode in {"single", "super"}:
            from ucagent.core.plugins import (
                configured_application_selectors,
                configured_plugin_search_paths,
                resolve_application_selection,
            )
            if mode == "single" and identity and identity["mode"] == "super":
                raise ValueError("A Super directory cannot be a Single management root. Use a separate root and --source.")
            existing = identity and identity["mode"] == mode
            if existing and identity.get("prepared") is not True:
                raise ValueError("Task preparation is incomplete. Retry preparation or create a new task.")
            selectors = request.applications
            if selectors is None:
                configured = configured_application_selectors(
                    discovery, skip_default=discovery.get_value("workflow_config_file") is not None)
                origin = discovery.__dict__.get("_config_sources", {}).get("applications")
                explicit_empty = mode == "single" and configured == [] and origin == "startup override"
                if existing and mode == "single" and options.get("config_file") and configured == []:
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
            if request.prepare_only and not workflow_task:
                raise ValueError("--prepare-only requires an application workflow")
            if existing and selected:
                owner, workflow = selected
                selected_ref = f"{owner.plugin.name}:{workflow.name}"
                auxiliary = (mode == "single" and request.applications is not None and
                             identity["workflow"] in {f"{owner.plugin.name}:{name}" for name in workflow.in_place_for})
                if selected_ref != identity["workflow"] and not auxiliary:
                    raise ValueError("Selected application workflow does not match the task directory")
        if mode == "single" and not (identity and identity["mode"] == "single") and workflow_task:
            source = request.source
            if source is None and (request.create_dut or (root / options["dut_name"]).is_dir()):
                source = str(root / options["dut_name"])
            if source is None:
                raise ValueError("Creating a Single task requires --source DUT_DIRECTORY; resume by passing its task directory")
            from ucagent.runtime.task_workspaces import prepare_new_task
            loaded, workflow = selected
            root = prepare_new_task(workspace_root=root, source=source,
                dut=options["dut_name"], workflow_ref=f"{loaded.plugin.name}:{workflow.name}",
                workflow=workflow, task_name=request.task_name, options=request.preparation)
            identity = read_workspace_identity(root)
            configuration_workspace = options["workspace"] = str(root)
        elif mode in {"single", "super"} and workflow_task:
            if identity is None or identity["mode"] != mode:
                raise ValueError("Internal Super requires its allocated task directory")
            if request.source is not None or request.prepare_only or request.preparation is not None:
                raise ValueError("Resume uses the existing task directory; omit source and preparation options")
            if request.task_name is not None and request.task_name != identity.get("task_name"):
                raise ValueError("Task name must match the existing task directory")
        if cleanup is not None:
            from ucagent.util.persistence import DirectoryLease
            lease = DirectoryLease(controller_lock(root, mode))
            cleanup.callback(lease.close)
        if mode in {"single", "super"} and workflow_task:
            write_workspace_identity(root, mode, options["dut_name"], task_id=identity["task_id"],
                            workflow=identity["workflow"], task_name=identity.get("task_name"))
        elif mode == "multi":
            write_workspace_identity(root, mode, options["dut_name"])
    if role == "global" or request.master:
        roots = discovery.get_value("multi.global.policy.workspace_roots", [])
        manager = None
        if role == "global" and not request.emulate_config:
            from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
            manager = MasterTaskClient.discover(root)
        if roots == []:
            if manager:
                roots = manager.source_roots[1:]
            else:
                saved = read_workspace_identity(root) or {}
                roots = saved.get("launch", {}).get("override", {}).get("multi.global.policy.workspace_roots")
                roots = roots or [Path.cwd()]
        if request.source is not None:
            roots = [*roots, str(Path(request.source).resolve())]
        resolved = source_roots(root, roots)[1:]
        if manager:
            outside = [str(path) for path in resolved
                       if not any(path.is_relative_to(allowed) for allowed in manager.source_roots)]
            if outside:
                raise ValueError(f"Global source roots are outside the running Master's policy: {outside}. "
                                 "Configure multi.global.policy.workspace_roots for Master and restart it.")
        overrides = options.get("cfg_override")
        overrides = list(overrides) if isinstance(overrides, list) else [overrides or {}]
        overrides.append({"multi.global.policy.workspace_roots": [str(path) for path in resolved]})
        options["cfg_override"] = overrides
    if request.master:
        options["workspace"] = str(root / ".ucagent/master")
        Path(options["workspace"]).mkdir(parents=True, exist_ok=True)
    if role == "global":
        execution_root = global_workspace(root)
        execution_root.mkdir(parents=True, exist_ok=True)
        overrides = options.get("cfg_override")
        overrides = list(overrides) if isinstance(overrides, list) else [overrides or {}]
        overrides.append({"multi.global.policy.launch_root": str(root)})
        options.update(workspace=str(execution_root), cfg_override=overrides)
    # Resolve the workspace before opening log files inside it.
    if request.log_file or request.msg_file or request.log:
        log_dir = root / "log"
        if request.master:
            log_dir /= "master"
        elif role == "global":
            log_dir /= "global"
        log_file = str((root / request.log_file).resolve() if request.log_file else log_dir / "ucagent-log.log")
        msg_file = str((root / request.msg_file).resolve() if request.msg_file else log_dir / "ucagent-msg.log")
        if log_file == msg_file:
            raise ValueError("System and message logs must use different files")
        multi = discovery.get_value("runtime_options.agent_mode", "single") == "multi"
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
    if (not request.master and not request.emulate_config and mode in {"single", "super"}
            and identity and workflow_task and not auxiliary):
        if prepared.workflow_ref != identity["workflow"]:
            raise ValueError("Resolved application workflow does not match the task directory")
    if (not request.master and not auxiliary and discovery.get_value("agent_run.agent_role") is None
            and not request.emulate_config and (mode == "multi" or identity is not None)):
        config_path = resolve_user_config_file(
            options.get("config_file"), os.path.expanduser("~"), prepared.cfg.get_value("lang", "zh"))
        # A startup Super belongs to its own task. Reopening Global must not resubmit it.
        selected = () if role == "global" else prepared.applications
        workspace_launch = {"backend": prepared.cfg.get_value("agent.backend.key_name"),
                          "applications": list(selected)}
        if config_path:
            workspace_launch["config"] = str(Path(config_path).resolve())
            if options.get("config_file"):
                # A later Web process resolves relative paths from a different working directory.
                options["config_file"] = workspace_launch["config"]
        if role == "global":
            workspace_launch["override"] = {
                "multi.global.policy.workspace_roots": [str((root / path).resolve())
                    for path in prepared.cfg.get_value("multi.global.policy.workspace_roots", [])],
            }
            options["config_file"] = workspace_launch.get("config")
        elif options.get("output") is not None:
            workspace_launch["output"] = options["output"]
        write_workspace_identity(root, mode, options["dut_name"],
                        task_id=identity["task_id"] if mode == "single" else None,
                        workflow=identity["workflow"] if mode == "single" else None,
                        task_name=identity.get("task_name") if mode == "single" else None,
                        launch=workspace_launch)
    from ucagent.core.agent.settings import launch_settings
    from ucagent.core.backends import get_backend_class
    launch = launch_settings(prepared.cfg)
    if options.get("no_embed_tools") is None:
        options["no_embed_tools"] = launch.no_embed_tools
    if options["no_embed_tools"] is None:
        options["no_embed_tools"] = (prepared.cfg.get_value("runtime_options.agent_mode") == "single"
                                      or not get_backend_class(prepared.cfg).capabilities.model_rounds)
    from dataclasses import replace
    prepared = replace(prepared, launch_root=str(root))
    options["initial_workflow"] = prepared.initial_workflow
    request = replace(request, task_options=options)
    plan = build_launch_plan(request, prepared.cfg)
    if request.switch_config:
        if (request.master or request.emulate_config or request.prepare_only or internal_super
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
