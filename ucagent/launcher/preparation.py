"""Prepare launch-wide workspace and logging, then resolve the Agent task contract."""

from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.launcher.plan import LaunchRequest, build_launch_plan
from ucagent.launcher.workspace import prepare_workspace
from ucagent.util.log import init_log_logger, init_msg_logger
from ucagent.util.config import resolve_user_config_file, get_config, discovery_overrides
from ucagent.core.multi_agent.mode import agent_role
from pathlib import Path
import os


def prepare_launch(request: LaunchRequest, *, cleanup=None):
    """Resolve workspace, workflow, configuration and launch plan once for application assembly."""
    options = dict(request.task_options)
    options["workspace"] = prepare_workspace(
        options["workspace"], options["dut_name"], request.workspace_base,
        temporary_prefix=request.temporary_prefix, create_workspace=request.create_workspace,
        create_dut=request.create_dut, cleanup=cleanup,
    )
    configuration_workspace = options["workspace"]
    discovery = get_config(options.get("config_file"), discovery_overrides(options.get("cfg_override")),
                           configuration_workspace, discovery=True)
    if agent_role(discovery) == "global":
        project = Path(configuration_workspace).resolve()
        base = Path(discovery.get_value("multi.global.policy.root") or project / ".ucagent/master_db/global_sessions")
        if not base.is_absolute():
            base = project / base
        session = base.resolve() / "default"
        global_workspace = session / "global"
        if cleanup is not None and not request.emulate_config:
            from ucagent.util.persistence import DirectoryLease
            lease = DirectoryLease(session / "controller.lock")
            cleanup.callback(lease.close)
        global_workspace.mkdir(parents=True, exist_ok=True)
        overrides = options.get("cfg_override")
        overrides = list(overrides) if isinstance(overrides, list) else [overrides or {}]
        overrides.append({"multi.global.policy.project_root": str(project), "multi.global.policy.root": str(base.resolve())})
        options.update(workspace=str(global_workspace), cfg_override=overrides)
    # Resolve the workspace before opening log files inside it.
    if request.log_file or request.msg_file or request.log:
        log_file = str(Path(request.log_file or "log/ucagent-log.log").resolve())
        msg_file = str(Path(request.msg_file or "log/ucagent-msg.log").resolve())
        if log_file == msg_file:
            raise ValueError("System and message logs must use different files")
        multi = discovery.get_value("runtime_options.agent_mode", "single") == "multi"
        from ucagent.util.log import get_log_logger, get_msg_logger
        for initialize, get_logger, path in (
            (init_log_logger, get_log_logger, log_file), (init_msg_logger, get_msg_logger, msg_file),
        ):
            initialize(log_file=path, split_agents=multi)
            if multi and cleanup is not None:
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
        applications=request.applications if request.applications is not None else options.get("applications"),
        **{key: options[key] for key in (
            "plugins", "workflow_config_file", "plugin_guide_doc_paths",
            "plugin_skill_paths", "template_dir", "template_target", "template_context_factory",
            "plugin_runtime_config_keys", "seed",
        ) if key in options},
    )
    if agent_role(prepared.cfg) == "global":
        options["config_file"] = resolve_user_config_file(
            options.get("config_file"), os.path.expanduser("~"), prepared.cfg.get_value("lang", "zh"))
    from ucagent.core.agent.settings import launch_settings
    from ucagent.core.backends import get_backend_class
    launch = launch_settings(prepared.cfg)
    if options.get("no_embed_tools") is None:
        options["no_embed_tools"] = launch.no_embed_tools
    if options["no_embed_tools"] is None:
        options["no_embed_tools"] = (prepared.cfg.get_value("runtime_options.agent_mode") == "single"
                                      or not get_backend_class(prepared.cfg).capabilities.model_rounds)
    from dataclasses import replace
    options["initial_workflow"] = prepared.initial_workflow
    request = replace(request, task_options=options)
    plan = build_launch_plan(request, prepared.cfg)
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
