"""Scope-aware tree and conversation queries for a Global session."""
from ucagent.runtime.views.contracts import EventPage, TaskChanges


class GlobalViews:
    """Read the current Global session without retaining a page, cursor or UI."""

    def __init__(self, session):
        """Use the session's existing Master connection and conversation owners."""
        self.session = session

    def tasks(self, after="", *, before="", limit=50):
        """Retain the source page boundary even when all its rows are hidden."""
        return self.session.list_agents(after, before=before, limit=limit)

    def counts(self):
        """Count across all authorized pages."""
        roots = [str(root) for root in self.session.duts.roots]
        return self.session.client.counts(roots, list(self.session.catalog.entries))

    def changes(self, after, visible_ids) -> TaskChanges:
        """Compute a page delta using session visibility, including scope exits."""
        return self.session.agent_changes(after, visible_ids)

    def children(self, parent, *, after="", before="", limit=50):
        """Reuse the checked Master row without fetching a live task for each node."""
        self.session.require_visible(parent)
        return self.session.client.children_page(parent["task_id"], after=after, before=before, limit=limit)

    def inbox_state(self):
        """Read the current delivery and queue without exposing retained prompts."""
        return self.session.inbox.state()

    def conversation(self, after, generation) -> EventPage:
        """Keep source cursor semantics when filtering non-conversation activity."""
        page = self.session.events.read("activity", after=after, generation=generation, sub_id="")
        messages = []
        for event in page["data"]:
            if event.get("task_id") or event.get("scope", "instance") != "instance":
                continue
            if ((event["source"] == "user" and event["kind"] == "user_input")
                    or (event["source"] in {"model", "backend"} and event["kind"] in {"message", "reasoning"}
                        and event.get("message_role") not in {"user", "system", "tool", "tool_call"})):
                messages.append(event)
        return {**page, "data": messages}
