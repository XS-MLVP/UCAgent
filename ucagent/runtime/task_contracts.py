"""Transport-independent task queries, actions and errors shared by Global and views."""
from dataclasses import dataclass
import re
from typing import Any, Literal, Protocol

from ucagent.core.task.contracts import SuperResumeOptions, WorkflowRequest
from ucagent.core.task.launch import ManagedLaunchOptions, TaskEnvironment


MANAGED_LAUNCH_FIELDS = ManagedLaunchOptions.__annotations__.keys() | WorkflowRequest.model_fields.keys() | {
    "agent_role", "workspace_id", "task_id", "client_id", "expected_client_id", "sub_workspace",
    "owner_session_id", "request_id", "submission_key", "submission_request", "submission_source",
    "form_digest", "client_launch", "task_environment", "env", "launch_profile", "profile",
    "application_sources", "source_files", "source_categories", "source_config", "source_config_files",
    "source_manifest", "source_digest", "config_root", "upload_root", "config_digest", "business_key",
    "preparation_timeout", "resources", "execution_config", "execution_policy", "effective_settings", "settings_digest",
    "failure_count", "service_requests", "output_logs", "auxiliary_workflow",
}


# Only Master constructs these fields after validating an execution request.
RESUME_INTERNAL = {"config_mounts", "managed_defaults", "switch_config", "resume_state", "resume_fixed", "resume_patch", "resume_parent", "resume_message", "resume_config"}
RESUME_OPTIONS = SuperResumeOptions.model_fields.keys() | {"instruction"}
_RESUME_TARGET = {"task_id", "workspace_id", "sub_workspace", "submission_key", "expected_client_id",
                  "owner_session_id", "request_id", "retry_preparation"}
# The authenticated task-directory CLI also carries its terminal and worker context.
_LOCAL_CONTEXT = {"client_launch", "task_environment", "submission_source", "export_cmd_api", "web_terminal",
                  "web_console", "human", "tui", "use_zip_workspace", "launch_mode"}


def validate_launch_fields(request, *, internal=False):
    """Validate a new launch or a resolved Master dispatch."""
    if "env" in request:
        TaskEnvironment(env=request["env"])
    unknown = set(request) - MANAGED_LAUNCH_FIELDS
    if internal:
        unknown -= RESUME_INTERNAL
    if unknown:
        raise ValueError("Unknown launch fields: " + ", ".join(sorted(unknown)))


def validate_public_overrides(request):
    """Protect management and identity settings in either supported mapping form."""
    if "override" not in request:
        return
    from ucagent.core.task.profiles import is_protected_override
    from ucagent.util.config import flatten_config_values
    overrides = request["override"]
    if not isinstance(overrides, dict):
        raise ValueError("override must be a mapping")
    if any(is_protected_override(key) for key in flatten_config_values(overrides)):
        raise ValueError("Cannot override task identity or management settings")


def validate_relaunch_fields(request, role, *, local_source=False):
    """Select the request contract from the stored executor before replay or admission."""
    if type(request.get("retry_preparation", False)) is not bool:
        raise ValueError("retry_preparation must be a boolean")
    validate_public_overrides(request)
    if role != "super":
        validate_launch_fields({k: v for k, v in request.items() if k != "retry_preparation"})
        return
    allowed = _RESUME_TARGET
    if not request.get("retry_preparation"):
        allowed = allowed | RESUME_OPTIONS
        if local_source and request.get("client_launch"):
            allowed |= _LOCAL_CONTEXT
    unknown = request.keys() - allowed
    if unknown:
        raise ValueError("Unknown Super resume fields: " + ", ".join(sorted(unknown)))
    for key in request.keys() & (_RESUME_TARGET - {"retry_preparation"}):
        if not isinstance(request[key], str) or not request[key].strip():
            raise ValueError(f"{key} must be a nonempty string")
    validate_resume_options({k: v for k, v in request.items() if k in RESUME_OPTIONS})


def validate_resume_options(request):
    """Validate the same sparse options in Global and Master before recording a control."""
    if "instruction" in request:
        message = request["instruction"]
        if not isinstance(message, str) or not message.strip() or len(message) > 32000:
            raise ValueError("instruction must be nonempty and at most 32000 characters")
    SuperResumeOptions.model_validate({k: v for k, v in request.items() if k != "instruction"})


class StaleExecution(ValueError):
    """The requested operation conflicts with the current execution or controller."""


@dataclass(frozen=True)
class WorkflowSelection:
    """Select one workflow executor independently of its optional Global request."""

    agent_mode: Literal["single", "multi"]
    session_id: str | None = None
    request_id: str | None = None

    def __post_init__(self):
        """Reject partial orchestration identity before allocating task resources."""
        if self.agent_mode not in ("single", "multi"):
            raise ValueError("Select Single or Multi mode")
        if self.session_id is not None or self.request_id is not None:
            if not all(isinstance(item, str) and item.strip() for item in (self.session_id, self.request_id)):
                raise ValueError("Global workflow selection requires both session_id and request_id")

    @property
    def agent_role(self):
        """Return the role of the workflow process, independently of its submitter."""
        return "super" if self.agent_mode == "multi" else "single"

    def task_fields(self):
        """Build the existing task fields without implicitly opening a Global session."""
        fields = {"agent_role": self.agent_role}
        if self.session_id is not None:
            fields.update(owner_session_id=self.session_id, request_id=self.request_id)
        return fields


WORKFLOW_MODES = {"single": "single", "super": "multi"}


def workflow_mode(role, *, requested=None):
    """Derive the workflow mode from its executor and reject contradictory overrides."""
    if not isinstance(role, str) or role not in WORKFLOW_MODES:
        raise ValueError("A workflow requires a Single or Super executor")
    mode = WORKFLOW_MODES[role]
    if requested is not None and requested != mode:
        raise ValueError("Cannot change the task mode. Create a new task with the desired executor.")
    return mode


def task_controls(task):
    """Project management actions from execution facts, independent of heartbeat visibility."""
    process = task.get("process_status")
    if process == "waiting":
        return {"cancel": True}
    if process in {"stopped", "failed"}:
        settling = (task.get("started_at") and (task.get("agent_role") == "super" or task.get("receipt_required"))
                    and task.get("evidence_status") not in {"accepted", "rejected", "missing"})
        # The last heartbeat may predate process exit. Local deletion also checks the
        # entire process group and workspace leases under the launch lock.
        draining = task.get("subs_drained") is False and task.get("launch_mode") != "process"
        return {} if settling or draining else {"delete": True}
    actions = {}
    if process in {"pending", "preparing", "starting", "running", "unknown"}:
        actions["stop"] = True
    if (process == "running" and task.get("cmd_api", {}).get("status") == "running"
            and not task.get("awaiting_finalization")):
        state = task.get("execution") or task.get("status")
        if (state in {"paused", "idle"} and task.get("agent_model_enabled", True)
                and not (task.get("recovery") or {}).get("issue")):
            actions["continue"] = True
        elif state == "running":
            actions["pause"] = True
    return actions


class TaskUnavailable(RuntimeError):
    """A task service is temporarily unreachable; its stored facts remain authoritative."""


class TaskNotFound(ValueError):
    """A task record was removed from the management space."""


def safe_task_name(name: str, fallback: str) -> str:
    """Keep generated task and archive names to one component."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip())
    return cleaned or fallback


class TaskClient(Protocol):
    """Expose task operations without HTTP routes, response envelopes or credentials."""

    def tasks(self, **filters):
        """Stream matching task summaries through indexed, bounded pages."""
        ...

    def task_page(self, *, after="", limit=50, **filters):
        """Return a bounded task page with a continuation cursor and watermark."""
        ...

    def counts(self, roots, workflows):
        """Count active tasks within the supplied source roots and workflows."""
        ...

    def children_page(self, task_id, *, after="", before="", limit=50):
        """Read a bounded tree page without polling child runtimes."""
        ...

    def events_page(self, task_id, *, client_id, live, view, after, sub_id, sub_attempt, generation):
        """Read an actor's live events or its archived availability."""
        ...

    def actor_logs(self, stream):
        """Read the registered log tails of one exact execution or attempt."""
        ...

    def sub_status(self, task_id, sub_id, client_id):
        """Project a parent containing only the requested Sub."""
        ...

    def command(self, task_id, command, *, expected_client_id=None):
        """Submit an operator command once."""
        ...

    def review(self, task_id, *, index, expected_revision, message):
        """Approve the selected stage at its observed control revision."""
        ...

    def notices(self, after, owner):
        """Read one authorized page of durable workflow facts."""
        ...

    def refresh_endpoint(self, *, reconnect=False):
        """Verify the same management authority before following a new endpoint."""
        ...

    def changes(self, after):
        """Read task changes after the supplied management cursor."""
        ...

    def status_batch(self, task_ids):
        """Return notification facts by task ID. Omit only explicitly confirmed missing tasks."""
        ...

    def task(self, task_id):
        """Read one task or raise TaskNotFound."""
        ...

    def status(self, task_id):
        """Project one task with its live runtime state when available."""
        ...

    def history(self, task_id: str, *, kind: str = "executions", after: str = "", before: str = "", limit: int = 20,
                client_id: str = "", sub_id: str = "", sub_attempt: int | None = None) -> dict:
        """Read one bounded execution/sub history page or exact detail."""
        ...

    def workspaces(self, source_workspace=None, *, workspace_id=""):
        """List workspaces, optionally discovering an existing source workspace."""
        ...

    def submit(self, request):
        """Submit an idempotent managed task request."""
        ...

    def relaunch(self, request):
        """Continue one task with a fenced execution identity."""
        ...

    def control_task(self, action, task_id, *, expected_client_id):
        """Request a management action for the exact execution selected by the operator."""
        ...

    def pause_task(self, task_id, *, expected_client_id):
        """Pause the identified execution while retaining its Super process."""
        ...

    def stop_task(self, task_id, *, expected_client_id=None):
        """Request task shutdown and return its current state."""
        ...

    def single_command(self, task_id, client_id, command, message):
        """Address a Single command to the observed execution."""
        ...

    def guide(self, task_id, message, *, expected_client_id):
        """Queue guidance without resuming a paused workflow."""
        ...

    def recover(self, task_id, request, *, expected_client_id):
        """Apply an explicitly authorized recovery action."""
        ...

    def resume(self, task_id, message, *, expected_client_id):
        """Start the existing workflow loop after an ordinary pause."""
        ...

    def operation(self, task_id, operation_id):
        """Read an already submitted command without repeating its side effects."""
        ...

    def artifact(self, task_id, client_id, path, max_bytes):
        """Read a bounded accepted artifact version."""
        ...
