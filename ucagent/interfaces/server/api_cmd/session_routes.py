"""Scope-checked workspace access shared by attached TUI and browser clients."""
from pathlib import Path
import re

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse

from ucagent.core.multi_agent.global_agent.session_contracts import ID_PATTERN
from ucagent.runtime.executions import execution_snapshot
from ucagent.runtime.task_contracts import TaskUnavailable, TaskNotFound
from ucagent.runtime.views.contracts import Stream


def validate_actor(*identifiers):
    """Reject path separators and ambiguous actor identities before contacting Master."""
    if any(not isinstance(value, str) or not re.fullmatch(ID_PATTERN, value) for value in identifiers):
        raise HTTPException(400, "Invalid actor identity")


def register_session_routes(app, server):
    """Resolve selected tasks from the Global owner's catalog on every request."""
    host = server.host_control
    router = APIRouter(prefix="/api/session")

    @router.get("")
    def identity():
        """Identify the controller without disclosing endpoint credentials."""
        return execution_snapshot(host)

    if not hasattr(host, "agent_sessions"):
        app.include_router(router)
        return
    session = host.agent_sessions
    views = session.views
    tasks = session.task_views

    @app.exception_handler(TaskUnavailable)
    async def unavailable(request, error):
        """Transport failures must not appear as empty task lists."""
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.exception_handler(TaskNotFound)
    async def missing(request, error):
        """Preserve an explicit missing task response."""
        return JSONResponse({"detail": str(error)}, status_code=404)

    def visible(task_id, client_id=""):
        """Read the current authority even for a direct link or a previously loaded page."""
        validate_actor(task_id)
        try:
            row = tasks.initial_snapshot(task_id)
        except ValueError as error:
            raise HTTPException(403, str(error)) from error
        if client_id and row["client_id"] != client_id:
            raise HTTPException(409, "Execution changed. Reopen the task.")
        return row

    @router.get("/tasks")
    def listing(after: str = "", before: str = "", limit: int = Query(50, ge=1, le=100)):
        """Retain continuation cursors even across an empty filtered page."""
        return views.tasks(after, before=before, limit=limit)

    @router.get("/counts")
    def counts():
        """Count each visible task once regardless of the number of children."""
        return views.counts()

    @router.post("/changes")
    def changes(body: dict):
        """Return the same scoped incremental page as the local Global tree."""
        return views.changes(body["after"], set(body["visible"]))

    @router.get("/children")
    def children(task_id: str, after: str = "", before: str = "", limit: int = Query(50, ge=1, le=100)):
        """Never trust a caller-supplied workflow or source path."""
        return views.children(visible(task_id), after=after, before=before, limit=limit)

    @router.get("/actor")
    def actor(task_id: str, client_id: str = "", sub_id: str = "", live: bool = True,
              after: str = "", before: str = ""):
        """Return one role-specific projection without exposing management secrets."""
        parent = visible(task_id)
        if client_id:
            validate_actor(client_id)
        if sub_id:
            validate_actor(sub_id)
            return tasks.sub_snapshot(parent, sub_id, client_id or parent["client_id"], live=live)
        if client_id and client_id != parent["client_id"]:
            raise HTTPException(409, "Execution changed. Reopen the task.")
        if not live:
            return parent
        row, history = tasks.super_snapshot(task_id, after=after, before=before)
        return {**row, "page": {key: history.data[key] for key in ("cursor", "first", "has_more", "has_previous")
                                if key in history.data} if history else {}}

    @router.get("/events")
    def events(task_id: str, client_id: str, sub_id: str = "", sub_attempt: int | None = None,
               view: str = "message", after: int | None = None, generation: str | None = None):
        """Pin output to an authorized actor, including an archived child."""
        row = actor(task_id, client_id, sub_id, live=False)
        stream = Stream(task_id, client_id, sub_id, sub_attempt)
        if stream.id != row["stream_id"]:
            raise HTTPException(409, "Actor attempt changed. Refresh the page.")
        return tasks.events(stream, row, view=view, after=after, generation=generation)

    from ucagent.interfaces.server.history_viewer import HistoryViewers, accepted_files
    from ucagent.runtime.workflow_evidence import WorkflowEvidence
    server.history_viewers = HistoryViewers(server.password, server.agent.cfg)
    app.mount("/history-viewer/{ticket}", server.history_viewers)

    @router.get("/history/", response_class=HTMLResponse, include_in_schema=False)
    def history():
        """Use the same read-only dashboard for tasks under an active Global."""
        return (Path(__file__).resolve().parents[1] / "templates/history.html").read_text(encoding="utf-8")

    @router.post("/viewer")
    def viewer(task: str, client: str, sub: str = ""):
        """Reauthorize the history selection before opening any artifact copies."""
        row = actor(task, client, sub, live=False)
        evidence = WorkflowEvidence(session.workspace / ".ucagent/master_db")
        return server.history_viewers.open(accepted_files(evidence, task, client, row))

    @router.post("/action")
    def action(body: dict):
        """Route conversation and explicit workflow actions to the existing owner."""
        name = body.get("action")
        try:
            if name == "message":
                return session.submit_input(body["message"])
            if name == "interrupt":
                return session.cancel_turn(body["operation_id"])
            task_id = body["task_id"]
            validate_actor(task_id, body["client_id"])
            visible(task_id, body["client_id"])
            controls = {"pause": session.pause_super, "cancel": session.cancel_super,
                        "continue": session.continue_super}
            if name in controls:
                result = controls[name](task_id, expected_client_id=body["client_id"])
                return {field: result[field] for field in (
                    "task_id", "client_id", "status", "accepted", "error", "next_action", "action",
                    "continuation", "task_outcome", "process_status", "workflow", "execution") if field in result}
            if name == "guide":
                child = actor(task_id, body["client_id"], body["sub_id"])
                if child["readonly"] or child["sub_attempt"] != body["attempt"] or not child.get("workspace_active"):
                    raise HTTPException(409, "Sub attempt changed. Reopen the task.")
                return tasks.send(child, body["message"], command=False, session_id=body["session_id"])
            if name == "command":
                return session.client.cmd(task_id, "cmd", body={"cmd": body["command"],
                    "session_id": body["session_id"]}, params={"expected_client_id": body["client_id"]}, method="POST")
            if name == "recover":
                return session.client.cmd(task_id, "runtime/recover", body=body["recovery"],
                    params={"expected_client_id": body["client_id"]}, method="POST")
            raise HTTPException(400, "Unknown session action")
        except (KeyError, ValueError) as error:
            raise HTTPException(400, str(error)) from error

    app.include_router(router)
