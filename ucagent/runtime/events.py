"""Bounded, independently retained activity, system and raw output transcripts."""

from collections import deque
import copy
import threading
import time
from uuid import uuid4
from ucagent.util.output import AGENT_ACTOR, FILE_LOG_DEFERRED


def _worker_matches(row, worker_id, worker_attempt):
    """None selects all actors; an empty worker ID selects only the parent Agent."""
    return (worker_id is None or (row.get("worker_id") or "") == worker_id) and (
        worker_attempt is None or row.get("worker_attempt", 1) == worker_attempt)


class EventBuffer:
    """Retain chunk events with restart-aware cursors and per-view eviction markers."""

    def __init__(self, *, max_records=10000, max_bytes=1024 * 1024, log_output=False):
        """Give each view its own record and UTF-8 byte budget."""
        if max_records < 1 or max_bytes < 4:
            raise ValueError("Event budgets must allow at least one UTF-8 character")
        self.generation = uuid4().hex
        self.max_records = max_records
        self.max_bytes = max_bytes
        self._lock = threading.RLock()
        self._rows = {view: deque() for view in ("activity", "system", "raw")}
        self._sizes = dict.fromkeys(self._rows, 0)
        self._evicted = dict.fromkeys(self._rows, 0)
        self._last = dict.fromkeys(self._rows, 0)
        self._sequence = 0
        self._notice = None
        self.log_output = log_output
        self.identity = {}
        self.on_activity = None

    def _retain(self, row):
        """Charge the larger display/body representation once within each view budget."""
        view = row["view"]
        self._rows[view].append(row)
        self._sizes[view] += max(len(row["text"].encode("utf-8")), len(row.get("content", "").encode("utf-8")))
        self._last[view] = max(self._last[view], row["id"])
        if (view == "system" and row.get("level") in ("WARNING", "ERROR", "CRITICAL")
                and (self._notice is None or self._notice["id"] <= row["id"])):
            self._notice = {"id": row["id"], "level": row["level"]}
        while len(self._rows[view]) > self.max_records or self._sizes[view] > self.max_bytes:
            removed = self._rows[view].popleft()
            self._sizes[view] -= max(len(removed["text"].encode("utf-8")), len(removed.get("content", "").encode("utf-8")))
            self._evicted[view] = max(self._evicted[view], removed["id"])

    def append(self, text, *, view="activity", source="model", kind="message", level=None,
               operation_id=None, session_id=None, stream=None, scope="instance",
               message_id=None, message_role=None, tool_call_id=None, content=None, http=None):
        """Record partial lines immediately, bounding oversized text without hiding truncation."""
        if not text:
            return
        if view not in self._rows:
            raise ValueError("Unknown event view")
        original_text = str(text)
        encoded = str(text).encode("utf-8", errors="replace")
        truncated = len(encoded) > self.max_bytes
        text = encoded[-self.max_bytes:].decode("utf-8", errors="ignore")
        with self._lock:
            self._sequence += 1
            row = dict(id=self._sequence, time=time.time(), source=source, kind=kind, view=view,
                       text=text, level=level, operation_id=operation_id, session_id=session_id,
                       stream=stream, scope=scope, truncated=truncated)
            for key, value in (("message_id", message_id), ("message_role", message_role),
                               ("tool_call_id", tool_call_id), ("http", http)):
                if value is not None:
                    row[key] = dict(value) if key == "http" else value
            if content is not None:
                body = str(content).encode("utf-8", errors="replace")
                row["content"] = body[:self.max_bytes].decode("utf-8", errors="ignore")
                row["truncated"] = truncated or len(body) > self.max_bytes
            actor = dict(AGENT_ACTOR.get() or {})
            row.update(self.identity)
            row.update({key: value for key, value in actor.items() if key in {"worker_id", "worker_attempt", "role"}})
            if actor.get("role") == "sub":
                row["worker_id"] = actor.get("worker_id", actor.get("agent_id"))
            self._retain(row)
            if view == "activity" and self.on_activity is not None:
                self.on_activity(row)
            if self.log_output and view != "raw" and not FILE_LOG_DEFERRED.get():
                from ucagent.util.log import write_event_log
                write_event_log(original_text, view=view, level=level)

    def read(self, view, *, after=None, generation=None, limit=200, tail=False,
             worker_id=None, worker_attempt=None):
        """Return a detached page; reset stale generations and explicitly report lost history."""
        if view not in {*self._rows, "combined"} or not 1 <= limit <= 1000 or (after is not None and after < 0):
            raise ValueError("Invalid event view, cursor or page limit")
        with self._lock:
            reset = generation is not None and generation != self.generation
            if reset:
                after = None
            views = ("activity", "system") if view == "combined" else (view,)
            rows = sorted((row for name in views for row in self._rows[name]
                           if _worker_matches(row, worker_id, worker_attempt)), key=lambda row: row["id"])
            last = max(self._last[name] for name in views)
            evicted = max(self._evicted[name] for name in views)
            if tail:
                selected = []
            elif after is None:
                selected = rows[-limit:]
            else:
                selected = [row for row in rows if row["id"] > after][:limit]
            has_more = bool(selected and rows and selected[-1]["id"] < rows[-1]["id"])
            cursor = selected[-1]["id"] if has_more else last
            return {"generation": self.generation, "data": [copy.deepcopy(row) for row in selected],
                    **({"client_id": self.identity["client_id"]} if self.identity.get("client_id") else {}),
                    "cursor": cursor, "reset": reset,
                    "gap": not tail and (evicted > (after or 0) or
                                          (after is None and len(rows) > limit)),
                    "has_more": has_more,
                    "system_notice": dict(self._notice) if self._notice else None}
