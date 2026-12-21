"""Master HTTP and WebSocket routes, authentication, and UI resources."""

from __future__ import annotations

from ucagent.runtime.task_queue import WAITING_TASK_STATUS
from ucagent.runtime.agent_view import label_sub_agents

import asyncio
import copy
import re
from contextlib import asynccontextmanager
import base64
import json
import mimetypes
import os
import pathlib
import shutil
import shlex
import tempfile
from typing import Any, Dict, Optional
from urllib.parse import quote, urlencode
from fastapi import WebSocketException
from ucagent.util.log import warning
from ucagent.util.workspace_archive import WorkspaceArchiveError

from ucagent.interfaces.server.api_master.common import (
    BaseModel,
    Body,
    Depends,
    FastAPI,
    HTMLResponse,
    HTTPBasic,
    HTTPBasicCredentials,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    _CONTAINER_LAUNCH_MODES,
    _Header,
    _PROXY_METHODS,
    _copy_jsonable,
    _fix_reported_tcp_url,
    _is_text_file,
    _master_log,
    _normalize_launch_mode_list,
    _now,
    _parse_module_names,
    _path_is_under,
    _plain_config_value,
    _rewrite_html,
    _strip_ansi,
    _sync_reported_service_tcp_url,
    _task_logs_for_display,
)


class RoutesMixin:
    """Master HTTP and WebSocket routes, authentication, and UI resources."""

    def _build_app(self):  # noqa: C901
        """Build the authenticated Master application and its HTTP and WebSocket routes."""
        import aiohttp
        import secrets as _secrets

        @asynccontextmanager
        async def lifespan(app):
            """Close this listener's proxy session on its own event loop after draining."""
            try:
                yield
            finally:
                session = self._proxy_sessions.pop(asyncio.get_running_loop(), None)
                if session is not None:
                    await session.close()

        app = FastAPI(
            lifespan=lifespan,
            title="UCAgent Master API",
            description="Aggregates heartbeats and manages launched UCAgent tasks.",
            version="2.0.0",
        )

        access_key = self.access_key
        password = self.password
        security = HTTPBasic(auto_error=False)
        proxy_timeout = aiohttp.ClientTimeout(total=120, connect=3, sock_connect=3, sock_read=120)
        from ucagent.interfaces.server.api_cmd.transport import XpraBrowserAccess
        xpra_browser_access = XpraBrowserAccess(password)

        async def _proxy_http_request(
            request: Request,
            target_url: str,
            headers: Dict[str, str],
            html_rewrites: Dict[str, str],
            failure_label: str,
            prefix: str,
        ) -> Response:
            body = await request.body()
            # Advertise aiohttp's own decoders rather than inheriting browser
            # codecs such as Brotli/Zstandard that may not be installed here.
            headers = {key: value for key, value in headers.items() if key.lower() != "accept-encoding"}
            if request.method == "HEAD":
                headers["Accept-Encoding"] = "identity"
            session = self._proxy_sessions.get(asyncio.get_running_loop())
            if session is None or session.closed:
                connector = aiohttp.TCPConnector(limit=256, limit_per_host=64, ttl_dns_cache=30, keepalive_timeout=30)
                session = aiohttp.ClientSession(connector=connector, timeout=proxy_timeout)
                self._proxy_sessions[asyncio.get_running_loop()] = session
            last_exc: Optional[BaseException] = None
            for attempt in range(3):
                try:
                    async with session.request(
                        request.method,
                        target_url,
                        data=body or None,
                        headers=headers,
                        allow_redirects=False,
                    ) as resp:
                        raw = await resp.read()
                        content_type = resp.headers.get("Content-Type", "")
                        if "text/html" in content_type and html_rewrites:
                            text = raw.decode("utf-8", errors="replace")
                            text = _rewrite_html(text, html_rewrites)
                            raw = text.encode("utf-8")
                        response_headers = {}
                        for key, value in resp.headers.items():
                            if key.lower() in {"content-length", "transfer-encoding", "content-encoding", "connection", "www-authenticate"}:
                                continue
                            if (key.lower() == "location" and 300 <= resp.status < 400
                                    and value.startswith("/") and not value.startswith("//")):
                                value = prefix + value
                            response_headers[key] = value
                        if request.method == "HEAD" and "Content-Length" in resp.headers:
                            response_headers["Content-Length"] = resp.headers["Content-Length"]
                        response = Response(content=raw, status_code=resp.status, headers=response_headers, media_type=None)
                        return xpra_browser_access.grant(request, response)
                except (aiohttp.ClientConnectorError, aiohttp.ServerDisconnectedError, aiohttp.ClientOSError, asyncio.TimeoutError) as exc:
                    last_exc = exc
                    if attempt >= 2:
                        break
                    await asyncio.sleep(0.15 * (attempt + 1))
            raise HTTPException(status_code=502, detail=f"Failed to proxy {failure_label}: {last_exc}") from last_exc

        async def _check_access_key(request: Request, x_access_key: str = _Header(default="")):
            """Accept operator credentials or an exact task/client-scoped reporting credential."""
            request.state.managed_client = None
            if access_key and _secrets.compare_digest(x_access_key, access_key):
                return
            if x_access_key:
                task = next((row for row in self._live_tasks() if row.get("child_access_key")
                             and _secrets.compare_digest(row["child_access_key"], x_access_key)), None)
                if task:
                    allowed = {"/api/register", "/api/records", "/api/workspace-sync/status",
                               "/api/workspace-sync/back", "/api/execution/reserve"}
                    if request.url.path not in allowed:
                        raise HTTPException(403, "Child credential cannot access this operation")
                    request.state.managed_client = task["client_id"]
                    if request.url.path in {"/api/register", "/api/records", "/api/execution/reserve"}:
                        payload = await request.json()
                        supplied = payload.get("id") if request.url.path == "/api/register" else payload.get("agent_id")
                        if supplied != task["client_id"]:
                            raise HTTPException(403, "Child credential identity mismatch")
                    return
            if access_key or x_access_key:
                raise HTTPException(status_code=403, detail="Invalid or missing access key.")

        async def _check_access_key_query(key: str = Query(default=""), x_access_key: str = _Header(default="")):
            if access_key and key != access_key and x_access_key != access_key:
                raise HTTPException(status_code=403, detail="Invalid or missing access key.")

        async def _check_workspace_archive_access(
            key: str = Query(default=""),
            x_access_key: str = _Header(default=""),
            credentials: Optional[HTTPBasicCredentials] = Depends(security),
        ):
            if access_key and (key == access_key or x_access_key == access_key):
                return
            if password and credentials is not None and _secrets.compare_digest(
                credentials.password.encode("utf-8"), password.encode("utf-8")
            ):
                return
            if access_key or password:
                raise HTTPException(status_code=403, detail="Invalid or missing workspace archive credentials.")

        async def _check_password(credentials: Optional[HTTPBasicCredentials] = Depends(security)):
            if not password:
                return
            if credentials is None or not _secrets.compare_digest(
                credentials.password.encode("utf-8"), password.encode("utf-8")
            ):
                raise HTTPException(
                    status_code=401,
                    detail="Authentication required.",
                    headers={"WWW-Authenticate": 'Basic realm="UCAgent Master"'},
                )

        async def _check_ws_password(websocket: WebSocket) -> None:
            """Authenticate the Master before looking up or connecting to a child."""
            if not password:
                return
            scheme, _, credentials = websocket.headers.get("authorization", "").partition(" ")
            try:
                decoded = base64.b64decode(credentials, validate=True).decode("utf-8")
            except (ValueError, UnicodeError):
                raise WebSocketException(code=1008, reason="Authentication required") from None
            _, separator, pwd = decoded.partition(":")
            if (scheme.lower() != "basic" or not separator or not _secrets.compare_digest(
                    pwd.encode("utf-8"), password.encode("utf-8"))):
                raise WebSocketException(code=1008, reason="Authentication required")

        def _fix_tcp_url(url: str, client_ip: str) -> str:
            return _fix_reported_tcp_url(url, client_ip)

        def _sync_service_tcp_url(service: Dict[str, Any], client_ip: str) -> Dict[str, Any]:
            return _sync_reported_service_tcp_url(service, client_ip)

        class StopTaskBody(BaseModel):
            force: bool = False

        @app.get("/", summary="Dashboard", response_class=HTMLResponse, dependencies=[Depends(_check_password)])
        def index():
            html_path = os.path.join(self._TEMPLATE_DIR, "master.html")
            try:
                with open(html_path, "r", encoding="utf-8") as fh:
                    return HTMLResponse(content=fh.read())
            except FileNotFoundError:
                return HTMLResponse("<h2>UCAgent Master API</h2><p><a href='/docs'>Swagger UI</a></p>")

        @app.get("/projects/", response_class=HTMLResponse, dependencies=[Depends(_check_password)])
        def projects_page():
            """Serve the shared single/multi project launcher."""
            with open(os.path.join(self._TEMPLATE_DIR, "projects.html"), encoding="utf-8") as stream:
                return HTMLResponse(stream.read())

        @app.get("/launch/", summary="Launch page", response_class=HTMLResponse, dependencies=[Depends(_check_password)])
        def launch_page():
            path = os.path.join(self._TEMPLATE_DIR, "launch.html")
            with open(path, "r", encoding="utf-8") as fh:
                return HTMLResponse(content=fh.read())

        @app.get("/task/", summary="Task page", response_class=HTMLResponse, dependencies=[Depends(_check_password)])
        def task_page():
            path = os.path.join(self._TEMPLATE_DIR, "task.html")
            with open(path, "r", encoding="utf-8") as fh:
                return HTMLResponse(content=fh.read())

        @app.get("/task/history/", response_class=HTMLResponse, dependencies=[Depends(_check_password)])
        def history_page():
            """Show an execution or Sub detail using durable presentation facts."""
            with open(os.path.join(self._TEMPLATE_DIR, "history.html"), encoding="utf-8") as stream:
                return HTMLResponse(stream.read())

        @app.get("/api/ui-meta", summary="UI metadata", dependencies=[Depends(_check_password)])
        def ui_meta():
            from ucagent.version import __version__

            uptime_s = 0.0
            if self.started_at:
                uptime_s = max(0.0, _now() - self.started_at)
            return {
                "status": "ok",
                "data": {
                    "product": "UCAgent",
                    "version": __version__,
                    "started_at": self.started_at,
                    "uptime_s": round(uptime_s, 1),
                },
            }

        @app.get("/api/capabilities", summary="Client-facing master capabilities", dependencies=[Depends(_check_access_key)])
        def capabilities(agent_id: str = Query(default="")):
            return {
                "status": "ok",
                "capabilities": {
                    "workspace_sync_back": self._workspace_sync_status(agent_id),
                },
            }

        @app.get("/api/workspace-sync/status", summary="Workspace sync-back status", dependencies=[Depends(_check_access_key)])
        def workspace_sync_status(request: Request, agent_id: str = Query(default="")):
            if request.state.managed_client and request.state.managed_client != agent_id:
                raise HTTPException(403, "Child credential identity mismatch")
            return {"status": "ok", "data": self._workspace_sync_status(agent_id)}

        @app.post("/api/records", summary="Report structured records", dependencies=[Depends(_check_access_key)])
        def report_records(body: Dict[str, Any] = Body(default_factory=dict)):
            raw_agent_id = body.get("agent_id")
            raw_record_type = body.get("record_type")
            raw_data_key = body.get("data_key", "")
            if not isinstance(raw_agent_id, str) or not raw_agent_id.strip():
                raise HTTPException(status_code=400, detail="'agent_id' must not be empty")
            if not isinstance(raw_record_type, str) or not raw_record_type.strip():
                raise HTTPException(status_code=400, detail="'record_type' must not be empty")
            if not isinstance(raw_data_key, str):
                raise HTTPException(status_code=400, detail="'data_key' must be a string")
            if "payload" not in body:
                raise HTTPException(status_code=400, detail="'payload' is required")
            schema_version = body.get("schema_version", 1)
            if isinstance(schema_version, bool) or not isinstance(schema_version, int):
                raise HTTPException(status_code=400, detail="'schema_version' must be an integer")
            if schema_version < 1:
                raise HTTPException(status_code=400, detail="'schema_version' must be at least 1")
            source = body.get("source", {})
            if source is None:
                source = {}
            if not isinstance(source, dict):
                raise HTTPException(status_code=400, detail="'source' must be an object")

            agent_id = raw_agent_id.strip()
            if raw_record_type.strip() == "workflow_result":
                try:
                    self._store_workflow_result(agent_id, body["payload"])
                except (ValueError, KeyError) as error:
                    raise HTTPException(409, str(error)) from error
            record_type = raw_record_type.strip()
            data_key = raw_data_key.strip()
            payload = body["payload"]
            launch_order = []
            if (
                record_type.lower() == "launch"
                and isinstance(payload, dict)
                and isinstance(payload.get("task_list"), list)
            ):
                task_list = payload["task_list"]
                item_count = len(task_list)
                for index, task in enumerate(task_list):
                    if isinstance(task, dict):
                        task_label = (
                            task.get("task_name")
                            or task.get("selected_module")
                            or task.get("dut_name")
                            or f"task-{index + 1}"
                        )
                    else:
                        task_label = task
                    launch_order.append(str(task_label))
            elif isinstance(payload, (list, dict)):
                item_count = len(payload)
            else:
                item_count = 0 if payload is None else 1
            stage_name = str(source.get("stage_name") or "").strip()
            launch_summary = (
                f" launch_order={json.dumps(launch_order, ensure_ascii=False)}"
                if launch_order
                else ""
            )
            _master_log(
                f"Record report received agent='{agent_id}' type='{record_type}' "
                f"data_key='{data_key or '-'}' stage='{stage_name or '-'}' items={item_count} "
                f"schema_version={schema_version}{launch_summary}"
            )
            return {
                "status": "ok",
                "message": "Record report accepted.",
                "accepted": {
                    "agent_id": agent_id,
                    "record_type": record_type,
                    "data_key": data_key,
                    "item_count": item_count,
                    "schema_version": schema_version,
                },
            }

        @app.post("/api/workspace-sync/back", summary="Sync a client workspace archive back to master", dependencies=[Depends(_check_access_key)])
        async def workspace_sync_back(request: Request):
            temp_dir = tempfile.mkdtemp(prefix="ucagent_workspace_sync_upload_")
            archive_path = os.path.join(temp_dir, "workspace.tar.gz")
            try:
                try:
                    form = await request.form()
                except Exception as exc:
                    raise HTTPException(status_code=400, detail=f"Failed to parse upload form: {exc}") from exc

                agent_id = str(
                    form.get("agent_id")
                    or request.query_params.get("agent_id")
                    or request.headers.get("X-UCAgent-Agent-Id", "")
                ).strip()
                upload_file = None
                for key in ("archive", "file", "workspace"):
                    candidate = form.get(key)
                    if hasattr(candidate, "read"):
                        upload_file = candidate
                        break
                if upload_file is None:
                    raise HTTPException(status_code=400, detail="Missing uploaded workspace archive")
                if not agent_id:
                    raise HTTPException(status_code=400, detail="'agent_id' is required")
                if request.state.managed_client and request.state.managed_client != agent_id:
                    raise HTTPException(403, "Child credential identity mismatch")

                size = 0
                with open(archive_path, "wb") as fh:
                    while True:
                        chunk = await upload_file.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        fh.write(chunk)
                if size <= 0:
                    raise HTTPException(status_code=400, detail="Uploaded workspace archive is empty")
                with self._launch_lock:
                    if request.state.managed_client and not any(
                            row.get("client_id") == agent_id for row in self._tasks.select(client=agent_id)):
                        raise HTTPException(409, "Stale workspace sync client")
                    sync_info = self._sync_workspace_archive_back(agent_id, archive_path, archive_size=size)
                return {"status": "ok", "sync": sync_info}
            except HTTPException:
                raise
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except (WorkspaceArchiveError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)

        @app.post("/api/register", summary="Register or heartbeat", dependencies=[Depends(_check_access_key)])
        def register(body: Dict[str, Any] = Body(default_factory=dict), request: Request = None):
            agent_id = str(body.get("id") or "").strip()
            if not agent_id:
                raise HTTPException(status_code=400, detail="'id' must not be empty")

            client_ip = request.client.host if request.client else ""
            is_force = bool(body.get("force"))
            is_client_exit = bool(body.get("client_exit") or body.get("exit"))
            if agent_id in self._removed:
                if is_force:
                    self._removed.pop(agent_id, None)
                else:
                    return {"status": "removed", "message": "This agent has been removed from the master."}

            display = body.get("display_snapshot")
            display_revision = None
            if display is not None:
                with self._launch_lock:
                    task = next(self._tasks.select(client=agent_id, limit=1), None)
                    if task is None:
                        raise HTTPException(409, "Display belongs to a stale execution")
                    if (not isinstance(display, dict) or type(display.get("revision")) is not int
                            or type(display.get("final")) is not bool or not isinstance(display.get("mission"), dict)):
                        raise HTTPException(400, "Invalid display snapshot")
                    try:
                        display_revision = self.store.save_display(task, display)
                    except ValueError as error:
                        raise HTTPException(409, str(error)) from error
                    self._save_db()
            sub_cursor = None
            updates = body.get("sub_updates")
            if updates is not None:
                with self._launch_lock:
                    task = next(self._tasks.select(client=agent_id, limit=1), None)
                    if task is None:
                        raise HTTPException(409, "Sub history belongs to a stale execution")
                    if (not isinstance(updates, dict) or type(updates.get("cursor")) is not int
                            or updates["cursor"] < 0 or not isinstance(updates.get("subs"), list)
                            or len(updates["subs"]) > 20):
                        raise HTTPException(400, "Invalid sub update page")
                    for row in updates["subs"]:
                        if not isinstance(row, dict) or not re.fullmatch(r"[A-Za-z0-9_.-]+", str(row.get("sub_id", ""))):
                            raise HTTPException(400, "Invalid sub identity")
                        origin = row.get("client_id")
                        if origin != agent_id and self.store.execution(task["task_id"], origin or "") is None:
                            raise HTTPException(409, "Sub history belongs to an unknown execution")
                    for row in updates["subs"]:
                        self.store.save_sub(task["task_id"], row["client_id"], row)
                    marker = self.store.metadata.setdefault("subs/" + agent_id, {"cursor": 0})
                    marker["cursor"] = max(marker["cursor"], updates["cursor"])
                    self._save_db()
                    sub_cursor = marker["cursor"]
            now = _now()
            with self._agents_lock:
                existing = self._agents.get(agent_id, {})
                is_new = not existing
                try:
                    reported_exited_at = float(body.get("exited_at")) if body.get("exited_at") not in (None, "") else now
                except (TypeError, ValueError):
                    reported_exited_at = now
                exit_reason = str(body.get("exit_reason") or ("quit" if is_client_exit else "")).strip()
                client_exit = True if is_client_exit else (False if is_force else bool(existing.get("client_exit")))
                exited_at = (
                    reported_exited_at
                    if is_client_exit
                    else (0 if not client_exit else existing.get("exited_at", 0))
                )
                exit_reason_value = (
                    exit_reason
                    if is_client_exit
                    else ("" if not client_exit else existing.get("exit_reason", ""))
                )
                tcp_url = _fix_tcp_url(str(body.get("cmd_api_tcp") or ""), client_ip)
                current_stage_index = int(body["current_stage_index"]) if body.get("current_stage_index") is not None else -1
                total_stage_count = int(body.get("total_stage_count", 0) or 0)
                raw_meta = body.get("meta")
                meta = _copy_jsonable(raw_meta) if isinstance(raw_meta, dict) else _copy_jsonable(existing.get("meta", {}))

                # Normalize web_console field
                raw_web_console = body.get("web_console")
                web_console = {}
                if isinstance(raw_web_console, str) and raw_web_console.strip():
                    # If web_console is a string (address), convert to object
                    fixed_web_console_url = _fix_tcp_url(raw_web_console.strip(), client_ip)
                    web_console = {
                        "enabled": True,
                        "tcp_url": fixed_web_console_url,
                        "host": fixed_web_console_url.strip().split(":")[0] if ":" in fixed_web_console_url else fixed_web_console_url.strip(),
                        "port": int(fixed_web_console_url.strip().split(":")[1]) if ":" in fixed_web_console_url else 8000
                    }
                elif isinstance(raw_web_console, dict):
                    web_console = _sync_service_tcp_url(raw_web_console, client_ip)
                    # Ensure enabled field exists
                    if "enabled" not in web_console:
                        web_console["enabled"] = bool(web_console.get("tcp_url") or web_console.get("base_url_internal") or web_console.get("port"))
                    # Ensure at least one address field exists
                    if web_console.get("host") and web_console.get("port") and not web_console.get("tcp_url"):
                        web_console["tcp_url"] = f"{web_console['host']}:{web_console['port']}"
                else:
                    # Use existing if no new data
                    web_console = _copy_jsonable(existing.get("web_console", {}))

                # Normalize terminal_api field
                raw_terminal_api = body.get("terminal_api")
                terminal_api = {}
                if isinstance(raw_terminal_api, str) and raw_terminal_api.strip():
                    # If terminal_api is a string (address), convert to object
                    fixed_terminal_url = _fix_tcp_url(raw_terminal_api.strip(), client_ip)
                    terminal_api = {
                        "enabled": True,
                        "tcp_url": fixed_terminal_url,
                        "host": fixed_terminal_url.strip().split(":")[0] if ":" in fixed_terminal_url else fixed_terminal_url.strip(),
                        "port": int(fixed_terminal_url.strip().split(":")[1]) if ":" in fixed_terminal_url else 8818
                    }
                elif isinstance(raw_terminal_api, dict):
                    terminal_api = _sync_service_tcp_url(raw_terminal_api, client_ip)
                    # Ensure enabled field exists
                    if "enabled" not in terminal_api:
                        terminal_api["enabled"] = bool(terminal_api.get("tcp_url") or terminal_api.get("base_url_internal") or terminal_api.get("port"))
                    # Ensure at least one address field exists
                    if terminal_api.get("host") and terminal_api.get("port") and not terminal_api.get("tcp_url"):
                        terminal_api["tcp_url"] = f"{terminal_api['host']}:{terminal_api['port']}"
                else:
                    # Use existing if no new data
                    terminal_api = _copy_jsonable(existing.get("terminal_api", {}))

                self._agents[agent_id] = {
                    "id": agent_id,
                    "host": str(body.get("host") or "") or existing.get("host", ""),
                    "version": str(body.get("version") or "") or existing.get("version", ""),
                    "cmd_api_tcp": tcp_url or existing.get("cmd_api_tcp", ""),
                    "cmd_api_sock": str(body.get("cmd_api_sock") or "") or existing.get("cmd_api_sock", ""),
                    "cmd_api_password": str(body.get("cmd_api_password") or ""),
                    "web_console": web_console,
                    "terminal_api": terminal_api,
                    "task_list": body.get("task_list") if body.get("task_list") is not None else existing.get("task_list"),
                    "current_stage_index": current_stage_index if current_stage_index >= 0 else existing.get("current_stage_index", -1),
                    "total_stage_count": total_stage_count if total_stage_count > 0 else existing.get("total_stage_count", 0),
                    "is_mission_complete": bool(body.get("is_mission_complete")),
                    "current_stage_name": str(body.get("current_stage_name") or "") or existing.get("current_stage_name", ""),
                    "mcp_running": bool(body.get("mcp_running")),
                    "is_break": bool(body.get("is_break")),
                    "last_cmd": str(body.get("last_cmd") or "") or existing.get("last_cmd", ""),
                    "mission_info_ansi": str(body.get("mission_info_ansi") or "") or existing.get("mission_info_ansi", ""),
                    "run_time": str(body.get("run_time") or "") or existing.get("run_time", ""),
                    "meta": meta,
                    "extra": body.get("extra") or existing.get("extra", {}),
                    "last_launch_task_id": str(
                        body.get("launch_task_id")
                        or body.get("task_id")
                        or existing.get("last_launch_task_id")
                        or existing.get("launch_task_id")
                        or ""
                    ).strip(),
                    "client_exit": client_exit,
                    "exited_at": exited_at,
                    "exit_reason": exit_reason_value,
                    "first_seen": existing.get("first_seen", now),
                    "last_seen": now,
                }
            self._mark_dirty()
            if is_client_exit:
                _master_log(f"Agent '{agent_id}' exited ({exit_reason_value or 'exit'})")
                self._save_db()
            elif is_new or is_force:
                action = "rejoined" if is_force else "joined"
                _master_log(f"Agent '{agent_id}' {action} host={str(body.get('host') or '?')}")
            return {
                "status": "ok",
                "message": f"Agent '{agent_id}' registered.",
                "sub_cursor": sub_cursor,
                "display_revision": display_revision,
                "capabilities": {
                    "workspace_sync_back": self._workspace_sync_status(agent_id),
                },
            }

        @app.get("/api/agents", summary="List all agents", dependencies=[Depends(_check_password)])
        def list_agents(
            include_offline: bool = True,
            include_self: bool = True,
            strip_ansi: bool = True,
            page: int = 1,
            page_size: int = 20,
            sort_by: str = "last_seen",
            sort_desc: bool = True,
            q: str = "",
        ):
            page = max(1, page)
            page_size = max(1, min(page_size, 100))
            valid_sort = {"id", "host", "status", "last_seen", "first_seen", "current_stage_index"}
            if sort_by not in valid_sort:
                sort_by = "last_seen"
            self._save_db()
            waiting_task_count = self.store.count("tasks", status="waiting")
            selection = self.store.agent_page(page=page, page_size=page_size, sort_by=sort_by,
                descending=sort_desc, include_offline=include_offline, include_self=include_self,
                cutoff=_now() - self.offline_timeout, query=q)
            with self._agents_lock:
                data = []
                for key in selection["keys"]:
                    agent = self._agents[key]
                    if not include_self and str(agent.get("id") or "") == "self":
                        continue
                    st = self._agent_status(agent)
                    if not include_offline and st != "online":
                        continue
                    tl = agent.get("task_list") or {}
                    raw_mi = agent.get("mission_info_ansi", "")
                    launch_task = self._launched_task_for_agent_id(agent["id"])
                    launch_task_exists = bool(launch_task)
                    launch_task_id = launch_task.get("task_id", "") if launch_task else self._agent_cached_launch_task_id(agent)
                    launch_task_status = str(launch_task.get("process_status") or "") if launch_task else ""
                    launch_task_finished = self._task_is_finished(launch_task)
                    completed_sub_workspace = self._agent_completed_sub_workspace(agent, launch_task)
                    data.append({
                        "id": agent["id"],
                        "host": agent["host"],
                        "version": agent["version"],
                        "cmd_api_tcp": agent["cmd_api_tcp"],
                        "cmd_api_sock": agent["cmd_api_sock"],
                        "status": st,
                        "client_exit": bool(agent.get("client_exit")),
                        "exited_at": agent.get("exited_at", 0),
                        "exit_reason": agent.get("exit_reason", ""),
                        "last_seen": agent["last_seen"],
                        "first_seen": agent["first_seen"],
                        "mission": tl.get("mission_name", ""),
                        "task_index": tl.get("task_index", -1),
                        "current_stage_index": agent.get("current_stage_index", -1),
                        "total_stage_count": agent.get("total_stage_count", 0),
                        "is_mission_complete": agent.get("is_mission_complete", False),
                        "current_stage_name": agent.get("current_stage_name", ""),
                        "mcp_running": agent.get("mcp_running", False),
                        "is_break": agent.get("is_break", False),
                        "last_cmd": agent.get("last_cmd", ""),
                        "run_time": agent.get("run_time", ""),
                        "meta": _copy_jsonable(agent.get("meta", {})) if isinstance(agent.get("meta"), dict) else {},
                        "mission_info_ansi": _strip_ansi(raw_mi) if strip_ansi else raw_mi,
                        "task_list": agent.get("task_list"),
                        "launch": bool(launch_task_id),
                        "launch_task_exists": launch_task_exists,
                        "launch_task_id": launch_task_id,
                        "launch_task_status": launch_task_status,
                        "launch_task_finished": launch_task_finished,
                        "completed_sub_workspace": completed_sub_workspace,
                        "cmd_api_proxy": f"/task/{launch_task_id}/cmd/" if launch_task_exists else f"/agent/{agent['id']}/cmd/",
                    })
                total_count = selection["count"]
                online_count = selection["online_count"]
                offline_count = selection["offline_count"]
                total_pages = selection["total_pages"]
                page = selection["page"]
                page_data = data
            return {
                "status": "ok",
                "count": total_count,
                "online_count": online_count,
                "offline_count": offline_count,
                "waiting_task_count": waiting_task_count,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "sort_by": sort_by,
                "sort_desc": sort_desc,
                "agents": page_data,
            }

        @app.get("/api/agent/{agent_id}", summary="Agent detail", dependencies=[Depends(_check_password)])
        def get_agent(agent_id: str, strip_ansi: bool = True):
            with self._agents_lock:
                agent = self._agents.get(agent_id)
            if agent is None:
                raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")
            st = self._agent_status(agent)
            tl = agent.get("task_list") or {}
            raw_mi = agent.get("mission_info_ansi", "")
            launch_task = self._launched_task_for_agent_id(agent["id"])
            launch_task_exists = bool(launch_task)
            launch_task_id = launch_task.get("task_id", "") if launch_task else self._agent_cached_launch_task_id(agent)
            launch_task_status = str(launch_task.get("process_status") or "") if launch_task else ""
            launch_task_finished = self._task_is_finished(launch_task)
            completed_sub_workspace = self._agent_completed_sub_workspace(agent, launch_task)
            data = {
                "id": agent["id"],
                "host": agent["host"],
                "version": agent["version"],
                "cmd_api_tcp": agent["cmd_api_tcp"],
                "cmd_api_sock": agent["cmd_api_sock"],
                "status": st,
                "client_exit": bool(agent.get("client_exit")),
                "exited_at": agent.get("exited_at", 0),
                "exit_reason": agent.get("exit_reason", ""),
                "last_seen": agent["last_seen"],
                "first_seen": agent["first_seen"],
                "mission": tl.get("mission_name", ""),
                "task_index": tl.get("task_index", -1),
                "current_stage_index": agent.get("current_stage_index", -1),
                "total_stage_count": agent.get("total_stage_count", 0),
                "is_mission_complete": agent.get("is_mission_complete", False),
                "current_stage_name": agent.get("current_stage_name", ""),
                "mcp_running": agent.get("mcp_running", False),
                "is_break": agent.get("is_break", False),
                "last_cmd": agent.get("last_cmd", ""),
                "run_time": agent.get("run_time", ""),
                "meta": _copy_jsonable(agent.get("meta", {})) if isinstance(agent.get("meta"), dict) else {},
                "mission_info_ansi": _strip_ansi(raw_mi) if strip_ansi else raw_mi,
                "task_list": agent.get("task_list"),
                "launch": bool(launch_task_id),
                "launch_task_exists": launch_task_exists,
                "launch_task_id": launch_task_id,
                "launch_task_status": launch_task_status,
                "launch_task_finished": launch_task_finished,
                "completed_sub_workspace": completed_sub_workspace,
                "cmd_api_proxy": f"/task/{launch_task_id}/cmd/" if launch_task_exists else f"/agent/{agent['id']}/cmd/",
            }
            return {"status": "ok", "agent_status": st, "data": data}

        @app.delete("/api/agent/{agent_id}", summary="Remove an agent", dependencies=[Depends(_check_password)])
        def delete_agent(agent_id: str, block_rejoin: bool = True):
            with self._agents_lock:
                if agent_id not in self._agents:
                    raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")
                del self._agents[agent_id]
            if block_rejoin:
                self._removed[agent_id] = {}
            else:
                self._removed.pop(agent_id, None)
            self._mark_dirty()
            action = "unregistered" if block_rejoin else "deleted"
            _master_log(f"Agent '{agent_id}' {action} by operator")
            return {"status": "ok", "message": f"Agent '{agent_id}' {action}.", "block_rejoin": block_rejoin}

        @app.get("/api/launch/file-roots", summary="List configured launch file roots", dependencies=[Depends(_check_password)])
        def launch_file_roots():
            return {"status": "ok", "roots": self._launch_roots}

        @app.get("/api/launch/config", summary="Get launch default configuration", dependencies=[Depends(_check_password)])
        def launch_config():
            """Expose launch defaults and current runtime and simulator availability."""
            default_args = _plain_config_value(self.cfg.get_value("launch.default_args", {}) or {})
            backend_cfg = _plain_config_value(self.cfg.get_value("agent.backend", {}) or {})
            backend_key_name = backend_cfg.get("key_name", "") if isinstance(backend_cfg, dict) else ""
            backend_options = []
            if isinstance(backend_cfg, dict):
                for key in backend_cfg.keys():
                    if key.startswith("_") or key == "key_name":
                        continue
                    if isinstance(backend_cfg.get(key), dict):
                        backend_options.append({"name": key, "value": key})
            launch_modes = self._launch_mode_options()
            enabled_launch_modes = self._enabled_launch_modes()
            default_launch_mode = enabled_launch_modes[0] if enabled_launch_modes else "process"
            if isinstance(default_args, dict):
                try:
                    enabled_launch_modes = _normalize_launch_mode_list(default_args.get("launch_mode", ["process"]))
                except ValueError:
                    enabled_launch_modes = ["process"]
                default_args["launch_mode"] = enabled_launch_modes
            first_available = next(
                (item["value"] for item in launch_modes if item["value"] in enabled_launch_modes and item["enabled"]),
                "",
            )
            if first_available:
                default_launch_mode = first_available
            elif not any(item["value"] == default_launch_mode and item["enabled"] for item in launch_modes):
                default_launch_mode = "process"
            simulators = self._picker_simulator_options()
            return {
                "status": "ok",
                "default_args": default_args,
                "backend_key_name": backend_key_name,
                "backend_options": backend_options,
                "simulators": simulators,
                "default_simulator": next((item["value"] for item in simulators if item["enabled"]), ""),
                "launch_modes": launch_modes,
                "default_launch_mode": default_launch_mode,
                "cluster": self._launch_cluster_config(),
            }

        @app.get("/api/launch/simulators", summary="Detect Picker simulators in the Master environment", dependencies=[Depends(_check_password)])
        def launch_simulators():
            """Refresh simulator executable availability without starting a compile."""
            simulators = self._picker_simulator_options()
            return {
                "status": "ok",
                "simulators": simulators,
                "default_simulator": next((item["value"] for item in simulators if item["enabled"]), ""),
            }

        @app.get("/api/launch/env-preview", summary="Preview inherited launch environment", dependencies=[Depends(_check_password)])
        def launch_env_preview():
            return {"status": "ok", "items": self._launch_env_preview()}

        @app.get("/api/launch/files", summary="Browse server files for launch", dependencies=[Depends(_check_password)])
        def launch_files(root_id: str, path: str = "", q: str = ""):
            try:
                root = self._get_launch_root(root_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            try:
                current = self._safe_under_root(root["path"], path)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            if not os.path.isdir(current):
                raise HTTPException(status_code=404, detail="Directory not found")

            query = q.strip().lower()
            dirs = []
            files = []
            for entry in sorted(os.listdir(current)):
                abs_path = os.path.join(current, entry)
                rel_path = os.path.relpath(abs_path, root["path"])
                rel_path = "" if rel_path == "." else rel_path
                if query and query not in entry.lower() and query not in rel_path.lower():
                    continue
                info = {
                    "name": entry,
                    "path": rel_path,
                    "size": os.path.getsize(abs_path) if os.path.isfile(abs_path) else 0,
                    "mtime": os.path.getmtime(abs_path),
                }
                if os.path.isdir(abs_path):
                    dirs.append(info)
                elif os.path.isfile(abs_path):
                    info["text"] = _is_text_file(abs_path)
                    files.append(info)
            parent_rel = os.path.relpath(os.path.dirname(current), root["path"])
            parent_rel = "" if parent_rel == "." else parent_rel
            breadcrumbs = []
            rel_current = os.path.relpath(current, root["path"])
            rel_current = "" if rel_current == "." else rel_current
            accum = []
            for part in [p for p in rel_current.split(os.sep) if p]:
                accum.append(part)
                breadcrumbs.append({"name": part, "path": os.path.join(*accum)})
            return {
                "status": "ok",
                "root": root,
                "path": rel_current,
                "parent_path": parent_rel if current != root["path"] else "",
                "breadcrumbs": breadcrumbs,
                "dirs": dirs,
                "files": files,
            }

        @app.get("/api/projects", dependencies=[Depends(_check_password)])
        def list_projects():
            """List registered project roots without reading their task artifacts."""
            from ucagent.util.project import read_project
            projects = []
            for ws in self._workspaces.values():
                if not ws.get("project_mode"):
                    continue
                row = {"project_id": ws["workspace_id"], "workspace": ws["workspace_dir"], "mode": ws["project_mode"]}
                try:
                    identity = read_project(ws["workspace_dir"])
                    if identity is None:
                        raise ValueError("Project identity is missing; restore the project directory before opening it")
                    row.update(identity)
                except (ValueError, OSError) as error:
                    row["error"] = str(error)
                row["task"] = (self._task_public(self._tasks[ws["task_id"]], include_logs=False)
                               if ws["task_id"] in self._tasks else None)
                projects.append(row)
            return {"projects": projects}

        @app.post("/api/projects", dependencies=[Depends(_check_password)])
        def open_project(body: Dict[str, Any] = Body(...)):
            """Create or open a project with the same layout used by the CLI."""
            try:
                project = self._open_project(body.get("workspace"), body.get("mode"), body.get("dut"))
                return {"project": project}
            except (ValueError, RuntimeError, OSError) as error:
                raise HTTPException(400, str(error)) from error

        @app.post("/api/projects/{project_id}/start", dependencies=[Depends(_check_password)])
        def start_project(project_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            """Start or resume a project without allocating a nested task workspace."""
            try:
                task = self._start_project(project_id, body)
                return {"task": self._task_public(task, include_logs=False)}
            except KeyError as error:
                raise HTTPException(404, str(error)) from error
            except (ValueError, RuntimeError, OSError) as error:
                raise HTTPException(400, str(error)) from error

        @app.post("/api/workspace", summary="Create launch workspace", dependencies=[Depends(_check_password)])
        def create_workspace():
            ws = self._create_workspace()
            return {"status": "ok", "workspace": self._workspace_public(ws)}

        @app.post("/api/workspace/{workspace_id}/heartbeat", summary="Refresh launch workspace page heartbeat", dependencies=[Depends(_check_password)])
        def workspace_heartbeat(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            try:
                status = str((body or {}).get("status") or "").strip()
                ws = self._touch_workspace_launch_session(workspace_id, status=status)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if ws.get("launch_status") == "released":
                self._cleanup_stale_workspaces()
            return {"status": "ok", "workspace": self._workspace_public(ws)}

        @app.get("/api/workspace/{workspace_id}.tar.gz", summary="Download compiled DUT workspace archive", dependencies=[Depends(_check_workspace_archive_access)])
        def workspace_download_compiled_archive(workspace_id: str):
            return _workspace_download_compiled(workspace_id)

        @app.get("/api/workspace/{workspace_id}", summary="Workspace detail", dependencies=[Depends(_check_password)])
        def get_workspace(workspace_id: str):
            try:
                ws = self._get_workspace(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {"status": "ok", "workspace": self._workspace_public(ws)}

        @app.get("/api/workspace/{workspace_id}/files", summary="List workspace files", dependencies=[Depends(_check_password)])
        def workspace_files(workspace_id: str):
            try:
                entries = self._list_workspace_tree(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {"status": "ok", "files": entries}

        @app.post("/api/workspace/{workspace_id}/file/upload", summary="Upload a file into launch workspace", dependencies=[Depends(_check_password)])
        async def workspace_upload_file(workspace_id: str, request: Request):
            try:
                self._get_workspace(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            try:
                form = await request.form()
            except Exception as exc:
                warning(f"Launch upload parse failed for workspace '{workspace_id}': {exc}")
                raise HTTPException(status_code=400, detail=f"Failed to parse upload form: {exc}") from exc
            category = str(form.get("category") or "misc").strip() or "misc"
            upload_file = None
            for key in ("file", "upload", "files"):
                candidate = form.get(key)
                if hasattr(candidate, "read"):
                    upload_file = candidate
                    break
            if upload_file is None:
                form_keys = sorted(str(key) for key in form.keys())
                detail = "Missing uploaded file"
                if form_keys:
                    detail += f"; received form fields: {', '.join(form_keys)}"
                raise HTTPException(status_code=400, detail=detail)
            category = str(category or "misc").strip() or "misc"
            if not hasattr(upload_file, "read"):
                raise HTTPException(status_code=400, detail="Invalid uploaded file")
            data = await upload_file.read()
            item = self._store_file_bytes(
                workspace_id,
                category,
                upload_file.filename or "upload.bin",
                data,
                "upload",
                upload_file.filename or "",
            )
            ws = self._get_workspace(workspace_id)
            return {"status": "ok", "file": self._workspace_file_public(ws, item), "workspace": self._workspace_public(ws)}

        @app.post("/api/workspace/{workspace_id}/import-files", summary="Import files from server into launch workspace", dependencies=[Depends(_check_password)])
        def workspace_import_files(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            root_id = str(body.get("root_id") or "").strip()
            if not root_id and self._launch_roots:
                root_id = self._launch_roots[0]["id"]
            category = str(body.get("category") or "misc").strip() or "misc"
            raw_paths = body.get("paths") or []
            if isinstance(raw_paths, str):
                paths = [raw_paths]
            elif isinstance(raw_paths, list):
                paths = [str(item).strip() for item in raw_paths if str(item).strip()]
            else:
                raise HTTPException(status_code=400, detail="'paths' must be a list of relative file paths")
            if not paths:
                raise HTTPException(status_code=400, detail="No files were selected for import")
            try:
                self._get_workspace(workspace_id)
                root = self._get_launch_root(root_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            imported = []
            for rel_path in paths:
                try:
                    abs_path = self._safe_under_root(root["path"], rel_path)
                except ValueError as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc
                if not os.path.isfile(abs_path):
                    raise HTTPException(status_code=400, detail=f"'{rel_path}' is not a file")
                imported.append(self._store_existing_file(workspace_id, category, abs_path))
            ws = self._get_workspace(workspace_id)
            return {
                "status": "ok",
                "files": [self._workspace_file_public(ws, item) for item in imported],
                "workspace": self._workspace_public(ws),
            }

        @app.post("/api/workspace/{workspace_id}/apply-yaml", summary="Apply launch YAML spec to workspace", dependencies=[Depends(_check_password)])
        def workspace_apply_yaml(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            root_id = str(body.get("root_id") or "").strip()
            if not root_id and self._launch_roots:
                root_id = self._launch_roots[0]["id"]
            rel_path = str(body.get("path") or body.get("yaml_path") or "").strip()
            if not rel_path:
                raise HTTPException(status_code=400, detail="'path' is required")
            try:
                self._get_workspace(workspace_id)
                root = self._get_launch_root(root_id)
                yaml_path = self._safe_under_root(root["path"], rel_path)
                result = self._apply_launch_yaml_spec(workspace_id, yaml_path)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", **result}

        @app.patch("/api/workspace/{workspace_id}/file", summary="Update launch workspace file metadata", dependencies=[Depends(_check_password)])
        def workspace_update_file(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            try:
                item_id = str(body.get("item_id") or "").strip()
                category = str(body.get("category") or "").strip()
                if not item_id:
                    raise ValueError("'item_id' is required")
                if not category:
                    raise ValueError("'category' is required")
                ws = self._update_workspace_item_category(workspace_id, item_id, category)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", "workspace": ws}

        @app.delete("/api/workspace/{workspace_id}/file", summary="Delete file from launch workspace", dependencies=[Depends(_check_password)])
        def workspace_delete_file(workspace_id: str, path: str = Query(...)):
            try:
                ws = self._get_workspace(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            item_id = str(path or "").strip()
            item_by_id = self._find_workspace_item_by_id(ws, item_id)
            if item_by_id is not None:
                stored_path = item_by_id.get("stored_path", "")
                with self._workspaces_lock:
                    ws_locked = self._workspaces.get(workspace_id)
                    if ws_locked is not None:
                        ws_locked["files"] = [
                            item for item in ws_locked.get("files", [])
                            if item.get("item_id") != item_id
                        ]
                        self._clear_workspace_compile_locked(ws_locked)
                if stored_path and _path_is_under(ws["workspace_dir"], stored_path) and os.path.exists(stored_path):
                    if os.path.isdir(stored_path):
                        shutil.rmtree(stored_path)
                    else:
                        os.unlink(stored_path)
                self._mark_dirty()
                return {"status": "ok"}
            try:
                abs_path = self._safe_under_root(ws["workspace_dir"], path)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            if not os.path.exists(abs_path):
                raise HTTPException(status_code=404, detail="Path not found")
            if os.path.isdir(abs_path):
                shutil.rmtree(abs_path)
            else:
                os.unlink(abs_path)
            with self._workspaces_lock:
                ws = self._workspaces.get(workspace_id)
                if ws is not None:
                    ws["files"] = [item for item in ws.get("files", []) if os.path.abspath(item.get("stored_path", "")) != os.path.abspath(abs_path)]
                    self._clear_workspace_compile_locked(ws)
            self._mark_dirty()
            return {"status": "ok"}

        @app.get("/api/workspace/{workspace_id}/file/download", summary="Download workspace file", dependencies=[Depends(_check_password)])
        def workspace_download_file(workspace_id: str, path: str):
            from fastapi.responses import FileResponse

            try:
                ws = self._get_workspace(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            item = self._find_workspace_item_by_id(ws, str(path or "").strip())
            if item is not None:
                abs_path = item.get("stored_path", "")
            else:
                try:
                    abs_path = self._safe_under_root(ws["workspace_dir"], path)
                except ValueError as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc
            if not os.path.isfile(abs_path):
                raise HTTPException(status_code=404, detail="File not found")
            return FileResponse(abs_path, filename=os.path.basename(abs_path))

        def _workspace_download_compiled(workspace_id: str):
            from starlette.background import BackgroundTask
            from fastapi.responses import FileResponse

            try:
                ws = self._get_workspace_by_id_or_dirname(workspace_id)
                archive_path, filename, temp_dir = self._create_compiled_workspace_archive(ws, workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return FileResponse(
                archive_path,
                filename=filename,
                media_type="application/gzip",
                background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
            )

        @app.get("/api/workspace/{workspace_id}/download", summary="Download compiled DUT workspace", dependencies=[Depends(_check_password)])
        def workspace_download_compiled(workspace_id: str):
            return _workspace_download_compiled(workspace_id)

        @app.post("/api/workspace/{workspace_id}/verilog/modules", summary="Parse Verilog modules or the FIRRTL circuit from Main RTL", dependencies=[Depends(_check_password)])
        def workspace_parse_modules(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            try:
                ws = self._get_workspace(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            file_path = str(body.get("file_path") or "").strip()
            try:
                item = self._select_main_item(ws, file_path)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if item is None:
                raise HTTPException(status_code=400, detail="No Main RTL file found in workspace")
            try:
                with open(item["stored_path"], "r", encoding="utf-8", errors="replace") as fh:
                    modules = _parse_module_names(fh.read(), os.path.splitext(fh.name)[1])
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Failed to parse Main RTL: {exc}") from exc
            return {"status": "ok", "file": self._workspace_file_public(ws, item), "modules": modules}

        @app.post("/api/workspace/{workspace_id}/compile", summary="Compile DUT in launch workspace", dependencies=[Depends(_check_password)])
        @app.post("/api/workspace/{workspace_id}/picker", summary="Run picker export in launch workspace", dependencies=[Depends(_check_password)])
        def workspace_picker(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            """Compile a workspace using validated simulator settings and return its result."""
            try:
                selected_module = str(body.get("selected_module") or "").strip()
                if not selected_module:
                    raise ValueError("'selected_module' is required")
                result = self._compile_workspace_dut(
                    workspace_id=workspace_id,
                    effective_dut=str(body.get("dut_name") or "").strip() or selected_module,
                    selected_module=selected_module,
                    main_verilog_path=str(body.get("main_verilog_path") or ""),
                    picker_extra_args=body.get("picker_args", body.get("picker_extra_args", None)),
                    simulator=body.get("simulator"),
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            ws = self._get_workspace(workspace_id)
            return {
                "status": "ok" if result["picker"]["success"] else "failed",
                "workspace": self._workspace_public(ws),
                "compile": self._workspace_compile_public(ws),
                "result": result["picker"],
                "prepared": result["prepared"],
            }

        @app.post("/api/workspace/{workspace_id}/compile/stream", summary="Compile DUT with streaming logs", dependencies=[Depends(_check_password)])
        def workspace_compile_stream(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            """Compile a workspace with NDJSON progress and a final simulator-specific result."""
            from fastapi.responses import StreamingResponse

            selected_module = str(body.get("selected_module") or "").strip()
            if not selected_module:
                raise HTTPException(status_code=400, detail="'selected_module' is required")
            effective_dut = str(body.get("dut_name") or "").strip() or selected_module
            main_verilog_path = str(body.get("main_verilog_path") or "")
            try:
                simulator, picker_extra_args = self._validate_compile_options(
                    body.get("simulator"), body.get("picker_args", body.get("picker_extra_args", None)),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            def emit(event: Dict[str, Any]) -> bytes:
                return (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")

            def stream():
                """Emit preparation, process output, and the persisted compilation result as NDJSON."""
                try:
                    prepared = self._prepare_workspace_layout(
                        workspace_id,
                        effective_dut=effective_dut,
                        selected_module=selected_module,
                        main_verilog_path=main_verilog_path,
                        picker_extra_args=picker_extra_args,
                        simulator=simulator,
                    )
                    yield emit({
                        "type": "info",
                        "message": (
                            f"Prepared workspace layout: RTL={prepared['rtl_dir']} DOC={prepared['doc_dir']}\n"
                            f"Picker: {shlex.join(prepared['picker_command'])}"
                        ),
                    })
                    picker = yield from self._stream_picker_run(
                        workspace_dir=prepared["workspace_dir"],
                        picker_workspace=prepared["picker_workspace"],
                        dut_name=prepared["dut_name"],
                        selected_module=selected_module,
                        main_verilog_path=prepared["main_verilog_path"],
                        filelist_path=prepared["filelist_path"],
                        f_filelist_paths=prepared["f_filelist_paths"],
                        picker_extra_args=prepared["picker_extra_args"],
                        command=prepared["picker_command"],
                    )
                    if self._picker_create_conflict(prepared["picker_workspace"], prepared["dut_name"], picker["stdout"] + picker["stderr"]):
                        yield emit({
                            "type": "info",
                            "message": f"Detected existing package directory, cleaning {os.path.join(prepared['picker_workspace'], prepared['dut_name'])} and retrying...",
                        })
                        shutil.rmtree(os.path.join(prepared["picker_workspace"], prepared["dut_name"]), ignore_errors=True)
                        picker = yield from self._stream_picker_run(
                            workspace_dir=prepared["workspace_dir"],
                            picker_workspace=prepared["picker_workspace"],
                            dut_name=prepared["dut_name"],
                            selected_module=selected_module,
                            main_verilog_path=prepared["main_verilog_path"],
                            filelist_path=prepared["filelist_path"],
                            f_filelist_paths=prepared["f_filelist_paths"],
                            picker_extra_args=prepared["picker_extra_args"],
                            command=prepared["picker_command"],
                        )
                    readme_path = ""
                    if picker["success"]:
                        readme_path = self._copy_requirement_readme(self._get_workspace(workspace_id), prepared["dut_dir"])
                    compile_info = {
                        "status": "success" if picker["success"] else "failed",
                        "dut_name": prepared["dut_name"],
                        "selected_module": selected_module,
                        "main_verilog_path": prepared["source_main_verilog_path"],
                        "compiled_main_verilog_path": prepared["main_verilog_path"],
                        "picker_workspace": prepared["picker_workspace"],
                        "rtl_dir": prepared["rtl_dir"],
                        "doc_dir": prepared["doc_dir"],
                        "dut_dir": prepared["dut_dir"],
                        "filelist_path": prepared["filelist_path"],
                        "source_f_filelist_paths": prepared["source_f_filelist_paths"],
                        "f_filelist_paths": prepared["f_filelist_paths"],
                        "generated_filelist": prepared["generated_filelist"],
                        "config_path": prepared.get("config_path", ""),
                        "readme_path": readme_path,
                        "compiled_at": _now(),
                        "copied_files": prepared["copied_files"],
                        "simulator": prepared["simulator"],
                        "waveform_suffix": prepared["waveform_suffix"],
                        "picker_command": picker["command"],
                        "picker_extra_args": prepared["picker_extra_args"],
                        "picker_exit_code": picker["exit_code"],
                        "picker_stdout": picker["stdout"],
                        "picker_stderr": picker["stderr"],
                    }
                    with self._workspaces_lock:
                        ws = self._workspaces.get(workspace_id)
                        if ws is None:
                            raise KeyError(f"Workspace '{workspace_id}' not found")
                        ws["compile"] = compile_info
                    self._mark_dirty()
                    ws = self._get_workspace(workspace_id)
                    yield emit({
                        "type": "final",
                        "status": "ok" if picker["success"] else "failed",
                        "workspace": self._workspace_public(ws),
                        "compile": self._workspace_compile_public(ws),
                        "result": picker,
                        "prepared": prepared,
                    })
                except Exception as exc:
                    yield emit({"type": "final", "status": "failed", "error": str(exc)})

            return StreamingResponse(stream(), media_type="application/x-ndjson")

        @app.post("/api/workspace/{workspace_id}/compile/start", summary="Start background DUT compile", dependencies=[Depends(_check_password)])
        def workspace_compile_start(workspace_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            """Validate a simulator selection and start or reuse its background compilation."""
            try:
                self._get_workspace(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            selected_module = str(body.get("selected_module") or "").strip()
            if not selected_module:
                raise HTTPException(status_code=400, detail="'selected_module' is required")
            try:
                runtime = self._start_compile_job(
                    workspace_id,
                    str(body.get("dut_name") or "").strip() or selected_module,
                    selected_module,
                    str(body.get("main_verilog_path") or ""),
                    body.get("picker_args", body.get("picker_extra_args", None)),
                    body.get("simulator"),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", "runtime": runtime}

        @app.get("/api/workspace/{workspace_id}/compile/status", summary="Get background DUT compile status", dependencies=[Depends(_check_password)])
        def workspace_compile_status(workspace_id: str, cursor: int = 0):
            try:
                self._get_workspace(workspace_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {"status": "ok", "runtime": self._compile_runtime_public(workspace_id, cursor)}

        @app.get("/api/workspace/{workspace_id}/config-options", summary="Get available config options for workspace", dependencies=[Depends(_check_password)])
        def workspace_config_options(workspace_id: str):
            ws = self._get_workspace(workspace_id)
            compile_info = ws.get("compile") or {}
            doc_dir = compile_info.get("doc_dir") or ""
            default_args = self.cfg.get_value("launch.default_args", {}) or {}
            if hasattr(default_args, "as_dict"):
                default_args = default_args.as_dict()
            predefined_configs = default_args.get("configs", {}) if isinstance(default_args, dict) else {}
            options = []
            if isinstance(predefined_configs, dict):
                for name, value in predefined_configs.items():
                    name_str = str(name)
                    if name_str.startswith("_"):
                        continue
                    cfg_value = ""
                    defaults: Dict[str, Any] = {}
                    value = _plain_config_value(value)
                    if isinstance(value, dict):
                        defaults = dict(value)
                        cfg_value = defaults.pop("cfg", defaults.get("config", ""))
                        if cfg_value not in (None, ""):
                            defaults["config"] = cfg_value
                    else:
                        cfg_value = value
                        if cfg_value not in (None, ""):
                            defaults["config"] = cfg_value
                    applications = defaults.get("applications", [])
                    selected_application = next((value for value in applications if ":" in value), None)
                    options.append({
                        "name": name_str,
                        "value": str(selected_application or (applications[0] if applications else None) or cfg_value or name_str),
                        "source": "predefined",
                        "defaults": defaults,
                        "preset_name": name_str,
                    })
            if doc_dir and os.path.isdir(doc_dir):
                try:
                    for entry in sorted(os.listdir(doc_dir)):
                        if entry.lower().endswith((".yaml", ".yml")):
                            options.append({"name": entry, "value": entry, "source": "doc_dir"})
                except OSError:
                    pass
            return {"status": "ok", "options": options, "doc_dir": doc_dir}

        @app.post("/api/tasks", summary="Create and start a managed task", dependencies=[Depends(_check_password)])
        def create_task(body: Dict[str, Any] = Body(default_factory=dict)):
            try:
                task = self._run_task_launch(dict(body))
            except (KeyError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            self._save_db()
            return {"status": "ok" if task["process_status"] != "failed" else "failed", "task": self._task_public(task, include_logs=True)}

        @app.get("/api/relaunch/status", summary="Check relaunch availability", dependencies=[Depends(_check_password)])
        def relaunch_status(
            task_id: str = "",
            workspace_id: str = "",
            sub_worspace: str = "",
            sub_workspace: str = "",
        ):
            try:
                data = self._relaunch_status(
                    task_id=task_id,
                    workspace_id=workspace_id,
                    sub_workspace=sub_worspace or sub_workspace,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", "data": data}

        @app.delete("/api/relaunch/ucagent-info", summary="Switch saved relaunch UCAgent info by config", dependencies=[Depends(_check_password)])
        def clear_relaunch_ucagent_info(
            task_id: str = "",
            workspace_id: str = "",
            sub_worspace: str = "",
            sub_workspace: str = "",
            target_config: str = "",
        ):
            try:
                data = self._clear_relaunch_ucagent_info(
                    task_id=task_id,
                    workspace_id=workspace_id,
                    sub_workspace=sub_worspace or sub_workspace,
                    target_config=target_config,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", "data": data}

        @app.post("/api/relaunch", summary="Relaunch a completed managed task", dependencies=[Depends(_check_password)])
        def relaunch_task(body: Dict[str, Any] = Body(default_factory=dict)):
            """Relaunch a completed task with its recorded DUT package and simulator."""
            try:
                task = self._run_relaunch(body)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            self._save_db()
            return {"status": "ok" if task["process_status"] != "failed" else "failed", "task": self._task_public(task, include_logs=True)}

        @app.post("/api/execution/reserve", dependencies=[Depends(_check_access_key)])
        def reserve_execution(body: Dict[str, Any] = Body(default_factory=dict)):
            """Reserve resumed execution atomically across every Web/Multi control path."""
            with self._launch_lock:
                task = self._get_task(body["task_id"])
                if task["client_id"] != body.get("agent_id"):
                    raise HTTPException(409, "Stale execution client")
                if task.get("process_status") not in {"starting", "running"}:
                    raise HTTPException(409, "Task process is not running")
                if not task.get("execution_reserved") and not self._workflow_capacity(task["cli_args_structured"], exclude=task["task_id"]):
                    raise HTTPException(409, "No session execution/resource capacity is available")
                reservation = body.get("reservation")
                if not isinstance(reservation, str) or not reservation:
                    raise HTTPException(400, "A reservation token is required")
                task.update(execution_reserved=True, execution="running", subs_drained=False,
                            execution_reservation=reservation)
                self._save_db()
                return {"accepted": True, "task_id": task["task_id"], "client_id": task["client_id"]}

        @app.get("/api/management", dependencies=[Depends(_check_password)])
        def management_identity():
            """Identify a management root before another frontend attaches to it."""
            return {"workspace": os.path.realpath(self.workspace)}

        @app.get("/api/workspaces", dependencies=[Depends(_check_password)])
        def list_workspaces(source_workspace: str = "", workspace_id: str = "", after: str = "",
                            limit: int = Query(default=50, ge=1, le=100)):
            """Read one indexed workspace page, optionally discovering an explicit source."""
            with self._launch_lock:
                if source_workspace and not after:
                    self._register_relaunch_workspace_from_path(source_workspace)
                if workspace_id:
                    row = self._workspaces.get(workspace_id)
                    rows = [row] if row is not None else []
                    more = False
                else:
                    rows = list(self._workspaces.select(after=after, limit=limit + 1,
                        **({"source": str(pathlib.Path(source_workspace).resolve())} if source_workspace else {})))
                    more, rows = len(rows) > limit, rows[:limit]
                result = [{**self._workspace_public(row), "ucagent_info": self._load_relaunch_ucagent_info(row)}
                          for row in rows]
                if source_workspace:
                    self._save_db()
                return {"workspaces": result, "cursor": rows[-1]["workspace_id"] if rows else after, "has_more": more}

        @app.get("/api/task/{task_id}/history", dependencies=[Depends(_check_password)])
        def task_history(task_id: str, after: str = "", before: str = "", limit: int = Query(default=50, ge=1, le=100)):
            """Page through archived execution summaries without loading other runs."""
            from ucagent.runtime.agent_view import task_summary
            rows = self.store.executions(task_id, after=after, before=before, limit=limit)
            first = task_id + "/" + rows[0]["client_id"] if rows else before or after
            last = task_id + "/" + rows[-1]["client_id"] if rows else before or after
            return {"history": [task_summary(row) for row in rows], "cursor": last, "first": first,
                    "has_more": bool(self.store.executions(task_id, after=last, limit=1)),
                    "has_previous": bool(first and self.store.executions(task_id, before=first, limit=1))}

        @app.get("/api/task/{task_id}/execution/{client_id}", dependencies=[Depends(_check_password)])
        def execution_detail(task_id: str, client_id: str):
            """Read one exact archived execution for a historical detail page."""
            task = self.store.execution(task_id, client_id)
            current = self._tasks.get(task_id)
            if current and current.get("client_id") == client_id:
                task = current
            if task is None:
                raise HTTPException(404, "Execution not found")
            return {"task": self._task_public(task)}

        @app.get("/api/task/{task_id}/children", dependencies=[Depends(_check_password)])
        def task_children(task_id: str, after: str = "", before: str = "", limit: int = Query(default=50, ge=1, le=100)):
            """Read one lightweight child page without contacting or rendering the Super."""
            task = self._tasks.get(task_id)
            if task is None:
                raise HTTPException(404, "Task not found")
            display = self.store.display_children.get(task_id + "/" + task["client_id"], {})
            if after and before:
                raise HTTPException(400, "Use either after or before")
            try:
                page = self.store.sub_page(task_id, after=after, before=before, limit=limit, summary=True)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            keys = {(task["client_id"], child["sub_id"]) for child in display.get("children", [])}
            children = [{**row, "historical": row.get("historical", False)
                         or (row["client_id"], row["sub_id"]) not in keys} for row in page["subs"]]
            return {"children": children, "complete": self.store.presentation_complete(task),
                    **{key: value for key, value in page.items() if key != "subs"}}

        @app.get("/api/task/{task_id}/subs", dependencies=[Depends(_check_password)])
        def sub_history(task_id: str, client_id: str = "", after: str = "", before: str = "",
                           limit: int = Query(default=50, ge=1, le=100)):
            """List final sub summaries without embedding them in every task heartbeat."""
            if after and before:
                raise HTTPException(400, "Use either after or before")
            try:
                return self.store.sub_page(task_id, client_id=client_id, after=after, before=before, limit=limit, summary=True)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error

        @app.get("/api/task/{task_id}/sub/{client_id}/{sub_id}", dependencies=[Depends(_check_password)])
        def sub_detail(task_id: str, client_id: str, sub_id: str):
            """Read one final Sub by its full execution identity."""
            row = self.store.subs.get(task_id + "/" + client_id + "/" + sub_id)
            if row is None:
                raise HTTPException(404, "Sub history not found")
            from ucagent.runtime.agent_view import project_sub_status
            task = self._tasks.get(task_id, {})
            if task.get("client_id") != client_id:
                task = self.store.execution(task_id, client_id) or {}
            row = project_sub_status(row, task)
            label_sub_agents([row])
            return {"sub": {**row, "historical": True, "readonly": True, "connected": False}}

        @app.get("/api/task/{task_id}/events", dependencies=[Depends(_check_password)])
        def historical_events(task_id: str, client_id: str, after: int = 0, view: str = "combined",
                              recent: bool = False, limit: int = Query(default=200, ge=1, le=1000),
                              sub_id: Optional[str] = None,
                              sub_attempt: Optional[int] = Query(default=None, ge=0)):
            """Explain the live-only event contract without interpreting old output archives."""
            from ucagent.core.multi_agent.global_agent.session_contracts import ID_PATTERN
            if not re.fullmatch(ID_PATTERN, task_id) or not re.fullmatch(ID_PATTERN, client_id) or after < 0:
                raise HTTPException(400, "Invalid task/client/cursor")
            if view not in {"combined", "activity", "system", "raw"}:
                raise HTTPException(400, "Invalid event view")
            return {"available": False, "data": [], "cursor": after, "has_more": False,
                    "message": "Execution events are live-only. Open the task text logs if logging was enabled."}

        @app.get("/api/task/{task_id}/artifact", dependencies=[Depends(_check_password)])
        def accepted_artifact(task_id: str, client_id: str, path: str, max_bytes: int = 65536):
            """Read a bounded accepted version and recheck its immutable evidence."""
            if not 1 <= max_bytes <= 1048576:
                raise HTTPException(400, "max_bytes must be 1..1048576")
            try:
                target, receipt = self._accepted_artifact(task_id, client_id, path)
                with target.open("rb") as stream:
                    content = stream.read(max_bytes)
                self._accepted_artifact(task_id, client_id, path)
            except (OSError, ValueError) as error:
                raise HTTPException(400, str(error)) from error
            return {"task_id": task_id, "client_id": client_id, **receipt,
                    "content": content.decode("utf-8", errors="replace"), "truncated": len(content) < receipt["size"]}

        @app.get("/api/tasks", summary="Page through task summaries", dependencies=[Depends(_check_password)])
        def list_tasks(status: list[str] = Query(default=[]), dut: str = "", q: str = "", after: str = "", before: str = "",
                       limit: int = Query(default=50, ge=1, le=100), workflow: str = "",
                       source: str = "", business: str = "", owner: str = "", client: str = ""):
            """Select a bounded indexed page before constructing public display rows."""
            from ucagent.runtime.agent_view import task_summary
            status = list(dict.fromkeys(value for value in status if value))
            filters = {key: value for key, value in (("status", status), ("dut", dut), ("workflow", workflow),
                       ("source", source), ("business", business), ("owner", owner), ("client", client)) if value}
            # Search is an explicit historical query, never the background refresh path.
            self._save_db()
            watermark = self.store.watermark()
            if after and before:
                raise HTTPException(400, "Use either after or before")
            queued = status == ["waiting"] and not any((dut, q, workflow, source, business, owner, client))

            def matching_tasks(*, after="", before="", limit):
                """Apply the same ordering and search predicate to page rows and boundary probes."""
                if queued:
                    boundary = self._tasks.get(before or after) if before or after else None
                    position = (self.queue.order(boundary), boundary["task_id"]) if boundary else None
                    yield from self.store.waiting(limit=limit, after=position if not before else None,
                                                  before=position if before else None)
                    return
                count = 0
                for task in self._tasks.select(after=after, before=before, **filters):
                    if q and q.lower() not in " ".join(str(task.get(key, "")) for key in ("task_id", "dut_name", "workspace_dir")).lower():
                        continue
                    yield task
                    count += 1
                    if count == limit:
                        return

            selected = list(matching_tasks(after=after, before=before, limit=limit + 1))
            overflow = len(selected) > limit
            selected = selected[:limit]
            if before:
                selected.reverse()
            rows = []
            for task in selected:
                row = task_summary(task)
                if task.get("process_status") == "waiting":
                    row["queue_position"] = self.store.queue_position(task)
                rows.append(row)
            first = rows[0]["task_id"] if rows else before or after
            cursor = rows[-1]["task_id"] if rows else before or after
            previous = overflow if before else bool(first and next(matching_tasks(before=first, limit=1), None))
            more = bool(next(matching_tasks(after=cursor, limit=1), None)) if before else overflow
            return {"status": "ok", "tasks": rows, "count": len(rows), "cursor": cursor, "first": first,
                    "has_previous": previous, "has_more": more, "watermark": watermark,
                    "max_task_count": self._max_task_count(), "total_count": self.store.count("tasks"),
                    "waiting_count": self.store.count("tasks", status="waiting")}

        @app.get("/api/task-counts", dependencies=[Depends(_check_password)])
        def task_counts(roots: list[str] = Query(default=[]), workflows: list[str] = Query(default=[])):
            """Return scoped live counts independent of the selected task page."""
            return self.store.active_counts(roots, workflows)

        @app.get("/api/task-changes", dependencies=[Depends(_check_password)])
        def task_changes(after: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=100)):
            """Publish one ordered change page with bounded task summaries."""
            from ucagent.runtime.agent_view import task_summary
            with self._launch_lock:
                page = self.store.changes(after, limit=limit)
                for change in page["changes"]:
                    task = self._tasks.get(change["task_id"])
                    change["deleted"] = task is None
                    if task is not None:
                        change["task"] = task_summary(task)
                return page

        @app.post("/api/tasks/waiting/order", summary="Reorder the waiting launch queue", dependencies=[Depends(_check_password)])
        def reorder_waiting_tasks(body: Dict[str, Any] = Body(default_factory=dict)):
            task_ids = body.get("task_ids")
            if not isinstance(task_ids, list):
                raise HTTPException(
                    status_code=400,
                    detail="'task_ids' must be a list of every waiting task id in the desired start order",
                )
            try:
                if body.get("window"):
                    with self._launch_lock:
                        self._save_db()
                        order = self.store.reorder_window(task_ids)
                        self._save_db()
                else:
                    order = self._reorder_waiting_tasks(task_ids)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", "task_ids": order, "count": len(order)}

        _STATIC_DIR = pathlib.Path(__file__).resolve().parent.parent / "static"

        @app.get("/static/{path:path}", summary="Serve bundled static assets", include_in_schema=False, dependencies=[Depends(_check_password)])
        def serve_static(path: str):
            from fastapi.responses import FileResponse

            abs_path = (_STATIC_DIR / path).resolve()
            if not str(abs_path).startswith(str(_STATIC_DIR)):
                raise HTTPException(status_code=403, detail="Forbidden")
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail=f"Static asset '{path}' not found")
            media_type, _ = mimetypes.guess_type(str(abs_path))
            return FileResponse(path=str(abs_path), media_type=media_type or "application/octet-stream")

        from ucagent.interfaces.server.workspace_view import register_workspace_view_routes
        from ucagent.runtime.workspace.access import WorkspaceTarget

        def _view_workspace(request: Request):
            """Select the Master management workspace for direct views."""
            return WorkspaceTarget(self.workspace, "", False)

        register_workspace_view_routes(
            app, _view_workspace, dependencies=[Depends(_check_password)],
            private_directory=self._db_dir,
            # Keep active workspace documents isolated from the Master origin.
            raw_headers={"Content-Security-Policy": "sandbox allow-scripts", "X-Content-Type-Options": "nosniff"},
        )

        @app.get("/api/task/{task_id}", summary="Managed task detail", dependencies=[Depends(_check_password)])
        def get_task(task_id: str, include_logs: bool = True):
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            data = self._task_public(task, include_logs=include_logs)
            if str(data.get("process_status") or "") == WAITING_TASK_STATUS:
                data["queue_position"] = self.store.queue_position(task)
            return {"status": "ok", "task": data}

        @app.get("/api/task/{task_id}/command", summary="Managed task command", dependencies=[Depends(_check_password)])
        def get_task_command(task_id: str):
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            public = self._task_public(task)
            return {"status": "ok", "command": public["resolved_command"], "env": public["env"]}

        @app.get("/api/task/{task_id}/logs", summary="Managed task logs", dependencies=[Depends(_check_password)])
        def get_task_logs(task_id: str, client_id: Optional[str] = None, channel: Optional[str] = None,
                          sub_id: str = "", sub_attempt: int = Query(default=1, ge=1),
                          backup: int = Query(default=0, ge=0, le=5), download: bool = False):
            """Read or download a registered actor's text log, never an arbitrary caller path."""
            from ucagent.core.multi_agent.global_agent.session_contracts import ID_PATTERN
            from ucagent.util.log_files import read_text_log, sub_log_path
            if not re.fullmatch(ID_PATTERN, task_id) or (client_id and not re.fullmatch(ID_PATTERN, client_id)):
                raise HTTPException(400, "Invalid task/client identity")
            task = self._tasks.get(task_id)
            if client_id and (task is None or task["client_id"] != client_id):
                task = self.store.execution(task_id, client_id)
                if task is None:
                    raise HTTPException(404, "Execution not found")
            if task is None:
                raise HTTPException(404, "Task not found")
            if not client_id or client_id == self._tasks.get(task_id, {}).get("client_id"):
                self._drain_finished_task_runtime(task)
            if channel is None:
                logs = _task_logs_for_display(task)
                return {"status": "ok", **logs}
            if channel not in {"system", "messages", "preparation"}:
                raise HTTPException(400, "Log channel must be system, messages or preparation")
            files = task.get("output_logs", {})
            if channel == "preparation":
                if sub_id:
                    raise HTTPException(400, "Preparation belongs to the Super execution, not a Sub")
                if backup:
                    raise HTTPException(400, "Preparation logs have no rotation backups")
                if not task.get("preparation_log_path"):
                    return {"available": False, "reason": "missing",
                            "message": "This execution has no workspace preparation log."}
                files = {"preparation": task["preparation_log_path"]}
            if not files:
                return {"available": False, "reason": "disabled",
                        "message": "Logging was not enabled for this execution; no Agent system/message history is saved."}
            try:
                path = pathlib.Path(files[channel])
                if sub_id:
                    path = sub_log_path(path, sub_id, sub_attempt)
                result = read_text_log(path, backup=backup, download=download)
                if isinstance(result, pathlib.Path):
                    from fastapi.responses import FileResponse
                    return FileResponse(result, media_type="text/plain", filename=result.name)
                return result
            except (ValueError, OSError) as error:
                raise HTTPException(400 if isinstance(error, ValueError) else 500,
                                    f"Cannot read execution log: {error}") from error

        @app.post("/api/task/{task_id}/stop", summary="Stop managed task", dependencies=[Depends(_check_password)])
        def stop_task(task_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            with self._launch_lock:
                try:
                    task = self._get_task(task_id)
                except KeyError as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
                expected = body.get("expected_client_id")
                if expected is not None and task["client_id"] != expected:
                    raise HTTPException(409, "Stale client_id; inspect the current task before stopping")
                if task["process_status"] in {"stopped", "failed"}:
                    return {"status": "ok", "task": self._task_public(task), "message": "Task already stopped"}
                task["stop_requested"] = True
                if task["process_status"] == "preparing":
                    self._preparation_jobs[task_id].cancelled.set()
                    return {"status": "ok", "task": self._task_public(task), "message": "Preparation is draining"}
                if task["process_status"] == WAITING_TASK_STATUS:
                    # Nothing is executing yet; leaving the queue keeps the record
                    # and its workspace so the task can be relaunched later.
                    task["process_status"] = "stopped"
                    task["task_outcome"] = "cancelled"
                    task["finished_at"] = _now()
                    task["cmd_api"]["status"] = "stopped"
                    task["terminal_api"]["status"] = "stopped"
                    self._append_task_log(task["stderr_log_path"], "Task removed from the waiting queue before it started.")
                    self._mark_dirty()
                    return {"status": "ok", "task": self._task_public(task), "message": "Task removed from waiting queue"}
                force = bool((body or {}).get("force"))
                if task["process_status"] == "stopping" and not force:
                    return {"status": "ok", "task": self._task_public(task), "message": "Task is still draining"}
                task["process_status"] = "stopping"
                graceful = False
                if not force and task.get("agent_role") == "super" and task.get("cmd_api", {}).get("status") == "running":
                    import requests
                    try:
                        response = requests.post(self._cmd_proxy_url(task, "api/cmd"), json={"cmd": "shutdown"},
                            headers=self._build_proxy_headers(task["cmd_api"].get("password", ""), {}), timeout=5)
                        response.raise_for_status()
                        result = response.json()
                        graceful = (result.get("status") == "accepted"
                                    and result.get("data", {}).get("state") in {"queued", "running", "succeeded"})
                    except requests.RequestException as error:
                        self._append_task_log(task["stderr_log_path"], f"Graceful shutdown unavailable: {error}")
                if not graceful:
                    self._terminate_task(task, force=force)
                self._mark_dirty()
                return {"status": "ok", "task": self._task_public(task)}

        @app.delete("/api/task/{task_id}", summary="Delete managed task record", dependencies=[Depends(_check_password)])
        def delete_task(task_id: str):
            """Archive and remove a drained task while excluding concurrent queue dispatch."""
            with self._launch_lock:
                task_snapshot: Dict[str, Any] = {}
                with self._tasks_lock:
                    task = self._tasks.get(task_id)
                    if task is None:
                        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
                    if task.get("process_status") in {"preparing", "starting", "running", "stopping", "unknown"}:
                        raise HTTPException(status_code=400, detail="Running or unresolved task cannot be deleted")
                    task_snapshot = dict(task)
                    self.store.archive(task_snapshot)
                    del self._tasks[task_id]
                if task_snapshot.get("process_status") == WAITING_TASK_STATUS:
                    # Cancelling a waiting task also drops its workspace so the
                    # queued submission leaves nothing behind.
                    removed_dir = self._purge_waiting_task_workspace(task_snapshot)
                    self._close_task_runtime(task_id)
                    self._save_db()
                    return {"status": "ok", "removed_workspace_dir": removed_dir}
                self._remember_task_launch_agent(task_snapshot)
                self._close_task_runtime(task_id)
                self._save_db()
                return {"status": "ok"}

        @app.api_route("/task/{task_id}/cmd", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/task/{task_id}/cmd/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_cmd(task_id: str, request: Request, subpath: str = ""):
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if task["cmd_api"].get("status") not in {"running", "starting", "unavailable"}:
                raise HTTPException(status_code=503, detail="CMD API service is not available")

            target_url = self._cmd_proxy_url(task, quote(subpath, safe="/"))
            if request.url.query:
                target_url += "?" + request.url.query
            headers = self._build_proxy_headers(task["cmd_api"].get("password", ""), dict(request.headers))
            return await _proxy_http_request(
                request,
                target_url,
                headers,
                {
                    '"/api/': f'"/task/{task_id}/cmd/api/',
                    "'/api/": f"'/task/{task_id}/cmd/api/",
                    '"/workspace': f'"/task/{task_id}/cmd/workspace',
                    "'/workspace": f"'/task/{task_id}/cmd/workspace",
                    '"/view/': f'"/task/{task_id}/cmd/view/',
                    "'/view/": f"'/task/{task_id}/cmd/view/",
                    '"/complete': f'"/task/{task_id}/cmd/complete',
                    "'/complete": f"'/task/{task_id}/cmd/complete",
                    '"/static/': f'"/task/{task_id}/cmd/static/',
                    "'/static/": f"'/task/{task_id}/cmd/static/",
                    '"/wave': f'"/task/{task_id}/cmd/wave',
                    "'/wave": f"'/task/{task_id}/cmd/wave",
                    '"/surfer': f'"/task/{task_id}/cmd/surfer',
                    "'/surfer": f"'/task/{task_id}/cmd/surfer",
                },
                "CMD API",
                f"/task/{task_id}/cmd",
            )

        @app.api_route("/agent/{agent_id}/cmd", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/agent/{agent_id}/cmd/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_agent_cmd(agent_id: str, request: Request, subpath: str = ""):
            try:
                with self._agents_lock:
                    agent = self._agents.get(agent_id)
                    if not agent:
                        raise KeyError(f"Agent '{agent_id}' not found")
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            status = self._agent_status(agent)
            if status != "online":
                raise HTTPException(status_code=503, detail="Agent is offline")

            if not agent.get("cmd_api_tcp"):
                raise HTTPException(status_code=503, detail="CMD API service is not available for this agent")

            target_url = self._agent_cmd_proxy_url(agent, quote(subpath, safe="/"))
            if request.url.query:
                target_url += "?" + request.url.query

            # Agent CMD API may not have password, use empty string if none
            password = agent.get("cmd_api_password", "")
            headers = self._build_proxy_headers(password, dict(request.headers))
            return await _proxy_http_request(
                request,
                target_url,
                headers,
                {
                    '"/api/': f'"/agent/{agent_id}/cmd/api/',
                    "'/api/": f"'/agent/{agent_id}/cmd/api/",
                    '"/workspace': f'"/agent/{agent_id}/cmd/workspace',
                    "'/workspace": f"'/agent/{agent_id}/cmd/workspace",
                    '"/view/': f'"/agent/{agent_id}/cmd/view/',
                    "'/view/": f"'/agent/{agent_id}/cmd/view/",
                    '"/complete': f'"/agent/{agent_id}/cmd/complete',
                    "'/complete": f"'/agent/{agent_id}/cmd/complete",
                    '"/static/': f'"/agent/{agent_id}/cmd/static/',
                    "'/static/": f"'/agent/{agent_id}/cmd/static/",
                    '"/wave': f'"/agent/{agent_id}/cmd/wave',
                    "'/wave": f"'/agent/{agent_id}/cmd/wave",
                    '"/surfer': f'"/agent/{agent_id}/cmd/surfer',
                    "'/surfer": f"'/agent/{agent_id}/cmd/surfer",
                },
                "Agent CMD API",
                f"/agent/{agent_id}/cmd",
            )

        @app.api_route("/task/{task_id}/terminal", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/task/{task_id}/terminal/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_terminal(task_id: str, request: Request, subpath: str = ""):
            if subpath == "ws":
                raise HTTPException(status_code=400, detail="Use WebSocket endpoint")
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if task["terminal_api"].get("status") not in {"running", "starting", "unavailable"}:
                raise HTTPException(status_code=503, detail="Terminal API service is not available")

            target_url = self._terminal_proxy_url(task, subpath)
            if request.url.query:
                target_url += "?" + request.url.query
            headers = self._build_proxy_headers(task["terminal_api"].get("password", ""), dict(request.headers))
            body = await request.body()
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.request(request.method, target_url, data=body or None, headers=headers, allow_redirects=False) as resp:
                        raw = await resp.read()
                        content_type = resp.headers.get("Content-Type", "")
                        if "text/html" in content_type:
                            text = raw.decode("utf-8", errors="replace")
                            text = _rewrite_html(text, {
                                '"/ws': f'"/task/{task_id}/terminal/ws',
                                "'/ws": f"'/task/{task_id}/terminal/ws",
                                '"/api/': f'"/task/{task_id}/terminal/api/',
                                "'/api/": f"'/task/{task_id}/terminal/api/",
                                '"/static/': f'"/task/{task_id}/terminal/static/',
                                "'/static/": f"'/task/{task_id}/terminal/static/",
                            })
                            raw = text.encode("utf-8")
                        response_headers = {}
                        for key, value in resp.headers.items():
                            if key.lower() in {"content-length", "transfer-encoding", "content-encoding", "connection", "www-authenticate"}:
                                continue
                            response_headers[key] = value
                        return Response(content=raw, status_code=resp.status, headers=response_headers, media_type=None)
                except Exception as exc:
                    raise HTTPException(status_code=502, detail=f"Failed to proxy Terminal API: {exc}") from exc

        @app.api_route("/agent/{agent_id}/terminal", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/agent/{agent_id}/terminal/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_agent_terminal(agent_id: str, request: Request, subpath: str = ""):
            if subpath == "ws":
                raise HTTPException(status_code=400, detail="Use WebSocket endpoint")
            try:
                with self._agents_lock:
                    agent = self._agents.get(agent_id)
                    if not agent:
                        raise KeyError(f"Agent '{agent_id}' not found")
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            status = self._agent_status(agent)
            if status != "online":
                raise HTTPException(status_code=503, detail="Agent is offline")

            terminal_api = agent.get("terminal_api", {})
            if not terminal_api:
                raise HTTPException(status_code=503, detail="Terminal API service is not available for this agent")

            target_url = self._agent_terminal_proxy_url(agent, subpath)
            if request.url.query:
                target_url += "?" + request.url.query

            password = terminal_api.get("password", "")
            headers = self._build_proxy_headers(password, dict(request.headers))
            body = await request.body()
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.request(request.method, target_url, data=body or None, headers=headers, allow_redirects=False) as resp:
                        raw = await resp.read()
                        content_type = resp.headers.get("Content-Type", "")
                        if "text/html" in content_type:
                            text = raw.decode("utf-8", errors="replace")
                            text = _rewrite_html(text, {
                                '"/ws': f'"/agent/{agent_id}/terminal/ws',
                                "'/ws": f"'/agent/{agent_id}/terminal/ws",
                                '"/api/': f'"/agent/{agent_id}/terminal/api/',
                                "'/api/": f"'/agent/{agent_id}/terminal/api/",
                                '"/static/': f'"/agent/{agent_id}/terminal/static/',
                                "'/static/": f"'/agent/{agent_id}/terminal/static/",
                            })
                            raw = text.encode("utf-8")
                        response_headers = {}
                        for key, value in resp.headers.items():
                            if key.lower() in {"content-length", "transfer-encoding", "content-encoding", "connection", "www-authenticate"}:
                                continue
                            response_headers[key] = value
                        return Response(content=raw, status_code=resp.status, headers=response_headers, media_type=None)
                except Exception as exc:
                    raise HTTPException(status_code=502, detail=f"Failed to proxy Agent Terminal API: {exc}") from exc

        @app.api_route("/task/{task_id}/web-console", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/task/{task_id}/web-console/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_web_console(task_id: str, request: Request, subpath: str = ""):
            if subpath == "ws":
                raise HTTPException(status_code=400, detail="Use WebSocket endpoint")
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if not (task.get("web_console") or {}).get("enabled"):
                raise HTTPException(status_code=503, detail="Web console service is not enabled")

            target_url = self._web_console_proxy_url(task, subpath)
            if request.url.query:
                target_url += "?" + request.url.query
            headers = self._build_proxy_headers((task.get("web_console") or {}).get("password", ""), dict(request.headers))
            body = await request.body()
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.request(request.method, target_url, data=body or None, headers=headers, allow_redirects=False) as resp:
                        raw = await resp.read()
                        content_type = resp.headers.get("Content-Type", "")
                        if "text/html" in content_type:
                            text = raw.decode("utf-8", errors="replace")
                            text = _rewrite_html(text, {
                                '"/ws': f'"/task/{task_id}/web-console/ws',
                                "'/ws": f"'/task/{task_id}/web-console/ws",
                                '"/api/': f'"/task/{task_id}/web-console/api/',
                                "'/api/": f"'/task/{task_id}/web-console/api/",
                                '"/static/': f'"/task/{task_id}/web-console/static/',
                                "'/static/": f"'/task/{task_id}/web-console/static/",
                            })
                            raw = text.encode("utf-8")
                        response_headers = {}
                        for key, value in resp.headers.items():
                            if key.lower() in {"content-length", "transfer-encoding", "content-encoding", "connection", "www-authenticate"}:
                                continue
                            response_headers[key] = value
                        return Response(content=raw, status_code=resp.status, headers=response_headers, media_type=None)
                except Exception as exc:
                    raise HTTPException(status_code=502, detail=f"Failed to proxy Web console: {exc}") from exc

        @app.api_route("/agent/{agent_id}/web-console", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/agent/{agent_id}/web-console/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_agent_web_console(agent_id: str, request: Request, subpath: str = ""):
            if subpath == "ws":
                raise HTTPException(status_code=400, detail="Use WebSocket endpoint")
            try:
                with self._agents_lock:
                    agent = self._agents.get(agent_id)
                    if not agent:
                        raise KeyError(f"Agent '{agent_id}' not found")
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            status = self._agent_status(agent)
            if status != "online":
                raise HTTPException(status_code=503, detail="Agent is offline")

            web_console = agent.get("web_console", {})
            if not web_console or not web_console.get("enabled", False):
                raise HTTPException(status_code=503, detail="Web console service is not available for this agent")

            target_url = self._agent_web_console_proxy_url(agent, subpath)
            if request.url.query:
                target_url += "?" + request.url.query

            password = web_console.get("password", "")
            headers = self._build_proxy_headers(password, dict(request.headers))
            body = await request.body()
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.request(request.method, target_url, data=body or None, headers=headers, allow_redirects=False) as resp:
                        raw = await resp.read()
                        content_type = resp.headers.get("Content-Type", "")
                        if "text/html" in content_type:
                            text = raw.decode("utf-8", errors="replace")
                            text = _rewrite_html(text, {
                                '"/ws': f'"/agent/{agent_id}/web-console/ws',
                                "'/ws": f"'/agent/{agent_id}/web-console/ws",
                                '"/api/': f'"/agent/{agent_id}/web-console/api/',
                                "'/api/": f"'/agent/{agent_id}/web-console/api/",
                                '"/static/': f'"/agent/{agent_id}/web-console/static/',
                                "'/static/": f"'/agent/{agent_id}/web-console/static/",
                            })
                            raw = text.encode("utf-8")
                        response_headers = {}
                        for key, value in resp.headers.items():
                            if key.lower() in {"content-length", "transfer-encoding", "content-encoding", "connection"}:
                                continue
                            response_headers[key] = value
                        return Response(content=raw, status_code=resp.status, headers=response_headers, media_type=None)
                except Exception as exc:
                    raise HTTPException(status_code=502, detail=f"Failed to proxy Agent Web console: {exc}") from exc

        @app.websocket("/task/{task_id}/terminal/ws", dependencies=[Depends(_check_ws_password)])
        async def proxy_terminal_ws(websocket: WebSocket, task_id: str):
            try:
                task = self._get_task(task_id)
            except KeyError:
                await websocket.close(code=4404)
                return
            if task["terminal_api"].get("status") not in {"running", "starting", "unavailable"}:
                await websocket.close(code=4503)
                return

            terminal_api = task.get("terminal_api") or {}
            try:
                target_url = self._terminal_proxy_url(task, "ws").replace("http://", "ws://")
            except Exception:
                await websocket.close(code=4503)
                return
            if websocket.url.query:
                target_url += "?" + urlencode(dict(websocket.query_params))
            upstream_headers = self._build_ws_proxy_headers(terminal_api.get("password", ""), dict(websocket.headers))
            # Set correct Origin header for upstream CORS validation
            from urllib.parse import urlparse
            parsed_url = urlparse(target_url)
            upstream_origin = f"{parsed_url.scheme.replace('ws', 'http')}://{parsed_url.netloc}"
            upstream_headers["Origin"] = upstream_origin
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.ws_connect(target_url, heartbeat=20, headers=upstream_headers, max_msg_size=100*1024*1024) as upstream:
                        # Pass negotiated subprotocol from upstream to client
                        await websocket.accept(subprotocol=upstream.protocol)

                        async def client_to_upstream():
                            try:
                                while True:
                                    msg = await websocket.receive()
                                    if msg["type"] == "websocket.disconnect":
                                        try:
                                            await upstream.close()
                                        except Exception:
                                            pass
                                        return
                                    if msg.get("text") is not None:
                                        await upstream.send_str(msg["text"])
                                    elif msg.get("bytes") is not None:
                                        await upstream.send_bytes(msg["bytes"])
                            except Exception:
                                try:
                                    await upstream.close()
                                except Exception:
                                    pass

                        async def upstream_to_client():
                            try:
                                async for msg in upstream:
                                    if msg.type == aiohttp.WSMsgType.TEXT:
                                        await websocket.send_text(msg.data)
                                    elif msg.type == aiohttp.WSMsgType.BINARY:
                                        await websocket.send_bytes(msg.data)
                                    elif msg.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                                        try:
                                            if websocket.client_state.name != "DISCONNECTED":
                                                await websocket.close(code=msg.data if msg.type == aiohttp.WSMsgType.CLOSE else 1011)
                                        except Exception:
                                            pass
                                        return
                            except Exception:
                                try:
                                    if websocket.client_state.name != "DISCONNECTED":
                                        await websocket.close()
                                except Exception:
                                    pass

                        task1 = asyncio.create_task(client_to_upstream())
                        task2 = asyncio.create_task(upstream_to_client())
                        try:
                            await asyncio.gather(task1, task2)
                        except (WebSocketDisconnect, RuntimeError, ConnectionError):
                            pass
                        finally:
                            task1.cancel()
                            task2.cancel()
                            for t in (task1, task2):
                                try:
                                    await t
                                except asyncio.CancelledError:
                                    pass
                            # Ensure all connections are properly closed
                            try:
                                await upstream.close()
                            except Exception:
                                pass
                            try:
                                if websocket.client_state.name != "DISCONNECTED":
                                    await websocket.close()
                            except Exception:
                                pass
                except WebSocketDisconnect:
                    return

        @app.websocket("/agent/{agent_id}/web-console/ws", dependencies=[Depends(_check_ws_password)])
        async def proxy_agent_web_console_ws(websocket: WebSocket, agent_id: str):
            try:
                with self._agents_lock:
                    agent = self._agents.get(agent_id)
                    if not agent:
                        raise KeyError(f"Agent '{agent_id}' not found")
            except KeyError:
                await websocket.close(code=4404)
                return

            status = self._agent_status(agent)
            if status != "online":
                await websocket.close(code=4503)
                return

            web_console = agent.get("web_console") or {}
            if not web_console.get("enabled"):
                await websocket.close(code=4503)
                return

            base_url = web_console.get("base_url_internal", "") or web_console.get("tcp_url", "")
            if not base_url:
                await websocket.close(code=4503)
                return

            if not base_url.startswith("http"):
                base_url = f"http://{base_url}"
            target_url = base_url.replace("http://", "ws://").rstrip("/") + "/ws"
            if websocket.url.query:
                target_url += "?" + urlencode(dict(websocket.query_params))

            upstream_headers = self._build_ws_proxy_headers(web_console.get("password", ""), dict(websocket.headers))
            # Set correct Origin header for upstream CORS validation
            from urllib.parse import urlparse
            parsed_url = urlparse(target_url)
            upstream_origin = f"{parsed_url.scheme.replace('ws', 'http')}://{parsed_url.netloc}"
            upstream_headers["Origin"] = upstream_origin

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.ws_connect(target_url, heartbeat=20, headers=upstream_headers, max_msg_size=100*1024*1024) as upstream:
                        # Pass negotiated subprotocol from upstream to client
                        await websocket.accept(subprotocol=upstream.protocol)

                        async def client_to_upstream():
                            try:
                                while True:
                                    msg = await websocket.receive()
                                    if msg["type"] == "websocket.disconnect":
                                        try:
                                            await upstream.close()
                                        except Exception:
                                            pass
                                        return
                                    if msg.get("text") is not None:
                                        await upstream.send_str(msg["text"])
                                    elif msg.get("bytes") is not None:
                                        await upstream.send_bytes(msg["bytes"])
                            except Exception:
                                try:
                                    await upstream.close()
                                except Exception:
                                    pass

                        async def upstream_to_client():
                            try:
                                async for msg in upstream:
                                    if msg.type == aiohttp.WSMsgType.TEXT:
                                        await websocket.send_text(msg.data)
                                    elif msg.type == aiohttp.WSMsgType.BINARY:
                                        await websocket.send_bytes(msg.data)
                                    elif msg.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                                        try:
                                            if websocket.client_state.name != "DISCONNECTED":
                                                await websocket.close(code=msg.data if msg.type == aiohttp.WSMsgType.CLOSE else 1011)
                                        except Exception:
                                            pass
                                        return
                            except Exception:
                                try:
                                    if websocket.client_state.name != "DISCONNECTED":
                                        await websocket.close()
                                except Exception:
                                    pass

                        task1 = asyncio.create_task(client_to_upstream())
                        task2 = asyncio.create_task(upstream_to_client())
                        try:
                            await asyncio.gather(task1, task2)
                        except (WebSocketDisconnect, RuntimeError, ConnectionError):
                            pass
                        finally:
                            task1.cancel()
                            task2.cancel()
                            for t in (task1, task2):
                                try:
                                    await t
                                except asyncio.CancelledError:
                                    pass
                            # Ensure all connections are properly closed
                            try:
                                await upstream.close()
                            except Exception:
                                pass
                            try:
                                if websocket.client_state.name != "DISCONNECTED":
                                    await websocket.close()
                            except Exception:
                                pass
                except WebSocketDisconnect:
                    return

        @app.websocket("/agent/{agent_id}/terminal/ws", dependencies=[Depends(_check_ws_password)])
        async def proxy_agent_terminal_ws(websocket: WebSocket, agent_id: str):
            try:
                with self._agents_lock:
                    agent = self._agents.get(agent_id)
                    if not agent:
                        raise KeyError(f"Agent '{agent_id}' not found")
            except KeyError:
                await websocket.close(code=4404)
                return

            status = self._agent_status(agent)
            if status != "online":
                await websocket.close(code=4503)
                return

            terminal_api = agent.get("terminal_api") or {}
            base_url = terminal_api.get("base_url_internal", "") or terminal_api.get("tcp_url", "")
            if not base_url:
                await websocket.close(code=4503)
                return

            if not base_url.startswith("http"):
                base_url = f"http://{base_url}"
            target_url = base_url.replace("http://", "ws://").rstrip("/") + "/ws"
            if websocket.url.query:
                target_url += "?" + urlencode(dict(websocket.query_params))

            upstream_headers = self._build_ws_proxy_headers(terminal_api.get("password", ""), dict(websocket.headers))
            # Set correct Origin header for upstream CORS validation
            from urllib.parse import urlparse
            parsed_url = urlparse(target_url)
            upstream_origin = f"{parsed_url.scheme.replace('ws', 'http')}://{parsed_url.netloc}"
            upstream_headers["Origin"] = upstream_origin
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.ws_connect(target_url, heartbeat=20, headers=upstream_headers, max_msg_size=100*1024*1024) as upstream:
                        # Pass negotiated subprotocol from upstream to client
                        await websocket.accept(subprotocol=upstream.protocol)

                        async def client_to_upstream():
                            try:
                                while True:
                                    msg = await websocket.receive()
                                    if msg["type"] == "websocket.disconnect":
                                        try:
                                            await upstream.close()
                                        except Exception:
                                            pass
                                        return
                                    if msg.get("text") is not None:
                                        await upstream.send_str(msg["text"])
                                    elif msg.get("bytes") is not None:
                                        await upstream.send_bytes(msg["bytes"])
                            except Exception:
                                try:
                                    await upstream.close()
                                except Exception:
                                    pass

                        async def upstream_to_client():
                            try:
                                async for msg in upstream:
                                    if msg.type == aiohttp.WSMsgType.TEXT:
                                        await websocket.send_text(msg.data)
                                    elif msg.type == aiohttp.WSMsgType.BINARY:
                                        await websocket.send_bytes(msg.data)
                                    elif msg.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                                        try:
                                            if websocket.client_state.name != "DISCONNECTED":
                                                await websocket.close(code=msg.data if msg.type == aiohttp.WSMsgType.CLOSE else 1011)
                                        except Exception:
                                            pass
                                        return
                            except Exception:
                                try:
                                    if websocket.client_state.name != "DISCONNECTED":
                                        await websocket.close()
                                except Exception:
                                    pass

                        task1 = asyncio.create_task(client_to_upstream())
                        task2 = asyncio.create_task(upstream_to_client())
                        try:
                            await asyncio.gather(task1, task2)
                        except (WebSocketDisconnect, RuntimeError, ConnectionError):
                            pass
                        finally:
                            task1.cancel()
                            task2.cancel()
                            for t in (task1, task2):
                                try:
                                    await t
                                except asyncio.CancelledError:
                                    pass
                            # Ensure all connections are properly closed
                            try:
                                await upstream.close()
                            except Exception:
                                pass
                            try:
                                if websocket.client_state.name != "DISCONNECTED":
                                    await websocket.close()
                            except Exception:
                                pass
                except WebSocketDisconnect:
                    return
                except Exception:
                    try:
                        if websocket.client_state.name != "DISCONNECTED":
                            await websocket.close(code=1011)
                    except Exception:
                        pass

        @app.websocket("/task/{task_id}/web-console/ws", dependencies=[Depends(_check_ws_password)])
        async def proxy_web_console_ws(websocket: WebSocket, task_id: str):
            try:
                task = self._get_task(task_id)
            except KeyError:
                await websocket.close(code=4404)
                return
            web_console = task.get("web_console") or {}
            if not web_console.get("enabled"):
                await websocket.close(code=4503)
                return

            try:
                target_url = self._web_console_proxy_url(task, "ws").replace("http://", "ws://")
            except Exception:
                await websocket.close(code=4503)
                return
            if websocket.url.query:
                target_url += "?" + urlencode(dict(websocket.query_params))
            upstream_headers = self._build_ws_proxy_headers(web_console.get("password", ""), dict(websocket.headers))
            # Set correct Origin header for upstream CORS validation
            from urllib.parse import urlparse
            parsed_url = urlparse(target_url)
            upstream_origin = f"{parsed_url.scheme.replace('ws', 'http')}://{parsed_url.netloc}"
            upstream_headers["Origin"] = upstream_origin

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.ws_connect(target_url, heartbeat=20, headers=upstream_headers, max_msg_size=100*1024*1024) as upstream:
                        # Pass negotiated subprotocol from upstream to client
                        await websocket.accept(subprotocol=upstream.protocol)

                        async def client_to_upstream():
                            try:
                                while True:
                                    msg = await websocket.receive()
                                    if msg["type"] == "websocket.disconnect":
                                        try:
                                            await upstream.close()
                                        except Exception:
                                            pass
                                        return
                                    if msg.get("text") is not None:
                                        await upstream.send_str(msg["text"])
                                    elif msg.get("bytes") is not None:
                                        await upstream.send_bytes(msg["bytes"])
                            except Exception:
                                try:
                                    await upstream.close()
                                except Exception:
                                    pass

                        async def upstream_to_client():
                            try:
                                async for msg in upstream:
                                    if msg.type == aiohttp.WSMsgType.TEXT:
                                        await websocket.send_text(msg.data)
                                    elif msg.type == aiohttp.WSMsgType.BINARY:
                                        await websocket.send_bytes(msg.data)
                                    elif msg.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                                        try:
                                            if websocket.client_state.name != "DISCONNECTED":
                                                await websocket.close(code=msg.data if msg.type == aiohttp.WSMsgType.CLOSE else 1011)
                                        except Exception:
                                            pass
                                        return
                            except Exception:
                                try:
                                    if websocket.client_state.name != "DISCONNECTED":
                                        await websocket.close()
                                except Exception:
                                    pass

                        task1 = asyncio.create_task(client_to_upstream())
                        task2 = asyncio.create_task(upstream_to_client())
                        try:
                            await asyncio.gather(task1, task2)
                        except (WebSocketDisconnect, RuntimeError, ConnectionError):
                            pass
                        finally:
                            task1.cancel()
                            task2.cancel()
                            for t in (task1, task2):
                                try:
                                    await t
                                except asyncio.CancelledError:
                                    pass
                            # Ensure all connections are properly closed
                            try:
                                await upstream.close()
                            except Exception:
                                pass
                            try:
                                if websocket.client_state.name != "DISCONNECTED":
                                    await websocket.close()
                            except Exception:
                                pass
                except WebSocketDisconnect:
                    return
                except Exception:
                    try:
                        if websocket.client_state.name != "DISCONNECTED":
                            await websocket.close(code=1011)
                    except Exception:
                        pass

        from ucagent.interfaces.server.api_cmd.master_proxy import register_master_xpra_routes
        register_master_xpra_routes(app, self, xpra_browser_access)
        return app
