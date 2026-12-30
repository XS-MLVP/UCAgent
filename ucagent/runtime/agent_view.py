"""Common CMD projection of a Super and its live subs."""
import copy
from pathlib import Path
import re
import time

from ucagent.core.agent.settings import skills_enabled
from ucagent.runtime.task_contracts import WORKFLOW_MODES
from ucagent.runtime.views.contracts import PanelSnapshot, TaskSummary
from ucagent.util.redaction import redact_config


DISPLAY_FIELDS = frozenset({"task_id", "client_id", "revision", "captured_at", "final", "partial",
                            "mission", "statistics", "backend", "use_skills", "tools", "changed_files", "children"})


_SUB_FIELDS = (DISPLAY_FIELDS - {"children"}) | {
    "workspace_active", "workspace_mode", "sub_id", "sub_attempt", "sub_sequence", "agent_role", "parent_id", "stage_index", "plan_id",
    "task_ref", "display_name", "state", "status", "instruction", "summary", "artifacts", "issue",
    "execution_issue", "batch_progress", "validation", "recovery_history", "evidence", "error",
    "warnings", "profile", "budget", "activity", "execution_started_at", "historical", "readonly", "connected",
}


def task_status(row):
    """Project one primary status without conflating process liveness with execution or acceptance."""
    if row.get("deleting"):
        return "deleting"
    process = row.get("process_status")
    outcome = row.get("task_outcome")
    if process in {"stopped", "failed"}:
        return outcome or process
    if process in {"pending", "waiting", "preparing", "starting", "stopping", "unknown"}:
        return "queued" if process == "waiting" else process
    instance = row.get("instance")
    if instance in {"starting", "closing", "closed", "failed"}:
        return {"closing": "stopping", "closed": "stopped"}.get(instance, instance)
    # A runtime's completed outcome is execution completion, not Master acceptance.
    if outcome == "succeeded" and row.get("evidence_status") == "accepted":
        return "succeeded"
    return row.get("execution") or process or "unknown"


def task_progress(row):
    """Summarize one execution without treating submission or process exit as acceptance."""
    status = task_status(row)
    outcome, evidence = row.get("task_outcome"), row.get("evidence_status")
    ended = row.get("process_status") in {"failed", "stopped"}
    if status == "deleting":
        state = status
    elif outcome == "cancelled":
        state = "cancelled"
    elif row.get("preparation_failure"):
        state = "preparation_failed"
    elif evidence in {"rejected", "missing"}:
        state = "verification_failed"
    elif outcome == "succeeded" and evidence == "accepted":
        state = "accepted"
    elif ended and (evidence in {"pending", "reported"} or outcome == "succeeded"):
        state = "verifying"
    elif ended:
        state = outcome or status
    else:
        state = status
    return {"state": state, "terminal": state == "accepted" or (ended and state != "verifying"),
            "reason": str(row.get("error") or row.get("preparation_progress") or
                          ((row.get("recovery") or {}).get("issue") or {}).get("summary") or "")[:500]}


def label_sub_agents(children):
    """Use persistent stage/Sub identity for labels and numeric ordering, never page position."""
    for child in children:
        match = re.fullmatch(r"stage-(\d+)-(.+)-sub-(\d+)", child["sub_id"])
        if match is None:
            if not child.get("display_name"):
                child["display_name"] = child["sub_id"]
            continue
        number, slug, sequence = int(match[1]), match[2], int(match[3])
        child["stage_index"] = number - 1
        child["sub_sequence"] = sequence
        stages = child.get("mission", {}).get("stages", [])
        stage = next((row for row in stages if row.get("index") == number - 1), {})
        saved = re.fullmatch(rf"{number}-(.+)-{sequence}", child.get("display_name") or "")
        name = stage.get("name") or (saved[1] if saved else slug)
        child["display_name"] = f"{number}-{name}-{sequence}"
    children.sort(key=lambda child: (
        child.get("stage_index") if child.get("stage_index") is not None else float("inf"),
        child.get("execution_started_at") or 0, child.get("sub_sequence") or 0,
        child["sub_id"], child.get("client_id") or ""))
    return children


def freeze_display(row):
    """Freeze presentation clocks in a detached snapshot without changing recorded progress."""
    for stage in row.get("mission", {}).get("stages", []):
        stage["time_running"] = False
    for tool in row.get("tools", []):
        tool["is_hot"] = False


def sub_presentation(sub):
    """Select detached Sub facts without forwarding private launch or connection data."""
    return redact_config({key: value for key, value in sub.items() if key in _SUB_FIELDS})


def project_sub_status(sub, task):
    """Reconcile saved sub activity with its owning execution, preserving observed results."""
    row = sub_presentation(sub)
    row.setdefault("state", row.get("status", "unknown"))
    row["status"] = {"submitted": "validating"}.get(row.get("status"), row.get("status", "unknown"))
    row.setdefault("client_id", task.get("client_id"))
    if not row.get("execution_started_at"):
        started = task.get("started_at") or task.get("created_at")
        if started:
            row["execution_started_at"] = started
    if task.get("process_status") in {"stopped", "failed"}:
        active = row.get("status") in {"queued", "validating", "running", "cancelling"}
        if active:
            row["status"] = "cancelled" if task.get("task_outcome") == "cancelled" else "interrupted"
        row.update(readonly=True, connected=False, historical=True,
                   partial=bool(row.get("partial") or (active and not row.get("final"))), final=True)
        freeze_display(row)
    return row


def super_display_name(task):
    """Project the canonical Single or Super task directory into every task view."""
    if task.get("agent_role") in {"single", "super"} and task.get("workspace_dir"):
        return {"display_name": Path(task["workspace_dir"]).name}
    return {}


def project_task_status(task, state=None):
    """Merge runtime presentation without overwriting authoritative execution identity or evidence."""
    row = copy.deepcopy(task)
    display = row.pop("display_snapshot", {})
    if (display.get("task_id"), display.get("client_id")) != (row.get("task_id"), row.get("client_id")):
        display = {}
    if display:
        row.update(copy.deepcopy({key: value for key, value in display.items()
                                  if key in DISPLAY_FIELDS - {"task_id", "client_id", "children"}}))
        row.setdefault("children", copy.deepcopy(display.get("children", [])))
    snapshot = row.pop("runtime_snapshot", {}) if state is None else state
    row.pop("runtime_snapshot", None)
    protected = {"task_id", "workspace_id", "client_id", "workflow", "process_status",
                 "task_outcome", "artifacts", "evidence_status", "evidence_revision",
                 "source_workspace", "workspace_dir", "dut_name", "agent_role", "owner_session_id",
                 "request_id", "submission_source", "agent_mode"}
    if row.get("evidence_status") == "accepted":
        protected.add("stages")
    if any(snapshot.get(key) and snapshot[key] != row.get(key) for key in ("task_id", "client_id")):
        row["connection_error"] = "Runtime snapshot belongs to a different execution; refresh task status"
    else:
        row.update(copy.deepcopy({key: value for key, value in snapshot.items() if key not in protected}))
    ended = row.get("process_status") in {"stopped", "failed"}
    if ended and display:
        row.update(copy.deepcopy({key: value for key, value in display.items()
                                  if key in DISPLAY_FIELDS - {"task_id", "client_id"}}))
        row.update(final=True, partial=bool(display.get("partial") or not display.get("final")))
    if ended:
        freeze_display(row)
    row.update(super_display_name(row))
    if mode := WORKFLOW_MODES.get(row.get("agent_role")):
        row["agent_mode"] = mode
    row["status"] = task_status(row)
    row["progress"] = task_progress(row)
    row["accepted"] = True
    children = {}
    for child in row.get("children", []):
        child = project_sub_status(child, row)
        children[(child["client_id"], child["sub_id"])] = child
    row["children"] = label_sub_agents(list(children.values()))
    row.setdefault("stages", [])
    row.setdefault("agent_role", "super")
    return row


def panel_snapshot(controller, *, include_outcomes=False) -> PanelSnapshot:
    """Collect the fields shared by the local TUI and live CMD snapshot."""
    cfg = controller.agent.cfg
    return {"mission": controller.mission_info(include_outcomes=include_outcomes),
            "statistics": controller.status(),
            "backend": cfg.get_value("agent.backend.key_name", "unknown"),
            "use_skills": skills_enabled(cfg),
            "tools": controller.tool_list(include_schema=False)}


def _runtime_recovery(host, stages=None):
    """Use the same allowed actions for live controls and bounded heartbeat facts."""
    agent = host.agent
    multi = getattr(agent, "multi_agent", None)
    recovery = multi.recovery_status() if multi else {}
    if not multi and getattr(agent, "_need_human", False):
        if stages is None:
            stages = host.operations.stages.snapshot() if host.operations.stages else {"stages": []}
        current = next((stage for stage in stages["stages"] if stage["index"] == stages["stage_index"]), None)
        if current and current["needs_human_check"]:
            recovery = {"issue": {"id": f"review-{stages['control_revision']}", "kind": "review",
                                   "summary": current["name"], "next_action": "Review the current stage."},
                        "actions": ["review"]}
    return recovery


def runtime_agent_snapshot(host, *, include_outcomes=False):
    """Project existing domain owners without a separate HTTP server, queue or event buffer."""
    agent = host.agent
    state = host.snapshot()
    stages = host.operations.stages.snapshot() if host.operations.stages else {"stages": [], "stage_index": 0}
    multi = getattr(agent, "multi_agent", None)
    identity = host.events.identity
    task_id = identity.get("task_id")
    client_id = identity.get("client_id")
    recovery = _runtime_recovery(host, stages)
    children = []
    if multi:
        for sub_id, item in multi.sub_snapshots().items():
            children.append(project_sub_status({**item, "sub_id": sub_id,
                             "task_id": task_id, "client_id": client_id, "agent_role": "sub", "status": item["state"]}, state))
    label_sub_agents(children)
    display = super_display_name({**identity, "workspace_dir": agent.workspace}) if identity.get("agent_role") == "super" else {}
    return {**state, **stages, **display, "status": task_status(state), "task_id": task_id,
            "client_id": client_id,
            "workflow": getattr(agent, "workflow_ref", ""), "children": children,
            "recovery": recovery, "agent_role": identity.get("agent_role", "single"),
            "stage_issues": multi.stage_issues() if multi else [],
            "instructions": copy.deepcopy(multi.operator_instructions[-100:]) if multi else [],
            **panel_snapshot(host.controller, include_outcomes=include_outcomes),
            "commands": [{"name": row["name"], "aliases": row["aliases"]} for row in host.registry.describe()],
            "changed_files": host.controller.changed_files(count=5)}


def runtime_agent_summary(host):
    """Build heartbeat facts without rendering missions, tools or scanning workspace files."""
    agent = host.agent
    multi = getattr(agent, "multi_agent", None)
    manager = agent.stage_manager
    state = host.snapshot()
    recovery = _runtime_recovery(host) if not multi or multi.issue else {}
    issue = recovery.get("issue") or {}
    return {**state, "status": task_status(state), "agent_model_enabled": getattr(agent, "agent_model_enabled", True),
            "task_id": agent.cfg.get_value("agent_run.task_id", None),
            "client_id": agent.cfg.get_value("agent_run.client_id", None),
            "stage_index": manager.stage_index, "stage_count": len(manager.stages),
            "child_count": len(multi.records) if multi else 0,
            "recovery": {"issue": {key: copy.deepcopy(issue[key]) for key in
                ("id", "kind", "summary", "next_action", "stage_index") if key in issue} or None,
                         "actions": recovery.get("actions", [])},
            "stage_issues": multi.stage_issues() if multi else []}


def task_summary(task) -> TaskSummary:
    """Project a bounded task-tree row without copying sub history or launch inputs."""
    snapshot = task.get("runtime_snapshot", {})
    if any(snapshot.get(key) and snapshot[key] != task.get(key) for key in ("task_id", "client_id")):
        snapshot = {}
    row = {key: task.get(key) for key in (
        "task_id", "client_id", "workspace_id", "workflow", "auxiliary_workflow", "dut_name", "task_name", "agent_role",
        "owner_session_id", "request_id", "submission_source", "source_workspace", "workspace_dir", "process_status", "task_outcome",
        "resources", "preparation_failure", "failure", "evidence_error", "exit_code", "awaiting_finalization",
        "evidence_status", "evidence_revision", "business_key", "created_at", "finished_at",
        "started_at", "launch_mode", "pid", "queue_seq",
        "registered_to_master", "registered_agent_id", "receipt_required") if key in task}
    if "deleting" in task:
        row["deleting"] = True
    effective = task.get("cli_args_structured", {}).get("effective_settings", {})
    if "agent_model_enabled" in effective:
        row["agent_model_enabled"] = effective["agent_model_enabled"]
    for key in ("instance", "execution", "stop_reason", "pause_operation_id", "stage_index", "agent_model_enabled",
                "subs_drained", "warnings", "awaiting_finalization"):
        value = snapshot.get(key, task.get(key))
        if value is not None:
            row[key] = value
    row["stage_count"] = snapshot.get("stage_count", len(snapshot.get("stages", task.get("stages", []))))
    children = snapshot.get("children", task.get("children", []))
    row["child_count"] = snapshot.get("child_count", len(children))
    issue = (snapshot.get("recovery", task.get("recovery", {})).get("issue") or {})
    row["recovery"] = {"issue": {key: str(issue[key])[:500] for key in ("id", "kind", "summary", "next_action") if key in issue} or None}
    for service in ("cmd_api", "terminal_api", "web_console"):
        row[service] = {key: task.get(service, {}).get(key) for key in ("status", "enabled", "host", "port")}
    for key in ("error", "preparation_progress"):
        if task.get(key):
            row[key] = str(task[key])[:1000]
    row.update(super_display_name(row))
    if mode := WORKFLOW_MODES.get(row.get("agent_role")):
        row["agent_mode"] = mode
    row["status"] = task_status(row)
    row["progress"] = task_progress(row)
    row["accepted"] = True
    return copy.deepcopy(row)


def runtime_agent_display(host, task, *, final=False):
    """Capture presentation facts independently of heartbeat summaries and acceptance evidence."""
    agent = host.agent
    multi = getattr(agent, "multi_agent", None)
    stages = copy.deepcopy(task["task_list"]["stage_list"])
    children = []
    if multi:
        for sub_id, view in multi.sub_snapshots().items():
            children.append({**view, "sub_id": sub_id, "agent_role": "sub",
                "task_id": agent.cfg.get_value("agent_run.task_id"),
                "client_id": agent.cfg.get_value("agent_run.client_id"), "status": view["state"]})
    label_sub_agents(children)
    if final:
        for child in children:
            freeze_display(child)
    for stage in stages:
        stage["time_running"] = (not final and not (multi and multi.issue)
                                 and bool(stage.get("time_start") and not stage.get("time_end")))
    return {"task_id": agent.cfg.get_value("agent_run.task_id"),
            "client_id": agent.cfg.get_value("agent_run.client_id"),
            "captured_at": time.time(), "revision": time.time_ns(), "final": final,
            "mission": {"mission_name": task["mission_name"], "current_index": task["task_index"], "stages": stages},
            "statistics": host.controller.status(),
            "backend": agent.cfg.agent.backend.get_value("key_name", "unknown"),
            "use_skills": skills_enabled(agent.cfg),
            "tools": [{"name": row["name"], "call_count": row["call_count"],
                       "is_hot": False if final else row["is_hot"]}
                      for row in host.controller.tool_list(include_schema=False)],
            "changed_files": [{key: value for key, value in row.items() if key != "age_seconds"}
                              for row in host.controller.changed_files(count=5)], "children": children}


def runtime_sub_snapshot(host, sub_id):
    """Read one current sub without collecting sibling file scans and backend statistics."""
    multi = getattr(host.agent, "multi_agent", None)
    if multi is None:
        raise KeyError(sub_id)
    row = multi.sub_snapshots(sub_id)[sub_id]
    child = {**row, "sub_id": sub_id, "agent_role": "sub", "status": row["state"],
             "client_id": host.agent.cfg.get_value("agent_run.client_id"),
             "task_id": host.agent.cfg.get_value("agent_run.task_id")}
    label_sub_agents([child])
    return project_sub_status(child, host.snapshot())


def terminal_status(row):
    """Distinguish execution activity from a live process, cleanup and receipt collection."""
    process = row.get("process_status")
    if process in {"stopped", "failed"}:
        return "stopped"
    if process != "running":
        return task_status(row)
    if row.get("connection_error"):
        return "unknown"
    if row.get("instance") in {"closing", "closed", "failed"}:
        return "stopping"
    if row.get("awaiting_finalization"):
        return "awaiting finalization"
    state = row.get("execution")
    if state == "waiting_human" or ((row.get("recovery") or {}).get("issue") and state != "paused"):
        return "waiting for input"
    return state or "unknown"
