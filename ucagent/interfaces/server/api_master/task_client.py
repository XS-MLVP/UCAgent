"""Authenticated HTTP access to the existing Master and its CMD task proxies."""
from __future__ import annotations

import json
from pathlib import Path
import shlex
from ucagent.interfaces.server.api_client import ApiClient, RequestError
from ucagent.runtime.task_contracts import TaskNotFound, TaskUnavailable
from ucagent.runtime.agent_view import project_task_status


class MasterTaskClient(ApiClient):
    """Use one public transport for Global tools, TUI pages and operator clients."""

    @classmethod
    def discover(cls, workspace):
        """Read the restricted same-root endpoint manifest and verify the listening manager."""
        root = Path(workspace).resolve()
        path = root / ".ucagent/master_db/connection.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        if data["workspace"] != str(root):
            raise ValueError("Master endpoint belongs to a different management root")
        host = "127.0.0.1" if data["host"] == "0.0.0.0" else data["host"]
        client = cls(f"http://{host}:{data['port']}", data["password"])
        try:
            identity = client.request("GET", "/api/management")
        except TaskUnavailable:
            return None
        if identity.get("workspace") != str(root):
            raise ValueError("Master endpoint identity does not match its management root")
        client.source_roots = tuple(Path(path) for path in identity["source_roots"])
        return client

    def task_page(self, *, after="", limit=50, **filters):
        """Read one bounded summary page; cursor and watermark remain explicit."""
        return self.request("GET", "/api/tasks", params={"after": after, "limit": limit, **filters})

    def tasks(self, **filters):
        """Stream explicit business queries across pages without materializing history."""
        cursor = ""
        while True:
            page = self.task_page(after=cursor, **filters)
            yield from page["tasks"]
            if not page["has_more"]:
                return
            cursor = page["cursor"]

    def counts(self, roots, workflows):
        """Read scope-wide active counts without downloading other task pages."""
        return self.request("GET", "/api/task-counts", params={"roots": roots, "workflows": workflows})

    def children_page(self, task_id, *, after="", before="", limit=50):
        """Fetch a page of lightweight tree children with its completeness flag."""
        return self.request("GET", f"/api/task/{task_id}/children",
                            params={"after": after, "before": before, "limit": limit})

    def events_page(self, task_id, *, client_id, live, view, after, sub_id, sub_attempt, generation):
        """Translate cursor and stream selection into CMD or archived event parameters."""
        params = {"view": view, "after": 0 if after is None else after, "sub_id": sub_id}
        if after is None:
            params["recent"] = True
        if sub_attempt is not None:
            params["sub_attempt"] = sub_attempt
        if generation is not None:
            params["generation"] = generation
        if live:
            return self.cmd(task_id, "events", params=params)
        return self.request("GET", f"/api/task/{task_id}/events", params={**params, "client_id": client_id})

    def review(self, task_id, *, index, expected_revision, message):
        """Approve only the stage revision seen by the operator."""
        return self.cmd(task_id, "stages/review", method="POST", body={
            "index": index, "expected_revision": expected_revision, "message": message, "approved": True})

    def changes(self, after):
        """Read one batch of task changes after a persistent management cursor."""
        return self.request("GET", "/api/task-changes", params={"after": after})

    def task(self, task_id):
        """Read authoritative task state by stable business identity."""
        try:
            return self.request("GET", f"/api/task/{task_id}", params={"include_logs": "false"})["task"]
        except RequestError as error:
            if error.status_code == 404:
                raise TaskNotFound(f"Task {task_id} was removed") from error
            raise

    def cmd(self, task_id, path, *, body=None, params=None, method="GET"):
        """Use the existing authenticated task proxy instead of child endpoint discovery."""
        return self.request(method, f"/task/{task_id}/cmd/api/{path}", body=body, params=params)

    def command(self, task_id, command):
        """Submit once; the existing session tick observes the returned operation to completion."""
        return self.cmd(task_id, "cmd", body={"cmd": command}, method="POST")

    def status(self, task_id):
        """Use the same live/saved projection for Global and independently attached views."""
        task = self.task(task_id)
        if task.get("cmd_api", {}).get("status") != "running":
            return project_task_status(task)
        try:
            state = self.cmd(task_id, "runtime/status", params={"details": "false"})["data"]
        except TaskUnavailable as error:
            return {**project_task_status(task), "connection_error": str(error)}
        return project_task_status(task, state)

    def sub_status(self, task_id, sub_id, client_id):
        """Resolve one exact sub without refreshing its parent's complete live display."""
        task = self.task(task_id)
        if task["client_id"] == client_id and task.get("cmd_api", {}).get("status") == "running":
            try:
                child = self.cmd(task_id, f"runtime/sub/{sub_id}")["data"]
                if child.get("client_id") == client_id:
                    return {**project_task_status(task), "children": [child]}
            except RequestError as error:
                if error.status_code != 404:
                    raise
        child = self.history(task_id, kind="subs", client_id=client_id, sub_id=sub_id)["sub"]
        return {**project_task_status(task), "children": [child]}

    def history(self, task_id, *, kind="executions", after="", before="", limit=20, client_id="", sub_id=""):
        """Read an indexed history page or one execution-scoped detail."""
        if kind == "subs":
            if sub_id and not client_id:
                raise ValueError("Sub details require client_id")
            path = f"/api/task/{task_id}/sub/{client_id}/{sub_id}" if sub_id else f"/api/task/{task_id}/subs"
        elif kind == "executions":
            path = f"/api/task/{task_id}/execution/{client_id}" if client_id else f"/api/task/{task_id}/history"
        else:
            raise ValueError("History kind must be executions or subs")
        if sub_id or (kind == "executions" and client_id):
            return self.request("GET", path)
        params = {"after": after, "before": before, "limit": limit}
        if client_id:
            params["client_id"] = client_id
        return self.request("GET", path, params=params)

    def workspaces(self, source_workspace=None, *, workspace_id=""):
        """Stream explicit workspace discovery through bounded indexed pages."""
        after = ""
        while True:
            page = self.request("GET", "/api/workspaces", params={"source_workspace": source_workspace or "",
                                "workspace_id": workspace_id, "after": after, "limit": 50})
            yield from page["workspaces"]
            if not page["has_more"]:
                return
            after = page["cursor"]

    def submit(self, request):
        """Submit a managed launch using the existing Master endpoint."""
        return self.request("POST", "/api/tasks", body=request)["task"]

    def relaunch(self, request):
        """Continue a fenced task through the shared relaunch endpoint."""
        return self.request("POST", "/api/relaunch", body=request)["task"]

    def pause_task(self, task_id, *, expected_client_id):
        """Fence pause at the receiving runtime so a replacement process cannot be interrupted."""
        result = self.cmd(task_id, "runtime/pause", method="POST",
                          body={"expected_client_id": expected_client_id})
        return result["data"]

    def stop_task(self, task_id, *, expected_client_id=None):
        """Request drained shutdown without claiming the process has exited."""
        return self.request("POST", f"/api/task/{task_id}/stop", body={"expected_client_id": expected_client_id})["task"]

    def single_command(self, task_id, client_id, command, message):
        """Deliver guidance or resume only the selected live Single."""
        response = self.cmd(task_id, "cmd", params={"expected_client_id": client_id},
                            body={"cmd": command + " " + shlex.quote(message)}, method="POST")
        if response["data"]["state"] in {"failed", "cancelled"}:
            raise ValueError(response["data"].get("error") or "Single rejected the command")
        return response

    def guide(self, task_id, message):
        """Preserve guidance as one command argument at the planning boundary."""
        return self.command(task_id, "workflow_message " + shlex.quote(message))

    def recover(self, task_id, request):
        """Preserve recovery authority and structured request validation."""
        return self.command(task_id, "workflow_recover " + shlex.quote(json.dumps(request)))

    def resume(self, task_id, message):
        """Resume an idle workflow through the existing model-operation owner."""
        return self.command(task_id, "loop " + shlex.quote(message))

    def operation(self, task_id, operation_id):
        """Query a previously accepted CMD operation without submitting it again."""
        return self.cmd(task_id, f"operations/{operation_id}")["data"]

    def artifact(self, task_id, client_id, path, max_bytes):
        """Read one digest-verified historical artifact through the shared API."""
        return self.request("GET", f"/api/task/{task_id}/artifact",
                            params={"client_id": client_id, "path": path, "max_bytes": max_bytes})
