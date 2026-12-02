"""TUI task adapters using the shared Master/CMD contracts and immutable history."""
import json
from pathlib import Path
import shlex
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient


class SuperAgentView:
    """Read and control one stable Master task through the public API."""

    def __init__(self, provider, task_id):
        """Accept the live Global runtime or a disk-discovered Master provider."""
        self.provider, self.task_id = provider, task_id
        self.client = provider.client
        self.generations = {}
        self.last_snapshot = None

    def snapshot(self):
        """Keep process state, execution outcome and connectivity distinct."""
        try:
            row = self.provider.agent_status(self.task_id)
        except (TaskUnavailable, ValueError) as error:
            if self.last_snapshot is None:
                raise
            return {**self.last_snapshot, "connected": False, "readonly": True, "connection_error": str(error)}
        connected = row.get("cmd_api", {}).get("status") == "running" and not row.get("connection_error")
        self.last_snapshot = {**row, "connected": connected, "readonly": not connected,
                              "stream_id": f"{self.task_id}/{row['client_id']}"}
        return self.last_snapshot

    def events_since(self, cursor=0, *, view="combined"):
        """Follow standard event cursors, including generation changes and retention gaps."""
        row = self.provider.agent_status(self.task_id)
        if row.get("cmd_api", {}).get("status") != "running":
            return self.client.request("GET", f"/api/task/{self.task_id}/events",
                params={"client_id": row["client_id"], "after": cursor, "view": view})
        params = {"view": view, "after": cursor}
        if self.generations.get(view):
            params["generation"] = self.generations[view]
        page = self.client.cmd(self.task_id, "events", params=params)
        if "data" in page and isinstance(page["data"], dict):
            page = page["data"]
        self.generations[view] = page.get("generation")
        return page

    def submit_input(self, text, *, command=False):
        """Execute operator commands or enqueue planning-boundary guidance."""
        return self.client.command(self.task_id, text if command else "workflow_message " + shlex.quote(text))

    def recover(self, request):
        """Use the existing recovery command and operation result contract."""
        return self.client.command(self.task_id, "workflow_recover " + shlex.quote(json.dumps(request)))

    def review(self, issue_id, index, expected_revision, message):
        """Preserve revision-checked human review, then explicitly resume the matching issue."""
        result = self.client.cmd(self.task_id, "stages/review", method="POST", body={
            "index": index, "expected_revision": expected_revision, "message": message, "approved": True})
        self.recover({"issue_id": issue_id, "action": "resume", "message": message})
        return result

    def cancel_operation(self):
        """Pause through the common runtime control endpoint."""
        return self.client.cmd(self.task_id, "runtime/pause", body={}, method="POST")


class SubAgentView:
    """Select a worker within its owning Master task, preserving parent-only controls."""

    def __init__(self, parent, worker_id):
        """Scope a worker identity to the parent task and current client."""
        self.parent, self.worker_id = parent, worker_id
        self.task_id = parent.task_id
        self.worker_attempt = 1

    def snapshot(self):
        """Read the worker projection from its parent's standard runtime snapshot."""
        parent = self.parent.snapshot()
        child = next((row for row in parent.get("children", []) if row["worker_id"] == self.worker_id), {})
        self.worker_attempt = child.get("attempt", 1)
        return {**child, "role": "sub", "task_id": self.parent.task_id, "worker_id": self.worker_id,
                "children": [], "workflow": parent.get("workflow", ""), "readonly": parent["readonly"],
                "connected": parent["connected"], "parent_recovery": parent.get("recovery", {}),
                "stream_id": f"{parent['stream_id']}/{self.worker_id}/{self.worker_attempt}"}

    def events_since(self, cursor=0, *, view="combined"):
        """Filter after scanning so a sparse worker stream still advances its cursor."""
        page = self.parent.events_since(cursor, view=view)
        return {**page, "data": [row for row in page.get("data", [])
                if row.get("worker_id") == self.worker_id and row.get("worker_attempt", 1) == self.worker_attempt]}

    def submit_input(self, text, *, command=False):
        """Route guidance through the Super without creating a second worker input owner."""
        if command:
            raise ValueError("Run control commands from the parent Super page")
        return self.parent.submit_input(f"Regarding Sub {self.worker_id}: {text}")

    def cancel_operation(self):
        """Keep cancellation at the parent workflow boundary."""
        raise ValueError("Cancel or pause work from the parent Super page")


class DiskRunProvider:
    """Discover the same Master from a persistent Global session directory."""

    def __init__(self, directory):
        """Read management identity without duplicating saved task facts."""
        state = json.loads((Path(directory) / "session.json").read_text())
        self.client = MasterTaskClient.discover(state["workspace_dir"])
        if self.client is None:
            raise ValueError("Master is offline; reopen this project's Global or Web manager")

    def agent_status(self, task_id):
        """Read live task facts and the standard runtime projection."""
        return self.client.status(task_id)
