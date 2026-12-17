"""Transport-independent task queries, actions and errors shared by Global and views."""
from typing import Protocol


class TaskUnavailable(RuntimeError):
    """A task service is temporarily unreachable; its stored facts remain authoritative."""


class TaskNotFound(ValueError):
    """A task record was removed from the management space."""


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

    def log_tail(self, task_id, *, client_id, channel, sub_id, sub_attempt):
        """Read one channel for an exact execution and attempt."""
        ...

    def sub_status(self, task_id, sub_id, client_id):
        """Project a parent containing only the requested Sub."""
        ...

    def command(self, task_id, command):
        """Submit an operator command once."""
        ...

    def review(self, task_id, *, index, expected_revision, message):
        """Approve the selected stage at its observed control revision."""
        ...

    def changes(self, after):
        """Read task changes after the supplied management cursor."""
        ...

    def task(self, task_id):
        """Read one task or raise TaskNotFound."""
        ...

    def status(self, task_id):
        """Project one task with its live runtime state when available."""
        ...

    def history(self, task_id: str, *, kind: str = "executions", after: str = "", before: str = "", limit: int = 20,
                client_id: str = "", sub_id: str = "") -> dict:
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

    def pause_task(self, task_id, *, expected_client_id):
        """Pause the identified execution while retaining its Super process."""
        ...

    def stop_task(self, task_id, *, expected_client_id=None):
        """Request task shutdown and return its current state."""
        ...

    def guide(self, task_id, message):
        """Queue guidance without resuming a paused workflow."""
        ...

    def recover(self, task_id, request):
        """Apply an explicitly authorized recovery action."""
        ...

    def resume(self, task_id, message):
        """Start the existing workflow loop after an ordinary pause."""
        ...

    def operation(self, task_id, operation_id):
        """Read an already submitted command without repeating its side effects."""
        ...

    def artifact(self, task_id, client_id, path, max_bytes):
        """Read a bounded accepted artifact version."""
        ...
