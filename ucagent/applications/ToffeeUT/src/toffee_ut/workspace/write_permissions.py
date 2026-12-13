"""Enforce the task write policy on workspace files and directory trees."""
from pathlib import Path

from ucagent.util.file_policy import deepest_matching_write_entry, is_file_writeable, wildcard_entry_overlaps

from .paths import local_path


def require_writable(workspace, cfg, paths, *, tree=False):
    """Check both link names and resolved targets, including protected output descendants."""
    root = Path(workspace).resolve()
    protected = list(cfg.get_value("un_write_dirs", []))
    writable = list(cfg.get_value("write_dirs", []))
    for path in paths:
        relative = path.relative_to(root).as_posix()
        local_path(root, relative)
        for name in {relative, path.resolve().relative_to(root).as_posix()}:
            allowed, reason = is_file_writeable(name, protected, writable)
            if not allowed:
                raise ValueError(reason)
            if tree:
                write_depth, _ = deepest_matching_write_entry(name, writable)
                for entry in protected:
                    if len(Path(entry).parts) > write_depth and wildcard_entry_overlaps(entry, name):
                        if not is_file_writeable(entry, protected, writable)[0]:
                            raise ValueError(f"Output directory {name} overlaps protected path {entry}")
