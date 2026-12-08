"""Single-writer Master persistence with recoverable multi-document commits and execution history."""
import copy
import hashlib
import json
import os
import re
from pathlib import Path

from ucagent.core.multi_agent.global_agent.session_contracts import SuperProfile
from ucagent.util.persistence import atomic_json


class TaskStore:
    """Own durable management records without depending on HTTP or a Master instance."""

    DOCUMENTS = frozenset({"agents.json", "tasks.json", "workspaces.json"})

    def __init__(self, root):
        """Bind storage to a directory whose caller holds the lifetime writer lease."""
        self.root = Path(root)
        self.pending = self.root / "pending_commit.json"

    def protect_launch(self, task):
        """Move managed launch inputs into private storage before publishing task metadata."""
        saved = copy.deepcopy(task)
        if task.get("role") != "super":
            return saved
        fields = ("cli_args_structured", "waiting_request", "env", "cli_args_extra")
        private = {key: saved.pop(key) for key in fields if key in saved}
        directory = self.root / "private_launch"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        encoded = json.dumps(private, sort_keys=True).encode("utf-8")
        reference = hashlib.sha256(encoded).hexdigest()
        path = directory / (reference + ".json")
        if not path.exists():
            atomic_json(path, private, private=True)
        saved["launch_material"] = reference
        return saved

    def restore_launch(self, task):
        """Restore private inputs for recovery; missing material must never select defaults."""
        saved = dict(task)
        reference = saved.pop("launch_material", None)
        if reference is None:
            if task.get("role") == "super":
                raise ValueError("Managed task is missing private launch material; restart this task from Global")
            return saved
        if not isinstance(reference, str) or not re.fullmatch(r"[a-f0-9]{64}", reference):
            raise ValueError("Invalid private launch reference; restart this task from Global")
        path = self.root / "private_launch" / (reference + ".json")
        try:
            if path.stat().st_mode & 0o077:
                raise ValueError("Private launch material has unsafe permissions")
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError("Cannot restore private launch configuration; restart this task from Global") from error
        if (not isinstance(data, dict) or set(data) - {"cli_args_structured", "waiting_request", "env", "cli_args_extra"}
                or hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest() != reference):
            raise ValueError("Invalid private launch material; restart this task from Global")
        return {**saved, **data}

    def read(self, name, default):
        """Read a document without hiding malformed or inaccessible persistent state."""
        path = self.root / name
        if not path.exists():
            return default
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if name == "tasks.json":
                data["tasks"] = {key: self.restore_launch(row) for key, row in data.get("tasks", {}).items()}
            elif path.name == "task.json":
                data = self.restore_launch(data)
            return data
        except (OSError, ValueError) as error:
            raise ValueError(f"Cannot load persistent state {path}: {error}") from error

    def recover(self):
        """Finish a durable redo record before readers observe any management documents."""
        if not self.pending.exists():
            return
        payload = self.read(self.pending.name, None)
        if (not isinstance(payload, dict) or payload.get("version") != 1
                or not isinstance(payload.get("documents"), dict)
                or set(payload["documents"]) != self.DOCUMENTS):
            raise ValueError("Invalid pending Master commit; preserve it for operator recovery")
        for name, data in payload["documents"].items():
            atomic_json(self.root / name, data, private=True)
        self.pending.unlink()
        descriptor = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def save(self, *, agents, tasks, workspaces):
        """Commit a full consistent snapshot; interrupted publication is replayed on reopen."""
        self.recover()
        tasks = {**tasks, "tasks": {key: self.protect_launch(row) for key, row in tasks["tasks"].items()}}
        atomic_json(self.pending, {"version": 1, "documents": {
            "agents.json": agents, "tasks.json": tasks, "workspaces.json": workspaces}}, private=True)
        self.recover()
        self.prune_launch_material()

    def prune_launch_material(self):
        """Remove only private blobs no longer referenced by committed tasks or execution history."""
        documents = [self.root / "tasks.json", *(self.root / "task_history").glob("*/*/task.json")]
        referenced = set()
        for path in documents:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = data.get("tasks", {}).values() if path.name == "tasks.json" else [data]
            referenced.update(row["launch_material"] for row in rows if "launch_material" in row)
        for path in (self.root / "private_launch").glob("*.json"):
            if path.stem not in referenced:
                path.unlink()

    def archive(self, task):
        """Preserve one execution before relaunch or removal changes its task record."""
        # History views are derived from these archives; nesting them would duplicate
        # every earlier execution again on each relaunch.
        saved = {key: value for key, value in task.items() if key != "worker_history"}
        atomic_json(self.root / "task_history" / task["task_id"] / task["client_id"] / "task.json", self.protect_launch(saved), private=True)

    def worker_history(self, task_id, current_client_id):
        """Recover read-only Sub views from archived executions, once on task creation/load."""
        executions = [self.read(str(path.relative_to(self.root)), {})
                      for path in (self.root / "task_history" / task_id).glob("*/task.json")
                      if path.parent.name != current_client_id]
        children = []
        for task in sorted(executions, key=lambda row: (row["created_at"], row["client_id"])):
            for child in task.get("runtime_snapshot", {}).get("children", []):
                row = copy.deepcopy(child)
                row.update(client_id=task["client_id"], historical=True, readonly=True, connected=False)
                if row.get("status") in {"queued", "running", "submitted", "cancelling"}:
                    row["status"] = "interrupted"
                children.append(row)
        return children

    def charge(self, request, previous=None):
        """Persist bounded launch consumption once per submission, including failed executions."""
        owner, origin = request.get("owner_session_id"), request.get("request_id")
        if not owner or not origin:
            raise ValueError("Managed submission requires owner_session_id and request_id")
        state = self.read("request_budgets.json", {})
        key = hashlib.sha256(f"{owner}:{origin}".encode()).hexdigest()
        entry = state.setdefault(key, {"submissions": [], "failure_counts": {}})
        submission = request["submission_key"]
        if submission in entry["submissions"]:
            return entry["failure_counts"][submission]
        if len(entry["submissions"]) >= request.get("execution_policy", {}).get("max_runs_per_request", 12):
            raise ValueError("This request exhausted its persistent launch budget")
        failures = int((previous or {}).get("failure_count", 0)) + int(bool(previous and previous.get("task_outcome") == "failed"))
        if failures >= SuperProfile.model_validate(request["profile"]).max_attempts:
            raise ValueError("Workflow failure budget exhausted; an operator must explicitly extend it")
        entry["submissions"].append(submission)
        entry["failure_counts"][submission] = failures
        atomic_json(self.root / "request_budgets.json", state)
        return failures
