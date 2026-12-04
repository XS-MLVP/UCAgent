"""Authenticated HTTP access to the existing Master and its CMD task proxies."""
from __future__ import annotations

import json
from pathlib import Path
import time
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

    def tasks(self):
        """Read all visible managed tasks, including completed executions."""
        return self.request("GET", "/api/tasks")["tasks"]

    def task(self, task_id):
        """Read authoritative task state by stable business identity."""
        try:
            return self.request("GET", f"/api/task/{task_id}")["task"]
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
        """Track accepted CMD operations to their actual result; acceptance is not success."""
        response = self.cmd(task_id, "cmd", body={"cmd": command}, method="POST")
        operation = response.get("operation_id")
        if not operation:
            return response
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            row = self.operation(task_id, operation)
            if row["state"] in {"succeeded", "failed", "cancelled"}:
                if row["state"] != "succeeded":
                    raise ValueError(f"Command {operation} {row['state']}: {row.get('error')}")
                return row.get("result")
            time.sleep(.05)
        return {"status": "accepted", "operation_id": operation, "next_action": "Query the existing operation; do not resubmit."}

    def status(self, task_id):
        """Use the same live/saved projection for Global and independently attached views."""
        task = self.task(task_id)
        state = self.cmd(task_id, "runtime/status", params={"details": "false"})["data"] if task.get("cmd_api", {}).get("status") == "running" else None
        return project_task_status(task, state)

    def workspaces(self, source_workspace=None):
        """Keep workspace discovery routes at the transport boundary."""
        return self.request("GET", "/api/workspaces", params={"source_workspace": source_workspace} if source_workspace else None)["workspaces"]

    def submit(self, request):
        """Submit a managed launch using the existing Master endpoint."""
        return self.request("POST", "/api/tasks", body=request)["task"]

    def relaunch(self, request):
        """Continue a fenced task through the shared relaunch endpoint."""
        return self.request("POST", "/api/relaunch", body=request)["task"]

    def stop_task(self, task_id):
        """Request drained shutdown without claiming the process has exited."""
        return self.request("POST", f"/api/task/{task_id}/stop", body={})["task"]

    def guide(self, task_id, message):
        """Preserve guidance as one command argument at the planning boundary."""
        return self.command(task_id, "workflow_message " + shlex.quote(message))

    def recover(self, task_id, request):
        """Preserve recovery authority and structured request validation."""
        return self.command(task_id, "workflow_recover " + shlex.quote(json.dumps(request)))

    def resume(self, task_id, message):
        """Resume an idle workflow through the existing model-operation owner."""
        return self.cmd(task_id, "cmd", body={"cmd": "loop " + shlex.quote(message)}, method="POST")

    def operation(self, task_id, operation_id):
        """Query a previously accepted CMD operation without submitting it again."""
        return self.cmd(task_id, f"operations/{operation_id}")["data"]

    def artifact(self, task_id, client_id, path, max_bytes):
        """Read one digest-verified historical artifact through the shared API."""
        return self.request("GET", f"/api/task/{task_id}/artifact",
                            params={"client_id": client_id, "path": path, "max_bytes": max_bytes})
