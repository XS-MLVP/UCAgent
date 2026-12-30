"""Access a workspace's existing CMD service without loading its workflow or acquiring its lease."""
from pathlib import Path
import shlex
from uuid import uuid4

from ucagent.interfaces.server.api_client import ApiClient
from ucagent.runtime.executions import (actor_transcript, archived_actor, workspace_key, workspace_task_id,
                                          execution_owner, run_directory, saved_snapshot)
from ucagent.runtime.transcript import saved_events
from ucagent.runtime.views.saved_global import SavedGlobalViews


class WorkspaceClient:
    """Expose the Global and actor view contracts over the scoped session routes."""

    def __init__(self, workspace, *, client_id=None):
        """Verify both the resolved workspace and its execution before attaching."""
        self.workspace = self.root = Path(workspace).resolve()
        owner = execution_owner(self.workspace)
        if not owner:
            raise ValueError("No active controller or execution history for this workspace")
        self.client_id = client_id or owner["client_id"]
        self.session_id = uuid4().hex
        self.task_id = owner.get("task_id") or (workspace_task_id(self.workspace) if owner["role"] == "single" else workspace_key(self.workspace))
        self.transport = None
        if self.client_id == owner["client_id"] and "port" in owner:
            self.transport = ApiClient(f"http://127.0.0.1:{owner['port']}", owner["password"])
        self.state = self.snapshot()
        if (self.state["task_id"], self.state["client_id"]) != (self.task_id, self.client_id):
            raise ValueError("Controller identity mismatch")
        self.role = self.state["agent_role"]
        if self.role == "global":
            self.views = WorkspaceGlobalViews(self) if self.transport else SavedGlobalViews(self.workspace, self.state)

    def request(self, path, *, body=None, **params):
        """Keep the controller ID on every read and mutation, including a stale browser tab."""
        if not self.transport:
            raise ValueError("This execution is read-only")
        return self.transport.request("GET" if body is None else "POST", "/api/" + path, body=body,
                                      params={**params, "expected_client_id": self.client_id})

    def snapshot(self):
        """Read the workspace controller or a frozen execution."""
        if not self.transport:
            return saved_snapshot(self.workspace, self.client_id)
        return self.request("session")

    def submit_input(self, text):
        """Queue one Global message."""
        return self.request("session/action", body={"action": "message", "message": text, "session_id": self.session_id})

    def cancel_turn(self, operation_id):
        """Interrupt only the observed conversation turn."""
        return self.request("session/action", body={"action": "interrupt", "operation_id": operation_id,
                                                     "session_id": self.session_id})

    def control(self, action, task_id, client_id, **fields):
        """Send one explicit action scoped to the selected execution."""
        return self.request("session/action", body={"task_id": task_id, "client_id": client_id,
                            "session_id": self.session_id, "action": action, **fields})

    def initial_snapshot(self, task_id, seed=None):
        """Verify a direct actor selection before loading its events."""
        if task_id == self.task_id:
            return self.snapshot()
        if not self.transport:
            return archived_actor(self.workspace, self.client_id, task_id)
        return self.request("session/actor", task_id=task_id, live=False)

    def archived_super(self, task_id, client_id):
        """Fetch only the selected historical parent via the scoped Global route."""
        if not self.transport:
            row = self.initial_snapshot(task_id)
        else:
            row = self.request("session/actor", task_id=task_id, client_id=client_id, live=False)
        if row["client_id"] != client_id or not row["readonly"]:
            raise ValueError("Saved Super is unavailable for this execution")
        return row

    def super_snapshot(self, task_id, *, previous, after, before, cache):
        """Retain only the current page's history cursors in this client."""
        from ucagent.runtime.views.tasks import HistoryPage
        if task_id == self.task_id or not self.transport:
            return self.initial_snapshot(task_id), None
        row = self.request("session/actor", task_id=task_id, after=after, before=before)
        return row, HistoryPage((task_id, row["client_id"]), row.pop("page"), 0)

    def sub_snapshot(self, parent, sub_id, client_id, *, live, previous):
        """Read one child of the selected execution."""
        if not self.transport:
            return archived_actor(self.workspace, self.client_id, parent["task_id"], sub_id)
        return self.request("session/actor", task_id=parent["task_id"], client_id=client_id,
                            sub_id=sub_id, live=live)

    def events(self, stream, snapshot, *, view, after, generation):
        """Page through a live or frozen actor with independent per-view cursors."""
        params = dict(view=view, after=after, generation=generation)
        if stream.task_id == self.task_id:
            if not self.transport:
                return saved_events(run_directory(self.workspace, self.client_id), **params)
            return self.request("events", **params)
        if not self.transport:
            return actor_transcript(self.workspace, snapshot, **params)
        return self.request("session/events", **vars(stream), **params)

    def _direct_single(self, row):
        """Only address a Single locally when attached to that exact execution."""
        if self.role != "single":
            return False
        if (row["task_id"], row["client_id"]) != (self.task_id, self.client_id):
            raise ValueError("Single execution changed. Reattach before sending commands.")
        return True

    def send(self, row, text, *, command, session_id, foreground=True):
        """Keep page commands separate from guidance delivered through the Super."""
        if row.get("sub_id"):
            return self.control("guide", row["task_id"], row["client_id"], sub_id=row["sub_id"],
                                attempt=row["sub_attempt"], message=text, session_id=session_id)
        if self._direct_single(row):
            line = text if command else "chat " + shlex.quote(text)
            return self.request("cmd", body={"cmd": line, "session_id": session_id, "foreground": foreground})
        return self.control("command" if command else "guidance", row["task_id"], row["client_id"],
                            **({"command": text} if command else {"message": text}),
                            session_id=session_id, foreground=foreground)

    def recover(self, row, request):
        """Preserve the issue and revision observed by the attached user."""
        payload = {**request, "session_id": self.session_id, "client_id": row["client_id"],
                   "expected_revision": row["control_revision"]}
        if self._direct_single(row):
            return self.request("runtime/recover", body=payload)
        return self.control("recover", row["task_id"], row["client_id"], recovery=payload)

    def cancel_foreground(self, row, session_id):
        """Forward the page identity unchanged through either attachment transport."""
        if self._direct_single(row):
            return self.request("operations/foreground/cancel-session", session_id=session_id, body={})
        return self.control("cancel_foreground", row["task_id"], row["client_id"], session_id=session_id)

    def pause(self, row):
        """Target the observed single or managed execution."""
        if self._direct_single(row):
            return self.request("runtime/pause", body={"expected_client_id": row["client_id"]})
        return self.control("pause", row["task_id"], row["client_id"])


class WorkspaceGlobalViews:
    """Adapt Global tree queries independently of actor commands and navigation state."""

    def __init__(self, client):
        """Use the selected local controller for all Global queries."""
        self.client = client

    def tasks(self, after="", *, before="", limit=50):
        """Read a filtered Global page."""
        return self.client.request("session/tasks", after=after, before=before, limit=limit)

    def changes(self, after, visible_ids):
        """Reconcile the current page with scoped changes."""
        return self.client.request("session/changes", body={"after": after, "visible": list(visible_ids)})

    def counts(self):
        """Read scope-wide counts."""
        return self.client.request("session/counts")

    def children(self, parent, **selection):
        """Expand a selected Super."""
        return self.client.request("session/children", task_id=parent["task_id"], **selection)

    def conversation(self, after, generation):
        """Read the Global conversation without transport logs."""
        return self.client.request("events", view="message", after=after, generation=generation)

    def inbox_state(self):
        """Return the most recent observed inbox state."""
        return self.client.state["inbox"]
