# -*- coding: utf-8 -*-
"""Authenticated HTTP controls, operation results and workspace inspection."""

import atexit
import os
import re
import threading
from ucagent.core.task.launch import DEFAULT_CMD_PORT
from ucagent.runtime.services import start_http_listeners, stop_http_listeners
import warnings
from typing import List, Optional, Tuple


# ---------------------------------------------------------------------------
# Output is retained by the runtime buffer shared with other frontends.
# ---------------------------------------------------------------------------

_ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def _strip_ansi(text: str) -> str:
    """Remove terminal styling from a text response."""
    return _ANSI_RE.sub("", text)


class ControlApiServer:
    """
    Authenticated FastAPI control surface for one runtime instance.

    Endpoints
    ---------
    GET  /                             - HTML dashboard (agent status + file manager)
    GET  /api/status                   - Structured agent status (?sub_workspace=...)
    GET  /api/server_info              - Running servers info (cmd_api, master_api, mcp)
    GET  /api/runtime/status           - Instance, execution and operation state
    GET  /api/tasks                    - Task list (?sub_workspace=...)
    GET  /api/task/{index}             - Task detail (?sub_workspace=...)
    GET  /api/mission                  - Mission overview (raw ANSI; ?strip_ansi=true to strip&sub_workspace=...)
    GET  /api/cmds                     - All available commands  (?prefix=)
    GET  /api/help                     - Command help  (?cmd=<name>)
    GET  /api/tools                    - Tool list with call counts
    GET  /api/changed_files            - Recently changed output files  (?count=10)
    GET  /api/sub_workspaces           - List UCAgent sub-workspace summaries (?page=1&page_size=20)
    GET  /api/sub_workspace            - Get one sub-workspace summary (?path=... or ?task_id=...)
    DELETE /api/sub_workspace          - Delete a sub-workspace and optional wrapper dirs (?path=...)
    GET  /api/stage/{index}/task       - Get task detail from a stage
    GET  /api/stage/{index}/file       - Get file content from a stage  (?file_path=...)
    GET  /api/stage/{index}/file_current - Get current stage file content (?file_path=...)
    POST /api/stage/{index}/file_current/sync - Sync live stage history and read the diff (?file_path=...)
    GET  /api/workspace_git_status     - Workspace Git modified/untracked files (?sub_workspace=...)
    GET  /api/workspace_git_file       - Workspace Git file content and diff (?file_path=...)
    GET  /api/events                   - Message and Console output with independent incremental cursors
    GET  /api/console                  - Captured stdout/stderr ring buffer (?lines=200&strip_ansi=false)
    DELETE /api/console                - Clear captured stdout buffer
    POST /api/cmd                      - Submit a registered command  {"cmd": "..."}
    POST /api/cmds/batch               - Submit ordered registered commands  {"cmds": [...]}
    POST /api/runtime/pause            - Pause at the next safe boundary
    GET  /api/files                    - List workspace directory  (?path=subdir&sub_workspace=...)
    GET  /api/file                     - Read text file content  (?path=...&sub_workspace=...)
    POST /api/file/new                 - Create new text file  body: {"path":"...","content":"..."}
    POST /api/file/rename              - Rename file or directory  body: {"path":"...","new_name":"..."}
    POST /api/file/edit                - Save/overwrite text file  body: {"path":"...","content":"..."}
    DELETE /api/file                   - Delete file or directory within the workspace  (?path=...)
    GET  /api/file/download            - Download file or directory as attachment  (?path=...)
    GET  /api/workspace/download       - Download whole workspace as {DUT}.tar.gz
    GET  /wave/                        - Dispatch a metadata-based waveform viewer
    POST /api/file/upload              - Upload file (multipart)  (?path=target_dir)
    GET  /workspace/{path}             - Serve workspace files as static assets (redirects to dashboard for root)
    GET  /view/{path}                   - Browse a workspace directory or preview a file
    GET  /static/{path}                - Serve bundled static assets
    GET  /surfer/ and /surfer/{path}   - Surfer waveform viewer (static)
    GET  /docs, /redoc                 - OpenAPI docs (Swagger UI, ReDoc)
    """

    def __init__(
        self,
        controller,
        *,
        registry=None,
        operations=None,
        services=None,
        host_control=None,
        host: str = "127.0.0.1",
        port: int = DEFAULT_CMD_PORT,
        sock: Optional[str] = None,
        tcp: bool = True,
        password: str = "",
    ) -> None:
        """Bind explicit controls and owned operations while preserving HTTP authentication."""
        from ucagent.runtime.control.commands import create_registry, SessionCommands
        from ucagent.runtime.operations import OperationExecutor

        self.controller = controller
        self.agent = getattr(controller, "agent", None)
        self.operations = operations
        if self.agent is not None and self.operations is None:
            self.operations = controller.operations or OperationExecutor(controller)
        self.services = services or getattr(self.agent, "services", None)
        self.host_control = host_control
        self.registry = registry or create_registry(controller, executors={
            "operations": self.operations, "stages": self.operations.stages,
            "services": self.services, "host": host_control, "session": SessionCommands()})
        self._sessions = {}

        # Resolve sock:
        #   None  → auto-generate a default path that embeds the port
        #   ""    → explicitly disabled
        #   other → use as-is (user-supplied path)
        self._auto_sock = sock is None
        if sock is None:
            sock = f"/tmp/ucagent_cmd_{port}.sock" if port else f"/tmp/ucagent_cmd_{os.getpid()}_{id(self):x}.sock"
        elif sock == "":
            sock = None

        if not tcp and not sock:
            raise ValueError("At least one of 'tcp' or 'sock' must be enabled.")

        self.host = host
        self.port = port
        self.sock = sock
        self.tcp = tcp
        self.password = password
        self._xpra = self._new_xpra_manager() if self.agent is not None else None
        self._lifecycle_lock = threading.RLock()
        self._listener_sockets = []
        self._listener_errors = []
        self._owned_sock_path = None
        self._stop_requested = False
        self._running = False
        self.started_at: Optional[float] = None
        # TCP listener state
        self._tcp_server = None
        self._tcp_thread: Optional[threading.Thread] = None
        # Unix socket listener state
        self._sock_server = None
        self._sock_thread: Optional[threading.Thread] = None
        from ucagent.runtime.events import EventBuffer
        from ucagent.runtime.output import OutputBuffer
        self._console_capture = host_control.output if host_control else OutputBuffer(events=EventBuffer())
        from ucagent.runtime.views.local import LocalViews
        self.views = host_control.views if host_control else LocalViews(controller, self.operations, self._console_capture.events)
        self._owns_output = host_control is None
        self._app = self._build_app()
        self._console_capture.install()
        atexit.register(self.close_sessions)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _new_xpra_manager(self):
        """Create an isolated manager from the agent's resolved server settings."""
        from ucagent.interfaces.server.api_cmd.xpra import XpraSessionManager
        return XpraSessionManager(self.agent.workspace, getattr(self.agent, "cfg", None),
                                  secrets=(self.password,))

    def close_sessions(self):
        """Clean up owned GUI applications without closing terminal services."""
        if self._xpra is not None:
            self._xpra.close()

    def _build_app(self):  # noqa: C901 – intentionally long; each section is self-contained
        import mimetypes
        import pathlib

        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=DeprecationWarning, module="fastapi")
            from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
            from fastapi.responses import FileResponse, HTMLResponse
        from pydantic import BaseModel, Field
        from uuid import uuid4
        from ucagent.interfaces.server.api_cmd.transport import basic_authorized, validate_workspace_query

        app = FastAPI(
            title="UCAgent Control API",
            dependencies=[Depends(validate_workspace_query)],
            description=(
                "REST API for the UCAgent runtime. "
                "Use GET /api/status, /api/mission, /api/tasks, /api/console for monitoring. "
                "GET /api/cmds lists available commands."
            ),
            version="1.0.0",
        )

        # ── auth middleware (HTTP Basic, skips /docs and /redoc) ──────────
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.requests import Request as _Request
        from fastapi.responses import JSONResponse as _JSONResponse

        _password = self.password
        _EXCLUDED_PATHS = {"/docs", "/redoc", "/openapi.json"}

        from ucagent.interfaces.server.api_cmd.actor_workspace import live_target
        identity = self._console_capture.events.identity
        server = self

        class _AuthMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request: _Request, call_next):
                if request.url.path in _EXCLUDED_PATHS:
                    return await call_next(request)
                auth = request.headers.get("Authorization", "")
                if basic_authorized(_password, auth):
                    expected = request.query_params.get("expected_client_id")
                    if expected and identity.get("client_id") != expected:
                        return _JSONResponse(status_code=409, content={"detail": "Execution changed. Reopen the task."})
                    if "actor" in request.query_params and server.agent is None:
                        return _JSONResponse(status_code=403, content={"detail": "Select a task execution first"})
                    if "actor" in request.query_params:
                        try:
                            request.state.actor_target = live_target(server, request.query_params)
                        except HTTPException as error:
                            return _JSONResponse(status_code=error.status_code, content={"detail": error.detail})
                        path = request.url.path
                        if path.startswith(("/api/cmd", "/api/stage", "/api/operations", "/api/sub_workspace",
                                            "/api/runtime/pause", "/api/console", "/api/tasks", "/api/task/")):
                            return _JSONResponse(status_code=403, content={"detail": "Use the parent Super for controls"})
                    return await call_next(request)
                return _JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required."},
                    headers={"WWW-Authenticate": 'Basic realm="UCAgent CMD API"'},
                )

        app.add_middleware(_AuthMiddleware)
        from ucagent.interfaces.server.api_cmd.actor_workspace import SubDashboard
        app.add_middleware(SubDashboard, identity=identity)
        if hasattr(self.host_control, "execution_root"):
            from ucagent.interfaces.server.api_cmd.session_routes import register_session_routes
            register_session_routes(app, self)

        from ucagent.core.workspace.files import WorkspaceAccessError
        from ucagent.runtime.control.controller import ControlError

        @app.exception_handler(ControlError)
        async def control_error(request, error):
            """Translate typed business errors without reporting them as successful commands."""
            code = 409 if error.code in {"busy", "stale_revision", "stale_stage", "closing"} else 404 if error.code in {"unknown_command", "unknown_operation", "not_found"} else 400
            return _JSONResponse(status_code=code, content={"status": "error", "error": error.as_dict()})


        if self.agent is None:
            from ucagent.interfaces.server.api_cmd.management import register_management_routes
            register_management_routes(app, self, _strip_ansi)
            return app

        from ucagent.interfaces.server.api_cmd.xpra_routes import register_xpra_routes
        register_xpra_routes(app, self)

        control = self.controller
        access = control.workspace_access
        queries = control.workspace_queries

        # ── request bodies ─────────────────────────────────────────────
        class CmdBody(BaseModel):
            cmd: str
            foreground: bool = Field(True, strict=True)
            session_id: str = Field(default_factory=lambda: uuid4().hex)
            cwd: Optional[str] = None
            confirmed: bool = False

        class CmdsBody(CmdBody):
            cmd: str = ""
            cmds: List[str]

        class StageFlagsBody(BaseModel):
            indices: List[int]
            expected_revision: int
            hmcheck_needed: Optional[bool] = None
            skip: Optional[bool] = None
            llm_fail_suggestion: Optional[bool] = None
            llm_pass_suggestion: Optional[bool] = None
        class StageReviewBody(BaseModel):
            """Bind approval to one observed stage revision."""
            index: int
            expected_revision: int
            approved: bool
            message: str = ""
            resume: bool = False
            session_id: str = Field(default_factory=lambda: uuid4().hex)


        def _request_workspace(request: Request):
            """Resolve the selected target once at the HTTP boundary."""
            if "actor" in request.query_params:
                return request.state.actor_target
            return access.select(request.query_params.get("sub_workspace", ""))

        from ucagent.interfaces.server.api_cmd.file_routes import register_file_routes
        from ucagent.interfaces.server.api_cmd.stage_routes import register_stage_routes
        from ucagent.interfaces.server.workspace_view import register_workspace_view_routes
        register_workspace_view_routes(app, _request_workspace, cmd_access=access)
        register_file_routes(app, access, queries, _request_workspace,
                             dut_name=getattr(self.agent, "dut_name", "") or "workspace")
        def actor_snapshot(request):
            """Refuse a newer attempt even if it replaced the actor during a display read."""
            state = self.views.sub_snapshot(request.query_params["actor"])
            if state["sub_attempt"] != int(request.query_params["attempt"]):
                raise HTTPException(409, "Sub attempt changed")
            return state

        register_stage_routes(app, control, self.views, _request_workspace, _strip_ansi, actor_snapshot)


        def command_session(request, session_id, cwd=None, confirmed=False):
            """Keep directories scoped to a client and selected workspace, with traversal checks."""
            from ucagent.runtime.control.commands import CommandSession
            from pathlib import Path

            workspace, relative, is_sub = _request_workspace(request)
            key = (session_id, workspace)
            with self._lifecycle_lock:
                session = self._sessions.setdefault(key, CommandSession(Path(workspace), repeat=False))
                if cwd is not None:
                    candidate = (Path(workspace) / cwd).resolve()
                    if not candidate.is_relative_to(Path(workspace).resolve()) or not candidate.is_dir():
                        raise HTTPException(403, "Command directory must be inside the selected workspace")
                    session.cwd = candidate
                session.confirmed = confirmed
            return session, is_sub

        if self.host_control is not None:
            from ucagent.interfaces.server.api_cmd.terminal_session import register_terminal_session
            register_terminal_session(app, self, _request_workspace)

        def submit_command(line, session, is_sub, foreground=True):
            """Record synchronous results and return existing IDs for real background operations."""
            from ucagent.runtime.control.controller import ControlError

            spec = self.registry.resolve(line.split(maxsplit=1)[0])
            if spec.owner == "view":
                raise ControlError("unavailable", "Display commands require a local view.")
            if is_sub and spec.name not in {"ls", "cd", "chcwd", "pwd", "help"}:
                raise HTTPException(403, "This command cannot control the parent from a sub-workspace")
            result = self.registry.submit(line, session, foreground=foreground)
            data = result.data
            if isinstance(data, dict) and isinstance(data.get("id"), str) and "state" in data:
                try:
                    return self.operations.get(data["id"])
                except ControlError as error:
                    if error.code != "unknown_operation":
                        raise
                # Guidance and other business records can also have id/state fields.
                # Only an executor-owned record may be advertised as an operation.
            operation = self.operations.record_result(result.command, data, session_id=session.id, input_line=line, foreground=foreground)
            return operation


        # ── HTML dashboard templates ─────────────────────────────────────
        _TEMPLATE_DIR = pathlib.Path(__file__).resolve().parents[1] / "templates"
        _HTML = (_TEMPLATE_DIR / "agent.html").read_text(encoding="utf-8")
        _COMPLETE_HTML = (_TEMPLATE_DIR / "complete.html").read_text(encoding="utf-8")
        # ── index: HTML dashboard ───────────────────────────────────────
        @app.get("/", summary="HTML dashboard", response_class=HTMLResponse)
        def index(request: Request):
            """Serve dashboards for workflow executions only."""
            if identity.get("agent_role") == "global":
                raise HTTPException(404, "No workflow dashboard for this controller")
            role = "sub" if "actor" in request.query_params else identity.get("agent_role", "single")
            html = _HTML.replace('<html lang="zh-CN">', f'<html lang="zh-CN" data-role="{role}">')
            if mount := request.scope.get("actor_mount"):
                for mark in ('"', "'"):
                    for name in ("api/", "workspace", "view/", "complete", "static/", "wave", "surfer"):
                        html = html.replace(mark + "/" + name, mark + mount + "/" + name)
            return HTMLResponse(content=html)

        @app.post("/api/runtime/guide-sub")
        def guide_sub(request: Request, body: dict):
            """Validate an operator's selected attempt before passing guidance to the parent."""
            import shlex
            if "actor" in request.query_params:
                raise HTTPException(403, "Send guidance through the parent")
            message = body.get("message")
            if not isinstance(message, str) or not message.strip() or len(message) > 32000:
                raise HTTPException(400, "Supply a guidance message")
            if not request.query_params.get("guide_sub"):
                raise HTTPException(400, "Select a Sub")
            live_target(self, {**request.query_params, "actor": request.query_params["guide_sub"]})
            session, is_sub = command_session(request, body.get("session_id") or uuid4().hex)
            text = "Regarding Sub " + request.query_params["guide_sub"] + ": " + message
            operation = submit_command("workflow_message " + shlex.quote(text), session, is_sub)
            return {"status": "accepted", "operation_id": operation["id"], "data": operation}

        @app.get("/complete", summary="Sub-workspace completion dashboard", response_class=HTMLResponse)
        @app.get("/complete/", include_in_schema=False, response_class=HTMLResponse)
        def complete_page():
            if identity.get("agent_role") == "global":
                raise HTTPException(404, "No workflow dashboard for this controller")
            return HTMLResponse(content=_COMPLETE_HTML)

        @app.get("/api/ui-meta", summary="UI metadata")
        def get_ui_meta():
            from ucagent.version import __version__
            import time as _time

            uptime_s = 0.0
            if self.started_at:
                uptime_s = max(0.0, _time.time() - self.started_at)
            return {
                "status": "ok",
                "data": {
                    "product": "UCAgent",
                    "version": __version__,
                    "started_at": self.started_at,
                    "uptime_s": round(uptime_s, 1),
                },
            }


        # ── GET /api/server_info ───────────────────────────────────────────
        @app.get("/api/server_info", summary="Running servers info (cmd_api, master_api, mcp)")
        def get_server_info():
            try:
                return {"status": "ok", "data": self.services.server_info()}
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc))

        def workspace_sessions(target):
            """Resolve command ownership under the server's session lock."""
            if not target.is_sub:
                return set()
            with self._lifecycle_lock:
                return {session.id for (_, root), session in self._sessions.items() if root == target.root}

        @app.get("/api/runtime/status", summary="Runtime and operation state")
        def runtime_status(request: Request, details: bool = True):
            """Expose application state separately from actual operation results."""
            from ucagent.core.multi_agent.super_agent.view import SubSnapshotChanged
            target = _request_workspace(request)
            try:
                if "actor" in request.query_params:
                    state = actor_snapshot(request)
                else:
                    state = self.views.snapshot(target, details=details, sessions=workspace_sessions(target))
            except SubSnapshotChanged as error:
                raise HTTPException(503, str(error)) from error
            return {"status": "ok", "data": state}

        @app.get("/api/runtime/sub/{sub_id}")
        def runtime_sub(sub_id: str, request: Request):
            """Return one sub view through its parent's authenticated runtime boundary."""
            if _request_workspace(request).is_sub:
                raise HTTPException(403, "Open the parent runtime to query subs")
            from ucagent.core.multi_agent.super_agent.view import SubSnapshotChanged
            try:
                sub = self.views.sub_snapshot(sub_id)
            except KeyError:
                raise HTTPException(404, "Sub is no longer current; read its saved history") from None
            except SubSnapshotChanged as error:
                raise HTTPException(503, str(error)) from error
            return {"status": "ok", "data": sub}

        @app.get("/api/operations", summary="Page through completed operation metadata")
        def operation_history(request: Request, after: int = Query(default=0, ge=0),
                              limit: int = Query(default=50, ge=1, le=100)):
            """Return bounded completion metadata; explicit ID reads retrieve full results."""
            if _request_workspace(request).is_sub:
                raise HTTPException(403, "Open the parent runtime to query operation history")
            cursor, rows = self.operations.completed_since(after, limit=limit, max_payload_bytes=0)
            return {"status": "ok", "operations": rows, "cursor": cursor, "has_more": len(rows) == limit}

        @app.get("/api/operations/{operation_id}")
        def operation_status(operation_id: str, request: Request):
            """A saved workspace may inspect only commands submitted in that workspace."""
            target = _request_workspace(request)
            data = self.views.operation(target, operation_id, sessions=workspace_sessions(target))
            return {"status": "ok", "data": data}

        @app.post("/api/operations/{operation_id}/cancel")
        def cancel_operation(operation_id: str, request: Request):
            """Cancel the identified operation; sub-workspace views cannot control the parent."""
            if _request_workspace(request).is_sub:
                raise HTTPException(403, "Parent operations cannot be cancelled from a sub-workspace")
            return {"status": "ok", "data": control.cancel_operation(operation_id)}

        @app.post("/api/operations/foreground/cancel-session")
        def cancel_foreground(request: Request, session_id: str, expected_client_id: str):
            """Never interrupt a different page or create a session on a stray Ctrl+C."""
            target = _request_workspace(request)
            if target.is_sub or not expected_client_id or expected_client_id != identity.get("client_id"):
                raise HTTPException(409, "Select the current parent execution")
            with self._lifecycle_lock:
                session = self._sessions.get((session_id, target.root))
            return {"cancelled": bool(session and self.operations.cancel_foreground(session.id))}

        @app.post("/api/runtime/pause")
        def pause_runtime(request: Request, body: dict = Body(default={})):
            """Request a safe pause instead of delivering process signals."""
            if _request_workspace(request).is_sub:
                raise HTTPException(403, "Parent runtime cannot be paused from a sub-workspace")
            expected = body.get("expected_client_id")
            if expected is not None and expected != identity.get("client_id", control.agent.cfg.get_value("agent_run.client_id", None)):
                raise HTTPException(409, "Stale client_id; inspect task status before pausing")
            if self.host_control.snapshot()["instance"] in {"closing", "closed", "failed"}:
                raise HTTPException(409, "Execution is ending; inspect task status before continuing")
            return {"status": "ok", "data": self.host_control.pause()}

        @app.get("/api/stages/output")
        def stage_output(request: Request, index: int = Query(ge=0)):
            """Use the stage's read-only history query, never synchronize history on a GET."""
            if _request_workspace(request).is_sub:
                raise HTTPException(403, "Select the parent workflow")
            state = control.stage_state()
            if index > state["stage_index"]:
                raise HTTPException(409, "Stage has not started")
            return {"status": "ok", "data": control.stage_outcome(index)}

        @app.get("/api/stages/state")
        def stage_state(request: Request):
            """Only the running workspace has a current control revision."""
            if _request_workspace(request).is_sub:
                raise HTTPException(403, "Stage controls require the running workspace")
            return {"status": "ok", "data": control.stage_state()}


        # ── GET /api/cmds ──────────────────────────────────────────────
        @app.get("/api/cmds", summary="List available commands")
        def get_cmds(
            request: Request,
            prefix: str = Query(default="", description="Filter commands by prefix"),
            session_id: Optional[str] = Query(default=None, description="Page command session"),
        ):
            """Complete in the selected session and return both tokens and input-ready lines."""
            from pathlib import Path
            from shlex import quote
            from ucagent.runtime.control.commands import CommandSession, completion_base

            try:
                workspace, _, _ = _request_workspace(request)
                # Completion is a read: do not create stored sessions or reset command approval.
                with self._lifecycle_lock:
                    session = self._sessions.get((session_id, workspace))
                    if session is None:
                        session = CommandSession(Path(workspace), repeat=False)
                    candidates = self.registry.complete(prefix, session)
                base = completion_base(prefix)
                return {"status": "ok", "data": candidates,
                        "completions": [base + (quote(item) if base else item) for item in candidates]}
            except (HTTPException, WorkspaceAccessError):
                raise
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc))

        @app.get("/api/help", summary="Registered command help")
        def get_help(cmd: str = ""):
            """Describe only declared commands; debugger methods are never discovered."""
            return {"status": "ok", "data": self.registry.describe(cmd or None)}

        # ── GET /api/tools ─────────────────────────────────────────────
        @app.get("/api/tools", summary="Tool list with call counts")
        def get_tools(request: Request):
            """List the running tools available to the selected workspace."""
            if "actor" in request.query_params:
                return {"status": "ok", "data": actor_snapshot(request)["tools"]}
            return {"status": "ok", "data": self.views.tools(_request_workspace(request))}

        # ── GET /api/changed_files ─────────────────────────────────────
        @app.get("/api/changed_files", summary="Recently changed output files")
        def get_changed_files(
            request: Request,
            count: int = Query(default=10, description="Maximum number of files to return")
        ):
            """Format recent workspace changes for the browser."""
            target = _request_workspace(request)
            files = (actor_snapshot(request)["changed_files"][:count] if "actor" in request.query_params
                     else self.views.changed_files(count, target=target))
            data = [{"delta_seconds": row["age_seconds"], "timestamp": row["mtime"], "file": row["path"]}
                    for row in files]
            return {"status": "ok", "data": data, "output_dir": self.views.output_directory(target)}


        # ── GET /api/console ───────────────────────────────────────────
        _capture = self._console_capture  # capture ref for closures

        @app.get("/api/events", summary="Source-classified output with independent view cursors")
        def get_events(request: Request, view: str = "message", after: Optional[int] = Query(default=None, ge=0),
                       generation: Optional[str] = None, limit: int = Query(default=200, ge=1, le=1000),
                       tail: bool = False, recent: bool = False, sub_id: Optional[str] = None,
                       sub_attempt: Optional[int] = Query(default=None, ge=0)):
            """Never substitute the host's live output for a selected child's saved transcript."""
            target = _request_workspace(request)
            if view not in ("message", "console", "activity", "system", "raw", "combined"):
                raise HTTPException(400, "Unknown event view")
            if view in {"message", "console"} and sub_id is None:
                sub_id = ""
            if "actor" in request.query_params:
                sub_id = request.query_params["actor"]
                sub_attempt = int(request.query_params["attempt"])
                target = access.select()
            page = self.views.events(target, view, after=None if recent else after, generation=generation,
                                     limit=limit, tail=tail, sub_id=sub_id, sub_attempt=sub_attempt)
            return {"status": "ok", **page}

        @app.get("/api/console", summary="Captured stdout ring buffer")
        def get_console(
            request: Request,
            lines: int = Query(default=200, description="Max lines to return (0 = all)"),
            strip_ansi: bool = Query(default=False, description="Strip ANSI colour codes"),
        ):
            try:
                _, _, is_sub = _request_workspace(request)
                data = [] if is_sub else _capture.get_lines(lines)
                if strip_ansi:
                    data = [_strip_ansi(l) for l in data]
                return {"status": "ok", "data": data, "count": len(data)}
            except (HTTPException, WorkspaceAccessError):
                raise
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc))

        @app.delete("/api/console", summary="Clear captured stdout buffer")
        def clear_console(request: Request):
            try:
                _, _, is_sub = _request_workspace(request)
                if is_sub:
                    raise HTTPException(403, "A saved workspace cannot clear host output")
                _capture.clear()
                return {"status": "ok", "message": "Console buffer cleared"}
            except (HTTPException, WorkspaceAccessError):
                raise
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc))

        @app.post("/api/cmd", summary="Submit a registered command")
        def post_cmd(body: CmdBody, request: Request):
            """Return an operation ID that identifies success, failure or pending work."""
            if not body.cmd.strip():
                raise HTTPException(400, "Command cannot be empty")
            if "guide_sub" in request.query_params:
                live_target(self, {**request.query_params, "actor": request.query_params["guide_sub"]})
            session, is_sub = command_session(request, body.session_id, body.cwd, body.confirmed)
            operation = submit_command(body.cmd.strip(), session, is_sub, body.foreground)
            return {"status": "accepted", "operation_id": operation["id"], "session_id": body.session_id, "data": operation}

        @app.post("/api/cmds/batch", summary="Submit ordered commands")
        def post_cmds_batch(body: CmdsBody, request: Request):
            """Execute each command after its predecessor finishes and retain per-command errors."""
            from ucagent.runtime.control.commands import COMMAND_ORIGIN

            session, is_sub = command_session(request, body.session_id, body.cwd, body.confirmed)
            commands = [line.strip() for line in body.cmds if line.strip()]
            if not commands:
                raise HTTPException(400, "Command list cannot be empty")

            def batch(context):
                """Wait for child results without claiming the model reservation itself."""
                from ucagent.runtime.control.controller import ControlError
                from ucagent.runtime.operations import OperationFailure
                results = []
                for line in commands:
                    context.checkpoint()
                    try:
                        child = submit_command(line, session, is_sub, body.foreground)
                        child = self.operations.wait_tree(context, child["id"])
                        results.append({"cmd": line, "operation_id": child["id"], "state": child["state"], "error": child["error"]})
                    except (ControlError, HTTPException) as error:
                        detail = error.as_dict() if isinstance(error, ControlError) else {"code": "forbidden", "message": str(error.detail), "details": {}}
                        child = self.operations.record_result(line, None, error=detail, session_id=session.id, foreground=body.foreground)
                        results.append({"cmd": line, "operation_id": child["id"], "state": "failed", "error": detail})
                if any(row["state"] != "succeeded" for row in results):
                    raise OperationFailure("batch_failed", "One or more commands failed or were cancelled.", results)
                return results

            token = COMMAND_ORIGIN.set((session.id, "batch", body.foreground))
            try:
                operation = self.operations.submit("batch", batch)
            finally:
                COMMAND_ORIGIN.reset(token)
            return {"status": "accepted", "operation_id": operation["id"], "session_id": body.session_id, "data": operation}

        @app.post("/api/runtime/recover")
        def recover(request: Request, body: dict = Body(...)):
            """Validate the observed interruption and review revision before dispatch."""
            import json
            import shlex
            if _request_workspace(request).is_sub:
                raise HTTPException(403, "Use the parent Super for recovery")
            from ucagent.runtime.agent_view import runtime_agent_snapshot
            state = runtime_agent_snapshot(self.host_control)
            recovery = state["recovery"]
            issue = recovery.get("issue")
            action = body.get("action")
            if (not issue or issue["id"] != body.get("issue_id") or action not in recovery["actions"]
                    or body.get("expected_revision") != state["control_revision"]
                    or body.get("client_id") != state["client_id"]):
                raise HTTPException(409, "Interruption changed. Refresh the task.")
            session, _ = command_session(request, body["session_id"])
            note = body.get("message", "")
            if action == "review":
                if body.get("stage_index", state["stage_index"]) != state["stage_index"]:
                    raise HTTPException(409, "Stage changed. Refresh the task.")
                single = state["agent_role"] == "single"
                result = control.review_stage(state["stage_index"], state["control_revision"], True, note,
                                              resume=single, session=session)
                if single:
                    return {"status": "ok", "data": result}
                action = "resume"
            payload = {"issue_id": issue["id"], "action": action, "message": note, "grant": body.get("grant", {})}
            operation = submit_command("workflow_recover " + shlex.quote(json.dumps(payload)), session, False)
            return {"status": "accepted", "data": operation}

        @app.post("/api/stages/review", summary="Review the observed current stage")
        def review_stage(body: StageReviewBody, request: Request):
            """Persist revision-checked human approval before optional coordinated resume."""
            session, is_sub = command_session(request, body.session_id)
            if is_sub:
                raise HTTPException(403, "Parent stage review is unavailable from a sub-workspace")
            return {"status": "ok", "data": control.review_stage(
                body.index, body.expected_revision, body.approved, body.message,
                resume=body.resume, session=session)}

        @app.post("/api/stages/update", summary="Update stage flags")
        def post_stage_update(body: StageFlagsBody, request: Request):
            try:
                _, _, is_sub_workspace = _request_workspace(request)
                if is_sub_workspace:
                    raise HTTPException(status_code=400, detail="Stage flags cannot be modified from sub-workspace view")
                updated = control.update_stage_flags(
                    expected_revision=body.expected_revision,
                    indices=body.indices,
                    **body.model_dump(exclude_unset=True, exclude={"indices", "expected_revision"}),
                )
                return {"status": "ok", "data": updated}
            except (HTTPException, WorkspaceAccessError):
                raise
            except ControlError:
                raise
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc))


        from ucagent.interfaces.server.api_cmd.waveform_routes import register_waveform_routes
        register_waveform_routes(app, self, _request_workspace)


        # ── GET /static/{path} — bundled static assets ─────────────────
        _STATIC_DIR = pathlib.Path(__file__).resolve().parents[1] / "static"

        @app.get("/static/{path:path}", summary="Serve bundled static assets", include_in_schema=False)
        def serve_static(path: str):
            abs_path = (_STATIC_DIR / path).resolve()
            if not str(abs_path).startswith(str(_STATIC_DIR)):
                raise HTTPException(status_code=403, detail="Forbidden")
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail=f"Static asset '{path}' not found")
            media_type, _ = mimetypes.guess_type(str(abs_path))
            return FileResponse(path=str(abs_path), media_type=media_type or "application/octet-stream")

        # ── GET /surfer — waveform viewer (redirects to /surfer/) ─────
        _SURFER_DIR = _STATIC_DIR / "surfer"
        _SURFER_ISOLATION_HEADERS = {
            "Cross-Origin-Embedder-Policy": "require-corp",
            "Cross-Origin-Opener-Policy": "same-origin",
        }
        _SURFER_BOOTSTRAP_ASSETS = {
            "deep-link.js",
            "fst-converter.wasm",
            "fst-fallback-worker.js",
            "fst-fallback.js",
            "sw.js",
            "ucagent-wave-ready.sucl",
        }

        def _surfer_file_response(
            path: pathlib.Path,
            media_type: str,
            *,
            prevent_stale_cache: bool = False,
        ):
            headers = dict(_SURFER_ISOLATION_HEADERS)
            if prevent_stale_cache:
                headers["Cache-Control"] = "no-store"
            return FileResponse(
                path=str(path),
                media_type=media_type,
                headers=headers,
            )

        @app.get("/surfer", include_in_schema=False)
        def serve_surfer_redirect(request: Request):
            from fastapi.responses import RedirectResponse
            return RedirectResponse(url=request.scope.get("actor_mount", "") + "/surfer/")

        @app.api_route(
            "/surfer/",
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        def serve_surfer_root():
            abs_path = _SURFER_DIR / "index.html"
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail="Surfer waveform viewer not found")
            return _surfer_file_response(
                abs_path,
                "text/html",
                prevent_stale_cache=True,
            )

        @app.api_route(
            "/surfer/{path:path}",
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        def serve_surfer_asset(path: str):
            abs_path = (_SURFER_DIR / path).resolve()
            if not str(abs_path).startswith(str(_SURFER_DIR)):
                raise HTTPException(status_code=403, detail="Forbidden")
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail=f"Surfer asset '{path}' not found")
            media_type, _ = mimetypes.guess_type(str(abs_path))
            return _surfer_file_response(
                abs_path,
                media_type or "application/octet-stream",
                prevent_stale_cache=path in _SURFER_BOOTSTRAP_ASSETS,
            )

        return app

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self, timeout=10) -> Tuple[bool, str]:
        """Use the common readiness lifecycle while retaining current command routes."""
        if self._xpra is not None and self._xpra._closed:
            self._xpra = self._new_xpra_manager() if self.agent is not None else None
        atexit.unregister(self.close_sessions)
        atexit.register(self.close_sessions)
        return start_http_listeners(self, timeout=timeout, name="command", lifespan="off")

    def stop(self, timeout=5) -> Tuple[bool, str]:
        """Restore captures only after all native request handlers have stopped."""
        ok, message = stop_http_listeners(self, timeout=timeout)
        if not ok:
            return ok, message
        self.close_sessions()
        atexit.unregister(self.close_sessions)
        if self._owns_output:
            self._console_capture.close()

        return True, "CMD API server stopped"

    @property
    def is_running(self) -> bool:
        """Keep startup and draining threads visible to the service owner."""
        return any(thread is not None and thread.is_alive()
                   for thread in (self._tcp_thread, self._sock_thread))

    @property
    def is_ready(self) -> bool:
        """Report readiness for every enabled listener, independently of route migration."""
        return self._running and not self._stop_requested and all(
            server is not None and server.started and thread is not None and thread.is_alive()
            for enabled, server, thread in ((self.tcp, self._tcp_server, self._tcp_thread),
                                            (bool(self.sock), self._sock_server, self._sock_thread)) if enabled)

    def url(self) -> str:
        """Return a human-readable address string for all active listeners."""
        parts: List[str] = []
        if self.tcp:
            parts.append(f"http://{self.host}:{self.port}")
        if self.sock:
            parts.append(f"unix://{self.sock}")
        return " | ".join(parts) if parts else "(none)"
