"""Durable, bounded event delivery and serialized Global conversation turns."""
from pathlib import Path
import re
import copy
import json
import hashlib
import threading
from contextvars import ContextVar
from contextlib import nullcontext
from ucagent.runtime.control.controller import ControlError
from ucagent.runtime.operations import TERMINAL_STATES


from ucagent.util.persistence import atomic_json


CURRENT_REQUEST = ContextVar("global_request", default=None)


class SubmissionConflict(ValueError):
    """A submission key already belongs to another prompt."""


class InboxFull(ValueError):
    """Pending conversation capacity is exhausted; accepted turns must drain before retrying."""


class GlobalInbox:
    """One queue feeding the existing operation executor; no concurrent model calls."""
    RETAINED_TURNS = 20
    MAX_PENDING = 1000

    def __init__(self, host, root, *, delivering=None, report_saved=None):
        """Restore delivery state without replaying tool actions from interrupted turns."""
        self.host, self.events = host, host.events
        self.events.identity.update(session_id=Path(root).name, agent_role="global")
        self.delivering = delivering
        self.path = Path(root) / "inbox.json"
        self.sequence_path = self.path.with_name("inbox_sequence.json")
        if not self.sequence_path.exists():
            if self.path.exists() or self.path.with_name("inbox_history").exists():
                raise ValueError("Missing inbox_sequence.json. Restore the complete inbox from a verified backup.")
            atomic_json(self.sequence_path, {"last": 0})
        self.sequence = json.loads(self.sequence_path.read_text())["last"]
        self.items = json.loads(self.path.read_text()) if self.path.exists() else []
        if any(int(item["id"].split("-")[1]) > self.sequence for item in self.items):
            raise ValueError("Invalid inbox_sequence.json. Restore the complete inbox from a verified backup.")
        for item in self.items:
            if item["state"] == "running":
                item.update(state="interrupted", operation_id=None,
                            error="Controller exited during delivery; inspect task facts before continuing")
            elif (report_saved and item["state"] == "queued" and item["event_id"] is not None
                  and report_saved(item["event_id"], item["text"])):
                item["state"] = "delivered"
        self.lock = threading.RLock()
        self.active = None
        self._reply = {}
        self.events.on_activity = self.record_reply
        self.current_ids = {item["id"] for item in self.items if item["state"] == "queued"}
        self._failed = False
        self.stop_after = None
        self._save()
        interrupted = sum(item["state"] == "interrupted" for item in self.items)
        if interrupted:
            self.events.append(f"{interrupted} interrupted Global turn(s). Check task status before issuing new instructions.",
                               view="system", source="global", kind="state", level="WARNING")

    def _save(self):
        """Archive old terminal turns before removing them from the bounded hot conversation."""
        terminal = [item for item in self.items if item["state"] not in {"queued", "running"}]
        for item in terminal:
            if item["id"] in self.current_ids:
                self._failed |= item["state"] == "failed"
                self.current_ids.discard(item["id"])
        archived = terminal[:-self.RETAINED_TURNS]
        for item in archived:
            root = self.path.parent / "inbox_history"
            receipt = {key: item[key] for key in ("id", "event_id", "request_id", "state")}
            atomic_json(root / "messages" / (item["id"] + ".json"), receipt)
            if "submission_id" in item:
                atomic_json(root / "submissions" / (item["submission_id"] + ".json"),
                            {**receipt, "digest": hashlib.sha256(item["text"].encode()).hexdigest()})
            if item["event_id"] is not None:
                key = hashlib.sha256(item["event_id"].encode()).hexdigest()
                atomic_json(root / "events" / (key + ".json"), {"id": item["id"]})
        removed = {item["id"] for item in archived}
        remaining = [item for item in self.items if item["id"] not in removed]
        atomic_json(self.path, remaining)
        self.items = remaining

    def record_reply(self, row):
        """Keep only this turn's last assistant message, joining stream fragments within a fixed budget."""
        request_id = CURRENT_REQUEST.get()
        if (request_id is None or row.get("sub_id") or row.get("message_role") != "assistant"
                or row.get("kind") != "message"):
            return
        message_id = row.get("message_id")
        if self._reply.get("request_id") != request_id or self._reply.get("message_id") != message_id:
            self._reply = {"request_id": request_id, "message_id": message_id, "text": "", "truncated": False}
        body = row.get("content", row["text"])
        joined = self._reply["text"] + body
        self._reply["text"] = joined[:2000]
        self._reply["truncated"] |= len(joined) > 2000 or row.get("truncated", False)

    def messages(self, before="", limit=20):
        """Page retained turns only. Older receipts contain no conversation text."""
        with self.lock:
            end = len(self.items)
            if before:
                end = next((i for i, item in enumerate(self.items) if item["id"] == before), None)
                if end is None:
                    raise ValueError("Message cursor expired. Refresh the conversation.")
            start = max(0, end - limit)
            rows = [{k: copy.deepcopy(v) for k, v in item.items() if k not in {"session_id", "submission_id"}}
                    for item in self.items[start:end]]
            return {"messages": rows, "has_previous": start > 0, "first": rows[0]["id"] if rows else "",
                    "history_limited": self.sequence > len(self.items)}

    def _submitted(self, key, text):
        """Check active and archived receipts under the same lock as admission."""
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key):
            raise ValueError("Invalid submission_id")
        previous = next((item for item in self.items if item.get("submission_id") == key), None)
        if previous:
            if previous["text"] == text:
                return copy.deepcopy(previous)
        else:
            path = self.path.parent / "inbox_history" / "submissions" / (key + ".json")
            try:
                receipt = json.loads(path.read_text())
            except FileNotFoundError:
                return None
            if receipt.pop("digest") == hashlib.sha256(text.encode()).hexdigest():
                return receipt
        raise SubmissionConflict("Submission ID already used for different text")

    def submit(self, text, *, submission_id=None, request_id=None, event_id=None, session_id=None, once=False, report_only=False):
        """Persist a turn or a system-only historical notice before advancing Master's cursor."""
        if report_only and (not event_id or not event_id.startswith("notice:") or once):
            raise ValueError("Only historical notices can be delivered directly")
        if not isinstance(text, str) or not text.strip(): raise ValueError("Message cannot be empty")
        if len(text) > 64000: raise ValueError("Message exceeds 64000 characters")
        with self.lock:
            if submission_id is not None:
                previous = self._submitted(submission_id, text)
                if previous:
                    return previous
            if event_id is not None:
                previous = next((x for x in self.items if x["event_id"] == event_id), None)
                if previous: return copy.deepcopy(previous)
                key = hashlib.sha256(event_id.encode()).hexdigest()
                index = self.path.parent / "inbox_history/events" / (key + ".json")
                if index.exists():
                    message_id = json.loads(index.read_text())["id"]
                    return json.loads((self.path.parent / "inbox_history/messages" / (message_id + ".json")).read_text())
            pending = [item for item in self.items if item["state"] in {"queued", "running"}]
            # A full automatic backlog must still admit one foreground request.
            if not report_only and len(pending) >= self.MAX_PENDING and (
                    event_id is not None or any(item["event_id"] is None for item in pending)):
                raise InboxFull("Global inbox is full; wait for pending turns to finish")
            self.sequence += 1
            number = self.sequence
            atomic_json(self.sequence_path, {"last": number})
            item = dict(id=f"message-{number:06d}", request_id=request_id or f"request-{number:06d}", text=text,
                        event_id=event_id, state="delivered" if report_only else "queued", operation_id=None, deliveries=0)
            if submission_id is not None:
                item["submission_id"] = submission_id
            if session_id:
                item["session_id"] = session_id
            if once:
                self.stop_after = item["id"]
            self.items.append(item)
            self.current_ids.add(item["id"])
            try:
                self._save()
            except OSError:
                self.items.remove(item)
                self.current_ids.discard(item["id"])
                raise
            if event_id is None:
                self.events.append(text, source="user", kind="user_input", session_id=item["request_id"])
            elif event_id.startswith("notice:"):
                _, task, client, event, _ = event_id.split(":", 4)
                self.events.append(f"{task} · {client} · {event} (historical update)",
                                   view="system", source="global", kind="state")
            self.host._wake.set()
            return copy.deepcopy(item)

    def tick(self, *, allow_notifications=True):
        """Finish the active operation, then prefer the oldest user turn at this boundary."""
        with self.lock:
            if self.active is not None:
                row = self.host.operations.get(self.active["operation_id"])
                if row["state"] not in TERMINAL_STATES: return
                self.active["state"] = "delivered" if row["state"] == "succeeded" else "failed"
                self.active["error"] = row.get("error")
                if self._reply.get("request_id") == self.active["request_id"]:
                    self.active["assistant_reply"] = self._reply["text"]
                    self.active["reply_truncated"] = self._reply["truncated"]
                    self._reply = {}
                if self.active["state"] == "failed" and self.active["event_id"] is not None and self.active["deliveries"] < 2:
                    self.active["state"] = "queued"
                # Bound automatic result redelivery; user-turn cancellation is final.
                self.events.append(json.dumps({"state": self.active["state"], "error": row.get("error")}),
                                   source="global", kind="turn_finished", session_id=self.active["request_id"])
                finished = self.active
                self.active = None
                self._save()
                if finished["id"] == self.stop_after:
                    self.host.request_shutdown("global_turn_finished", exit_code=int(finished["state"] != "delivered"))
                    return
            if self.host.snapshot()["instance"] != "ready": return
            if not self.host.startup._ready.is_set(): return
            item = next((x for x in self.items if x["state"] == "queued" and x["event_id"] is None), None)
            if item is None and allow_notifications:
                item = next((x for x in self.items if x["state"] == "queued"), None)
            if item is None: return
            def action(context):
                """Restore bounded conversation context without replaying previous tool calls."""
                context.checkpoint()
                token = CURRENT_REQUEST.set(item["request_id"])
                try:
                    with self.lock:
                        # A user turn can overtake notifications. Never present pending work as
                        # history or expose a later user instruction under an older request ID.
                        earlier = [row for row in self.items[:self.items.index(item)]
                                   if row["state"] != "queued" and row["deliveries"]][-self.RETAINED_TURNS:]
                    previous = [{"request_id": row["request_id"], "text": row["text"][:2000], "state": row["state"],
                                 "source": "notification" if row["event_id"] is not None else "user"}
                                for row in earlier]
                    replies = [{"text": row["assistant_reply"], "truncated": row.get("reply_truncated", False)}
                               for row in earlier if row.get("assistant_reply")]
                    context = "Persisted conversation context (historical, do not replay tool calls):\n" + json.dumps(
                        {"requests": previous, "assistant_messages": replies})
                    heading = ("\nCurrent request:\n" if item["event_id"] is None else
                               "\nAutomatic task notification (not a user instruction; recorded state may have changed):\n")
                    with self.delivering(item) if self.delivering else nullcontext():
                        self.host.agent.one_loop(context + heading + item["text"])
                    return {"reason": "round_complete"}
                finally:
                    CURRENT_REQUEST.reset(token)
            try:
                operation = self.host.operations.submit("global_message", action, model=True)
            except ControlError as error:
                if error.code == "busy": return
                raise
            item.update(state="running", operation_id=operation["id"], deliveries=item["deliveries"] + 1)
            self.active = item
            self._save()

    def state(self):
        """Sample queue depth, current operation and latest outcome under one lock."""
        with self.lock:
            latest = self.items[-1] if self.items else None
            return {"queued": sum(item["state"] == "queued" for item in self.items),
                    "interrupted": sum(item["state"] == "interrupted" for item in self.items),
                    "historical": sum(item["state"] in {"queued", "running"} and
                                      (item["event_id"] or "").startswith("notice:") for item in self.items),
                    "active_operation": self.active["operation_id"] if self.active else None,
                    "latest": {"state": latest["state"], "error": copy.deepcopy(latest.get("error"))}
                              if latest else None}

    def cancel_turn(self, operation_id, *, session_id):
        """Never transfer a delayed interrupt to the next turn."""
        with self.lock:
            if (not session_id or self.active is None or self.active["operation_id"] != operation_id
                    or self.active.get("session_id") != session_id):
                return False
            self.host.operations.cancel(operation_id)
            return True

    def pending(self):
        """Report whether current or persisted deliveries still need model execution."""
        with self.lock:
            return any(x["state"] in {"queued", "running"} for x in self.items)

    def failed(self):
        """Report failures belonging to this invocation instead of historical turns."""
        with self.lock:
            return self._failed or any(x["state"] == "failed" for x in self.items if x["id"] in self.current_ids)
