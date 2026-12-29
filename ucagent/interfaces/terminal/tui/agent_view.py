"""Page-local navigation and interaction state for managed Agent screens."""
from uuid import uuid4

from ucagent.runtime.views.contracts import Stream
from ucagent.runtime.views.tasks import TaskViews


class AgentView:
    """Keep generation cursors isolated between actor pages and channels."""

    def __init__(self, views: TaskViews, task_id):
        """Attach to the current session's query and control owners."""
        self.views = views
        self.task_id = task_id
        self.session_id = uuid4().hex
        self.generations = {}
        self.last_snapshot = None

    def events_since(self, cursor=None, *, view="combined"):
        """Never commit a generation after the screen has switched execution."""
        row = self.last_snapshot or self.initial_snapshot()
        stream = Stream(self.task_id, row["client_id"], row.get("sub_id", ""), row.get("sub_attempt"))
        key = (stream, view)
        page = self.views.events(stream, row, view=view, after=cursor, generation=self.generations.get(key))
        if self.last_snapshot["stream_id"] == stream.id and "generation" in page:
            self.generations[key] = page["generation"]
            while len(self.generations) > 64:
                self.generations.pop(next(iter(self.generations)))
        return page


class SuperAgentView(AgentView):
    """Retain one screen's child page, cache and explicit command actions."""

    def __init__(self, views: TaskViews, task_id, *, snapshot=None, terminal=None, archived_client=None):
        """Seed first paint from the already selected Global tree row."""
        super().__init__(views, task_id)
        self.archived_client = archived_client
        self.terminal = terminal
        if terminal:
            self.session_id = terminal.session.id
        self.sub_cursor = ""
        self.sub_before = ""
        self.history = None
        if snapshot is not None:
            self.last_snapshot = views.initial_snapshot(task_id, snapshot)

    def initial_snapshot(self):
        """Read saved presentation without waiting for live telemetry."""
        if self.last_snapshot is None:
            self.last_snapshot = (self.views.archived_super(self.task_id, self.archived_client)
                                  if self.archived_client else self.views.initial_snapshot(self.task_id))
        return self.last_snapshot

    def snapshot(self):
        """Discard a completed request when navigation has already changed its page."""
        if self.archived_client:
            return self.initial_snapshot()
        after, before = self.sub_cursor, self.sub_before
        row, history = self.views.super_snapshot(self.task_id, previous=self.last_snapshot,
                                                after=after, before=before, cache=self.history)
        selected = self.terminal.client_id if self.terminal else (self.last_snapshot or {}).get("client_id")
        if selected and row["client_id"] != selected:
            raise ValueError("Execution changed. Reopen the task.")
        if (after, before) == (self.sub_cursor, self.sub_before):
            self.last_snapshot, self.history = row, history
        return self.last_snapshot

    def next_subs(self, *, first=False, previous=False):
        """Navigate history without accumulating earlier pages."""
        page = self.history.data if self.history else {}
        if first:
            self.sub_cursor = self.sub_before = ""
        elif previous and page.get("has_previous"):
            self.sub_cursor, self.sub_before = "", page["first"]
        elif not previous and page.get("has_more"):
            self.sub_cursor, self.sub_before = page["cursor"], ""
        self.history = None

    def submit_input(self, text, *, command=False, foreground=True):
        """Send either an explicit command or operator guidance."""
        row = self.last_snapshot or self.initial_snapshot()
        if row.get("readonly"):
            raise ValueError("This execution is read-only")
        if self.terminal:
            import shlex
            return self.terminal.execute_line(text if command else "workflow_message " + shlex.quote(text), foreground=foreground)
        return self.views.send(row, text, command=command, session_id=self.session_id, foreground=foreground)

    def recover(self, snapshot, request):
        """Submit only for the execution observed when the operator opened the form."""
        if snapshot["stream_id"] != self.last_snapshot["stream_id"]:
            raise ValueError("Execution changed. Reopen the task.")
        return self.views.recover(snapshot, request)

    def cancel_operation(self):
        """Cancel only work submitted in this page's foreground."""
        if self.terminal:
            return {"cancelled": self.terminal.cancel_foreground()}
        return self.views.cancel_foreground(self.last_snapshot or self.initial_snapshot(), self.session_id)


class SubAgentView(AgentView):
    """Pin the page to an execution while following its current Sub attempt."""

    def __init__(self, parent, sub_id, *, client_id=None, attempt=None):
        """Share the parent's query owner, never its event position."""
        super().__init__(parent.views, parent.task_id)
        self.parent, self.sub_id = parent, sub_id
        self.attempt = attempt
        self.client_id = client_id

    def initial_snapshot(self):
        """Use the saved tree selection or fetch only the pinned archive."""
        if self.last_snapshot is None:
            parent = self.parent.initial_snapshot()
            selected = self.client_id or parent["client_id"]
            available = any(row["sub_id"] == self.sub_id and row["client_id"] == selected
                            for row in parent.get("children", []))
            self.snapshot(live=not available and selected == parent["client_id"] and parent.get("live_events"))
        return self.last_snapshot

    def snapshot(self, *, live=True):
        """Refresh this actor without a full live Super read."""
        parent = self.parent.initial_snapshot()
        if self.client_id is None:
            self.client_id = parent["client_id"]
        self.last_snapshot = self.views.sub_snapshot(parent, self.sub_id, self.client_id,
                                                     live=live and self.attempt is None, previous=self.last_snapshot,
                                                     **({"attempt": self.attempt} if self.attempt is not None else {}))
        return self.last_snapshot

    def submit_input(self, text, *, command=False):
        """Route guidance through the Super without creating a second sub input owner."""
        snapshot = self.last_snapshot or self.snapshot()
        if snapshot["readonly"]:
            raise ValueError("This Sub execution is read-only; open the current Super page")
        words = text.strip().removeprefix("/").split(maxsplit=1)
        if command or (words and words[0] in {"stop", "global"}):
            raise ValueError("Run control commands from the parent Super page")
        return self.views.send(snapshot, text, command=False, session_id=self.session_id)

    def cancel_operation(self):
        """Keep cancellation at the parent workflow boundary."""
        raise ValueError("Cancel or pause work from the parent Super page")
