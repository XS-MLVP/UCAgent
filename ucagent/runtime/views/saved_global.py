"""Read-only Global tree over the owner's frozen, scope-checked selection."""
from ucagent.runtime.project_runs import archived_actor, run_directory
from ucagent.runtime.transcript import saved_events


def _page(rows, name, after, before, limit):
    """Page immutable rows by position without reopening a management store."""
    end = int(before) if before else len(rows)
    start = max(0, end - limit) if before else int(after or 0)
    end = min(end, start + limit)
    return {name: rows[start:end], "first": str(start), "cursor": str(end),
            "has_more": end < len(rows), "has_previous": start > 0}


class SavedGlobalViews:
    """Serve the same Global navigation contract without command capabilities."""

    def __init__(self, workspace, state):
        """Pin both the tree and its conversation to one completed controller."""
        self.workspace = workspace
        self.state = state
        self.execution = state["client_id"]
        self.directory = run_directory(workspace, self.execution)

    def tasks(self, after="", *, before="", limit=50):
        """Return the task summaries authorized at capture time."""
        return {**_page(self.state["agents"], "agents", after, before, limit), "watermark": 0}

    def changes(self, after, visible_ids):
        """An immutable snapshot cannot acquire newer tasks or change visibility."""
        return {"updated": [], "removed": [], "reload_page": False, "cursor": after, "has_more": False}

    def counts(self):
        """Archived controllers have no live tasks or actionable approvals."""
        return {"active": 0, "waiting_human": 0}

    def children(self, parent, *, after="", before="", limit=50):
        """Read only the authorized execution's saved children."""
        row = archived_actor(self.workspace, self.execution, parent["task_id"])
        return {**_page(row["children"], "children", after, before, limit), "complete": True}

    def conversation(self, after, generation):
        """Load the selected Global conversation, independent of text logging."""
        return saved_events(self.directory, "message", after=after, generation=generation, sub_id="")

    def inbox_state(self):
        """Preserve the delivery state recorded at close."""
        return self.state["inbox"]
