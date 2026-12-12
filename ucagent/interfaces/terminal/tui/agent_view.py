"""TUI task adapters using the shared Master/CMD contracts and immutable history."""
import json
from pathlib import Path
import shlex
import time
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.runtime.agent_view import label_sub_agents, project_task_status
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient


_WORKER_TERMINAL_STATES = frozenset({"verified", "failed", "cancelled", "completed", "needs_attention"})
_WORKER_PRESENTATION_FIELDS = ("mission", "statistics", "backend", "tools", "changed_files", "use_skills")
_WORKER_SUMMARY_FIELDS = ("state", "status", "attempt", "stage_index", "execution_started_at",
                          "sub_sequence", "final", "partial", "warnings", "display_name")


def _merge_worker_history(live, history, *, parent_ended):
    """Reconcile lifecycle summaries without discarding same-worker display details."""
    rows = {(child.get("client_id"), child["worker_id"]): child for child in live}
    for saved in history:
        key = (saved.get("client_id"), saved["worker_id"])
        current = rows.get(key)
        if current is None:
            rows[key] = {**saved, "historical": True, "readonly": True, "connected": False}
            continue

        live_attempt = int(current.get("attempt") or 1)
        saved_attempt = int(saved.get("attempt") or 1)
        live_state = current.get("state", current.get("status"))
        saved_state = saved.get("state", saved.get("status"))
        live_terminal = live_state in _WORKER_TERMINAL_STATES
        saved_terminal = saved_state in _WORKER_TERMINAL_STATES
        prefer_saved = (saved_attempt > live_attempt
                        or (saved_attempt == live_attempt and saved_terminal and not live_terminal)
                        or (saved_attempt == live_attempt and saved_terminal and live_terminal and parent_ended))
        if not prefer_saved:
            continue

        merged = dict(current)
        if saved_attempt > live_attempt:
            # Details belong to the old attempt. The selected Sub page can fetch the newer attempt.
            for field in _WORKER_PRESENTATION_FIELDS:
                merged.pop(field, None)
        for field in _WORKER_SUMMARY_FIELDS:
            if field in saved and saved[field] is not None:
                merged[field] = saved[field]
        rows[key] = merged
    return list(rows.values())


class SuperAgentView:
    """Read and control one stable Master task through the public API."""

    def __init__(self, provider, task_id, *, snapshot=None):
        """Accept the live Global runtime or a disk-discovered Master provider."""
        self.provider, self.task_id = provider, task_id
        self.client = provider.client
        self.generations = {}
        self.worker_cursor = ""
        self.worker_next = ""
        self.workers_more = False
        self.worker_before = ""
        self.worker_first = ""
        self.workers_previous = False
        self._history_page = None
        self._history_at = 0.0
        self._history_key = None
        self.last_snapshot = None
        if snapshot is not None:
            self._project_snapshot(snapshot)

    def _project_snapshot(self, row):
        """Bind detached presentation data to its exact execution and connectivity."""
        previous = self.last_snapshot or {}
        if previous.get("client_id") == row.get("client_id"):
            for key in ("mission", "statistics", "backend", "tools", "changed_files", "use_skills"):
                if key not in row and key in previous:
                    row[key] = previous[key]
        connected = (row.get("process_status") not in {"stopped", "failed"}
                     and row.get("cmd_api", {}).get("status") == "running" and not row.get("connection_error"))
        self.last_snapshot = {**row, "connected": connected, "readonly": not connected,
                              "stream_id": f"{self.task_id}/{row['client_id']}"}
        return self.last_snapshot

    def initial_snapshot(self):
        """Show Master-owned saved facts without waiting for the worker's live status query."""
        if self.last_snapshot is None:
            self._project_snapshot(self.provider.agent_status(self.task_id, live=False))
        return self.last_snapshot

    def snapshot(self):
        """Keep process state, execution outcome and connectivity distinct."""
        try:
            row = self.provider.agent_status(self.task_id)
        except (TaskUnavailable, ValueError) as error:
            if self.last_snapshot is None:
                raise
            self.last_snapshot = {**self.last_snapshot, "connected": False, "readonly": True,
                                  "connection_error": str(error)}
            return self.last_snapshot
        key = (row["client_id"], self.worker_cursor, self.worker_before, row.get("process_status"),
               row.get("revision") if row.get("final") else None, bool(row.get("final")),
               bool(row.get("history_complete")))
        try:
            if (self._history_page is None or key != self._history_key
                    or ((not row.get("history_complete") or row.get("cmd_api", {}).get("status") == "running") and time.monotonic() - self._history_at >= 5)):
                history = self.client.request("GET", f"/api/task/{self.task_id}/workers",
                                              params={"after": self.worker_cursor, "before": self.worker_before, "limit": 50})
                self._history_page, self._history_key = history, key
                self._history_at = time.monotonic()
            history = self._history_page
        except (TaskUnavailable, ValueError) as error:
            row["workers_error"] = str(error)
            history = self._history_page if key == self._history_key else None
            history = history or {"workers": [], "cursor": self.worker_cursor, "has_more": False}
        self.worker_next, self.workers_more = history["cursor"], history["has_more"]
        self.worker_first = history.get("first", "")
        self.workers_previous = history.get("has_previous", False)
        live = row.get("children", [])
        if history.get("has_more") or history.get("has_previous"):
            page_keys = {(child["client_id"], child["worker_id"]) for child in history["workers"]}
            live = [child for child in live if (child.get("client_id", row["client_id"]), child["worker_id"]) in page_keys]
        row["children"] = label_sub_agents(_merge_worker_history(
            live, history["workers"], parent_ended=row.get("process_status") in {"stopped", "failed"}))
        row["workers_has_more"] = self.workers_more
        row["workers_has_previous"] = self.workers_previous
        return self._project_snapshot(row)

    def next_workers(self, *, first=False, previous=False):
        """Navigate history without adding rendered rows to earlier pages."""
        if first:
            self.worker_cursor = self.worker_before = ""
        elif previous and self.workers_previous:
            self.worker_cursor, self.worker_before = "", self.worker_first
        elif not previous and self.workers_more:
            self.worker_cursor, self.worker_before = self.worker_next, ""
        self._history_at = 0.0
        self._history_page = None

    def worker_snapshot(self, worker_id, client_id):
        """Refresh only the selected Sub through the standard task transport."""
        return self._project_snapshot(self.client.worker_status(self.task_id, worker_id, client_id))

    def events_since(self, cursor=None, *, view="combined", worker_id="", worker_attempt=None, client_id=None):
        """Read this actor's recent tail first, then incrementally follow its exact execution."""
        row = self.last_snapshot if self.last_snapshot is not None else self.initial_snapshot()
        client_id = client_id or row["client_id"]
        params = {"view": view, "after": cursor if cursor is not None else 0, "worker_id": worker_id}
        if cursor is None:
            params["recent"] = True
        if worker_attempt is not None:
            params["worker_attempt"] = worker_attempt
        key = (client_id, view, worker_id, worker_attempt)
        if client_id == row["client_id"]:
            if row.get("connection_error"):
                raise TaskUnavailable(row["connection_error"])
            if row.get("cmd_api", {}).get("status") == "running":
                if self.generations.get(key):
                    params["generation"] = self.generations[key]
                page = self.client.cmd(self.task_id, "events", params=params)
                if "data" in page and isinstance(page["data"], dict):
                    page = page["data"]
                if (page.get("client_id", client_id) == client_id
                        and all(event.get("client_id", client_id) == client_id for event in page.get("data", []))):
                    self.generations[key] = page.get("generation")
                    while len(self.generations) > 64:
                        self.generations.pop(next(iter(self.generations)))
                    return page
                # A relaunch can switch the proxy between status and events. Read the
                # original execution's availability without consuming the new run.
        params.pop("generation", None)
        return self.client.request("GET", f"/api/task/{self.task_id}/events",
                                   params={**params, "client_id": client_id})

    def logs(self, *, worker_id="", worker_attempt=1, client_id=None):
        """Load bounded text tails for this exact execution after its live stream ends."""
        row = self.last_snapshot or self.initial_snapshot()
        params = {"client_id": client_id or row["client_id"], "worker_id": worker_id,
                  "worker_attempt": worker_attempt}
        channels = ("messages", "system") if worker_id else ("messages", "system", "preparation")
        return {channel: self.client.request("GET", f"/api/task/{self.task_id}/logs",
                    params={**params, "channel": channel}) for channel in channels}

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
        row = self.last_snapshot or self.initial_snapshot()
        return self.client.pause_task(self.task_id, expected_client_id=row["client_id"])


class SubAgentView:
    """Select a worker within its owning Master task, preserving parent-only controls."""

    def __init__(self, parent, worker_id, *, client_id=None):
        """Pin a worker to its execution while allowing retries within that execution."""
        self.parent, self.worker_id = parent, worker_id
        self.task_id = parent.task_id
        self.client_id = client_id
        self.worker_attempt = 1
        self.last_snapshot = None
        if getattr(parent, "last_snapshot", None) is not None:
            child = next((row for row in parent.last_snapshot.get("children", [])
                          if row["worker_id"] == worker_id and (client_id is None or row.get("client_id") == client_id)), None)
            if child is not None and not child.get("historical"):
                self._project_snapshot(parent.last_snapshot)

    def initial_snapshot(self):
        """Project the worker from the fast saved parent snapshot."""
        if self.last_snapshot is None:
            self.snapshot(live=False)
        return self.last_snapshot

    def snapshot(self, *, live=True):
        """Project the pinned worker using live or saved parent state."""
        if (self.last_snapshot and self.last_snapshot.get("historical")
                and self.last_snapshot.get("final") and not self.last_snapshot.get("partial")):
            return self.last_snapshot
        if live:
            if self.client_id is None:
                self.client_id = self.parent.initial_snapshot()["client_id"]
            parent = self.parent.worker_snapshot(self.worker_id, self.client_id)
        else:
            parent = self.parent.initial_snapshot()
        client_id = self.client_id or parent["client_id"]
        child = next((row for row in parent.get("children", []) if row["worker_id"] == self.worker_id
                      and row.get("client_id", parent["client_id"]) == client_id and not row.get("historical")), None)
        if child is None:
            archived = next((row for row in parent.get("children", []) if row["worker_id"] == self.worker_id
                             and row.get("client_id") == client_id and row.get("historical")
                             and "mission" in row), None)
            child = archived if archived is not None else self.parent.client.request("GET",
                f"/api/task/{self.task_id}/worker/{client_id}/{self.worker_id}")["worker"]
            parent = {**parent, "children": [child]}
        return self._project_snapshot(parent)

    def _project_snapshot(self, parent):
        """Keep a pinned historical worker separate from the parent's replacement execution."""
        child = next((row for row in reversed(parent.get("children", []))
                      if row["worker_id"] == self.worker_id and (self.client_id is None
                          or row.get("client_id", parent.get("client_id")) == self.client_id)), None)
        if child is None:
            raise TaskUnavailable("Sub execution is unavailable; refresh the parent task")
        self.client_id = child.get("client_id", parent.get("client_id"))
        historical = child.get("historical", False) or self.client_id != parent.get("client_id")
        self.worker_attempt = child.get("attempt", 1)
        previous = self.last_snapshot or {}
        if previous.get("client_id") == self.client_id and previous.get("attempt") == self.worker_attempt:
            child = {**{key: previous[key] for key in ("mission", "statistics", "backend", "tools", "changed_files", "use_skills")
                        if key in previous}, **child}
        self.last_snapshot = {**child, "role": "sub", "task_id": self.task_id, "worker_id": self.worker_id,
                "children": [], "workflow": parent.get("workflow", ""),
                "historical": historical, "readonly": historical or parent["readonly"],
                "connected": not historical and parent["connected"],
                "parent_recovery": {} if historical else parent.get("recovery", {}),
                "stream_id": f"{self.task_id}/{self.client_id}/{self.worker_id}/{self.worker_attempt}"}
        if not historical and parent.get("connection_error"):
            self.last_snapshot["connection_error"] = parent["connection_error"]
        return self.last_snapshot

    def events_since(self, cursor=None, *, view="combined"):
        """Filter at the event owner before pagination so unrelated workers never delay this page."""
        snapshot = self.last_snapshot if self.last_snapshot is not None else self.initial_snapshot()
        attempt = snapshot.get("attempt", 1)
        page = self.parent.events_since(cursor, view=view, worker_id=self.worker_id,
                                       worker_attempt=attempt, client_id=self.client_id)
        return {**page, "data": [row for row in page.get("data", [])
                if row.get("worker_id") == self.worker_id and row.get("worker_attempt", 1) == attempt]}

    def logs(self):
        """Select this Sub's saved attempt without borrowing its parent's output."""
        return self.parent.logs(worker_id=self.worker_id, worker_attempt=self.worker_attempt,
                                client_id=self.client_id)

    def submit_input(self, text, *, command=False):
        """Route guidance through the Super without creating a second worker input owner."""
        snapshot = self.snapshot()
        if snapshot["readonly"]:
            raise ValueError("This Sub execution is read-only; open the current Super page")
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

    def agent_status(self, task_id, *, live=True):
        """Use saved Master facts for first paint, then refresh live task telemetry."""
        return self.client.status(task_id) if live else project_task_status(self.client.task(task_id))
