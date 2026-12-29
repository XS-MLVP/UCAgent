"""Resolve live Sub identity separately from saved nested workspace selection."""
from pathlib import Path

from fastapi import HTTPException
from ucagent.runtime.workspace.access import WorkspaceTarget


def actor_key(query):
    """Distinguish Xpra sessions even when two attempts share the same workspace."""
    return (query["actor"], int(query["attempt"])) if "actor" in query else ()


def live_target(server, query):
    """Use the scheduler-owned directory for exactly one currently mounted attempt."""
    multi = getattr(server.agent, "multi_agent", None)
    if not multi or query.get("expected_client_id") != server.views.buffer.identity.get("client_id"):
        raise HTTPException(409, "A live parent execution is required")
    if query.get("sub_workspace"):
        raise HTTPException(400, "A live actor cannot select another workspace")
    try:
        workspace, isolated = multi.sub_workspace(query["actor"], int(query["attempt"]))
    except (KeyError, ValueError) as error:
        raise HTTPException(409, "Sub attempt unavailable. Reopen it from Agents.") from error
    base = Path(server.agent.workspace).resolve()
    root = Path(workspace).resolve()
    if (isolated and Path(workspace).absolute() != root) or not root.is_relative_to(base) or isolated == (root == base) or not root.is_dir():
        raise HTTPException(403, "Sub workspace is unavailable")
    return WorkspaceTarget(str(root), str(root.relative_to(base)) if isolated else "", True)


class SubDashboard:
    """Carry an execution and attempt through nested HTTP resources and WebSocket upgrades."""

    def __init__(self, app, identity):
        self.app, self.identity = app, identity

    async def __call__(self, scope, receive, send):
        from urllib.parse import parse_qsl, urlencode
        import re
        from fastapi.responses import JSONResponse

        path = scope.get("path", "")
        if not path.startswith("/api/local-actors/"):
            return await self.app(scope, receive, send)
        match = re.fullmatch(r"/api/local-actors/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+)/([1-9][0-9]{0,8})/(.*)", path)
        params = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        if (not match or self.identity.get("agent_role") != "super" or match[1] != self.identity.get("client_id")
                or any(k in {"actor", "attempt", "guide_sub", "sub_id", "sub_attempt", "expected_client_id"} for k, _ in params)
                or any(part in {".", ".."} for part in path.split("/")) or "\\" in path):
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 4409})
            return await JSONResponse({"detail": "Invalid or stale Sub selection"}, status_code=409)(scope, receive, send)
        client, sub, attempt, remainder = match.groups()
        target = "/" + remainder
        params.extend([("actor", sub), ("attempt", attempt), ("expected_client_id", client)])
        scope = {**scope, "path": target, "raw_path": target.encode(), "query_string": urlencode(params).encode(),
                 "actor_mount": path[:len(path) - len(target)]}
        return await self.app(scope, receive, send)
