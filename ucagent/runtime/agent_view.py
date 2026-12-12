"""Common CMD projection of a Super and its live workers."""
import copy
import re
import time


DISPLAY_FIELDS = frozenset({"task_id", "client_id", "revision", "captured_at", "final", "partial",
                            "mission", "statistics", "backend", "use_skills", "tools", "changed_files", "children"})


def task_status(row):
    """Project one primary status without conflating process liveness with execution or acceptance."""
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


def label_sub_agents(children):
    """Use persistent stage/Sub identity for labels and numeric ordering, never page position."""
    for child in children:
        match = re.fullmatch(r"stage-(\d+)-(.+)-sub-(\d+)", child["worker_id"])
        if match is None:
            if not child.get("display_name"):
                child["display_name"] = child["worker_id"]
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
        child["worker_id"], child.get("client_id") or ""))
    return children


def freeze_display(row):
    """Freeze presentation clocks in a detached snapshot without changing recorded progress."""
    for stage in row.get("mission", {}).get("stages", []):
        stage["time_running"] = False
    for tool in row.get("tools", []):
        tool["is_hot"] = False


def project_worker_status(worker, task):
    """Reconcile saved worker activity with its owning execution, preserving observed results."""
    row = copy.deepcopy(worker)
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
                 "source_workspace", "workspace_dir", "dut_name", "role", "owner_session_id"}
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
    row["status"] = task_status(row)
    row["accepted"] = True
    children = {}
    for child in row.get("children", []):
        child = project_worker_status(child, row)
        children[(child["client_id"], child["worker_id"])] = child
    row["children"] = label_sub_agents(list(children.values()))
    row.setdefault("stages", [])
    row.setdefault("role", "super")
    return row


def runtime_agent_snapshot(host, *, include_outcomes=False):
    """Project existing domain owners without a separate HTTP server, queue or event buffer."""
    agent = host.agent
    state = host.snapshot()
    stages = host.operations.stages.snapshot() if host.operations.stages else {"stages": [], "stage_index": 0}
    multi = getattr(agent, "multi_agent", None)
    task_id = agent.cfg.get_value("agent_run.task_id") if agent.cfg.has_attr("agent_run") else None
    client_id = agent.cfg.get_value("agent_run.client_id") if agent.cfg.has_attr("agent_run") else None
    children = []
    if multi:
        for worker_id, item in multi.worker_snapshots().items():
            children.append(project_worker_status({**item, "worker_id": worker_id,
                             "task_id": task_id, "client_id": client_id, "role": "sub", "status": item["state"]}, state))
    label_sub_agents(children)
    return {**state, **stages, "status": task_status(state), "task_id": task_id,
            "client_id": client_id,
            "workflow": getattr(agent, "workflow_ref", ""), "children": children,
            "recovery": multi.recovery_status() if multi else {},
            "stage_issues": multi.stage_issues() if multi else [],
            "instructions": copy.deepcopy(multi.operator_instructions[-100:]) if multi else [],
            "mission": host.controller.mission_info(include_outcomes=include_outcomes), "statistics": host.controller.status(),
            "backend": agent.cfg.agent.backend.get_value("key_name", "unknown") if agent.cfg.has_attr("agent") else "unknown",
            "use_skills": agent.cfg.skill.get_value("use_skill", False) if agent.cfg.has_attr("skill") else False,
            "commands": [{"name": row["name"], "aliases": row["aliases"]} for row in host.registry.describe()],
            "changed_files": host.controller.changed_files(count=5),
            "tools": [{key: row[key] for key in ("name", "call_count", "is_hot")} for row in host.controller.tool_list(include_schema=False)]}


def runtime_agent_summary(host):
    """Build heartbeat facts without rendering missions, tools or scanning workspace files."""
    agent = host.agent
    multi = getattr(agent, "multi_agent", None)
    manager = agent.stage_manager
    state = host.snapshot()
    issue = (multi.issue or {}) if multi else {}
    return {**state, "status": task_status(state), "task_id": agent.cfg.get_value("agent_run.task_id", None),
            "client_id": agent.cfg.get_value("agent_run.client_id", None),
            "stage_index": manager.stage_index, "stage_count": len(manager.stages),
            "child_count": len(multi.records) if multi else 0,
            "recovery": {"issue": {key: copy.deepcopy(issue[key]) for key in
                ("id", "kind", "summary", "next_action", "stage_index") if key in issue} or None},
            "stage_issues": multi.stage_issues() if multi else []}


def task_summary(task):
    """Project a bounded task-tree row without copying worker history or launch inputs."""
    snapshot = task.get("runtime_snapshot", {})
    row = {key: task.get(key) for key in (
        "task_id", "client_id", "workspace_id", "workflow", "dut_name", "task_name", "role",
        "owner_session_id", "source_workspace", "workspace_dir", "process_status", "task_outcome",
        "evidence_status", "evidence_revision", "business_key", "created_at", "finished_at",
        "started_at", "launch_mode", "pid", "selected_module", "picker_status", "queue_seq",
        "registered_to_master", "registered_agent_id") if key in task}
    for key in ("instance", "execution", "stage_index", "workers_drained", "warnings"):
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
    row["status"] = task_status(row)
    row["accepted"] = True
    return row


def runtime_agent_display(host, task, *, final=False):
    """Capture presentation facts independently of heartbeat summaries and acceptance evidence."""
    agent = host.agent
    multi = getattr(agent, "multi_agent", None)
    stages = copy.deepcopy(task["task_list"]["stage_list"])
    children = []
    if multi:
        for worker_id, view in multi.worker_snapshots().items():
            children.append({**view, "worker_id": worker_id, "role": "sub",
                "task_id": agent.cfg.get_value("agent_run.task_id"),
                "client_id": agent.cfg.get_value("agent_run.client_id"), "status": view["state"]})
    label_sub_agents(children)
    for stage in stages:
        stage["time_running"] = (not final and not (multi and multi.issue)
                                 and bool(stage.get("time_start") and not stage.get("time_end")))
    return {"task_id": agent.cfg.get_value("agent_run.task_id"),
            "client_id": agent.cfg.get_value("agent_run.client_id"),
            "captured_at": time.time(), "revision": time.time_ns(), "final": final,
            "mission": {"mission_name": task["mission_name"], "current_index": task["task_index"], "stages": stages},
            "statistics": host.controller.status(),
            "backend": agent.cfg.agent.backend.get_value("key_name", "unknown"),
            "use_skills": agent.cfg.get_value("skill.use_skill", False),
            "tools": [{"name": row["name"], "call_count": row["call_count"],
                       "is_hot": False if final else row["is_hot"]}
                      for row in host.controller.tool_list(include_schema=False)],
            "changed_files": [{key: value for key, value in row.items() if key != "age_seconds"}
                              for row in host.controller.changed_files(count=5)], "children": children}


def runtime_worker_snapshot(host, worker_id):
    """Read one current worker without collecting sibling file scans and backend statistics."""
    multi = getattr(host.agent, "multi_agent", None)
    if multi is None:
        raise KeyError(worker_id)
    row = multi.worker_snapshots(worker_id)[worker_id]
    child = {**row, "worker_id": worker_id, "role": "sub", "status": row["state"],
             "client_id": host.agent.cfg.get_value("agent_run.client_id"),
             "task_id": host.agent.cfg.get_value("agent_run.task_id")}
    label_sub_agents([child])
    return project_worker_status(child, host.snapshot())
