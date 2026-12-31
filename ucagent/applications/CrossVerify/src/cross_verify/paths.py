"""Restrict artifact access to original workspace paths."""

from pathlib import Path

from ucagent.util.file_policy import is_file_writeable, resolve_workspace_path


def direct_path(root, relative):
    path = Path(resolve_workspace_path(str(root), relative, allow_workspace=False))
    if path != path.resolve():
        raise ValueError(f"{relative}: use a direct workspace path without symbolic links")
    return path


def writable_path(root, relative, cfg):
    path = direct_path(root, relative)
    allowed, reason = is_file_writeable(relative, list(cfg.get_value("un_write_dirs", [])),
                                       list(cfg.get_value("write_dirs", [])))
    if not allowed:
        raise ValueError(reason)
    return path
