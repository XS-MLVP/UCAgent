"""Record the exact workspace files installed by resource preparation."""
from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path

from .file_policy import normalize_relative_path
from .persistence import atomic_json


def guide_cache_path(value: str) -> str:
    """Use the same workspace-relative directory for copying, indexing and refresh."""
    relative = normalize_relative_path(value)
    if (value != value.strip() or "\x00" in value or "\\" in value or ".." in Path(value).parts
            or Path(relative).parts[0] == ".ucagent"):
        raise ValueError("guide_doc.path must specify a relative directory outside .ucagent without '..'")
    return relative


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def asset_paths(workspace: Path, target: Path) -> list[Path]:
    """Inspect a cache before changing permissions, copying or removing files.

    Traverse explicitly so unreadable directories cannot disappear from validation.
    A hard link would propagate a write or chmod to a file outside the cache.
    """
    current = workspace
    for part in target.relative_to(workspace).parts:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            return []
        if stat.S_ISLNK(mode):
            raise ValueError(f"Asset paths must not contain symbolic links: {current}")
        if not stat.S_ISDIR(mode):
            raise ValueError(f"Expected an asset directory: {current}")

    paths = [target]
    directories = [target]
    while directories:
        for path in directories.pop().iterdir():
            entry = path.lstat()
            if stat.S_ISLNK(entry.st_mode):
                raise ValueError(f"Asset paths must not contain symbolic links: {path}")
            if stat.S_ISDIR(entry.st_mode):
                directories.append(path)
            elif not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                raise ValueError(f"Expected a regular asset file without hard links: {path}")
            paths.append(path)
    return paths


class CopiedAssets:
    """Only copy operations establish ownership. Existing user files never do."""

    def __init__(self, workspace):
        self.workspace = Path(workspace).resolve()
        self.record = self.workspace / ".ucagent/copied_assets.json"
        self.files = {}
        self.guide = None
        if self.record.is_symlink() or self.record.parent.is_symlink():
            raise ValueError("Copied asset metadata must not be a symlink")
        if self.record.exists():
            data = json.loads(self.record.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or set(data) != {"guide", "files"}:
                raise ValueError(f"Invalid copied asset inventory: {self.record}")
            self.guide = guide_cache_path(data["guide"])
            files = data["files"]
            if not isinstance(files, dict) or not all(
                normalize_relative_path(key) == key and isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
                for key, value in files.items()
            ):
                raise ValueError(f"Invalid copied asset inventory: {self.record}")
            self.files = files

    def copied(self, destination):
        """Record installed bytes, including replacements on subsequent launches."""
        path = Path(destination).resolve(strict=True)
        self.files[path.relative_to(self.workspace).as_posix()] = _digest(path)

    def save(self):
        atomic_json(self.record, {"guide": guide_cache_path(self.guide), "files": self.files}, private=True)

    def check_tree(self, target: Path):
        """Refuse unexpected or changed entries before deleting either cache."""
        for path in asset_paths(self.workspace, target):
            if path.is_dir():
                continue
            relative = path.relative_to(self.workspace).as_posix()
            if not path.is_file() or self.files.get(relative) != _digest(path):
                raise ValueError(f"Untracked or modified asset: {relative}. Preserve it outside the cache first.")

    def forget_tree(self, target: Path):
        prefix = target.relative_to(self.workspace).as_posix() + "/"
        self.files = {key: value for key, value in self.files.items() if not key.startswith(prefix)}
