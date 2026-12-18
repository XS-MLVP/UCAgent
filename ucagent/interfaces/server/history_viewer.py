"""Independent Xpra viewers backed exclusively by disposable artifact copies."""
from pathlib import Path
import shutil
import tempfile
import threading
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from ucagent.interfaces.server.api_cmd.transport import basic_authorized
from ucagent.interfaces.server.api_cmd.xpra import XpraSessionManager
from ucagent.interfaces.server.api_cmd.xpra_routes import register_xpra_routes


class HistoryViewer:
    """Own one copy and one Xpra service, without any execution or file-management API."""

    def __init__(self, password, cfg, sources):
        """Initialize a clean viewer root from validated snapshot files."""
        self.directory = tempfile.TemporaryDirectory(prefix="ucagent-view-")
        root = Path(self.directory.name)
        for name, source in sources.items():
            target = (root / name).resolve()
            if not target.is_relative_to(root):
                raise ValueError("Invalid artifact path")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        self.password = password
        self.agent = SimpleNamespace(cfg=cfg)
        self._xpra = XpraSessionManager(root, cfg, secrets=(password,))
        self.app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        register_xpra_routes(self.app, self, allow_waveform=False)

        @self.app.middleware("http")
        async def authorize(request: Request, next_handler):
            """Keep the same operator boundary as the history page."""
            if not basic_authorized(self.password, request.headers.get("authorization", "")):
                return JSONResponse(status_code=401, content={"detail": "Authentication required"})
            return await next_handler(request)

    def close(self):
        """Drain applications before releasing copied data."""
        self._xpra.close()
        self.directory.cleanup()


class HistoryViewers:
    """Route temporary viewer IDs to their own isolated Xpra manager."""

    def __init__(self, password, cfg):
        """Keep a bounded set of viewers until the Master closes."""
        self.password, self.cfg = password, cfg
        self.lock = threading.Lock()
        self.viewers = {}

    def open(self, sources):
        """Reject missing artifacts rather than exposing the current workspace."""
        if not sources:
            raise HTTPException(404, "No saved artifacts available for this execution")
        with self.lock:
            if len(self.viewers) >= 8:
                idle = next((key for key, view in self.viewers.items() if not view._xpra.list()["active_count"]), None)
                if not idle:
                    raise HTTPException(409, "Close a history viewer session before opening another")
                self.viewers.pop(idle).close()
            key = uuid4().hex
            self.viewers[key] = HistoryViewer(self.password, self.cfg, sources)
        return {"url": f"/history-viewer/{key}/api/xpra/"}

    async def __call__(self, scope, receive, send):
        """Dispatch mounted HTTP and WebSocket requests to the same viewer."""
        viewer = self.viewers.get(scope["path_params"]["ticket"])
        if viewer:
            await viewer.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4404})
        else:
            await JSONResponse({"detail": "Viewer expired"}, 404)(scope, receive, send)

    def close(self):
        """Release all applications and temporary copies owned by this Master."""
        for viewer in self.viewers.values():
            viewer.close()
        self.viewers.clear()


def accepted_files(evidence, task_id, client_id, row):
    """Match the selected actor's exact digest to the immutable acceptance receipt."""
    sources = {}
    for name, recorded in row.get("artifacts", {}).items():
        try:
            source, receipt = evidence.artifact(task_id, client_id, name)
        except (FileNotFoundError, ValueError) as error:
            raise HTTPException(404, "Accepted artifact unavailable") from error
        digest = recorded if row.get("sub_id") else recorded["sha256"]
        if digest != receipt["sha256"]:
            raise HTTPException(409, "Artifact differs from the selected execution")
        sources[name] = source
    return sources
