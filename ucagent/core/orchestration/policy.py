"""Stateless Global choices given a resolved catalog, task facts and a live instruction."""


def turn_authorization(action, delivery, *, current_notification=False):
    """Only a live user turn can control existing work. Current events may request downstream work."""
    if not delivery:
        return {"accepted": False, "error_code": "NO_ACTIVE_USER_TURN",
                "error": "No user instruction is being processed.",
                "next_action": "Submit a new user instruction before starting, continuing, pausing or ending a task."}
    if delivery["event_id"] is not None and (action != "start_workflow" or not current_notification):
        return {"accepted": False, "error_code": "USER_INSTRUCTION_REQUIRED",
                "error": "A task notification does not authorize task control.",
                "next_action": "Report the task state and wait for an explicit user instruction."}
    return None


def select_task(spec, tasks, agent_role, owner, business_key):
    """Choose a compatible task, require disambiguation or allow creation."""
    if spec.independent:
        if spec.task_id or spec.workspace_id:
            raise ValueError("Independent work cannot select an existing task or workspace")
        return None, None
    candidates = []
    for row in tasks:
        if (row.get("agent_role") != agent_role or row.get("owner_session_id") != owner
                or row.get("business_key") != business_key):
            continue
        if spec.task_id and row["task_id"] != spec.task_id:
            continue
        if spec.workspace_id and row["workspace_id"] != spec.workspace_id:
            continue
        if spec.task_name is not None and row.get("task_name") != spec.task_name:
            continue
        candidates.append(row)
    if (spec.task_id or spec.workspace_id) and not candidates:
        raise ValueError("Selected task/workspace is missing or incompatible with the source, DUT or workflow")
    if len(candidates) > 1:
        return None, {"accepted": False, "candidates": candidates,
                "next_action": "Select an explicit task_id or workspace_id; several compatible tasks exist."}
    return (candidates[0] if candidates else None), None


def reuse_action(task, allow_continue):
    """Notifications may reuse verified results but never restart unfinished work."""
    if allow_continue:
        return "continue"  # Record the instruction and the idempotent result, even for accepted work.
    if task.get("task_outcome") == "succeeded" and task.get("evidence_status") == "accepted":
        return "reuse"
    return "require_user"


def select_entry(catalog, settings, spec):
    """Apply the existing workflow/profile and accepted-input declaration policy."""
    entry = catalog.entries.get(spec.workflow)
    if entry is None or entry.unavailable:
        raise ValueError("Workflow is unavailable; inspect ListWorkflows")
    if spec.launch_profile not in settings.launch.profiles:
        raise ValueError("Unknown launch profile; inspect ListLaunchProfiles")
    required_inputs = set(entry.workflow.inputs)
    optional_inputs = set(getattr(entry.workflow, "optional_inputs", {}) or {})
    supplied_inputs = set(spec.inputs)
    if not required_inputs <= supplied_inputs or not supplied_inputs <= (required_inputs | optional_inputs):
        if not optional_inputs:
            raise ValueError(f"Workflow requires exactly these inputs: {sorted(required_inputs)}")
        raise ValueError(
            f"Workflow requires inputs {sorted(required_inputs)} and accepts optional_inputs {sorted(optional_inputs)}"
        )
    declared_bundles = getattr(entry.workflow, "input_bundles", {}) or {}
    if set(spec.input_bundles) != set(declared_bundles):
        raise ValueError(f"Workflow requires exactly these input_bundles: {sorted(declared_bundles)}")
    return entry


def workflow_actions(row):
    """Return actions for the observed workflow, leaving final validation to the controller."""
    if not row.get("orchestrated"):
        return []
    process = row.get("process_status")
    pending = row.get("continuation", {}).get("status") == "pending"
    if process in {"stopped", "failed"} and row.get("agent_role") == "super":
        return [] if pending else ["resume"]
    if row.get("task_outcome") == "succeeded" and row.get("evidence_status") == "accepted":
        return []
    if process in {"stopped", "failed"}:
        return [] if pending else ["continue"]
    if process in {"pending", "waiting", "preparing", "starting"}:
        return ["cancel"]
    if process != "running" or row.get("status") == "stopping":
        return []
    if row.get("cmd_api", {}).get("status") != "running" or pending:
        return ["cancel"]
    if row.get("status") in {"idle", "paused"}:
        return ["continue", "cancel"]
    return ["pause", "cancel"] if row.get("status") == "running" else ["cancel"]


def authorize_control(row, request_id):
    """A catalog match grants visibility only. Operator commands carry their own authority."""
    if not row["orchestrated"] and (request_id != "operator" or row.get("agent_role") != "single"):
        raise ValueError("This task is visible only. Use its own operator controls.")
