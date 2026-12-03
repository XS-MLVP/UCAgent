"""Bounded, independently retained activity, system and raw output transcripts."""

from collections import deque
import copy
import threading
import time
from uuid import uuid4
from pathlib import Path
import json
import os
from ucagent.util.persistence import atomic_json
from ucagent.util.output import AGENT_ACTOR


def _worker_matches(row, worker_id, worker_attempt):
    """None selects all actors; an empty worker ID selects only the parent Agent."""
    return (worker_id is None or (row.get("worker_id") or "") == worker_id) and (
        worker_attempt is None or row.get("worker_attempt", 1) == worker_attempt)


def read_event_archive(path, *, view="combined", after=0, limit=200,
                       worker_id=None, worker_attempt=None):
    """Page one actor, or read its bounded recent tail with after=None, without changing the archive."""
    if (view not in {"combined", "activity", "system", "raw"}
            or (after is not None and after < 0) or not 1 <= limit <= 1000):
        raise ValueError("Invalid event view, cursor or page limit")
    path = Path(path)
    rows = deque(maxlen=limit + 1)
    generation, incomplete, sequence = None, False, 0
    views = {"activity", "system"} if view == "combined" else {view}
    if path.exists():
        offset = 0
        checkpoint = path.with_suffix(path.suffix + ".checkpoint.json")
        if checkpoint.exists():
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            metadata = path.stat()
            if (saved.get("version") != 1 or saved.get("file") != [metadata.st_dev, metadata.st_ino]
                    or not 0 <= saved["offset"] <= metadata.st_size):
                raise ValueError("Event checkpoint does not match its archive")
            if after is not None and after >= saved["sequence"]:
                offset, sequence = saved["offset"], saved["sequence"]
                generation = saved.get("generation")
        with path.open("rb") as stream:
            stream.seek(offset)
            for line in stream:
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeDecodeError) as error:
                    if line.endswith(b"\n"):
                        raise ValueError("Corrupt event archive record") from error
                    incomplete = True
                    break
                if (not isinstance(row, dict) or not isinstance(row.get("id"), int)
                        or row["id"] <= sequence or row.get("view") not in {"activity", "system", "raw"}
                        or not isinstance(row.get("text"), str)):
                    raise ValueError("Invalid or non-monotonic event archive record")
                sequence, generation = row["id"], row.get("generation")
                if (row["view"] in views and row["id"] > (after or 0)
                        and _worker_matches(row, worker_id, worker_attempt)):
                    rows.append(row)
                    if after is not None and len(rows) > limit:
                        break
    has_more = after is not None and len(rows) > limit
    selected = list(rows)[-limit:] if after is None else list(rows)[:limit]
    # Once a scoped scan reaches EOF, advance past unrelated actors too. Otherwise
    # every poll of a finished Sub would scan the same later parent events again.
    cursor = (sequence if not has_more and (worker_id is not None or after is None)
              else selected[-1]["id"] if selected else after or 0)
    result = {"data": selected, "generation": generation,
              "cursor": max(cursor, after or 0), "gap": incomplete or (after is None and len(rows) > limit),
              "reset": False, "has_more": has_more}
    if incomplete:
        result["archive_warning"] = "Incomplete final event; preserved in the archive for writer recovery"
    return result


class EventBuffer:
    """Retain chunk events with restart-aware cursors and per-view eviction markers."""

    def __init__(self, *, max_records=10000, max_bytes=1024 * 1024):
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
        self._archive = None
        self._checkpoint_sequence = 0
        self.identity = {}

    def archive(self, path, **identity):
        """Persist the same event schema and generation without a second message transport."""
        with self._lock:
            target = Path(path)
            if self._archive is not None:
                if self._archive != target or self.identity != identity:
                    raise ValueError("Event archive is already attached to another identity")
                return
            pending = sorted((row for rows in self._rows.values() for row in rows), key=lambda row: row["id"])
            self._rows = {view: deque() for view in self._rows}
            self._sizes = dict.fromkeys(self._rows, 0)
            self._last = dict.fromkeys(self._rows, 0)
            self._evicted = dict.fromkeys(self._rows, 0)
            self._sequence = 0
            self._notice = None
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch(exist_ok=True)
            checkpoint_path = target.with_suffix(target.suffix + ".checkpoint.json")
            offset = 0
            if checkpoint_path.exists():
                checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                metadata = target.stat()
                if (checkpoint.get("version") != 1 or checkpoint.get("identity") != identity
                        or checkpoint.get("file") != [metadata.st_dev, metadata.st_ino]
                        or not 0 <= checkpoint["offset"] <= metadata.st_size):
                    raise ValueError("Event checkpoint does not match its archive; preserve both for recovery")
                offset, self._sequence = checkpoint["offset"], checkpoint["sequence"]
                self._last, self._evicted = checkpoint["last"], checkpoint["evicted"]
                self._notice = checkpoint["notice"]
                for row in checkpoint["rows"]:
                    self._retain(row)
            recovered = None
            with target.open("r+b") as stream:
                stream.seek(offset)
                while True:
                    start = stream.tell()
                    line = stream.readline()
                    if not line:
                        break
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeDecodeError) as error:
                        if line.endswith(b"\n"):
                            raise ValueError(f"Corrupt event archive record at byte {start}: {error}") from error
                        # Only an incomplete final write is recoverable; preserve its exact bytes first.
                        recovered = target.with_name(target.name + ".damaged-" + uuid4().hex)
                        with recovered.open("xb") as backup:
                            backup.write(line)
                            backup.flush()
                            os.fsync(backup.fileno())
                        stream.seek(start)
                        stream.truncate()
                        stream.flush()
                        os.fsync(stream.fileno())
                        break
                    if (not isinstance(row, dict) or not isinstance(row.get("id"), int)
                            or row["id"] <= self._sequence or row.get("view") not in self._rows
                            or not isinstance(row.get("text"), str)):
                        raise ValueError(f"Invalid or non-monotonic event archive record at byte {start}")
                    self._sequence = row["id"]
                    self._retain(row)
                    if not line.endswith(b"\n"):
                        # A complete JSON object lacking only its newline is still a valid event.
                        stream.write(b"\n")
                        stream.flush()
                        os.fsync(stream.fileno())
            self._archive = target
            self.identity = identity
            # Startup output precedes archive attachment; keep it after restored history.
            for row in pending:
                self._sequence += 1
                row.update(identity, id=self._sequence, generation=self.generation)
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                self._retain(row)
            if recovered:
                self.append(f"Recovered an incomplete final event; damaged bytes preserved at {recovered.name}",
                            view="system", source="runtime", kind="archive_recovery", level="WARNING")
            self._checkpoint()

    def _checkpoint(self):
        """Persist retained views and a durable byte cursor so reopen reads only the unchecked tail."""
        with self._archive.open("rb") as stream:
            os.fsync(stream.fileno())
            metadata = os.fstat(stream.fileno())
        atomic_json(self._archive.with_suffix(self._archive.suffix + ".checkpoint.json"), {
            "version": 1, "identity": self.identity, "generation": self.generation, "file": [metadata.st_dev, metadata.st_ino],
            "offset": metadata.st_size, "sequence": self._sequence,
            "last": self._last, "evicted": self._evicted, "notice": self._notice,
            "rows": sorted((row for rows in self._rows.values() for row in rows), key=lambda row: row["id"])})
        self._checkpoint_sequence = self._sequence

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
            if self._archive:
                with self._archive.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({**row, "view": view, "generation": self.generation}, ensure_ascii=False) + "\n")
            self._retain(row)
            if self._archive and self._sequence - self._checkpoint_sequence >= 256:
                self._checkpoint()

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
