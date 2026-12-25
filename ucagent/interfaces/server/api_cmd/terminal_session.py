"""A bounded, execution-fenced transport for the ordinary terminal frontend."""
from pathlib import Path
import threading
import time
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ucagent.runtime.control.commands import CommandSession
from ucagent.runtime.control.controller import ControlError
from ucagent.util.text_buffer import DISPLAY_CHARS


class TerminalRequest(BaseModel):
    """Caller cursors are independent of command identity, directory and foreground ownership."""
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["open", "read", "submit", "complete", "cancel", "ready", "display", "close", "files"]
    session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    line: str = Field(default="", max_length=100000)
    foreground: bool = True
    confirmed: bool = False
    after: int = Field(default=0, ge=0)
    generation: str | None = None
    completion: int = Field(default=0, ge=0)
    panel: bool = False
    messages: bool = False


def register_terminal_session(app, server, select):
    """Serve the same registry, operations and views as the in-process terminal."""
    sessions = {}
    lock = threading.Lock()
    host = server.host_control

    @app.post("/api/terminal/session")
    def terminal(request: Request, body: TerminalRequest, expected_client_id: str):
        target = select(request)
        if hasattr(host, "agent_sessions") or target.is_sub or "actor" in request.query_params:
            raise HTTPException(403, "Open a terminal only on the selected live execution")
        if not expected_client_id or host.events.identity.get("client_id") != expected_client_id:
            raise HTTPException(409, "Execution changed. Reopen the terminal.")
        now = time.monotonic()
        control = "terminal:" + body.session_id
        with lock:
            for key, (_, _, last) in tuple(sessions.items()):
                if now - last > 300:
                    sessions.pop(key)
                    host.detach_control("terminal:" + key)
            existing = sessions.get(body.session_id)
            if body.action == "close":
                sessions.pop(body.session_id, None)
                host.detach_control(control)
                return {"closed": True}
            if existing is None:
                if body.action != "open":
                    raise HTTPException(409, "Terminal session expired. Reattach to the task.")
                if len(sessions) >= 128:
                    raise HTTPException(429, "Too many live terminal sessions")
                existing = (CommandSession(Path(target.root)), threading.RLock(), now)
            session, session_lock, _ = existing
            sessions[body.session_id] = (session, session_lock, now)
        with session_lock:
            if body.action == "open":
                return {"id": session.id, "workspace": str(session.workspace), "panel": host.views.panel()}
            if body.action in {"ready", "display"}:
                if host.snapshot()["instance"] == "ready":
                    host.detach_control(control)
                    host.attach_control(control, messages=body.messages)
                if body.action == "ready":
                    host.startup.release()
                return {"ready": True}
            if body.action == "files":
                return {"files": host.views.changed_files(5)}
            if body.action == "read":
                page = host.events.read("combined", after=body.after, generation=body.generation, sub_id="", limit=200)
                cursor, completed = host.operations.completed_since(
                    body.completion, session_id=session.id, limit=8, max_payload_bytes=DISPLAY_CHARS)
                return {"activity": host.views.activity(), "events": page, "completed": completed,
                        "completion": cursor, **({"panel": host.views.panel()} if body.panel else {})}
            if body.action == "complete":
                return {"candidates": host.registry.complete(body.line, session)}
            if body.action == "cancel":
                return {"accepted": host.operations.cancel_foreground(session.id)}
            session.confirmed, session.foreground = body.confirmed, body.foreground
            try:
                result = host.registry.submit(body.line, session)
            except ControlError as error:
                return {"error": error.as_dict()}
            finally:
                session.confirmed = False
            return {"result": result.as_dict() if result else None, "cwd": str(session.cwd),
                    "last_command": session.last_command}
