"""Scope-checked workspace access for attached terminal clients."""
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from ucagent.core.locales import RESUME_FAILURE
from ucagent.core.task.contracts import ID_PATTERN
from ucagent.interfaces.server.api_client import RequestError
from ucagent.runtime.global_session.events import SubmissionConflict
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
        state = execution_snapshot(host)
        if hasattr(host, "agent_sessions"):
            state.update(protocol=1, capabilities=[
                "messages", "actor_logs", "task_changes", "actor_history", "actor_files", "operation_query",
                "review", "command_confirmation", "guidance", "workbench", "submission_query", "result_view",
                "task_search", "related_tasks",
            ])
        return state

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
        # Workflow controls depend on the observing Global, not on the shared actor snapshot.
        snapshot = tasks.initial_snapshot(task_id, seed=row)
        return {**snapshot, "orchestrated": row.get("orchestrated", False),
                "workflow_actions": row.get("workflow_actions", [])}

    @router.get("/catalog")
    def catalog(query: str = Query("", max_length=128)):
        return views.catalog(query)

    @router.get("/issues")
    def issues(after: str = "", limit: int = Query(50, ge=1, le=100)):
        if after:
            validate_actor(after)
        return views.issues(after, limit)

    @router.get("/history")
    def history(task_id: str, client_id: str = "", after: str = "", before: str = "",
                limit: int = Query(50, ge=1, le=100)):
        if after and before:
            raise HTTPException(400, "Use either after or before")
        if client_id:
            actor(task_id, client_id, live=False)
        else:
            visible(task_id)
        try:
            page = session.client.history(task_id, kind="subs" if client_id else "executions",
                                          client_id=client_id, after=after, before=before, limit=limit)
            for row in page["subs" if client_id else "history"]:
                if row["task_id"] != task_id or (client_id and row["client_id"] != client_id):
                    raise HTTPException(409, "History belongs to another execution")
                if not client_id and not session.visible_task(row):
                    raise HTTPException(403, "Execution outside this Global scope")
            return page
        except RequestError as error:
            raise HTTPException(error.status_code, str(error)) from error

    @router.get("/messages")
    def messages(before: str = "", limit: int = Query(20, ge=1, le=20)):
        """Read a bounded page from the active Global conversation."""
        try:
            return views.messages(before, limit)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @router.get("/submission")
    def submission(submission_id: str):
        """Look up an operator receipt without repeating admission."""
        validate_actor(submission_id)
        result = session.workflow_submission(submission_id)
        task = result.get("receipt", {}).get("task_id")
        if task:
            visible(task)
        return result

    @router.get("/related")
    def related(request_id: list[str] = Query(min_length=1, max_length=20)):
        """Resolve the visible conversation independently of the current task page."""
        validate_actor(*request_id)
        return views.related(request_id)

    @router.get("/tasks")
    def listing(after: str = "", before: str = "", limit: int = Query(50, ge=1, le=100),
                query: str = Query("", max_length=128),
                filter_by: Literal["", "active", "ended", "waiting_human", "single", "super"] = ""):
        """Retain continuation cursors even across an empty filtered page."""
        if after and before:
            raise HTTPException(400, "Use either after or before")
        return views.tasks(after, before=before, limit=limit, query=query, filter_by=filter_by)

    @router.get("/counts")
    def counts():
        """Count each visible task once regardless of the number of children."""
        return views.counts()

    @router.post("/changes")
    def changes(body: dict):
        """Return the same scoped incremental page as the local Global tree."""
        if (body.keys() != {"after", "visible"} or type(body["after"]) is not int or body["after"] < 0
                or not isinstance(body["visible"], list) or len(body["visible"]) > 100):
            raise HTTPException(400, "Expected a cursor and one visible task page")
        validate_actor(*body["visible"])
        return views.changes(body["after"], set(body["visible"]))

    @router.get("/children")
    def children(task_id: str, client_id: str = "", after: str = "", before: str = "", limit: int = Query(50, ge=1, le=100)):
        """Never trust a caller-supplied workflow or source path."""
        return views.children(visible(task_id, client_id), after=after, before=before, limit=limit)

    @router.get("/actor")
    def actor(task_id: str, client_id: str = "", sub_id: str = "", live: bool = True,
              after: str = "", before: str = "", attempt: int | None = None):
        """Return one role-specific projection without exposing management secrets."""
        parent = visible(task_id)
        if client_id:
            validate_actor(client_id)
        if sub_id:
            validate_actor(sub_id)
            if client_id and client_id != parent["client_id"]:
                parent = actor(task_id, client_id, live=False)
                live = False
            try:
                return tasks.sub_snapshot(parent, sub_id, client_id or parent["client_id"], live=live, attempt=attempt)
            except RequestError as error:
                raise HTTPException(error.status_code, str(error)) from error
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
        if client_id and client_id != parent["client_id"]:
            if live:
                raise HTTPException(409, "Execution changed. Reopen the task.")
            try:
                return tasks.archived_execution(task_id, client_id)
            except RequestError as error:
                raise HTTPException(error.status_code, str(error)) from error
            except ValueError as error:
                raise HTTPException(403, str(error)) from error
        if not live:
            return parent
        row, history = tasks.super_snapshot(task_id, after=after, before=before)
        if parent["client_id"] != row["client_id"]:
            raise HTTPException(409, "Execution changed. Reopen the task.")
        return {**row, "orchestrated": parent["orchestrated"], "workflow_actions": parent["workflow_actions"],
                "page": {key: history.data[key] for key in ("cursor", "first", "has_more", "has_previous")
                                if key in history.data} if history else {}}

    def selected_stream(task_id, client_id, sub_id, sub_attempt):
        """Bind archived and current reads to the same authorized execution."""
        validate_actor(task_id, client_id)
        if bool(sub_id) != (sub_attempt is not None) or (sub_attempt is not None and sub_attempt < 1):
            raise HTTPException(400, "Sub identity and attempt must be supplied together")
        row = actor(task_id, client_id, sub_id, live=False, attempt=sub_attempt)
        stream = Stream(task_id, client_id, sub_id, sub_attempt)
        if stream.id != row["stream_id"]:
            raise HTTPException(409, "Actor attempt changed. Refresh the page.")
        return stream, row

    @router.get("/events")
    def events(task_id: str, client_id: str, sub_id: str = "", sub_attempt: int | None = None,
               view: str = "message", after: int | None = None, generation: str | None = None):
        """Pin output to an authorized actor, including an archived child."""
        stream, row = selected_stream(task_id, client_id, sub_id, sub_attempt)
        return tasks.events(stream, row, view=view, after=after, generation=generation)

    @router.get("/logs")
    def logs(task_id: str, client_id: str, sub_id: str = "", sub_attempt: int | None = None):
        """Use the same scope and attempt fence as transcript selection."""
        stream, _ = selected_stream(task_id, client_id, sub_id, sub_attempt)
        try:
            return session.client.actor_logs(stream)
        except RequestError as error:
            raise HTTPException(error.status_code, str(error)) from error

    def resource(task_id, client_id, route, **params):
        """Forward only fixed read routes to the authorized, pinned task CMD."""
        validate_actor(task_id, client_id)
        row = visible(task_id, client_id)
        if not row["connected"]:
            raise HTTPException(409, "The selected execution has no live workspace")
        try:
            return session.client.cmd(task_id, route, params={**params, "expected_client_id": client_id})
        except RequestError as error:
            raise HTTPException(error.status_code, str(error)) from error

    @router.get("/result")
    def result(task_id: str, client_id: str):
        """A workflow projects only digest-verified artifacts of the selected execution."""
        validate_actor(task_id, client_id)
        row = actor(task_id, client_id, live=False)
        if row.get("evidence_status") != "accepted" or row.get("task_outcome") != "succeeded":
            raise HTTPException(409, "Execution has no accepted result")
        try:
            return views.result(row)
        except RequestError as error:
            raise HTTPException(error.status_code, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @router.get("/artifact")
    def artifact(task_id: str, client_id: str, path: str = Query(min_length=1, max_length=4096)):
        """Only read digest-checked artifacts of the selected execution."""
        validate_actor(task_id, client_id)
        row = actor(task_id, client_id, live=False)
        if row.get("evidence_status") != "accepted" or path not in row.get("artifacts", {}):
            raise HTTPException(404, "Artifact not listed in the accepted execution")
        try:
            return session.read_agent_artifact(task_id, client_id, path, 1048576)
        except RequestError as error:
            raise HTTPException(error.status_code, str(error)) from error

    @router.get("/stage")
    def stage(task_id: str, client_id: str, index: int = Query(ge=0)):
        return resource(task_id, client_id, "stages/output", index=index)["data"]

    @router.get("/operation")
    def operation(task_id: str, client_id: str, operation_id: str):
        """Read a single parent operation, including the result of Sub guidance."""
        validate_actor(operation_id)
        return resource(task_id, client_id, "operations/" + operation_id)["data"]

    @router.get("/files")
    @router.get("/file")
    def files(request: Request, task_id: str, client_id: str, path: str = "",
              sub_id: str = "", sub_attempt: int | None = None):
        """Resolve live Sub mounts at the scheduler, never from user-supplied roots."""
        if bool(sub_id) != (sub_attempt is not None) or (sub_attempt is not None and sub_attempt < 1):
            raise HTTPException(400, "Sub identity and attempt must be supplied together")
        params = {"path": path}
        if sub_id:
            validate_actor(sub_id)
            params.update(actor=sub_id, attempt=sub_attempt)
        route = "file" if request.url.path.endswith("/file") else "files"
        if route == "file":
            params["max_bytes"] = 2 * 1024 * 1024
        return resource(task_id, client_id, route, **params)

    @router.post("/action")
    def action(body: dict):
        """Route conversation and explicit workflow actions to the existing owner."""
        name = body.get("action")
        if not isinstance(name, str):
            raise HTTPException(400, "Missing action")
        if name in {"message", "guidance", "guide", "command", "review"}:
            validate_actor(body.get("session_id"))
        try:
            if name == "start_workflow":
                if set(body) != {"action", "submission_id", "session_id", "request"}:
                    raise ValueError("Expected a workflow request and submission ID")
                validate_actor(body["submission_id"], body["session_id"])
                return session.submit_workflow(body["request"], body["submission_id"])
            if name == "message":
                if body.keys() - {"action", "message", "session_id", "submission_id"}:
                    raise ValueError("Unexpected message field")
                result = session.submit_input(body["message"], session_id=body["session_id"],
                                              submission_id=body.get("submission_id"))
                return {key: value for key, value in result.items() if key != "session_id"}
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
            if name in {"guidance", "guide"}:
                if not isinstance(body["message"], str) or not body["message"].strip():
                    raise ValueError("A nonempty message is required")
            if name == "guidance":
                if body.keys() - {"action", "session_id", "task_id", "client_id", "message", "foreground"}:
                    raise ValueError("Unexpected guidance field")
                return tasks.send(selected, body["message"], command=False, session_id=body["session_id"],
                                  foreground=body.get("foreground", True))
            if name == "review":
                if body.keys() - {"action", "session_id", "task_id", "client_id", "approved", "expected_revision",
                                  "stage_index", "issue_id", "message"}:
                    raise ValueError("Unexpected review field")
                if (type(body["approved"]) is not bool or type(body["expected_revision"]) is not int
                        or type(body["stage_index"]) is not int or not isinstance(body["message"], str)):
                    raise ValueError("Review requires a stage, revision, decision and message")
                payload = {"session_id": body["session_id"], "expected_revision": body["expected_revision"],
                           "message": body["message"]}
                if body["approved"] and body.get("issue_id"):
                    route = "runtime/recover"
                    payload.update(action="review", issue_id=body["issue_id"], client_id=body["client_id"],
                                   stage_index=body["stage_index"])
                else:
                    route = "stages/review"
                    payload.update(index=body["stage_index"], approved=body["approved"], resume=body["approved"])
                return session.client.cmd(task_id, route, method="POST", body=payload,
                                          params={"expected_client_id": body["client_id"]})
            if name == "guide":
                if type(body["attempt"]) is not int or body["attempt"] < 1:
                    raise ValueError("A positive Sub attempt is required")
                child = actor(task_id, body["client_id"], body["sub_id"])
                if child["readonly"] or child["sub_attempt"] != body["attempt"] or not child.get("workspace_active"):
                    raise HTTPException(409, "Sub attempt changed. Reopen the task.")
                return tasks.send(child, body["message"], command=False, session_id=body["session_id"])
            if name == "cancel_foreground":
                return tasks.cancel_foreground(selected, body["session_id"])
            if name == "command":
                if type(body.get("confirmed", False)) is not bool:
                    raise ValueError("confirmed must be boolean")
                command = {"cmd": body["command"], "confirmed": body.get("confirmed", False),
                           "foreground": body.get("foreground", True), "session_id": body["session_id"]}
                return session.client.cmd(task_id, "cmd", body=command, method="POST",
                                          params={"expected_client_id": body["client_id"]})
            if name == "recover":
                return session.client.cmd(task_id, "runtime/recover", body=body["recovery"],
                    params={"expected_client_id": body["client_id"]}, method="POST")
            raise HTTPException(400, "Unknown session action")
        except RequestError as error:
            raise HTTPException(error.status_code, str(error)) from error
        except SubmissionConflict as error:
            raise HTTPException(409, str(error)) from error
        except (KeyError, ValueError) as error:
            raise HTTPException(400, str(error)) from error

    app.include_router(router)
