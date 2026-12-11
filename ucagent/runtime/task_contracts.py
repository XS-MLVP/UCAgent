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

    def changes(self, after):
        """Read task changes after the supplied management cursor."""
        ...

    def task(self, task_id):
        """Read one task or raise TaskNotFound."""
        ...

    def status(self, task_id):
        """Project one task with its live runtime state when available."""
        ...

    def history(self, task_id: str, *, kind: str = "executions", after: str = "", limit: int = 20,
                client_id: str = "", worker_id: str = "") -> dict:
        """Read one bounded execution/worker history page or exact detail."""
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
