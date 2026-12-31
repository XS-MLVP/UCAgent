"""Review the first run and validate a new run after testbench repairs."""

from hashlib import file_digest
import os
from pathlib import Path
from threading import Lock

_STAGE = "repair_uvm_run"
_PROTECTED = ("testplan.yaml", "testbench.yaml", "run.yaml")
_SOURCE_SUFFIXES = {".sv", ".svh", ".v", ".vh"}
_OUTPUT_DIRS = {Path("runs"), Path("tb"), Path(".uniuvm/sync-builds")}
_lock = Lock()


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _source_state(project: Path) -> dict[str, str]:
    state = {}
    for directory, folders, filenames in os.walk(project):
        relative = Path(directory).relative_to(project)
        folders[:] = [
            name for name in folders
            if name not in {"__pycache__", ".git", "generated", "preview"}
            and (relative / name) not in _OUTPUT_DIRS
        ]
        for filename in filenames:
            path = Path(directory) / filename
            if (path.suffix in _SOURCE_SUFFIXES or filename == "agent.yaml") and path.is_file():
                state[path.relative_to(project).as_posix()] = _digest(path)
    return state


def _protected_state(project: Path) -> dict[str, str]:
    return {name: _digest(project / name) for name in _PROTECTED}
