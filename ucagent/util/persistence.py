"""Atomic JSON storage and process leases for single-writer runtime directories."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import tempfile


def atomic_json(path, value, *, private=False):
    """Replace a JSON document only after its contents have reached stable storage."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if not private and path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class DirectoryLease:
    """Hold an OS lock until all writers owned by this process have drained."""

    def __init__(self, path):
        """Acquire without waiting; PID files or elapsed time never establish ownership."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = path.open("a+")
        try:
            fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.stream.close()
            raise RuntimeError(f"Directory already has an active controller: {path.parent}") from error

    def close(self):
        """Release the lease without unlinking an inode another process may be locking."""
        if not self.stream.closed:
            fcntl.flock(self.stream, fcntl.LOCK_UN)
            self.stream.close()
