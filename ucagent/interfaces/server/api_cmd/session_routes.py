"""Scope-checked workspace access for attached terminal clients."""
from ucagent.core.locales import RESUME_FAILURE
import re

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from ucagent.core.task.contracts import ID_PATTERN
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

    def visible(task_id, client_id="", *, control=False):
        """Read the current authority even for a direct link or a previously loaded page."""
        validate_actor(task_id)
        try:
            row = session.agent_status(task_id, live=False)
        except ValueError as error:
            raise HTTPException(403, str(error)) from error
        if client_id and row["client_id"] != client_id:
            raise HTTPException(409, "Execution changed. Reopen the task.")
        if control and not row.get("orchestrated"):
            raise HTTPException(403, "This task is visible only. Open its own operator controls.")
        return tasks.initial_snapshot(task_id, seed=row)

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
              after: str = "", before: str = "", attempt: int | None = None):
        """Return one role-specific projection without exposing management secrets."""
        parent = visible(task_id)
        if client_id:
            validate_actor(client_id)
        if sub_id:
            validate_actor(sub_id)
            return tasks.sub_snapshot(parent, sub_id, client_id or parent["client_id"], live=live, attempt=attempt)
        if client_id and client_id != parent["client_id"]:
            if live:
                raise HTTPException(409, "Execution changed. Reopen the task.")
            try:
                return tasks.archived_super(task_id, client_id)
            except ValueError as error:
                raise HTTPException(403, str(error)) from error
        if not live:
            return parent
        row, history = tasks.super_snapshot(task_id, after=after, before=before)
        return {**row, "page": {key: history.data[key] for key in ("cursor", "first", "has_more", "has_previous")
                                if key in history.data} if history else {}}

    @router.get("/events")
    def events(task_id: str, client_id: str, sub_id: str = "", sub_attempt: int | None = None,
               view: str = "message", after: int | None = None, generation: str | None = None):
        """Pin output to an authorized actor, including an archived child."""
        row = actor(task_id, client_id, sub_id, live=False, attempt=sub_attempt)
        stream = Stream(task_id, client_id, sub_id, sub_attempt)
        if stream.id != row["stream_id"]:
            raise HTTPException(409, "Actor attempt changed. Refresh the page.")
        return tasks.events(stream, row, view=view, after=after, generation=generation)

    @router.post("/action")
    def action(body: dict):
        """Route conversation and explicit workflow actions to the existing owner."""
        name = body.get("action")
        try:
            if name == "message":
                return session.submit_input(body["message"], session_id=body["session_id"])
            if name == "interrupt":
                return session.cancel_turn(body["operation_id"], session_id=body["session_id"])
            task_id = body["task_id"]
            validate_actor(task_id, body["client_id"])
            selected = visible(task_id, body["client_id"], control=True)
            controls = {"pause": session.pause_workflow, "stop": session.cancel_workflow,
                        "continue": session.continue_workflow, "resume": session.resume_workflow}
            if name in controls:
                options = {}
                if name == "resume":
                    unknown = body.keys() - {"action", "task_id", "client_id", "session_id", "options"}
                    if unknown or not isinstance(body.get("options", {}), dict):
                        raise ValueError(f"{RESUME_FAILURE}Supply execution settings in the options mapping")
                    options["options"] = body.get("options", {})
                result = controls[name](task_id, expected_client_id=body["client_id"], **options)
                return {field: result[field] for field in (
                    "task_id", "client_id", "status", "accepted", "error", "error_code", "next_action", "action",
                    "continuation", "task_outcome", "process_status", "workflow", "execution") if field in result}
            if selected["readonly"]:
                raise HTTPException(409, "Execution is offline. Reopen its live controls before sending commands.")
            if name == "guide":
                child = actor(task_id, body["client_id"], body["sub_id"])
                if child["readonly"] or child["sub_attempt"] != body["attempt"] or not child.get("workspace_active"):
                    raise HTTPException(409, "Sub attempt changed. Reopen the task.")
                return tasks.send(child, body["message"], command=False, session_id=body["session_id"])
            if name == "cancel_foreground":
                return tasks.cancel_foreground(selected, body["session_id"])
            if name == "command":
                return session.client.cmd(task_id, "cmd", body={"cmd": body["command"], "foreground": body.get("foreground", True),
                    "session_id": body["session_id"]}, params={"expected_client_id": body["client_id"]}, method="POST")
            if name == "recover":
                return session.client.cmd(task_id, "runtime/recover", body=body["recovery"],
                    params={"expected_client_id": body["client_id"]}, method="POST")
            raise HTTPException(400, "Unknown session action")
        except (KeyError, ValueError) as error:
            raise HTTPException(400, str(error)) from error

    app.include_router(router)
