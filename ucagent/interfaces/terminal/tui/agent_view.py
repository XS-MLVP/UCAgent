"""Page-local navigation and interaction state for managed Agent screens."""
from ucagent.runtime.views.contracts import Stream
from ucagent.runtime.views.tasks import TaskViews


class AgentView:
    """Keep generation cursors isolated between actor pages and channels."""

    def __init__(self, views: TaskViews, task_id):
        """Attach to the current session's query and control owners."""
        self.views = views
        self.task_id = task_id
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

    def logs(self):
        """Select the currently displayed execution, including the exact Sub attempt."""
        row = self.last_snapshot or self.initial_snapshot()
        return self.views.logs(Stream(self.task_id, row["client_id"], row.get("sub_id", ""), row.get("sub_attempt")))


class SuperAgentView(AgentView):
    """Retain one screen's child page, cache and explicit command actions."""

    def __init__(self, views: TaskViews, task_id, *, snapshot=None):
        """Seed first paint from the already selected Global tree row."""
        super().__init__(views, task_id)
        self.sub_cursor = ""
        self.sub_before = ""
        self.history = None
        if snapshot is not None:
            self.last_snapshot = views.initial_snapshot(task_id, snapshot)

    def initial_snapshot(self):
        """Read saved presentation without waiting for live telemetry."""
        if self.last_snapshot is None:
            self.last_snapshot = self.views.initial_snapshot(self.task_id)
        return self.last_snapshot

    def snapshot(self):
        """Discard a completed request when navigation has already changed its page."""
        after, before = self.sub_cursor, self.sub_before
        row, history = self.views.super_snapshot(self.task_id, previous=self.last_snapshot,
                                                after=after, before=before, cache=self.history)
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

    def submit_input(self, text, *, command=False):
        """Send either an explicit command or operator guidance."""
        action = self.views.client.command if command else self.views.client.guide
        return action(self.task_id, text)

    def recover(self, request):
        """Recover through the existing session command owner."""
        return self.views.client.recover(self.task_id, request)

    def review(self, issue_id, index, expected_revision, message):
        """Resume only after the selected control revision has been approved."""
        result = self.views.client.review(self.task_id, index=index, expected_revision=expected_revision, message=message)
        self.recover({"issue_id": issue_id, "action": "resume", "message": message})
        return result

    def cancel_operation(self):
        """Pause only the execution displayed by this page."""
        row = self.last_snapshot or self.initial_snapshot()
        return self.views.client.pause_task(self.task_id, expected_client_id=row["client_id"])


class SubAgentView(AgentView):
    """Pin the page to an execution while following its current Sub attempt."""

    def __init__(self, parent, sub_id, *, client_id=None):
        """Share the parent's query owner, never its event position."""
        super().__init__(parent.views, parent.task_id)
        self.parent, self.sub_id = parent, sub_id
        self.client_id = client_id

    def initial_snapshot(self):
        """Use the saved tree selection or fetch only the pinned archive."""
        if self.last_snapshot is None:
            self.snapshot(live=False)
        return self.last_snapshot

    def snapshot(self, *, live=True):
        """Refresh this actor without a full live Super read."""
        parent = self.parent.initial_snapshot()
        if self.client_id is None:
            self.client_id = parent["client_id"]
        self.last_snapshot = self.views.sub_snapshot(parent, self.sub_id, self.client_id,
                                                     live=live, previous=self.last_snapshot)
        return self.last_snapshot

    def submit_input(self, text, *, command=False):
        """Route guidance through the Super without creating a second sub input owner."""
        snapshot = self.snapshot()
        if snapshot["readonly"]:
            raise ValueError("This Sub execution is read-only; open the current Super page")
        if command:
            raise ValueError("Run control commands from the parent Super page")
        return self.parent.submit_input(f"Regarding Sub {self.sub_id}: {text}")

    def cancel_operation(self):
        """Keep cancellation at the parent workflow boundary."""
        raise ValueError("Cancel or pause work from the parent Super page")
