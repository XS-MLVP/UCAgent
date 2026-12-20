"""Authenticated Web attachment and history for registered local projects."""
import asyncio
import json
import logging
import re
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse

from ucagent.interfaces.server.api_cmd.transport import authorize_websocket, relay_websocket
from ucagent.interfaces.server.api_master.common import _PROXY_METHODS
from ucagent.interfaces.server.history_viewer import HistoryViewers, accepted_files
from ucagent.runtime.project_runs import actor_transcript, archived_actor, project_id, registration, registry, run_directory, saved_snapshot
from ucagent.runtime.transcript import saved_events
from ucagent.util.project import project_path, read_project


def cmd_mount(prefix):
    """Map dashboard-owned URLs once for task, agent and project proxies."""
    return {mark + "/" + name: mark + prefix + "/" + name
            for mark in ('"', "'") for name in ("api/", "workspace", "view/", "complete", "static/", "wave", "surfer")}


def register_project_routes(app, server, auth, proxy, browser):
    """Keep local-only credentials on the server and enforce the project root on every request."""
    dependencies = [Depends(auth)]

    def allowed(root):
        """Use the same resolved roots as manual Open."""
        return any(root.is_relative_to(parent) for parent in server.project_roots())

    def workspace(key):
        """Reject moved projects and manually crafted IDs."""
        try:
            ws = server._get_workspace(key)
        except KeyError as error:
            raise HTTPException(404, "Unknown project") from error
        root = project_path(ws["workspace_dir"])
        if not ws.get("project_mode") or project_id(root) != key or not allowed(root) or not read_project(root):
            raise HTTPException(403, "Project outside the configured roots or no longer available")
        return root

    def archive_root(key):
        """Use the per-user archive identity independently of the live project."""
        if not re.fullmatch(r"project-[0-9a-f]{16}", key):
            raise HTTPException(404, "Unknown project archive")
        ws = server._workspaces.get(key)
        if ws and ws.get("project_mode"):
            root = project_path(ws["workspace_dir"])
        else:
            owner = registry() / key / "owner.json"
            if not owner.is_file():
                raise HTTPException(404, "Unknown project archive")
            root = project_path(json.loads(owner.read_text(encoding="utf-8"))["workspace"])
        if project_id(root) != key or not allowed(root):
            raise HTTPException(403, "Project archive is outside the configured roots")
        return root

    def history(key, current=None):
        """List preserved runs, including those with no live project directory."""
        saved = (registry() / key).glob("*/display.json")
        return [p.parent.name for p in sorted(saved, key=lambda p: p.stat().st_mtime, reverse=True)
                if p.parent.name != current]

    def endpoint(key, client):
        """Pin the proxy to the run selected when the page opened."""
        owner = registration(workspace(key))
        if not owner or owner["client_id"] != client or "port" not in owner:
            raise HTTPException(409, "Project execution ended or changed. Reopen Projects.")
        return f"http://127.0.0.1:{owner['port']}/", owner["password"]

    @app.get("/api/projects", dependencies=dependencies)
    def projects():
        """Discover only registrations made by the current user inside allowed roots."""
        archived = {}
        for path in registry().glob("project-*/owner.json"):
            if path.parent.name in server._workspaces:
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                root = project_path(data["workspace"])
                if not allowed(root) or project_id(root) != path.parent.name:
                    continue
                if read_project(root):
                    server._open_project(str(root))
                else:
                    if data["role"] == "single" and data.get("task_id") == path.parent.name:
                        # Framework-only workspaces are not numbered projects, even when still live.
                        continue
                    runs = history(path.parent.name)
                    if runs:
                        saved_snapshot(root, runs[0])
                        archived[path.parent.name] = {"project_id": path.parent.name, "workspace": str(root),
                            "mode": "multi" if data["role"] == "global" else "single", "history": runs,
                            "archive_only": True}
            except (KeyError, ValueError, OSError) as error:
                logging.getLogger(__name__).warning("Cannot discover project %s: %s", path.parent.name, error)
        rows = server.views.projects(server._task_public)
        for row in rows:
            if row.get("prepared") is False:
                continue
            if row.get("error"):
                root = project_path(row["workspace"])
                if allowed(root) and project_id(root) == row["project_id"]:
                    row["history"] = history(row["project_id"])
                    row["archive_only"] = bool(row["history"])
                continue
            try:
                root = workspace(row["project_id"])
                owner = registration(root)
            except HTTPException as error:
                row["error"] = error.detail
                continue
            except (KeyError, ValueError, OSError) as error:
                row["error"] = str(error)
                continue
            if owner and "port" in owner:
                row["controller"] = owner["client_id"]
            row["history"] = history(row["project_id"], row.get("controller"))
        return {"projects": rows + list(archived.values())}

    prefix = "/project/{key}/{client}/cmd"

    @app.api_route(prefix + "/{path:path}", methods=_PROXY_METHODS, dependencies=dependencies, include_in_schema=False)
    async def dashboard(key: str, client: str, path: str, request: Request):
        """Forward the complete dashboard, including file uploads and viewer assets."""
        url, password = await asyncio.to_thread(endpoint, key, client)
        target = url + quote(path, safe="/")
        if request.url.query:
            target += "?" + request.url.query
        headers = server._build_proxy_headers(password, dict(request.headers))
        return await proxy(request, target, headers, cmd_mount(prefix.format(key=key, client=client)), "project")

    @app.websocket(prefix + "/{path:path}/sessions/{session_id}/client/")
    async def upgrade(websocket: WebSocket, key: str, client: str, path: str, session_id: str):
        """Relay browser upgrades only to Xpra sessions on the selected controller."""
        if not await authorize_websocket(websocket, server.password, browser):
            return
        try:
            url, password = await asyncio.to_thread(endpoint, key, client)
        except HTTPException:
            await websocket.close(code=4404)
            return
        if not ("/" + path).endswith("/api/xpra"):
            await websocket.close(code=4403)
            return
        target = url + quote(path, safe="/") + f"/sessions/{session_id}/client/"
        if websocket.url.query:
            target += "?" + websocket.url.query
        await relay_websocket(websocket, target, headers=server._build_ws_proxy_headers(password, dict(websocket.headers)))

    @app.get("/api/projects/{key}/history/{client}", dependencies=dependencies)
    def snapshot(key: str, client: str, agent: str = "", sub: str = ""):
        """Expose a frozen presentation without current workspace access."""
        try:
            root = archive_root(key)
            saved = saved_snapshot(root, client)
            return {"task": archived_actor(root, client, agent, sub) if agent else saved}
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/api/projects/{key}/history/{client}/events", dependencies=dependencies)
    def events(key: str, client: str, view: str, after: int | None = None, generation: str | None = None,
               tail: bool = False, limit: int = 200, agent: str = "", sub: str = ""):
        """Read retained channels without constructing a controller."""
        try:
            root = archive_root(key)
            row = snapshot(key, client, agent, sub)["task"]
            if agent:
                return actor_transcript(root, row, view, after=after, generation=generation, tail=tail, limit=limit)
            return saved_events(run_directory(root, client), view, after=after,
                                generation=generation, tail=tail, limit=limit, sub_id="")
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/projects/{key}/history/{client}/file", dependencies=dependencies)
    def artifact(key: str, client: str, path: str):
        """Download only an archived artifact recorded in this execution."""
        root = archive_root(key)
        row = snapshot(key, client)["task"]
        base = run_directory(root, client) / "artifacts"
        file = (base / path).resolve()
        if path not in row.get("saved_files", []) or not file.is_relative_to(base) or not file.is_file():
            raise HTTPException(404, "Saved artifact unavailable")
        return FileResponse(file, filename=file.name)

    server.history_viewers = HistoryViewers(server.password, server.cfg)
    app.mount("/history-viewer/{ticket}", server.history_viewers)

    @app.post("/api/history/viewer", dependencies=dependencies)
    def viewer(client: str, project: str = "", task: str = "", sub: str = "", agent: str = ""):
        """Start a viewer only after an explicit request for this exact archive."""
        if project and agent:
            from ucagent.runtime.workflow_evidence import WorkflowEvidence
            row = snapshot(project, client, agent, sub)["task"]
            evidence = WorkflowEvidence(archive_root(project) / ".ucagent/master_db")
            sources = accepted_files(evidence, agent, row["client_id"], row)
        elif project:
            files = snapshot(project, client)["task"].get("saved_files", [])
            sources = {name: artifact(project, client, name).path for name in files}
        else:
            from ucagent.runtime.task_contracts import TaskNotFound
            try:
                row = server.views.sub_detail(task, client, sub) if sub else server.store.resolve_execution(task, client)
            except TaskNotFound as error:
                raise HTTPException(404, "Unknown execution") from error
            sources = accepted_files(server.evidence, task, client, row)
        return server.history_viewers.open(sources)
