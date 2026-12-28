"""Mount managed dashboards below a Global controller's authenticated scope."""
import asyncio
import base64
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from fastapi import HTTPException, Request, Response, WebSocket
import requests

from ucagent.interfaces.server.api_cmd.session_routes import validate_actor
from ucagent.interfaces.server.api_cmd.transport import XpraBrowserAccess, authorize_websocket, relay_websocket

PREFIX = "/api/session/actors/{task_id}/{client_id}/{child}/{attempt}"


def register_actor_proxy(app, server, session):
    """Forward only scoped CMD requests and Xpra upgrades, never the management API."""
    browser = XpraBrowserAccess(server.password)

    def resolve(task_id, client_id, child, attempt):
        """Validate source, catalog and execution before looking up any child endpoint."""
        validate_actor(task_id, client_id, child)
        if (child == "-" and attempt != 0) or (child != "-" and attempt < 1):
            raise HTTPException(400, "Invalid actor attempt")
        try:
            row = session.agent_status(task_id, live=False)
        except ValueError as error:
            raise HTTPException(403, str(error)) from error
        if row["client_id"] != client_id:
            raise HTTPException(409, "Execution changed. Reopen the task.")
        params = {"expected_client_id": client_id}
        if child != "-":
            params.update(actor=child, attempt=attempt)
        return f"/task/{quote(task_id, safe='')}/cmd/", params

    @app.api_route(PREFIX + "/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH"])
    async def forward(request: Request, task_id: str, client_id: str, child: str, attempt: int, path: str):
        """Rebase the Master-mounted HTML and bind all files, waveforms and controls to the URL actor."""
        if any(part in {".", ".."} for part in path.split("/")) or "\\" in path:
            raise HTTPException(400, "Invalid dashboard path")
        base, scope = await asyncio.to_thread(resolve, task_id, client_id, child, attempt)
        if {"actor", "attempt", "guide_sub", "sub_id", "sub_attempt"} & request.query_params.keys():
            raise HTTPException(400, "Use the selected actor URL")
        # Keep the identity parameters private to the upstream hop.
        params = [(key, value) for key, value in request.query_params.multi_items() if key not in scope]
        params.extend(scope.items())
        headers = {k: v for k, v in request.headers.items() if k.lower() in
                   {"content-type", "range", "if-none-match", "if-modified-since"}}
        if path == "view" or path.startswith("view/"):
            headers["X-UCAgent-Actor-Proxy"] = "1"
        try:
            result = await asyncio.to_thread(requests.request, request.method,
                session.client.url + base + quote(path, safe="/"), params=params, data=await request.body(),
                auth=("", session.client.password), headers=headers, timeout=120, allow_redirects=False)
        except (requests.ConnectionError, requests.Timeout) as error:
            raise HTTPException(503, "Task connection unavailable") from error
        data = result.content
        mount = PREFIX.format(task_id=task_id, client_id=client_id, child=child, attempt=attempt) + "/"
        if "text/html" in result.headers.get("Content-Type", ""):
            data = data.replace(base.encode(), mount.encode())
        headers = {k.lower(): v for k, v in result.headers.items() if k.lower() in
                   {"content-type", "content-disposition", "location", "content-range", "cache-control",
                    "cross-origin-embedder-policy", "cross-origin-opener-policy"}}
        location = result.headers.get("Location", "")
        if 300 <= result.status_code < 400 and location.startswith(base):
            target = urlsplit(location)
            query = urlencode([(k, v) for k, v in parse_qsl(target.query, keep_blank_values=True) if k not in scope])
            headers["location"] = target._replace(path=mount + target.path[len(base):], query=query).geturl()
        return browser.grant(request, Response(data, status_code=result.status_code, headers=headers))

    @app.websocket(PREFIX + "/api/xpra/sessions/{session_id}/client/")
    async def upgrade(websocket: WebSocket, task_id: str, client_id: str, child: str, attempt: int, session_id: str):
        """Use the same actor scope for browser upgrades as for the manager page."""
        if not await authorize_websocket(websocket, server.password, browser):
            return
        try:
            base, params = await asyncio.to_thread(resolve, task_id, client_id, child, attempt)
        except HTTPException:
            await websocket.close(code=4403)
            return
        auth = base64.b64encode(f":{session.client.password}".encode()).decode()
        target = session.client.url + base + f"api/xpra/sessions/{session_id}/client/"
        await relay_websocket(websocket, target + "?" + urlencode(params), headers={"Authorization": "Basic " + auth})
