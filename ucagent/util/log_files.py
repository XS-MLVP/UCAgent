"""Bounded text log files and deterministic per-Agent output paths."""

import logging
import logging.handlers
from pathlib import Path
from urllib.parse import quote

from ucagent.util.output import AGENT_ACTOR

LOG_BYTES = 10 * 1024 * 1024
LOG_BACKUPS = 5
SYSTEM_LOG = "ucagent-log.log"
MESSAGE_LOG = "ucagent-msg.log"


def task_log_settings(workspace, task_id, options):
    """Only the selected names enter the Super's per-execution directory."""
    base = Path(workspace)
    return {"run_id": task_id,
            "system": str(base / Path(options.get("log_file") or SYSTEM_LOG).name),
            "messages": str(base / Path(options.get("msg_file") or MESSAGE_LOG).name)}


def sub_log_path(base, sub_id, attempt):
    """Keep a sub's exact identity in one safe component below its Super log root."""
    if not isinstance(sub_id, str) or not sub_id or type(attempt) is not int or attempt < 1:
        raise ValueError("A Sub log requires a sub ID and positive attempt")
    base = Path(base).absolute()
    target = base.parent / "sub" / ("sub-" + quote(sub_id, safe="")) / f"attempt-{attempt}" / base.name
    if not target.resolve().is_relative_to(base.parent.resolve()):
        raise ValueError("Sub log path escapes its Super log directory")
    return target


def super_log_files(settings, workspace, client_id):
    """Derive one execution's files from trusted absolute launch paths."""
    if not settings:
        return {}
    import re
    root = Path(workspace)
    if not root.is_absolute():
        raise ValueError("Invalid workspace identity")
    for value in (settings["run_id"], client_id):
        if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]+", value) is None:
            raise ValueError("Invalid log execution identity")
    result = {}
    for channel in ("system", "messages"):
        base = Path(settings[channel])
        if not base.is_absolute():
            raise ValueError("Launch log paths must be absolute")
        target = root / "log" / settings["run_id"] / client_id / base.name
        if not target.resolve().is_relative_to(root.resolve()):
            raise ValueError("Super log path escapes its launch log directory")
        result[channel] = str(target)
    if Path(result["system"]).resolve() == Path(result["messages"]).resolve():
        raise ValueError("System and message logs must use different files")
    return result


def log_source_exclusions(settings):
    """Exclude owned log files/rotations and child trees without hiding neighboring DUT inputs."""
    if not settings:
        return []
    paths = []
    for channel in ("system", "messages"):
        path = Path(settings[channel]).resolve()
        paths.extend([path, *(Path(str(path) + f".{index}") for index in range(1, LOG_BACKUPS + 1))])
    return paths


class BoundedFileHandler(logging.handlers.RotatingFileHandler):
    """Rotate by actual UTF-8 bytes, including records larger than a whole file."""

    def __init__(self, path, *, max_bytes=LOG_BYTES, backups=LOG_BACKUPS):
        """Open one append-only text target with a bounded rotation window."""
        if max_bytes < 4:
            raise ValueError("Log file budget must fit a UTF-8 character")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        super().__init__(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")

    def emit(self, record):
        """Split formatted text at character boundaries without inventing newlines."""
        data = (self.format(record) + getattr(record, "end", "\n")).encode("utf-8", errors="replace")
        while data:
            self.stream.flush()
            room = self.maxBytes - self.stream.tell()
            chunk = data[:max(0, room)].decode("utf-8", errors="ignore")
            if not chunk:
                self.doRollover()
                continue
            self.stream.write(chunk)
            self.stream.flush()
            data = data[len(chunk.encode("utf-8")):]


class AgentFileHandler(logging.Handler):
    """Route same-process Subs to separate handlers under the owning Super file."""

    def __init__(self, path, *, formatter=None):
        """Open the parent's file before accepting any sub execution."""
        super().__init__()
        self.baseFilename = str(Path(path).resolve())
        self.setFormatter(formatter)
        self.targets = {}
        self.targets[None] = self._open(self.baseFilename)

    def _open(self, path):
        """Apply the channel's existing text format to each independent file."""
        handler = BoundedFileHandler(path)
        handler.setFormatter(self.formatter)
        return handler

    def emit(self, record):
        """Use actor context, never display prefixes, to select a file under our lock."""
        actor = AGENT_ACTOR.get() or {}
        key = ((actor["sub_id"], actor.get("sub_attempt", 1)) if actor.get("agent_role") == "sub" else None)
        if key not in self.targets:
            self.targets[key] = self._open(sub_log_path(self.baseFilename, *key))
        self.targets[key].handle(record)

    def close_sub(self, sub_id, attempt):
        """Release a completed sub without retaining one descriptor per past task."""
        with self.lock:
            handler = self.targets.pop((sub_id, attempt), None)
            if handler is not None:
                handler.close()

    def close(self):
        """Flush and release every target after its producers have stopped."""
        with self.lock:
            for handler in self.targets.values():
                handler.close()
            self.targets.clear()
        super().close()


def read_text_log(path, *, backup=0, max_bytes=65536, download=False):
    """Read a bounded tail or expose a specific existing rotation to a trusted caller."""
    if type(backup) is not int or not 0 <= backup <= LOG_BACKUPS or not 1 <= max_bytes <= LOG_BYTES:
        raise ValueError("Invalid log backup or read limit")
    path = Path(str(path) + (f".{backup}" if backup else ""))
    if path.is_symlink():
        raise ValueError("Log files must not be symbolic links")
    try:
        # Open once so a concurrent rollover cannot switch the inode halfway through a tail read.
        with path.open("rb") as stream:
            if download:
                return path
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - max_bytes))
            text = stream.read(max_bytes).decode("utf-8", errors="replace")
    except FileNotFoundError:
        return {"available": False, "reason": "missing", "message": "Log file is missing or has rotated out."}
    return {"available": True, "text": text, "truncated": size > max_bytes, "backup": backup,
            "size": size, "path": str(path)}


class DiagnosticTail:
    """File-like, memory-only process capture for bounded startup diagnostics."""

    def __init__(self, max_chars=16384):
        """Retain only a fixed suffix, independently of process line boundaries."""
        from ucagent.util.text_buffer import TextBuffer
        import threading
        self.buffer = TextBuffer(max_chars=max_chars, max_chunks=128)
        self.lock = threading.Lock()

    def write(self, text):
        """Consume an output chunk without retaining a permanent transcript."""
        with self.lock:
            self.buffer.append(text)
        return len(text)

    def snapshot(self):
        """Read the retained diagnostic suffix without consuming it."""
        with self.lock:
            return self.buffer.snapshot()

    def flush(self):
        """No external resource needs flushing."""

    def close(self):
        """Memory is released with the process runtime owner."""
