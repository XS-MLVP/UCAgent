"""Per-user discovery and read-only presentation storage for workspace controllers."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time

from ucagent.util.persistence import atomic_json
from ucagent.util.workspace_identity import workspace_path, read_workspace_identity
from ucagent.util.redaction import redact_config
from ucagent.runtime.agent_view import freeze_display, task_status
from ucagent.runtime.transcript import Transcript, saved_events
from ucagent.runtime.views.contracts import Stream


def workspace_key(workspace):
    """Use the same resolved path identity for local archives and local discovery."""
    return "workspace-" + hashlib.sha256(str(workspace_path(workspace)).encode()).hexdigest()[:16]


def workspace_task_id(workspace):
    """Return the stable task ID declared by a Single workspace."""
    identity = read_workspace_identity(workspace)
    if identity is None or identity.get("agent_mode") != "single":
        raise ValueError(f"Not a declared Single task workspace: {workspace}")
    return identity["task_id"]


def execution_storage():
    """Keep endpoint credentials outside downloadable workspace directories."""
    return Path.home() / ".ucagent" / "executions"


def execution_owner(workspace):
    """Verify the owner file belongs to this workspace and check process liveness."""
    root = workspace_path(workspace)
    path = execution_storage() / workspace_key(root) / "owner.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["workspace"] != str(root):
        raise ValueError("Workspace owner identity mismatch")
    if "pid" in data:
        try:
            os.kill(data["pid"], 0)
        except ProcessLookupError:
            return {key: data[key] for key in ("workspace", "client_id", "role")}
    return data


def run_directory(workspace, client_id):
    """Constrain run lookup to the selected workspace's generated execution IDs."""
    if not re.fullmatch("[0-9a-f]{32}", client_id):
        raise ValueError("Invalid workspace execution ID")
    return execution_storage() / workspace_key(workspace) / client_id


def saved_snapshot(workspace, client_id, *, archived_task_id=None):
    """Read only the display captured by the requested controller."""
    path = run_directory(workspace, client_id) / "display.json"
    if not path.is_file():
        raise ValueError("Execution snapshot unavailable")
    row = json.loads(path.read_text(encoding="utf-8"))
    identity = read_workspace_identity(workspace)
    root = workspace_path(workspace)
    if row.get("workspace_dir") != str(root):
        raise ValueError("Execution snapshot workspace mismatch")
    if archived_task_id is not None:
        # A Master archive survives disk loss. Bind it to the registered path and
        # execution even when there is no longer a live workspace to inspect.
        from ucagent.util.workspace_identity import is_numbered_task_id
        if (row.get("agent_role") != "single" or not is_numbered_task_id(archived_task_id)
                or root.name.partition("@")[0] != archived_task_id
                or (root.exists() and workspace_task_id(root) != archived_task_id)):
            raise ValueError("Archived Single identity mismatch")
        task_id = archived_task_id
    elif not identity:
        raise ValueError("Missing workspace identity")
    elif identity["kind"] == "global" and row.get("agent_role") == "global":
        task_id = workspace_key(workspace)
    elif identity["kind"] == "workflow" and row.get("agent_role") == "single":
        task_id = workspace_task_id(workspace)
    else:
        raise ValueError("Execution snapshot role mismatch")
    if (row.get("task_id"), row.get("client_id")) != (task_id, client_id):
        raise ValueError("Execution snapshot identity mismatch")
    return row


def execution_snapshot(host):
    """Expose the local execution through the same identified view used by managed tasks."""
    identity = host.events.identity
    if identity.get("agent_role") == "global":
        state = host.snapshot()
        state["inbox"] = host.agent_sessions.views.inbox_state()
    else:
        state = host.views.snapshot(host.controller.workspace_access.select(), details=False)
    stream = Stream(host.controller_id, identity["client_id"])
    return {**state, "task_id": stream.task_id, "client_id": stream.client_id, "stream_id": stream.id,
            "agent_role": identity["agent_role"], "workspace_dir": str(host.execution_root),
            "readonly": False, "connected": True, "live_events": True}


def save_artifacts(directory, root, paths, *, max_bytes=64 * 2**20):
    """Copy only observed regular files under the output root within a bounded budget."""
    root = Path(root).resolve()
    saved = []
    for name in paths:
        source = (root / name).resolve()
        if not source.is_relative_to(root) or not source.is_file():
            continue
        relative = source.relative_to(root)
        size = source.stat().st_size
        if size > max_bytes:
            continue
        target = directory / "artifacts" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        saved.append(relative.as_posix())
        max_bytes -= size
    return saved


def prepare_run(host, workspace):
    """Assign identity before creating any listener, without changing workflow configuration."""
    result = host.agent.cfg.get_value("agent_run.result_path", None)
    if result and host.agent.cfg.get_value("agent_run.agent_role") == "super":
        host.events.identity["agent_role"] = "super"
        host.events.transcript = Transcript(Path(result).parent, host.events.generation)
        return False
    host.execution_root = workspace_path(workspace)
    role = "global" if hasattr(host, "agent_sessions") else "single"
    host.controller_id = workspace_key(workspace) if role == "global" else workspace_task_id(workspace)
    client = host.agent.cfg.get_value("agent_run.client_id", None) or host.events.generation
    host.events.identity.update(client_id=client, agent_role=role)
    if role == "single":
        host.events.identity["task_id"] = host.controller_id
    root = run_directory(workspace, client)
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    host.events.transcript = Transcript(root, host.events.generation)
    return True


def publish_owner(host, server):
    """Remove the loopback endpoint before the workspace controller lease is released."""
    client = host.events.identity["client_id"]
    root = run_directory(host.execution_root, client)
    path = root.parent / "owner.json"
    identity = {"workspace": str(host.execution_root), "client_id": client,
                "role": host.events.identity["agent_role"], "task_id": host.controller_id}

    def finish():
        """Archive a frozen projection and revoke discovery even if capture fails."""
        atomic_json(path, identity, private=True)
        row = execution_snapshot(host)
        row.update(connected=False, readonly=True, historical=True, live_events=False, final=True,
                   captured_at=time.time(), process_status="stopped", instance="closed")
        row["status"] = task_status(row)
        freeze_display(row)
        if identity["role"] == "global":
            row["agents"] = host.agent_sessions.archived_agents
        atomic_json(root / "display.json", redact_config(row), private=True)
        if identity["role"] == "single":
            files = host.controller.changed_files(count=100)
            row["saved_files"] = save_artifacts(root, host.agent.output_dir, (file["path"] for file in files))
            atomic_json(root / "display.json", redact_config(row), private=True)

    host.add_cleanup(finish)
    initial = execution_snapshot(host)
    if identity["role"] == "global":
        initial["agents"] = []
    initial.update(connected=False, readonly=True, historical=True, live_events=False, partial=True,
                   captured_at=time.time(), status="interrupted")
    freeze_display(initial)
    atomic_json(root / "display.json", redact_config(initial), private=True)
    atomic_json(path, {**identity, "pid": os.getpid(), "port": server.port, "password": server.password}, private=True)


def archive_agents(session):
    """Record only visible task identities and projections before the session releases its Master."""
    directory = session.events.transcript.root / "agents"
    agents = []
    after = ""
    while True:
        page = session.views.tasks(after)
        for summary in page["agents"]:
            task = summary["task_id"]
            try:
                row = session.task_views.initial_snapshot(task)
            except ValueError as error:
                session.host.record_warning("archive " + task, error)
                continue
            row.update(connected=False, readonly=True, historical=True, live_events=False)
            freeze_display(row)
            atomic_json(directory / (hashlib.sha256(task.encode()).hexdigest() + ".json"), row, private=True)
            agents.append({key: row[key] for key in (
                "task_id", "client_id", "agent_role", "task_name", "display_name", "workflow",
                "status", "process_status", "dut_name", "stage_index", "stage_count") if key in row})
        if not page["has_more"]:
            return agents
        after = page["cursor"]


def archived_actor(workspace, execution, task, sub=""):
    """Resolve an authorized saved actor without starting a Global or a database writer."""
    root = run_directory(workspace, execution)
    file = root / "agents" / (hashlib.sha256(task.encode()).hexdigest() + ".json")
    if not file.is_file():
        raise ValueError("No saved task in this Global execution")
    row = json.loads(file.read_text(encoding="utf-8"))
    if row["task_id"] != task:
        raise ValueError("Archived task identity mismatch")
    if not sub:
        return row
    child = next((item for item in row.get("children", []) if item["sub_id"] == sub
                  and item["client_id"] == row["client_id"]), None)
    if not child:
        raise ValueError("No saved Sub in this execution")
    stream = Stream(task, row["client_id"], sub, child["sub_attempt"])
    return {**child, "task_id": task, "agent_role": "sub", "stream_id": stream.id,
            "connected": False, "readonly": True, "historical": True, "live_events": False}


def actor_transcript(workspace, row, view, **params):
    """Use only the owning Master's registered run directory and exact attempt."""
    root = workspace_path(workspace) / ".ucagent/master_db/task_history"
    if row.get("agent_role") == "single":
        task_root = workspace_path(row["workspace_dir"])
        if (task_root.parent != workspace_path(workspace)
                or saved_snapshot(task_root, row["client_id"], archived_task_id=row["task_id"])["task_id"] != row["task_id"]):
            raise ValueError("Single history is outside the workspace")
        return saved_events(run_directory(task_root, row["client_id"]), view, sub_id="", **params)
    directory = (root / row["task_id"] / row["client_id"]).resolve()
    if not directory.is_relative_to(root):
        raise ValueError("Invalid task history directory")
    return saved_events(directory, view, sub_id=row.get("sub_id", ""),
                        sub_attempt=row.get("sub_attempt"), **params)
