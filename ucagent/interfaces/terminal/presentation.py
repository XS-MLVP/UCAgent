"""Human-readable terminal rendering shared by the console and Textual frontend."""

import json

from ucagent.util.functions import format_stage_elapsed
from ucagent.util.log import L_BLUE, L_GREEN, L_RED, L_YELLOW, RESET
from ucagent.version import banner


def format_status(stats):
    """Render agent statistics with the original compact wrapping and precision."""
    text = ""
    for key, value in stats.items():
        if isinstance(value, float):
            value = f"{value:.2f}"
        text += ("" if not text or text.endswith("\n") else " ") + f"{key}: {value}"
        if len(text.rsplit("\n", 1)[-1]) > 80:
            text += "\n"
    return text


def format_mission(mission, *, use_skills=False, elapsed_delta=0):
    """Render stage indices, review flags, failures and timing without domain access."""
    stages = mission["stages"]
    flags = (("need_fail_llm_suggestion", L_BLUE),
             ("need_pass_llm_suggestion", L_GREEN), ("needs_human_check", L_RED))
    visible = [(key, color) for key, color in flags if any(row.get(key) for row in stages)]
    lines = []
    for stage in stages:
        index = stage["index"]
        color = L_GREEN if index < mission["current_index"] else (
            L_RED if index == mission["current_index"] else "")
        title = stage["title"]
        skills = stage.get("skill_list", [])
        skills_text = f"[{', '.join(skills)}], " if use_skills and skills else ""
        elapsed = stage.get("time_cost", "")
        if elapsed_delta and stage.get("time_running") and "time_cost_seconds" in stage:
            elapsed = format_stage_elapsed(stage["time_cost_seconds"] + elapsed_delta)
        suffix = f" ({skills_text}{stage.get('fail_count', '—')} fails{', ' + elapsed if elapsed else ''})"
        if stage.get("is_skipped"):
            color, suffix = L_YELLOW, " (skipped)"
        end = RESET if color else ""
        marks = "".join(f"{tint}*{RESET}" if stage.get(key) else " " for key, tint in visible)
        lines.append(f"{color}{index:2d}{end} {marks}{color}{title}{suffix}{end}")
    return lines


def format_data(data):
    """Display scalar and structured command data without transport envelopes."""
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    if isinstance(data, list) and all(isinstance(row, str) for row in data):
        return "\n".join(data)
    return json.dumps(data, ensure_ascii=False, indent=2)


def format_result(result, *, use_skills=False):
    """Render a registry result for people while leaving API results structured."""
    if result is None:
        return ""
    data = result.data
    if result.command == "logo_and_version":
        return banner
    if result.command == "stop" and isinstance(data, dict):
        shutdown = data.get("shutdown", {})
        pending = shutdown.get("pending", [])
        if data.get("instance") in {"closed", "failed"}:
            return f"Shutdown {data['instance']}."
        return ("Shutting down" + (" (grace period expired)" if shutdown.get("grace_expired") else "")
                + ": " + ("; ".join(pending) or shutdown.get("phase") or "cleanup")
                + ". Use stop to check pending cleanup.")
    if result.command == "status":
        return format_status(data)
    if result.command == "mission_info":
        return data["mission_name"] + "\n" + "\n".join(format_mission(data, use_skills=use_skills))
    if result.command == "help":
        commands = data if isinstance(data, list) else [data]
        return "\n".join(f"{row['usage']}\n  {row['summary']}" + (
            f" (aliases: {', '.join(row['aliases'])})" if row['aliases'] else "") for row in commands)
    if result.command == "message":
        return f"[{data['id']}] Message: {data['state']}"
    if isinstance(data, dict) and {"id", "state", "command"} <= data.keys():
        return f"[{data['id']}] {data['command']}: {data['state']}"
    if result.command in {"pwd", "cd", "chcwd"} and isinstance(data, dict):
        return "\n".join(f"{key}: {value}" for key, value in data.items())
    return format_data(data)


def format_operation(operation, label=None):
    """Show terminal outcomes, including nonzero exits and cancellation, once."""
    text = f"[{operation['id']}] {label or operation['command']}: {operation['state']}"
    error = operation.get("error")
    if error:
        text += f"\n{error['code']}: {error['message']}"
    result = operation.get("result")
    if isinstance(result, dict):
        # Shell streams already passed through the output buffer as they arrived.
        result = {key: value for key, value in result.items() if key not in {"stdout", "stderr"}}
    if result is not None and result != {}:
        text += "\n" + format_data(result)
    return text


def task_exit_text(task_id, client_id, task, root):
    """Render the last confirmed execution state and a shell-safe navigation command."""
    import shlex
    from ucagent.runtime.agent_view import terminal_status

    lookup = shlex.join(["ucagent", "tasks", "--root", str(root)])
    if not task:
        return f"{task_id} status is unknown. Check {lookup}"
    if task["client_id"] != client_id:
        return f"{task_id} execution changed. Check {lookup}"
    status = terminal_status(task)
    if status == "unknown":
        return f"{task_id} status is unknown. Check {lookup}"
    if status == "stopped":
        outcome, evidence = task.get("task_outcome"), task.get("evidence_status")
        if outcome == "succeeded" and evidence == "accepted":
            detail = " Verification passed."
        elif evidence in {"pending", "reported"}:
            detail = " Verification is pending."
        elif outcome == "cancelled":
            detail = " Verification was cancelled."
        elif outcome == "failed" or evidence in {"missing", "rejected"} or task["process_status"] == "failed":
            detail = " Verification failed."
        else:
            detail = ""
        return f"{task_id} is stopped.{detail}"
    suffix = " in the background" if status in {"running", "idle"} else ""
    text = f"{task_id} is {status}{suffix}."
    if status == "awaiting finalization":
        text += " Use stop to finalize this execution."
    if task.get("process_status") == "running" and status != "stopping":
        text += "\nReattach with " + shlex.join(["ucagent", "attach", task_id, "--root", str(root)])
    return text


def management_exit_text(client, root, *, visible=None):
    """Read all visible pages within a bounded deadline over the private Master connection."""
    from copy import copy
    import shlex
    import time
    from ucagent.runtime.agent_view import terminal_status
    from ucagent.runtime.task_contracts import TaskUnavailable
    from ucagent.util.workspace_identity import is_numbered_task_id

    lines = ["Global stopped. Automatic follow-up is offline." if visible else "Web management listener closed."]
    deadline = time.monotonic() + 4
    reader = copy(client)
    cursor, rows, incomplete = "", {}, False

    def budget():
        """Bound both initial enumeration and changes during pagination."""
        reader.timeout = deadline - time.monotonic()
        if reader.timeout <= 0:
            raise TimeoutError

    def update(task):
        """Apply the current visibility rules even when a new execution replaces a previous one."""
        key = task["task_id"]
        if (task.get("agent_role") in {"single", "super"} and is_numbered_task_id(key)
                and (visible is None or visible(task))):
            rows[key] = task
        else:
            rows.pop(key, None)

    try:
        while True:
            budget()
            page = reader.task_page(after=cursor, limit=100)
            if not cursor:
                watermark = page["watermark"]
            for task in page["tasks"]:
                update(task)
            if not page["has_more"]:
                break
            if page["cursor"] == cursor:
                raise ValueError("Task cursor did not advance")
            cursor = page["cursor"]
        while True:
            budget()
            delta = reader.changes(watermark)
            for change in delta["changes"]:
                if change["deleted"]:
                    rows.pop(change["task_id"], None)
                else:
                    update(change["task"])
            if not delta["has_more"]:
                break
            if delta["cursor"] <= watermark:
                raise ValueError("Task change cursor did not advance")
            watermark = delta["cursor"]
    except (TaskUnavailable, ValueError, OSError, KeyError):
        incomplete = True
    running = []
    waiting = 0
    for key in sorted(rows, key=lambda value: (len(value), value)):
        task = rows[key]
        status = terminal_status(task)
        if status == "waiting for input":
            waiting += 1
        if status == "running":
            label = task.get("task_name") or task.get("dut_name") or task.get("workflow") or ""
            label = "".join(c if c.isprintable() else " " for c in label)
            running.append(f"  {key}  {task['agent_role'].capitalize()}  {label}".rstrip())
    if running:
        lines.extend(["Running verification tasks", *running])
    elif not incomplete:
        lines.append("No verification tasks are running.")
    if incomplete:
        lines.append("Unable to confirm all running tasks. The list may be incomplete.")
    if waiting:
        lines.append(f"{waiting} {'task needs' if waiting == 1 else 'tasks need'} input. Check "
                     + shlex.join(["ucagent", "tasks", "--root", str(root)]))
    return "\n".join(lines)
