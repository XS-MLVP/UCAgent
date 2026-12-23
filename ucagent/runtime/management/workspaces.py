"""Workspace identity checks shared by dispatch and explicit task continuation."""
from pathlib import Path

from ucagent.runtime.task_contracts import workflow_mode
from ucagent.runtime.task_queue import ACTIVE_TASK_STATUSES
from ucagent.util.workspace_identity import read_workspace_identity


def prepared_workspace(root, req, ws, *, live_tasks, workspaces):
    """Verify the declared identity and exclusive use before granting a launch."""
    if req.get("task_id", ws["task_id"]) != ws["task_id"] or req.get("workspace_id") != ws["workspace_id"]:
        raise ValueError("Task number and workspace do not match")
    preparation = ws.get("workflow_preparation")
    if preparation and (preparation.get("status") != "ready" or preparation.get("workflow") != req.get("workflow")):
        raise ValueError("Workflow workspace preparation is not ready or does not match")
    if req.get("no_history") or req.get("template_overwrite"):
        raise ValueError("Original workspace continuation cannot disable history or overwrite templates")
    path = Path(ws["workspace_dir"])
    if path.is_symlink() or path.parent != Path(root) or not path.is_dir():
        raise ValueError("Prepared workflow workspace is missing or relocated")
    identity = read_workspace_identity(path)
    if not preparation:
        if not identity or identity.get("agent_mode") != "single" or ws.get("agent_role") != "single":
            raise ValueError("Select a prepared Single task workspace")
        req.setdefault("agent_role", "single")
        req.setdefault("task_name", identity.get("task_name"))
        req.setdefault("dut_name", identity["dut"])
        req.setdefault("selected_module", identity["dut"])
        req.setdefault("log", True)
    mode = workflow_mode(req.get("agent_role"), requested=req.get("agent_mode"))
    if (not identity or identity.get("prepared") is not True or identity["workflow"] != req.get("workflow", identity["workflow"])
            or identity.get("agent_mode") != mode
            or identity["task_id"] != ws["task_id"] or identity.get("task_name") != req.get("task_name")
            or identity["dut"] != req.get("dut_name")):
        raise ValueError("Task identity does not match the prepared workspace")
    for other in live_tasks:
        if other.get("task_id") == ws["task_id"]:
            continue
        if other.get("process_status") in ACTIVE_TASK_STATUSES:
            other_ws = workspaces.get(other.get("workspace_id"), {})
            if Path(other_ws.get("workspace_dir", other.get("workspace_dir", ""))).resolve() == path.resolve():
                raise ValueError("Workspace already has a writable executor")
    return path
