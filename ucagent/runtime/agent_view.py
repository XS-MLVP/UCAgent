"""Common CMD projection of a Super and its live workers."""
import copy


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
    row.setdefault("children", [])
    row.setdefault("stages", [])
    row.setdefault("role", "super")
    return row


def runtime_agent_snapshot(host):
    """Project existing domain owners without a separate HTTP server, queue or event buffer."""
    agent = host.agent
    state = host.snapshot()
    cfg = agent.cfg.as_dict()
    stages = host.operations.stages.snapshot() if host.operations.stages else {"stages": [], "stage_index": 0}
    multi = getattr(agent, "multi_agent", None)
    task_id = agent.cfg.get_value("agent_run.task_id") if agent.cfg.has_attr("agent_run") else None
    children = []
    if multi:
        views = multi.worker_snapshots()
        for item in multi.status()["tasks"]:
            children.append({**item, **views.get(item["task_id"], {}), "worker_id": item["task_id"],
                             "task_id": task_id, "role": "sub", "status": item["state"]})
    return {**state, **stages, "task_id": task_id,
            "client_id": agent.cfg.get_value("agent_run.client_id") if agent.cfg.has_attr("agent_run") else None,
            "workflow": getattr(agent, "plugin_workflow", ""), "children": children,
            "recovery": multi.recovery_status() if multi else {},
            "stage_issues": multi.stage_issues() if multi else [],
            "instructions": copy.deepcopy(multi.operator_instructions[-100:]) if multi else [],
            "mission": host.controller.mission_info(), "statistics": host.controller.status(),
            "backend": cfg.get("backend", {}).get("key_name", "unknown"),
            "use_skills": cfg.get("skill", {}).get("use_skill", False),
            "commands": [{"name": row["name"], "aliases": row["aliases"]} for row in host.registry.describe()],
            "changed_files": host.controller.changed_files(count=5),
            "tools": [{key: row[key] for key in ("name", "call_count", "is_hot")} for row in host.controller.tool_list()]}
