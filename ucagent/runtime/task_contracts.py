"""Transport-independent task queries, actions and errors shared by Global and views."""
from typing import Protocol


class TaskUnavailable(RuntimeError):
    """A task service is temporarily unreachable; its stored facts remain authoritative."""


class TaskNotFound(ValueError):
    """A task record was removed from the management space."""


class TaskClient(Protocol):
    """Expose task operations without HTTP routes, response envelopes or credentials."""

    def tasks(self):
        """Return a consistent management-space task listing."""
        ...

    def task(self, task_id):
        """Read one task or raise TaskNotFound."""
        ...

    def status(self, task_id):
        """Project one task with its live runtime state when available."""
        ...

    def workspaces(self, source_workspace=None):
        """List workspaces, optionally discovering an existing source workspace."""
        ...

    def submit(self, request):
        """Submit an idempotent managed task request."""
        ...

    def relaunch(self, request):
        """Continue one task with a fenced execution identity."""
        ...

    def stop_task(self, task_id):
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
