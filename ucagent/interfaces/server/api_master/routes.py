"""Master HTTP and WebSocket routes, authentication, and UI resources."""

from __future__ import annotations

from ucagent.core.locales import RESUME_FAILURE
from ucagent.core.configuration.resolver import web_options
from ucagent.runtime.task_queue import WAITING_TASK_STATUS
from ucagent.runtime.task_contracts import StaleExecution, TaskNotFound, TaskUnavailable, task_controls

import asyncio
import copy
import re
from contextlib import asynccontextmanager
import base64
import json
import mimetypes
import os
import time
import pathlib
import shutil
import shlex
import tempfile
from typing import Any, Dict, Literal, Optional
from urllib.parse import quote, urlencode
from fastapi import WebSocketException
from ucagent.util.log import warning
from ucagent.util.workspace_archive import WorkspaceArchiveError
from ucagent.util.workspace_identity import IDENTITY_VERSION, is_numbered_task_id

from ucagent.interfaces.server.api_master.common import (
    validate_task_arguments,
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
    _now,
    _path_is_under,
    _plain_config_value,
    _rewrite_html,
    _sync_reported_service_tcp_url,
    _task_logs_for_display,
)


class RoutesMixin:
    """Master HTTP and WebSocket routes, authentication, and UI resources."""

    def _stop_managed_task(self, task_id, *, expected_client_id=None, force=False):
        """Translate transport-independent shutdown decisions to the operator API."""
        try:
            task, message = self.management.stop_task(
                task_id, expected_client_id=expected_client_id, force=force,
                shutdown=self._request_child_shutdown, terminate=self._terminate_task)
        except KeyError as error:
            raise HTTPException(404, str(error)) from error
        except (StaleExecution, TaskUnavailable) as error:
            raise HTTPException(409, str(error)) from error
        result = {"status": "ok", "task": self._task_public(task)}
        if message:
            result["message"] = message
        return result

    def _request_child_shutdown(self, task):
        """Send a fenced control request without changing the task record."""
        if task.get("observed"):
            try:
                result = self._single_endpoint(task).request("POST", "/api/cmd",
                    params={"expected_client_id": task["client_id"]}, body={"cmd": "stop"})
            except ValueError as error:
                raise TaskUnavailable(str(error)) from error
            if result["data"]["state"] in {"failed", "cancelled"}:
                raise TaskUnavailable("Single rejected shutdown")
            return True
        import requests
        try:
            response = requests.post(self._cmd_proxy_url(task, "api/cmd"), json={"cmd": "stop"},
                params={"expected_client_id": task["client_id"]},
                headers=self._build_proxy_headers(task["cmd_api"].get("password", ""), {}), timeout=5)
            if response.status_code == 409:
                raise StaleExecution("Execution changed. Refresh the task before stopping.")
            response.raise_for_status()
            result = response.json()
            return (isinstance(result, dict) and result.get("status") == "accepted"
                    and isinstance(result.get("data"), dict)
                    and result["data"].get("state") in ("queued", "running", "succeeded"))
        except StaleExecution:
            raise
        except (requests.RequestException, ValueError) as error:
            self._append_task_log(task["stderr_log_path"], f"Graceful shutdown unavailable: {error}")
            return False

    def stop_verification_tasks(self, task_id=None):
        """Only stop executions selected from this Master's managed task records."""
        if task_id is not None and not is_numbered_task_id(task_id):
            raise ValueError("Expected a task ID such as task-2")
        with self._launch_lock:
            statuses = ("unknown", "pending", "waiting", "preparing", "starting", "running", "stopping")
            targets = [(row["task_id"], row["client_id"]) for row in self._tasks.select(status=statuses)
                       if row.get("agent_role") in {"single", "super"} and task_id in (None, row["task_id"])]
            if task_id and not targets:
                raise ValueError(f"No running verification task found for '{task_id}'")
        results = []
        for key, client in targets:
            try:
                result = self._stop_managed_task(key, expected_client_id=client)
                results.append({"task_id": key, "state": "stop_requested",
                                "message": result.get("message", "Shutdown requested")})
            except HTTPException as error:
                results.append({"task_id": key, "state": "failed", "message": str(error.detail)})
            except (ValueError, RuntimeError, OSError) as error:
                results.append({"task_id": key, "state": "failed", "message": str(error)})
        return {"requested": len(results), "tasks": results}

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
        from ucagent.interfaces.server.api_cmd.transport import (
            XpraBrowserAccess, validate_workspace_query,
        )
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
                    if request.method not in {"GET", "HEAD"} or attempt >= 2:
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
                    allowed = {"/api/workflow-notices", "/api/register", "/api/records", "/api/workspace-sync/status",
                               "/api/workspace-sync/back", "/api/execution/reserve", "/api/execution/claim"}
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

        launch_dependencies = [Depends(_check_password), Depends(validate_workspace_query)]

        @app.get("/launch/", summary="Launch page", response_class=HTMLResponse, dependencies=launch_dependencies)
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

        @app.post("/api/workflow-notices", dependencies=[Depends(_check_access_key)])
        def workflow_notices(body: Dict[str, Any], request: Request):
            """Only the current execution's private reporter can publish business events."""
            client_id = request.state.managed_client
            if not client_id or body.get("id") != client_id or set(body) != {"id", "items"}:
                raise HTTPException(403, "Workflow reporter identity mismatch")
            with self._launch_lock:
                task = next(self._tasks.select(client=client_id, limit=1), None)
                if not task or task.get("process_status") in {"failed", "stopped"}:
                    raise HTTPException(409, "Workflow execution ended or changed")
                try:
                    self.store.receive_notices(task, body["items"])
                except ValueError as error:
                    raise HTTPException(400, "Invalid workflow notice page") from error
                self.store.flush()
                return {"received": len(body["items"])}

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
            if tcp_url and not client_exit and request.state.managed_client == agent_id:
                # Record readiness at registration. A fast worker can exit between
                # two monitor ticks, and an old client cannot promote its replacement.
                with self._launch_lock:
                    task = next(self._tasks.select(client=agent_id, limit=1), None)
                    if task and task.get("agent_role") == "super" and not task.get("resume_ready"):
                        task["resume_ready"] = True
                        self._save_db()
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

        def registered_agent(agent, status, task):
            """Attach a command link to the structured registration view."""
            task_id = task["task_id"] if task else self._agent_cached_launch_task_id(agent)
            data = self.views.agent(agent, status, task, task_id, self._agent_completed_sub_workspace(agent, task))
            data["cmd_api_proxy"] = f"/task/{task_id}/cmd/" if task else f"/agent/{agent['id']}/cmd/"
            return data

        def task_actions(task, *, detail=False):
            """Expose execution-specific links and check recovery eligibility only for the selected task."""
            key, client = task["task_id"], task["client_id"]
            finished = self._task_is_finished(task)
            actions = task_controls(task) if detail else dict(task["actions"])
            if task.get("deleting"):
                return actions
            if not finished and task.get("cmd_api", {}).get("status") == "running":
                actions["connect"] = f"/task/{quote(key, safe='')}/execution/{quote(client, safe='')}/cmd/"
            if not finished:
                return actions
            actions["history"] = "/task/history/?" + urlencode({"task": key, "client": client})
            progress = self._task_completed_sub_workspace(task) if detail else task.get("completed_sub_workspace")
            controller = self._agents.get("self")
            if progress and controller and controller.get("cmd_api_tcp") and self._agent_status(controller) == "online":
                actions["progress"] = "/agent/self/cmd/?" + urlencode({
                    "sub_workspace": progress, "task_id": key, "progress_client_id": client})
            if detail:
                try:
                    status = self._relaunch_status(task_id=key, refresh=False)
                    if status["can_relaunch"]:
                        actions["resume"] = True
                    elif status["can_retry_preparation"]:
                        actions["retry_preparation"] = True
                    else:
                        actions["blockers"] = status["blockers"]
                    if actions.get("resume") or actions.get("retry_preparation"):
                        actions["launch"] = "/launch/?" + urlencode({
                            "action": "resume" if actions.get("resume") else "retry_preparation",
                            "task_id": key, "expected_client_id": client})
                except (KeyError, ValueError, OSError) as error:
                    actions["blockers"] = [str(error)]
            return actions

        @app.get("/api/dashboard", summary="List tasks and independent clients", dependencies=[Depends(_check_password)])
        def dashboard(
            scope: Literal["tasks", "clients"] = "tasks",
            page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
            sort_by: Literal["id", "host", "status", "last_seen", "first_seen", "current_stage_index"] = "last_seen",
            sort_desc: bool = True, include_self: bool = False, include_offline: bool = True,
            client_status: Literal["all", "online", "offline"] = "all", q: str = "",
        ):
            """Publish a single page without registering discovered tasks or modifying client records."""
            with self._launch_lock, self._agents_lock:
                self._save_db()
                result = self.views.dashboard(scope=scope, page=page, page_size=page_size, sort_by=sort_by, sort_desc=sort_desc,
                    include_self=include_self, include_offline=include_offline, client_status=client_status,
                    cutoff=_now() - self.offline_timeout, q=q.strip(), registered_agent=registered_agent)
                for row in result["rows"]:
                    task = row["task"]
                    if self._task_is_finished(task):
                        task["completed_sub_workspace"] = (row["agent"]["completed_sub_workspace"]
                                                           if row["agent"] else self._task_completed_sub_workspace(task))
                    if task:
                        task["actions"] = task_actions(task)
                return result

        @app.get("/api/agents", summary="List all agents", dependencies=[Depends(_check_password)])
        def list_agents(
            include_offline: bool = True,
            include_self: bool = True,
            page: int = 1,
            page_size: int = 20,
            sort_by: str = "last_seen",
            sort_desc: bool = True,
            q: str = "",
        ):
            """Page registrations under the existing publication and liveness rules."""
            self._save_db()
            selection = self.views.agents(page=page, page_size=page_size, sort_by=sort_by,
                sort_desc=sort_desc, include_offline=include_offline, include_self=include_self,
                cutoff=_now() - self.offline_timeout, q=q)
            with self._agents_lock:
                data = []
                for key in selection.pop("keys"):
                    agent = self._agents[key]
                    if not include_self and str(agent.get("id") or "") == "self":
                        continue
                    st = self._agent_status(agent)
                    if not include_offline and st != "online":
                        continue
                    data.append(registered_agent(agent, st, self._launched_task_for_agent_id(key)))
            return {"status": "ok", **selection, "agents": data}

        @app.get("/api/agent/{agent_id}", summary="Agent detail", dependencies=[Depends(_check_password)])
        def get_agent(agent_id: str):
            with self._agents_lock:
                agent = self._agents.get(agent_id)
            if agent is None:
                raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")
            st = self._agent_status(agent)
            data = registered_agent(agent, st, self._launched_task_for_agent_id(agent_id))
            return {"status": "ok", "agent_status": st, "data": data}

        @app.delete("/api/agent/{agent_id}", summary="Remove an agent", dependencies=[Depends(_check_password)])
        def delete_agent(agent_id: str, block_rejoin: bool = True):
            with self._launch_lock, self._agents_lock:
                self._save_db()
                if agent_id == "self" or self.store.agent_is_managed(agent_id):
                    raise HTTPException(409, "Only independent clients can be unregistered")
                if agent_id not in self._agents:
                    raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")
                del self._agents[agent_id]
                if block_rejoin:
                    self._removed[agent_id] = {}
                else:
                    self._removed.pop(agent_id, None)
                self._save_db()
            action = "unregistered" if block_rejoin else "removed"
            _master_log(f"Agent '{agent_id}' {action} by operator")
            return {"status": "ok", "message": f"Agent '{agent_id}' {action}.", "block_rejoin": block_rejoin}

        @app.get("/api/launch/file-roots", summary="List launch DUT source roots", dependencies=[Depends(_check_password)])
        def launch_file_roots():
            return {"status": "ok", "roots": self._launch_roots}

        @app.post("/api/launch/file-roots", summary="Add a DUT source root", dependencies=[Depends(_check_password)])
        def add_launch_file_root(body: Dict[str, Any] = Body(...)):
            try:
                root = self._add_launch_root(str(body.get("path", "")))
            except (OSError, ValueError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            return {"status": "ok", "root": root, "roots": self._launch_roots}

        def launch_catalog():
            """Use the same initial workflow on the form and in its default backend list."""
            from ucagent.core.plugins import PluginError, resolve_application_selection
            catalog, workflows, profiles = self._manual_launch_definitions()
            selectors = self.cfg.get_value("management.task_defaults.applications", self.cfg.get_value("applications", []))
            try:
                _, selected = resolve_application_selection(
                    selectors, list(catalog.plugins.values()), check_dependencies=False)
            except PluginError:
                warning("Cannot resolve management.task_defaults.applications. Check the configured Launch workflow.")
                selected = None
            default_workflow = f"{selected[0].plugin.name}:{selected[1].name}" if selected else ""
            available_workflows = {item["workflow"] for item in workflows if not item["unavailable"]}
            if default_workflow not in available_workflows:
                default_workflow = "toffee-ut:ut" if "toffee-ut:ut" in available_workflows else ""
            return catalog, workflows, profiles, default_workflow

        @app.get("/api/launch/workflows", summary="List launchable application workflows", dependencies=[Depends(_check_password)])
        def launch_workflows():
            _, workflows, profiles, default_workflow = launch_catalog()
            return {"status": "ok", "workflows": workflows, "profiles": sorted(profiles),
                    "default_workflow": default_workflow}

        @app.post("/api/launch/backends", summary="List child backends for the Launch form", dependencies=[Depends(_check_password)])
        def launch_backends(body: Dict[str, Any] = Body(...)):
            try:
                catalog, entry, target = self._manual_launch_target(body, require_source=False)
                names, _ = self._manual_child_settings(catalog, entry, target)
            except (KeyError, ValueError, OSError, RuntimeError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            return {"status": "ok", "backend_options": [{"name": name, "value": name} for name in names]}

        @app.post("/api/launch/preview", summary="Preview the task command", dependencies=[Depends(_check_password)])
        def launch_preview(body: Dict[str, Any] = Body(...)):
            try:
                return self._preview_manual_launch(body)
            except (KeyError, ValueError, OSError, RuntimeError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error

        @app.post("/api/launch/start", summary="Create a Single or Multi task", dependencies=[Depends(_check_password)])
        async def launch_start(request: Request):
            try:
                form = await request.form()
                fields = {str(key): str(value) for key, value in form.multi_items()
                          if not hasattr(value, "read")}
                task = await asyncio.to_thread(self._start_manual_launch, fields)
            except (KeyError, ValueError, OSError, RuntimeError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            self._save_db()
            status = "failed" if task.get("process_status") == "failed" else "ok"
            return {"status": status, "task": self._task_public(task, include_logs=True)}

        @app.get("/api/launch/config", summary="Get launch default configuration", dependencies=[Depends(_check_password)])
        def launch_config():
            """Expose launch defaults and configured executor availability."""
            from .manual_launch import FORM_OPTIONS
            default_args = web_options(self.cfg)
            try:
                catalog, _, _, workflow = launch_catalog()
                target = {"agent_role": "single", "config": self._manual_default_config()}
                names, _ = self._manual_child_settings(catalog, catalog.entries.get(workflow), target)
            except (KeyError, ValueError, OSError, RuntimeError):
                # Keep the form usable so the operator can select a different configuration.
                warning("Cannot list child backends from the default configuration. Check the Launch configuration.")
                names = []
            launch_modes = self._launch_mode_options()
            configured = [item["value"] for item in launch_modes if item["configured"]]
            default_args["launch_mode"] = configured
            default_launch_mode = self._default_launch_mode(launch_modes)
            return {
                "status": "ok",
                "management_root": os.path.realpath(self.workspace),
                "default_args": default_args,
                "task_options": sorted(FORM_OPTIONS),
                "backend_options": [{"name": name, "value": name} for name in names],
                "launch_modes": launch_modes,
                "default_launch_mode": default_launch_mode,
                "cluster": self._launch_cluster_config(),
            }

        @app.get("/api/launch/env-preview", summary="Preview inherited launch environment", dependencies=[Depends(_check_password)])
        def launch_env_preview():
            return {"status": "ok", "items": self._launch_env_preview()}

        @app.post("/api/launch/upload", summary="Upload DUT files for launch", dependencies=[Depends(_check_password)])
        async def launch_upload(request: Request):
            try:
                async with request.form() as form:
                    files = [value for _, value in form.multi_items() if hasattr(value, "filename") and value.filename]
                    uploaded = await asyncio.to_thread(self._manual_upload_files, files)
            except (KeyError, ValueError, OSError, RuntimeError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            return {"status": "ok", **uploaded}

        @app.post("/api/launch/apply-yaml", summary="Apply a launch YAML", dependencies=[Depends(_check_password)])
        def launch_apply_yaml(body: Dict[str, Any] = Body(...)):
            try:
                return {"status": "ok", **self._manual_apply_yaml(str(body.get("root_id", "")), str(body.get("path", "")))}
            except (KeyError, ValueError, OSError, RuntimeError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error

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

        from fastapi.responses import FileResponse
        from ucagent.interfaces.server.history_viewer import HistoryViewers, accepted_files
        from ucagent.runtime.executions import run_directory, saved_snapshot

        self.history_viewers = HistoryViewers(self.password, self.cfg)
        app.mount("/history-viewer/{ticket}", self.history_viewers)

        def archived_files(row):
            """Resolve only immutable copies authorized by the exact task execution."""
            task, client = row["task_id"], row["client_id"]
            if row.get("agent_role") != "single" or row.get("evidence_status") == "accepted":
                return accepted_files(self.evidence, task, client, row)
            root = pathlib.Path(row["workspace_dir"])
            if root.parent != pathlib.Path(self.workspace) or root.is_symlink():
                raise HTTPException(403, "Execution workspace outside the management root")
            directory = run_directory(root, client)
            if not (directory / "display.json").is_file():
                return {}
            saved = saved_snapshot(root, client)
            if saved["task_id"] != task:
                raise HTTPException(409, "Saved execution identity changed")
            base = directory / "artifacts"
            return {name: str(path) for name in saved.get("saved_files", [])
                    if (path := (base / name).resolve()).is_relative_to(base) and path.is_file()}

        @app.get("/api/task/{task_id}/execution/{client_id}/file", dependencies=[Depends(_check_password)])
        def execution_file(task_id: str, client_id: str, path: str):
            """Download a selected execution's archived file without exposing current inputs."""
            try:
                row = self.store.resolve_execution(task_id, client_id)
                file = archived_files(row).get(path)
            except (TaskNotFound, ValueError, OSError) as error:
                raise HTTPException(404, "Saved artifact unavailable") from error
            if not file:
                raise HTTPException(404, "Saved artifact unavailable")
            return FileResponse(file, filename=pathlib.Path(file).name)

        @app.post("/api/history/viewer", dependencies=[Depends(_check_password)])
        def viewer(task: str, client: str, sub: str = "", attempt: int | None = Query(None, ge=1)):
            """Launch a viewer using copies from this execution or Sub only."""
            try:
                if sub:
                    row = self.views.sub_detail(task, client, sub, attempt)
                    sources = accepted_files(self.evidence, task, client, row)
                else:
                    sources = archived_files(self.store.resolve_execution(task, client))
            except (TaskNotFound, ValueError, OSError) as error:
                raise HTTPException(404, "Saved execution unavailable") from error
            return self.history_viewers.open(sources)

        def terminal_mount(prefix):
            """Keep HTTP assets and the terminal socket on the same execution."""
            return {mark + "/" + name: mark + prefix + "/" + name
                    for mark in ('"', "'") for name in ("ws", "api/", "static/")}

        def cmd_mount(prefix):
            """Scope dashboard assets and service calls to the selected controller."""
            return {mark + "/" + name: mark + prefix + "/" + name
                    for mark in ('"', "'") for name in ("api/", "workspace", "view/", "complete", "static/", "wave", "surfer")}

        def check_public_launch(body, *, resume=False):
            try:
                validate_task_arguments(body.get("extra_args", []))
                if {"client_launch", "task_environment", "worker", "child_access_key", "launch_config",
                        "auxiliary_workflow", "effective_settings", "settings_digest", "submission_request"} & body.keys():
                    raise ValueError("Private worker launch fields cannot be supplied through Web")
                if body.get("submission_source") == "cli":
                    raise ValueError("CLI submissions require the local management endpoint")
                if not resume:
                    from ucagent.runtime.task_contracts import validate_launch_fields, validate_public_overrides
                    validate_launch_fields(body)
                    validate_public_overrides(body)
            except ValueError as error:
                raise HTTPException(400, f"{RESUME_FAILURE}{error}" if resume else str(error)) from error

        @app.post("/api/tasks", summary="Create and start a managed task", dependencies=[Depends(_check_password)])
        def create_task(body: Dict[str, Any] = Body(default_factory=dict)):
            check_public_launch(body)
            try:
                task = self._run_task_launch(dict(body))
            except (KeyError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            self._save_db()
            return {"status": "ok" if task["process_status"] != "failed" else "failed", "task": self._task_public(task, include_logs=True)}

        @app.get("/api/relaunch/status", summary="Check relaunch availability", dependencies=launch_dependencies)
        def relaunch_status(
            task_id: str = "",
            workspace_id: str = "",
            sub_workspace: str = "",
        ):
            try:
                data = self._relaunch_status(
                    task_id=task_id,
                    workspace_id=workspace_id,
                    sub_workspace=sub_workspace,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", "data": data}

        @app.delete("/api/relaunch/ucagent-info", summary="Switch offline Single progress by configuration", dependencies=launch_dependencies)
        def clear_relaunch_ucagent_info(
            task_id: str = "",
            workspace_id: str = "",
            sub_workspace: str = "",
            target_config: str = "",
        ):
            try:
                data = self._clear_relaunch_ucagent_info(
                    task_id=task_id,
                    workspace_id=workspace_id,
                    sub_workspace=sub_workspace,
                    target_config=target_config,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"status": "ok", "data": data}

        @app.post("/api/relaunch/preview", dependencies=launch_dependencies)
        def preview_relaunch(body: Dict[str, Any] = Body(default_factory=dict)):
            """Validate a fenced request without creating an execution."""
            check_public_launch(body, resume=True)
            try:
                return {"status": "ok", "data": self._run_relaunch(body, require_client=True, preview=True)}
            except (KeyError, ValueError) as exc:
                raise HTTPException(409 if isinstance(exc, StaleExecution) else 400, str(exc)) from exc

        @app.post("/api/relaunch", summary="Resume a managed task after its process exits", dependencies=launch_dependencies)
        def relaunch_task(body: Dict[str, Any] = Body(default_factory=dict)):
            """Start a new execution in the existing task workspace."""
            check_public_launch(body, resume=True)
            try:
                task = self._run_relaunch(body, require_client=True)
            except StaleExecution as exc:
                raise HTTPException(409, str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            self._save_db()
            return {"status": "ok" if task["process_status"] != "failed" else "failed", "task": self._task_public(task, include_logs=True)}

        @app.post("/api/execution/claim", dependencies=[Depends(_check_access_key)])
        def claim_worker(request: Request, body: Dict[str, Any]):
            """Only the scheduled child may consume a single-use dispatch identity."""
            with self._launch_lock:
                task = self._tasks.get(body.get("task_id"))
                if (not task or not request.state.managed_client or task.get("worker_claimed")
                        or task["client_id"] != request.state.managed_client
                        or task["client_id"] != body.get("client_id")
                        or task["process_status"] not in {"starting", "running"}
                        or task["workspace_dir"] != body.get("workspace")
                        or task["agent_role"] != body.get("agent_role")):
                    raise HTTPException(409, "Worker scheduling identity is stale or already claimed")
                task["worker_claimed"] = True
                self._save_db()
                return {"accepted": True}

        @app.post("/api/execution/reserve", dependencies=[Depends(_check_access_key)])
        def reserve_execution(body: Dict[str, Any] = Body(default_factory=dict)):
            """Reserve resumed execution atomically across every Web/Multi control path."""
            with self._launch_lock:
                task = self._get_task(body["task_id"])
                if task["client_id"] != body.get("agent_id"):
                    raise HTTPException(409, "Stale execution client")
                if task.get("process_status") not in {"starting", "running"}:
                    raise HTTPException(409, "Task process is not running")
                if not task.get("execution_reserved") and not self.management.capacity(task["cli_args_structured"], exclude=task["task_id"]):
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
            if self.local_host:
                with self._launch_lock:
                    if self.local_host.stop.is_set():
                        raise HTTPException(503, "Master is draining")
                    self.local_host.last_use = time.monotonic()
            return {"workspace": os.path.realpath(self.workspace),
                    "protocol": 1, "generation": self.generation, "ready": self.is_ready,
                    "capabilities": ["workflow", "relaunch", "history"],
                    "workspace_identity_version": IDENTITY_VERSION,
                    "resources": _plain_config_value(self.cfg.get_value("management.resources", {})),
                    "allowed_workflows": self.cfg.get_value("management.catalog.allowed_workflows", []),
                    "workspace_roots": self.cfg.get_value("management.workspace_roots", []),
                    "source_roots": [str(path) for path in self.workflow_source_roots()]}

        @app.post("/api/management/local", dependencies=[Depends(_check_password)], include_in_schema=False)
        def local_management(body: Dict[str, Any]):
            """Require a private discovery capability in addition to browser authentication."""
            if (body.get("generation") != self.generation or not isinstance(body.get("key"), str)
                    or not _secrets.compare_digest(body["key"], self.local_key)):
                raise HTTPException(403, "Local management identity mismatch")
            action, options = body.get("action"), body.get("options", {})
            if not isinstance(options, dict):
                raise HTTPException(400, "Local management options must be a mapping")
            try:
                if action in {"submit", "preview", "relaunch"}:
                    with self._launch_lock:
                        if self.local_host and self.local_host.stop.is_set():
                            raise HTTPException(503, "Master is draining")
                        if self.local_host:
                            self.local_host.last_use = time.monotonic()
                        if action == "preview" and (options.get("task_id") or options.get("sub_workspace")):
                            return self._run_relaunch(options, local_source=True, require_client=True, preview=True)
                        if action == "relaunch":
                            return self._task_public(self._run_relaunch(options, local_source=True, require_client=True))
                        req = self._normalized_launch_request(options)
                        if action == "preview":
                            return self.management.preview(req, local_source=True)
                        return self._task_public(self.management.submit(req, local_source=True))
                if action == "notices":
                    return self.store.notice_page(options["after"], options["owner"])
                if action == "check-settings":
                    for key, expected in options.items():
                        from ucagent.core.configuration.sources import project_file
                        value = project_file(self.cfg) if key == "_project_file" else self.cfg.get_value(key)
                        if (value.as_dict() if hasattr(value, "as_dict") else value) != expected:
                            raise ValueError(f"Running Master has different {key} settings. "
                                             "Use its current policy or drain it before restarting.")
                    return {"matched": True}
                if self.local_host is None:
                    raise HTTPException(409, "Explicit Master lifetime belongs to its host")
                return self.local_host.control(action, options)
            except (ValueError, KeyError, RuntimeError, OSError) as error:
                raise HTTPException(409, str(error)) from error

        @app.get("/api/workspace/{workspace_id}/files", dependencies=[Depends(_check_password)])
        def task_workspace_files(workspace_id: str):
            """List task artifacts without creating or changing task inputs."""
            try:
                ws = self._get_workspace(workspace_id)
                root = pathlib.Path(self._launchable_workspace_dir(ws)).resolve()
                files = [{"path": path.relative_to(root).as_posix(), "size": path.stat().st_size}
                         for path in sorted(root.rglob("*")) if path.is_file()
                         and path.resolve().is_relative_to(root)
                         and not any(part.startswith(".") for part in path.relative_to(root).parts)]
                return {"files": files}
            except (KeyError, ValueError, OSError) as error:
                raise HTTPException(404, str(error)) from error

        @app.get("/api/workspaces", dependencies=[Depends(_check_password)])
        def list_workspaces(source_workspace: str = "", workspace_id: str = "", after: str = "",
                            limit: int = Query(default=50, ge=1, le=100)):
            """Filter indexed workspaces without importing arbitrary source directories."""
            with self._launch_lock:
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
                return {"workspaces": result, "cursor": rows[-1]["workspace_id"] if rows else after, "has_more": more}

        @app.get("/api/task/{task_id}/history", dependencies=[Depends(_check_password)])
        def task_history(task_id: str, after: str = "", before: str = "", limit: int = Query(default=50, ge=1, le=100)):
            """Page through archived execution summaries without loading other runs."""
            return self.views.history(task_id, after=after, before=before, limit=limit)

        @app.get("/api/task/{task_id}/execution/{client_id}", dependencies=[Depends(_check_password)])
        def execution_detail(task_id: str, client_id: str):
            """Read one exact archived execution for a historical detail page."""
            try:
                row = self.views.execution(task_id, client_id, self._task_public)
                if row.get("agent_role") == "single" and self._task_is_finished(row):
                    try:
                        row["saved_files"] = list(archived_files(row))
                    except (ValueError, OSError) as error:
                        row["archive_error"] = str(error)
                return {"task": row}
            except TaskNotFound as error:
                raise HTTPException(404, str(error)) from error

        @app.get("/api/task/{task_id}/children", dependencies=[Depends(_check_password)])
        def task_children(task_id: str, after: str = "", before: str = "", limit: int = Query(default=50, ge=1, le=100)):
            """Read one lightweight child page without contacting or rendering the Super."""
            try:
                return self.views.children(task_id, after=after, before=before, limit=limit)
            except TaskNotFound as error:
                raise HTTPException(404, str(error)) from error
            except ValueError as error:
                raise HTTPException(400, str(error)) from error

        @app.get("/api/task/{task_id}/subs", dependencies=[Depends(_check_password)])
        def sub_history(task_id: str, client_id: str = "", after: str = "", before: str = "",
                           limit: int = Query(default=50, ge=1, le=100)):
            """List final sub summaries without embedding them in every task heartbeat."""
            try:
                return self.views.subs(task_id, client_id=client_id, after=after, before=before, limit=limit)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error

        @app.get("/api/task/{task_id}/sub/{client_id}/{sub_id}", dependencies=[Depends(_check_password)])
        def sub_detail(task_id: str, client_id: str, sub_id: str, attempt: int | None = Query(None, ge=1)):
            """Read one final Sub by its full execution identity."""
            try:
                return {"sub": self.views.sub_detail(task_id, client_id, sub_id, attempt)}
            except TaskNotFound as error:
                raise HTTPException(404, str(error)) from error

        @app.get("/api/task/{task_id}/events", dependencies=[Depends(_check_password)])
        def historical_events(task_id: str, client_id: str, after: int = 0, view: str = "combined",
                              generation: Optional[str] = None, tail: bool = False,
                              recent: bool = False, limit: int = Query(default=200, ge=1, le=1000),
                              sub_id: Optional[str] = None,
                              sub_attempt: Optional[int] = Query(default=None, ge=0)):
            """Page through an exact execution or Sub attempt."""
            try:
                return self.views.historical_events(task_id, client_id, view, after, recent=recent, limit=limit,
                    generation=generation, tail=tail, sub_id=sub_id or "", sub_attempt=sub_attempt)
            except TaskNotFound as error:
                raise HTTPException(404, str(error)) from error
            except ValueError as error:
                raise HTTPException(400, str(error)) from error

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
            self._save_db()
            try:
                page = self.views.tasks(status=status, dut=dut, q=q, after=after, before=before, limit=limit,
                                        workflow=workflow, source=source, business=business, owner=owner, client=client)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            for task in page["tasks"]:
                task["actions"] = task_actions(task)
            return {"status": "ok", **page, "max_task_count": self._max_task_count(),
                    "management_root": os.path.realpath(self.workspace)}

        @app.get("/api/task-counts", dependencies=[Depends(_check_password)])
        def task_counts(roots: list[str] = Query(default=[]), workflows: list[str] = Query(default=[])):
            """Return scoped live counts independent of the selected task page."""
            return self.store.active_counts(roots, workflows)

        @app.get("/api/task-changes", dependencies=[Depends(_check_password)])
        def task_changes(after: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=100)):
            """Publish one ordered change page with bounded task summaries."""
            with self._launch_lock:
                return self.views.changes(after, limit=limit)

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
                    order = self.management.reorder(task_ids)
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
            data["actions"] = task_actions(data, detail=True)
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
            return {"status": "ok", "command": public.get("resolved_command", []), "env": public["env"]}

        @app.get("/api/task/{task_id}/logs", summary="Managed task logs", dependencies=[Depends(_check_password)])
        def get_task_logs(task_id: str, client_id: Optional[str] = None, channel: Optional[str] = None,
                          sub_id: str = "", sub_attempt: int = Query(default=1, ge=1),
                          backup: int = Query(default=0, ge=0, le=5), download: bool = False):
            """Read or download a registered actor's text log, never an arbitrary caller path."""
            from ucagent.core.task.contracts import ID_PATTERN
            if not re.fullmatch(ID_PATTERN, task_id) or (client_id and not re.fullmatch(ID_PATTERN, client_id)):
                raise HTTPException(400, "Invalid task/client identity")
            try:
                task = self.store.resolve_execution(task_id, client_id)
                if not client_id or client_id == self._tasks.get(task_id, {}).get("client_id"):
                    self._drain_finished_task_runtime(task)
                if channel is None:
                    return {"status": "ok", **_task_logs_for_display(task)}
                result = self.views.log(task, channel, sub_id=sub_id, sub_attempt=sub_attempt,
                                        backup=backup, download=download)
                if isinstance(result, pathlib.Path):
                    from fastapi.responses import FileResponse
                    return FileResponse(result, media_type="text/plain", filename=result.name)
                return result
            except TaskNotFound as error:
                raise HTTPException(404, str(error)) from error
            except (ValueError, OSError) as error:
                raise HTTPException(400 if isinstance(error, ValueError) else 500,
                                    f"Cannot read execution log: {error}") from error

        @app.post("/api/task/{task_id}/stop", summary="Stop managed task", dependencies=[Depends(_check_password)])
        def stop_task(task_id: str, body: Dict[str, Any] = Body(default_factory=dict)):
            if not body.get("expected_client_id"):
                raise HTTPException(409, "Refresh the task and supply expected_client_id before stopping")
            return self._stop_managed_task(task_id,
                expected_client_id=(body or {}).get("expected_client_id"), force=bool((body or {}).get("force")))

        @app.post("/api/task/{task_id}/cancel", summary="Withdraw a queued submission", dependencies=[Depends(_check_password)])
        def cancel_task(task_id: str, body: Dict[str, Any] = Body(...)):
            """Never turn a late queue cancellation into deletion or process shutdown."""
            try:
                self.management.cancel_task(task_id, expected_client_id=body.get("expected_client_id"))
            except TaskNotFound as error:
                raise HTTPException(404, str(error)) from error
            except (StaleExecution, OSError) as error:
                raise HTTPException(409, str(error)) from error
            return {"status": "ok", "cancelled": task_id}

        @app.delete("/api/task/{task_id}", summary="Permanently delete a stopped task", dependencies=[Depends(_check_password)])
        def delete_task(task_id: str, expected_client_id: str, permanent: bool = False):
            """Require explicit destructive intent and the execution that the operator reviewed."""
            try:
                if not permanent:
                    raise StaleExecution("Confirm permanent removal of the task, workspace, history and logs")
                self.management.delete_task(task_id, expected_client_id=expected_client_id)
            except TaskNotFound as error:
                raise HTTPException(404, str(error)) from error
            except (StaleExecution, RuntimeError, OSError) as error:
                raise HTTPException(409, str(error)) from error
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            return {"status": "ok", "deleted": task_id}

        @app.api_route("/task/{task_id}/cmd", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/task/{task_id}/cmd/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/task/{task_id}/execution/{client_id}/cmd/{subpath:path}", methods=_PROXY_METHODS,
                       dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_cmd(task_id: str, request: Request, subpath: str = "", client_id: str = ""):
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if any(value and value != task["client_id"] for value in
                   (client_id, request.query_params.get("expected_client_id"))):
                raise HTTPException(409, "Execution changed. Reopen this task.")
            if self._task_is_finished(task):
                raise HTTPException(503, "This execution ended. Open Tasks to review its history or continue in Launch.")
            if task["cmd_api"].get("status") not in {"running", "starting", "unavailable"}:
                raise HTTPException(status_code=503, detail="CMD API service is not available")

            try:
                target_url, password = self._task_cmd_target(task, quote(subpath, safe="/"))
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
            if request.url.query:
                target_url += "?" + request.url.query
            headers = self._build_proxy_headers(password, dict(request.headers))
            prefix = f"/task/{task_id}/execution/{client_id}/cmd" if client_id else f"/task/{task_id}/cmd"
            return await _proxy_http_request(request, target_url, headers, cmd_mount(prefix), "CMD API", prefix)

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
                cmd_mount(f"/agent/{agent_id}/cmd"),
                "Agent CMD API",
                f"/agent/{agent_id}/cmd",
            )

        @app.api_route("/task/{task_id}/terminal", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/task/{task_id}/terminal/{subpath:path}", methods=_PROXY_METHODS, dependencies=[Depends(_check_password)], include_in_schema=False)
        @app.api_route("/task/{task_id}/execution/{client_id}/terminal/{subpath:path}", methods=_PROXY_METHODS,
                       dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_terminal(task_id: str, request: Request, subpath: str = "", client_id: str = ""):
            if subpath == "ws":
                raise HTTPException(status_code=400, detail="Use WebSocket endpoint")
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if any(value and value != task["client_id"] for value in
                   (client_id, request.query_params.get("expected_client_id"))):
                raise HTTPException(409, "Execution changed. Reopen this task.")
            if task["terminal_api"].get("status") not in {"running", "starting", "unavailable"}:
                raise HTTPException(status_code=503, detail="Terminal API service is not available")

            target_url = self._terminal_proxy_url(task, subpath)
            if request.url.query:
                target_url += "?" + request.url.query
            headers = self._build_proxy_headers(task["terminal_api"].get("password", ""), dict(request.headers))
            prefix = f"/task/{task_id}/execution/{client_id}/terminal" if client_id else f"/task/{task_id}/terminal"
            return await _proxy_http_request(request, target_url, headers, terminal_mount(prefix), "terminal", prefix)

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
        @app.api_route("/task/{task_id}/execution/{client_id}/web-console/{subpath:path}", methods=_PROXY_METHODS,
                       dependencies=[Depends(_check_password)], include_in_schema=False)
        async def proxy_web_console(task_id: str, request: Request, subpath: str = "", client_id: str = ""):
            if subpath == "ws":
                raise HTTPException(status_code=400, detail="Use WebSocket endpoint")
            try:
                task = self._get_task(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if any(value and value != task["client_id"] for value in
                   (client_id, request.query_params.get("expected_client_id"))):
                raise HTTPException(409, "Execution changed. Reopen this task.")
            web_console = task.get("web_console") or {}
            if self._task_is_finished(task) or not web_console.get("enabled") or web_console.get("status") != "running":
                raise HTTPException(status_code=503, detail="Web console is unavailable. Check the current task status.")

            target_url = self._web_console_proxy_url(task, subpath)
            if request.url.query:
                target_url += "?" + request.url.query
            headers = self._build_proxy_headers(web_console.get("password", ""), dict(request.headers))
            prefix = f"/task/{task_id}/execution/{client_id}/web-console" if client_id else f"/task/{task_id}/web-console"
            return await _proxy_http_request(request, target_url, headers, terminal_mount(prefix), "web-console", prefix)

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
        @app.websocket("/task/{task_id}/execution/{client_id}/terminal/ws", dependencies=[Depends(_check_ws_password)])
        async def proxy_terminal_ws(websocket: WebSocket, task_id: str, client_id: str = ""):
            try:
                task = self._get_task(task_id)
            except KeyError:
                await websocket.close(code=4404)
                return
            if client_id and task["client_id"] != client_id:
                await websocket.close(code=4409, reason="Execution changed. Reopen this task.")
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
        @app.websocket("/task/{task_id}/execution/{client_id}/web-console/ws", dependencies=[Depends(_check_ws_password)])
        async def proxy_web_console_ws(websocket: WebSocket, task_id: str, client_id: str = ""):
            try:
                task = self._get_task(task_id)
            except KeyError:
                await websocket.close(code=4404)
                return
            if client_id and task["client_id"] != client_id:
                await websocket.close(code=4409, reason="Execution changed. Reopen this task.")
                return
            web_console = task.get("web_console") or {}
            if self._task_is_finished(task) or not web_console.get("enabled") or web_console.get("status") != "running":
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
