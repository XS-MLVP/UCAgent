"""Authenticated operator API for a management console and read-only saved tasks."""
from pathlib import Path

from fastapi import HTTPException, Request
from pydantic import BaseModel

from ucagent.core.workspace.files import WorkspaceAccessError
from ucagent.runtime.control.commands import CommandSession
from ucagent.runtime.control.controller import ControlError
from .file_routes import register_file_routes
from .stage_routes import register_stage_routes


class OperatorCommand(BaseModel):
    cmd: str


def register_management_routes(app, server, strip_ansi):
    control = server.controller
    access = control.workspace_access

    @app.exception_handler(WorkspaceAccessError)
    async def access_error(request, error):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": str(error)}, status_code=404 if error.code == "not_found" else 400)

    def selected(request):
        target = access.select(request.query_params.get("sub_workspace"))
        if not target.is_sub and request.url.path != "/api/sub_workspaces":
            raise HTTPException(400, "Select a saved task with sub_workspace")
        return target

    register_file_routes(app, access, control.workspace_queries, selected, dut_name="", readonly=True)
    register_stage_routes(app, control, server.views, selected, strip_ansi, None, readonly=True)

    @app.get("/api/runtime/status")
    def status():
        return {"status": "ok", "data": control.snapshot()}

    @app.get("/api/server_info")
    def info():
        return {"status": "ok", "data": control.services.server_info()}

    @app.get("/api/cmds")
    @app.get("/api/help")
    def commands(cmd: str = ""):
        return {"status": "ok", "data": control.registry.describe(cmd or None)}

    @app.post("/api/cmd")
    def execute(request: Request, body: OperatorCommand):
        target = access.select(request.query_params.get("sub_workspace"))
        line = body.cmd.strip()
        if not line:
            raise HTTPException(400, "Command cannot be empty")
        try:
            spec = control.registry.resolve(line.split(maxsplit=1)[0])
            if target.is_sub and spec.name not in {"pwd", "ls", "help"}:
                raise HTTPException(403, "Saved tasks are read-only")
            if spec.name == "cmd_api_stop":
                raise HTTPException(400, "Stop this listener from the local console")
            result = control.registry.execute(line, CommandSession(Path(target.root), repeat=False))
        except ControlError as error:
            raise HTTPException(400, error.as_dict()) from error
        return {"status": "ok", "data": result.data}
