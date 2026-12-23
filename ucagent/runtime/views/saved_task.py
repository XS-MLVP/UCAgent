"""Read an exact execution without opening a writer or starting a controller."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from ucagent.runtime.agent_view import project_task_status, project_sub_status
from ucagent.util.workspace_identity import IDENTITY_VERSION
from ucagent.runtime.executions import run_directory
from ucagent.runtime.transcript import saved_events
from ucagent.runtime.views.tasks import TaskViews, project_super


class SavedTaskViews(TaskViews):
    """Pin every read to the selected task and client. Only read public display fields."""

    def __init__(self, root, task_id, client_id=None):
        super().__init__(None)
        self.root = Path(root).resolve()
        db = self.root / ".ucagent/master_db/management.sqlite3"
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.execute("BEGIN")

            def read(collection, key):
                row = connection.execute("SELECT data FROM records WHERE collection=? AND key=?",
                                         (collection, key)).fetchone()
                return json.loads(row[0]) if row else {}

            if read("metadata", "workspace_identity").get("version") != IDENTITY_VERSION:
                raise ValueError("Invalid workspace identity in the task store.")
            task = read("tasks", task_id)
            if client_id and task.get("client_id") != client_id:
                task = read("history", task_id + "/" + client_id)
            if not task or task["task_id"] != task_id or (client_id and task["client_id"] != client_id):
                raise ValueError("Requested task execution is unavailable")
            if Path(task["workspace_dir"]).resolve().parent != self.root:
                raise ValueError("Task directory belongs to a different management root")
            client_id = task["client_id"]
            key = task_id + "/" + client_id
            display = read("displays", key)
            if not display and not task.get("runtime_snapshot"):
                raise ValueError("No saved display for this execution")
            if display:
                display["children"] = [project_sub_status(read("subs", key + "/" + child["sub_id"]) or child, task)
                                       for child in display.get("children", [])]
                task["display_snapshot"] = display
            task["cmd_api"] = {}
            self.row = project_super(project_task_status(task))
            self.row.update(readonly=True, historical=True, connected=False, live_events=False)
            self.directory = (run_directory(task["workspace_dir"], client_id) if task.get("agent_role") == "single"
                              else db.parent / "task_history" / task_id / client_id)
            self.db = db

    def initial_snapshot(self, task_id, seed=None):
        if task_id != self.row["task_id"]:
            raise ValueError("Task identity changed")
        return self.row

    def super_snapshot(self, task_id, **kwargs):
        return self.initial_snapshot(task_id), None

    def sub_snapshot(self, parent, sub_id, client_id, **kwargs):
        if client_id != self.row["client_id"]:
            raise ValueError("Execution identity changed")
        with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as connection:
            key = parent["task_id"] + "/" + client_id + "/" + sub_id
            attempt = kwargs.get("attempt")
            query = "SELECT data FROM records WHERE collection='subs' AND key=?"
            row = connection.execute(query, (key,)).fetchone()
            if row and attempt is not None and json.loads(row[0]).get("sub_attempt") != attempt:
                row = connection.execute(query, (key + "/" + str(attempt),)).fetchone()
        if not row or (attempt is not None and json.loads(row[0]).get("sub_attempt") != attempt):
            raise ValueError("Requested Sub history is unavailable")
        child = project_sub_status(json.loads(row[0]), parent)
        return self.project_child(parent, {**child, "historical": True}, client_id, sub_id)

    def events(self, stream, snapshot, **selection):
        if stream.id != snapshot["stream_id"] or stream.client_id != self.row["client_id"]:
            raise ValueError("Execution identity changed")
        return saved_events(self.directory, sub_id=stream.sub_id, sub_attempt=stream.sub_attempt, **selection)
