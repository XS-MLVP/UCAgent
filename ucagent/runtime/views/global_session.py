"""Scope-aware tree and conversation queries for a Global session."""
from ucagent.core.orchestration.service import GlobalAgentService
from ucagent.runtime.views.contracts import EventPage, TaskChanges


class GlobalViews:
    """Read the current Global session without retaining a page, cursor or UI."""

    def __init__(self, session):
        """Use the session's existing Master connection and conversation owners."""
        self.session = session

    def tasks(self, after="", *, before="", limit=50, query="", filter_by=""):
        """Retain the source page boundary even when all its rows are hidden."""
        filters = {"query": query, "filter_by": filter_by} if query or filter_by else {}
        return self.session.list_agents(after, before=before, limit=limit, **filters)

    def related(self, request_ids):
        """Read at most 100 indexed references and check the current view scope again."""
        owners = {}
        for request_id in dict.fromkeys(request_ids):
            for key in self.session.references.keys_where(owner=request_id, limit=100 - len(owners)):
                owners[key] = request_id
            if len(owners) >= 100:
                break
        rows = self.session.client.status_batch(list(owners)) if owners else {}
        return [{**{k: row[k] for k in ("task_id", "client_id", "task_name", "display_name", "dut_name",
                                        "workflow", "agent_role", "status", "stage_index", "stage_count") if k in row},
                 "request_id": owners[key]}
                for key, row in rows.items() if key in owners and self.session.visible_task(row)]

    def result(self, row):
        """Give the registered workflow only its accepted paths and an execution-pinned reader."""
        from ucagent.runtime.views.result import project_result

        entry = self.session.catalog.entries.get(row.get("workflow"))
        provider = entry.workflow.result_view if entry else None
        return project_result(provider, self.session, row)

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

    def messages(self, before="", limit=20):
        """Return retained conversation turns without operator session credentials."""
        return self.session.inbox.messages(before, limit)

    def catalog(self, query=None):
        """Use the same discoverable sources, workflows and profiles as the Global tools."""
        service = GlobalAgentService(self.session.settings, self.session.catalog)
        return {**self.session.list_duts(query), **service.list_workflows()}

    def issues(self, after="", limit=50, *, max_pages=50):
        """Only scan active Master pages, and hydrate actionable summaries in batches."""
        agents = []
        pages = 0
        while True:
            page = self.session.client.task_page(after=after, limit=100,
                status=["waiting", "preparing", "starting", "running", "stopping"])
            pages += 1
            ids = [row["task_id"] for row in page["tasks"]
                   if row.get("status") == "waiting_human" and self.session.visible_task(row)]
            rows = self.session.client.status_batch(ids) if ids else {}
            for task_id in ids:
                row = rows.get(task_id)
                if not row or row.get("status") != "waiting_human" or not self.session.visible_task(row):
                    continue
                if len(agents) == limit:
                    return {"agents": agents, "cursor": agents[-1]["task_id"], "has_more": True}
                agents.append(self.session._session_status(row))
            if not page["has_more"]:
                return {"agents": agents, "cursor": "", "has_more": False}
            after = page["cursor"]
            if pages >= max_pages:
                return {"agents": agents, "cursor": after, "has_more": True, "truncated": True}

    def inbox_state(self):
        """Read the current delivery and queue without exposing retained prompts."""
        return self.session.inbox.state()

    def conversation(self, after, generation) -> EventPage:
        """Use the same restricted channel for local and remote Global conversations."""
        return self.session.events.read("message", after=after, generation=generation, sub_id="")
