"""Bounded business facts shared by workflow producers and the management journal."""
import heapq
import json
from pathlib import Path
import threading
import time
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ucagent.util.persistence import atomic_json
from ucagent.util.redaction import public_text, redact_config


class WorkflowNotice(BaseModel):
    """Identify a durable issue transition without carrying prompts, grants or launch inputs."""

    model_config = ConfigDict(extra="forbid", strict=True)
    client_id: str = Field(min_length=1, max_length=256)
    event: Literal["stage_issue", "requested", "resolved", "review", "workflow_failed"]
    source_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")
    kind: str = Field(max_length=80)
    summary: str = Field(max_length=1200)
    next_action: str | None = Field(default=None, max_length=600)
    stage_index: int | None = None
    sub_id: str | None = Field(default=None, max_length=256)
    sub_attempt: int | None = None

    def public(self):
        """Keep only validated display fields and redact credentials at both boundaries."""
        values = redact_config(self.model_dump(exclude_none=True))
        for key in ("kind", "summary", "next_action"):
            if key in values:
                values[key] = public_text(values[key]).strip()
        return values


class WorkflowOutbox:
    """Keep unacknowledged facts beside one execution's receipt, outside the task workspace."""

    def __init__(self, directory, client_id):
        """Scope every file to the assigned execution directory."""
        self.directory = Path(directory) / "pending_notices"
        self.client_id = client_id
        self.lock = threading.Lock()

    def publish(self, event, source_id, kind, summary, **fields):
        """Persist one immutable, bounded record before it can enter a heartbeat."""
        notice = WorkflowNotice(client_id=self.client_id, event=event, source_id=source_id,
                                kind=kind, summary=str(summary)[:1200], **fields)
        with self.lock:
            if self.directory.is_symlink():
                raise ValueError("The notice directory must be private to this execution")
            atomic_json(self.directory / f"{time.time_ns():020d}-{uuid4().hex}.json", notice.public(), private=True)

    def pending(self, *, limit=20):
        """Return the oldest page in source order, including records left by a terminated worker."""
        with self.lock:
            if self.directory.is_symlink():
                raise ValueError("The notice directory must be private to this execution")
            result = {}
            paths = self.directory.glob("*.json")
            for path in (sorted(paths) if limit is None else heapq.nsmallest(limit, paths)):
                if path.is_symlink() or path.stat().st_size > 32768:
                    raise ValueError("Invalid workflow notice file")
                notice = WorkflowNotice.model_validate(json.loads(path.read_text(encoding="utf-8")))
                if notice.client_id != self.client_id:
                    raise ValueError("Notice belongs to another execution")
                result[path.name] = notice.public()
            return result

    def acknowledge(self, page):
        """Remove only locally selected records after Master confirms the entire page."""
        with self.lock:
            for name in page:
                (self.directory / name).unlink(missing_ok=True)
