"""HTTP adapters for live stage controls and saved workspace history queries."""

from fastapi import HTTPException, Query, Request
from ucagent.core.workspace.files import WorkspaceAccessError
from ucagent.runtime.workspace.access import load_info
from ucagent.runtime.workspace.git import workspace_git_status, workspace_git_file
from ucagent.util.log import L_GREEN, L_RED, L_YELLOW, RESET


def register_stage_routes(app, control, views, _request_workspace, _strip_ansi, actor_snapshot, *, readonly=False):
    """Bind explicit live and saved query owners to the existing HTTP contract."""

    @app.get("/api/status", summary="Agent status")
    def get_status(request: Request):
        """Query status from the selected workspace."""
        target = _request_workspace(request)
        if "actor" in request.query_params:
            return {"status": "ok", "data": actor_snapshot(request)["statistics"]}
        data = views.statistics(target)
        if target.is_sub:
            data = "\n".join(f"{key}: {value}" for key, value in data.items())
        return {"status": "ok", "data": data}

    @app.get("/api/tasks", summary="Task list")
    def get_tasks(request: Request):
        """Query tasks from the selected workspace."""
        return {"status": "ok", "data": views.stages(_request_workspace(request))}

    @app.get("/api/task/{index}", summary="Task detail")
    @app.get("/api/stage/{index}/task", summary="Get task detail from a stage")
    def get_stage_task(index: int, request: Request):
        """Query stage task from the selected workspace."""
        return {"status": "ok", "data": views.stage_detail(_request_workspace(request), index)}

    @app.get("/api/mission", summary="Mission overview")
    def get_mission(
        request: Request,
        strip_ansi: bool = Query(default=False, description="Strip ANSI escape codes from output"),
    ):
        """Query mission from the selected workspace."""
        target = _request_workspace(request)
        if "actor" in request.query_params:
            return {"status": "ok", "data": {**actor_snapshot(request)["mission"], "readonly": True}}
        mission_data = views.mission(target)
        if target.is_sub:
            for row in mission_data["stages"]:
                fail_count = row["fail_count"]
                time_cost = row["time_cost"]
                skipped = row["is_skipped"]
                suffix = "" if skipped else f" ({fail_count} fails{', ' + time_cost if time_cost else ''})"
                title = row["title"] + (" (skipped)" if skipped else "")
                color = L_YELLOW if skipped else L_RED if row["is_current"] else L_GREEN if row["is_completed"] else ""
                end = RESET if color else ""
                row["text"] = f"{color}{row['index']:2d}{end} {color}{title}{suffix}{end}"
        if strip_ansi:
            for stage in mission_data["stages"]:
                stage["text"] = _strip_ansi(stage.get("text", stage.get("title", "")))
        return {"status": "ok", "data": mission_data}

    @app.get("/api/stage/{index}/file", summary="Get file content from a stage")
    def get_stage_file(
        request: Request,
        index: int,
        file_path: str = Query(..., description="Path to the file in the stage")
    ):
        """Query stage file from the selected workspace."""
        data = views.stage_file(_request_workspace(request), index, file_path, current=False)
        return {"status": "ok", "data": data}

    def validate_file_query(request: Request):
        """Reject ambiguous file reads and writes before selecting the workspace."""
        allowed = {"file_path", "sub_workspace", "expected_client_id", "actor", "attempt"}
        for name in request.query_params:
            if name not in allowed or len(request.query_params.getlist(name)) != 1:
                raise HTTPException(400, f"Unknown or repeated stage file parameter: {name}")

    @app.get("/api/stage/{index}/file_current", summary="Get file content from a stage")
    def get_stage_file_current(
        request: Request,
        index: int,
        file_path: str = Query(..., description="Path to the file in the stage"),
    ):
        """Read the selected stage without creating a history checkpoint."""
        validate_file_query(request)
        data = views.stage_file(_request_workspace(request), index, file_path, current=True)
        return {"status": "ok", "data": data}

    @app.get("/api/workspace_git_status", summary="Workspace Git status")
    def get_workspace_git_status(request: Request):
        """Query workspace git status from the selected workspace."""
        try:
            workspace_root, _, _ = _request_workspace(request)
            return {"status": "ok", "data": workspace_git_status(workspace_root)}
        except (HTTPException, WorkspaceAccessError):
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    @app.get("/api/workspace_git_file", summary="Get workspace Git file content and diff")
    def get_workspace_git_file(
        request: Request,
        file_path: str = Query(..., description="Path to the workspace file")
    ):
        """Query workspace git file from the selected workspace."""
        try:
            workspace_root, _, _ = _request_workspace(request)
            return {
                "status": "ok",
                "data": workspace_git_file(workspace_root, file_path),
            }
        except (HTTPException, WorkspaceAccessError):
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))


    if readonly:
        return

    @app.post("/api/stage/{index}/file_current/sync", summary="Synchronize stage history and read the diff")
    def sync_stage_file(request: Request, index: int, file_path: str):
        """Synchronize only the operator-selected workspace on an explicit write."""
        validate_file_query(request)
        target = _request_workspace(request)
        if target.is_sub:
            data = control.workspace_queries.stage_file(
                target.root, load_info(target.root), index, file_path, current=True, sync_history=True)
        else:
            data = control.stage_cfile_content(file_path, index, sync_history=True)
        return {"status": "ok", "data": data}
