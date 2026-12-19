"""Atomic JSON storage and process leases for single-writer runtime directories."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time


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


@contextmanager
def directory_scope(path, *, exclusive=False, create=True):
    """Protect a directory from deletion while any cooperating descendant is in use.

    Shared ancestor locks admit independent siblings. Cleanup takes an exclusive
    lock on its root. Directory inodes keep this gate outside the files being
    deleted, without leaving lock files outside a project.
    """
    path = Path(path).resolve()
    descriptors = []
    try:
        for directory in (*reversed(path.parents), path):
            if create:
                directory.mkdir(exist_ok=True)
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            descriptors.append(fd)
            mode = fcntl.LOCK_EX if exclusive and directory == path else fcntl.LOCK_SH
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError(
                    f"Workspace is in use: {directory}; stop its controllers and tasks before cleaning or retry after cleanup"
                ) from error
            # An open directory may have been removed/replaced before flock.
            if not os.path.samestat(os.fstat(fd), directory.stat()):
                raise RuntimeError(f"Workspace changed during access: {directory}; retry the operation")
        yield path
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


class DirectoryLease:
    """Hold an OS lock until all writers owned by this process have drained."""

    def __init__(self, path, *, timeout=0):
        """Fail fast for controllers, waiting only for explicitly short-lived writer leases."""
        path = Path(path)
        self._scope = directory_scope(path.parent)
        self._scope.__enter__()
        try:
            self.stream = path.open("a+")
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as error:
                    if not timeout:
                        raise RuntimeError(f"Directory already has an active controller: {path.parent}") from error
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for writer lock: {path}") from error
                    time.sleep(.01)
        except BaseException:
            if hasattr(self, "stream"):
                self.stream.close()
            self._scope.__exit__(None, None, None)
            raise

    def close(self):
        """Release the lease without unlinking an inode another process may be locking."""
        if not self.stream.closed:
            fcntl.flock(self.stream, fcntl.LOCK_UN)
            self.stream.close()
            self._scope.__exit__(None, None, None)
