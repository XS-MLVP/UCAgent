"""Canonical task records for tests of Master presentation and execution."""
from ucagent.core.task.contracts import WorkflowRequest
from ucagent.util.workspace_identity import write_workspace_identity


def reserve_workspace(server, dut="Adder"):
    """Reserve a task identity without constructing an Agent or running a compiler."""
    return server.management.reserve_workspace(agent_role="super", spec=WorkflowRequest(agent_mode="multi", workflow="toffee-ut:ut", dut_name=dut,
                                                     instruction="Verify the DUT"))


def ready_workspace(server, dut="Adder"):
    """Register a declared Single for queue and process-transport tests."""
    ws = reserve_workspace(server, dut)
    write_workspace_identity(ws["workspace_dir"], "single", dut, task_id=ws["task_id"], workflow="toffee-ut:ut", prepared=True)
    ws.update(agent_role="single", materialized=True)
    return ws


def allocated_launch(request):
    """Prepare a real fixture directory for tests that replace the worker process with local mocks."""
    from dataclasses import replace
    from pathlib import Path
    from ucagent.core.plugins import configured_application_selectors, configured_plugin_search_paths, resolve_application_selection
    from ucagent.runtime.task_workspaces import prepare_new_task
    from ucagent.util.config import get_config, discovery_overrides
    from ucagent.util.workspace_identity import read_workspace_identity
    options = request.task_options
    if request.global_session or request.emulate_config or not options.get("workspace"):
        return request
    root = Path(options["workspace"])
    if read_workspace_identity(root):
        return request
    cfg = get_config(options.get("config_file"), discovery_overrides(options.get("cfg_override")),
                     str(root), discovery=True)
    cfg.update_template({"WORKSPACE": str(root), "DUT": options["dut_name"], "OUT": options.get("output") or ""})
    selectors = request.applications
    if selectors is None:
        selectors = configured_application_selectors(cfg, skip_default=cfg.get_value("workflow_config_file") is not None)
    _, selected = resolve_application_selection(selectors, search_paths=configured_plugin_search_paths(cfg))
    if not selected:
        from ucagent.core.task.contracts import YAML_WORKFLOW
        from ucagent.runtime.workspace_preparation import resolve_task_workflow
        ref = YAML_WORKFLOW
        workflow = resolve_task_workflow({"workflow": ref, "client_launch": {"task_options": options},
                                          "config": options["config_file"], "applications": []})
    else:
        owner, workflow = selected
        ref = f"{owner.plugin.name}:{workflow.name}"
    dut = options["dut_name"]
    source = request.source or root / dut
    path = prepare_new_task(workspace_root=root, source=source, dut=dut,
        workflow_ref=ref, workflow=workflow,
        task_name=request.task_name, options=request.preparation)
    return replace(request, task_options={**options, "workspace": str(path)}, source=None,
                   preparation=None)


def yaml_worker_workspace(root, dut="DUT", *, mode="single"):
    """Reserve a numbered task for unit tests that call worker assembly directly."""
    from ucagent.util.workspace_identity import allocate_task_workspace
    from ucagent.core.task.contracts import YAML_WORKFLOW
    task, directory = allocate_task_workspace(root, dut, YAML_WORKFLOW)
    write_workspace_identity(directory, mode, dut, task_id=task, workflow=YAML_WORKFLOW, prepared=True,
                             launch={"applications": []})
    return directory


def yaml_worker_args(root, dut="DUT", *, mode="single"):
    """Return CLI arguments for a prepared YAML task."""
    directory = yaml_worker_workspace(root, dut, mode=mode)
    return ["resume", "--path", str(directory), "--dut", dut]
