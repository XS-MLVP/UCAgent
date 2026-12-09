"""Common CMD projection of a Super and its live workers."""
import copy


def label_sub_agents(children):
    """Number ordered Sub views using the delegated stage's English name, never its root title."""
    for number, child in enumerate(children, 1):
        stages = child.get("mission", {}).get("stages", [])
        stage = next((row for row in stages if row.get("index") == child.get("stage_index")), None)
        if stage is None:
            stage = next((row for row in stages if row.get("is_current")), stages[0] if stages else {})
        name = stage.get("name") or child["worker_id"]
        child["display_name"] = f"{number}-{name}"
    return children


def project_task_status(task, state=None):
    """Merge runtime presentation without overwriting authoritative execution identity or evidence."""
    row = copy.deepcopy(task)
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
    row["status"] = row.get("task_outcome") or (
        "waiting_input" if row.get("execution") == "waiting_human" else row["process_status"])
    row["accepted"] = True
    children = {}
    for child in row.get("children", []):
        child.setdefault("client_id", row["client_id"])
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
    children = []
    if multi:
        views = multi.worker_snapshots()
        for item in multi.status()["tasks"]:
            children.append({**item, **views.get(item["task_id"], {}), "worker_id": item["task_id"],
                             "task_id": task_id, "role": "sub", "status": item["state"]})
    label_sub_agents(children)
    return {**state, **stages, "task_id": task_id,
            "client_id": agent.cfg.get_value("agent_run.client_id") if agent.cfg.has_attr("agent_run") else None,
            "workflow": getattr(agent, "plugin_workflow", ""), "children": children,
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
    return {**state, "task_id": agent.cfg.get_value("agent_run.task_id", None),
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
    for key in ("execution", "stage_index", "workers_drained"):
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
    row["status"] = row.get("task_outcome") or ("waiting_input" if row.get("execution") == "waiting_human" else row.get("process_status", "unknown"))
    row["accepted"] = True
    return row
