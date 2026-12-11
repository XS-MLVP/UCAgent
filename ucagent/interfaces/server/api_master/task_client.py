"""Authenticated HTTP access to the existing Master and its CMD task proxies."""
from __future__ import annotations

import json
from pathlib import Path
import requests
import shlex
from ucagent.runtime.task_contracts import TaskNotFound, TaskUnavailable
from ucagent.runtime.agent_view import project_task_status


class MasterRequestError(ValueError):
    """Retain HTTP status so callers distinguish temporary unavailability from rejected actions."""

    def __init__(self, status_code, message):
        """Carry the bounded public response without exposing connection credentials."""
        super().__init__(message)
        self.status_code = status_code


class MasterTaskClient:
    """Use one public transport for Global tools, TUI pages and operator clients."""

    def __init__(self, url, password="", *, timeout=15):
        """Retain management credentials privately; never include them in task projections."""
        self.url, self.password, self.timeout = url.rstrip("/"), password, timeout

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
        return client

    def request(self, method, path, *, body=None, params=None):
        """Return decoded API data, preserving transport and business failures."""
        try:
            response = requests.request(method, self.url + path, json=body, params=params,
                                        auth=("", self.password), timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as error:
            raise TaskUnavailable(f"Master {method} {path} is unavailable: {error}") from error
        if response.status_code in {502, 503, 504}:
            raise TaskUnavailable(f"Master {method} {path}: HTTP {response.status_code}")
        if not response.ok:
            raise MasterRequestError(response.status_code, f"Master {method} {path}: HTTP {response.status_code}: {response.text[:2000]}")
        return response.json()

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

    def changes(self, after):
        """Read one batch of task changes after a persistent management cursor."""
        return self.request("GET", "/api/task-changes", params={"after": after})

    def task(self, task_id):
        """Read authoritative task state by stable business identity."""
        try:
            return self.request("GET", f"/api/task/{task_id}", params={"include_logs": "false"})["task"]
        except MasterRequestError as error:
            if error.status_code == 404:
                raise TaskNotFound(f"Task {task_id} was removed") from error
            raise

    def cmd(self, task_id, path, *, body=None, params=None, method="GET"):
        """Use the existing authenticated task proxy instead of child endpoint discovery."""
        try:
            return self.request(method, f"/task/{task_id}/cmd/api/{path}", body=body, params=params)
        except TaskUnavailable as error:
            if path != "runtime/status" or method != "GET":
                raise
            task = self.task(task_id)
            return {"data": {**task.get("runtime_snapshot", {}), "connection_error": str(error)}}

    def command(self, task_id, command):
        """Submit once; the existing session tick observes the returned operation to completion."""
        return self.cmd(task_id, "cmd", body={"cmd": command}, method="POST")

    def status(self, task_id):
        """Use the same live/saved projection for Global and independently attached views."""
        task = self.task(task_id)
        state = self.cmd(task_id, "runtime/status", params={"details": "false"})["data"] if task.get("cmd_api", {}).get("status") == "running" else None
        return project_task_status(task, state)

    def worker_status(self, task_id, worker_id, client_id):
        """Resolve one exact worker without refreshing its parent's complete live display."""
        task = self.task(task_id)
        if task["client_id"] == client_id and task.get("cmd_api", {}).get("status") == "running":
            try:
                child = self.cmd(task_id, f"runtime/worker/{worker_id}")["data"]
                if child.get("client_id") == client_id:
                    return {**project_task_status(task), "children": [child]}
            except MasterRequestError as error:
                if error.status_code != 404:
                    raise
        child = self.history(task_id, kind="workers", client_id=client_id, worker_id=worker_id)["worker"]
        return {**project_task_status(task), "children": [child]}

    def history(self, task_id, *, kind="executions", after="", limit=20, client_id="", worker_id=""):
        """Read an indexed history page or one execution-scoped detail."""
        if kind == "workers":
            if worker_id and not client_id:
                raise ValueError("Worker details require client_id")
            path = f"/api/task/{task_id}/worker/{client_id}/{worker_id}" if worker_id else f"/api/task/{task_id}/workers"
        elif kind == "executions":
            path = f"/api/task/{task_id}/execution/{client_id}" if client_id else f"/api/task/{task_id}/history"
        else:
            raise ValueError("History kind must be executions or workers")
        return self.request("GET", path, params={"after": after, "limit": limit, "client_id": client_id})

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
