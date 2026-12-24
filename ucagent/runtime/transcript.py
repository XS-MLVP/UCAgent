"""Bounded execution transcripts, independent of optional operator text logs."""
import json
import os
import re
from pathlib import Path

from ucagent.util.redaction import REDACTED, redact_config


def event_channel(event):
    """Classify producer metadata before paging, excluding transport diagnostics and echoes."""
    source, kind = event.get("source"), event.get("kind")
    if event["view"] == "raw" or source == "http":
        return None
    if event["view"] == "system":
        return "console"
    if event.get("agent_role") == "global":
        if event.get("task_id") or event.get("scope", "instance") != "instance":
            return None
        if (source == "user" and kind == "user_input") or (
                source in {"model", "backend"} and kind in {"message", "reasoning"}
                and event.get("message_role") not in {"user", "system", "tool", "tool_call"}):
            return "message"
        return "console" if source in {"command", "runtime", "stage", "service"} else None
    if kind != "log" and (event.get("message_role") or (source in {"model", "backend", "user", "tool"}
            and kind in {"message", "reasoning", "user_input", "call", "result", "tool_detail"})):
        return "message"
    return "console"


_CREDENTIAL = re.compile(r"""(?ix)(?:\b(?:password|passwd|secret|authorization|(?:api|access|private)[_-]?key|token)\b["']?\s*[:=]|--(?:password|passwd|token|api-key|access-key|key)(?:\s+|=)|://[^/\s]+@)""")


def public_text(text):
    """Withhold credential-bearing records, including quoted values and command flags."""
    return REDACTED + "\n" if _CREDENTIAL.search(text) else text


def failure_message(error):
    """Expose one bounded diagnostic without tracebacks, raw model input or secrets."""
    from pydantic import ValidationError
    if isinstance(error, ValidationError):
        problem = error.errors(include_input=False, include_context=False, include_url=False)[0]
        return f"Invalid {'.'.join(map(str, problem['loc'])) or 'configuration'} ({problem['type']})"[:500]
    line = next((s.strip() for s in str(error).splitlines() if s.strip()), "")
    if (not line or line.startswith(("Traceback ", 'File "')) or public_text(line) != line
            or re.search(r"(?i)\b[\w.-]*_(?:token|secret|password|api_key|access_key)\b|\bbearer\s", line)):
        return "Diagnostic withheld. Check the execution settings and private logs."
    return "".join(c for c in redact_config(line) if c.isprintable())[:500]


def record_failure(task, phase, error, next_action):
    """Keep the first cause and execution identity independent of receipt settlement."""
    if not task.get("error"):
        task["error"] = failure_message(error)
    task.setdefault("failure", {"phase": phase, "client_id": task["client_id"],
                                "message": task["error"], "next_action": next_action})
    return task["error"]


def command_receipt(command, line, result):
    """Render shared command receipts without publishing service credentials or configuration."""
    if command in {"cmd_api_start", "master_api_start", "connect_master_to", "config_detail", "show_web_session", "terminal_api_start"}:
        return command + " " + REDACTED + "\n", None
    data = redact_config(result)
    value = json.dumps(data, ensure_ascii=False, default=str)
    text = f"ucagent> {line}\n{value}\n"
    if _CREDENTIAL.search(text):
        return REDACTED + "\n", None
    return text, {"line": line, "result": data}


class Transcript:
    """Keep two rotating segments per display channel under one execution identity."""

    def __init__(self, directory, generation, *, segment_bytes=2**20):
        """Create private files only for a newly launched owner."""
        self.root = Path(directory)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.generation = generation
        self.segment_bytes = segment_bytes
        for channel in ("message", "console"):
            self._start(channel, 0)

    def _start(self, channel, dropped):
        """Record the eviction boundary even when a segment contains no more rows."""
        path = self.root / (channel + ".jsonl")
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
            print(json.dumps({"generation": self.generation, "dropped": dropped}), file=stream)

    def write(self, channel, event):
        """Append under the event buffer lock, rotating without rewriting old messages."""
        path = self.root / (channel + ".jsonl")
        if path.stat().st_size >= self.segment_bytes:
            path.replace(path.with_suffix(".previous"))
            self._start(channel, event["id"] - 1)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")


def saved_events(directory, view, **selection):
    """Use the live pagination contract for a retained, immutable execution."""
    from ucagent.runtime.events import EventBuffer
    if view not in {"message", "console", "combined"}:
        raise ValueError("Select message, console or combined")
    buffer = EventBuffer(max_bytes=4 * 2**20)
    found = False
    for channel in (("message", "console") if view == "combined" else (view,)):
        current = Path(directory) / (channel + ".jsonl")
        for path in (current.with_suffix(".previous"), current):
            if not path.exists():
                continue
            with path.open(encoding="utf-8") as stream:
                header = json.loads(next(stream))
                if not found:
                    buffer.generation = header["generation"]
                    found = True
                if buffer.generation != header["generation"]:
                    raise ValueError("Mixed transcript generations")
                dropped = header["dropped"] if path != current or not current.with_suffix(".previous").exists() else 0
                for line in stream:
                    event = json.loads(line)
                    buffer.restore(channel, event, dropped)
    if not found:
        return {"available": False, "data": [], "cursor": selection.get("after") or 0, "has_more": False,
                "message": "No transcript was saved for this execution."}
    return {"available": True, **buffer.read(view, **selection)}
