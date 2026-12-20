"""Safely remove one stopped workspace for the clean-workspace CLI."""
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import shutil

from ucagent.util.persistence import directory_scope
from ucagent.util.workspace_identity import read_workspace_identity


def _workspace_path(workspace):
    """Validate deletion boundaries before inspecting workspace contents."""
    if workspace is None or not str(workspace).strip():
        raise ValueError("workspace must be a non-empty path")
    supplied = Path(os.path.abspath(Path(workspace).expanduser()))
    if any(path.is_symlink() for path in (supplied, *supplied.parents)):
        raise ValueError(f"Workspace path must not contain symlinks: {supplied}")
    root = supplied.resolve()
    package_root = Path(__file__).resolve().parents[2]
    if (root == Path(root.anchor) or Path.home().resolve().is_relative_to(root)
            or package_root.is_relative_to(root) or (root / '.git').exists()
            or ((root / 'Makefile').is_file() and (root / 'ucagent/__init__.py').is_file())):
        raise ValueError(f"Refusing to delete a filesystem, home or repository root: {root}")
    if root.exists() and not root.is_dir():
        raise ValueError(f"Workspace is not a directory: {root}")
    return root


def clean_workspace(workspace):
    """Delete one stopped workspace without deleting nested independent workspaces."""
    root = _workspace_path(workspace)
    if not root.exists():
        return False
    with directory_scope(root, exclusive=True, create=False), ExitStack() as locks:
        runtime = root / '.ucagent'
        if runtime.is_symlink() or (any(root.iterdir()) and not runtime.is_dir()):
            raise ValueError(f"Not a managed workspace: {root}; expected a real .ucagent directory")
        if (runtime / 'workspace.json').is_symlink():
            raise ValueError(f"Workspace identity must not be a symlink: {runtime / 'workspace.json'}")
        read_workspace_identity(root)  # Validate an existing identity; preparation/Master roots have none.
        # Honor runtime file leases as well as the directory gate. Hold every
        # lease until deletion finishes; never unlink a live lock inode.
        if not os.access(root.parent, os.W_OK | os.X_OK):
            raise PermissionError(f"Cannot remove workspace from its parent: {root}")
        errors = []
        for current, directories, files in os.walk(root, followlinks=False, onerror=errors.append):
            current = Path(current)
            if (directories or files) and not os.access(current, os.W_OK | os.X_OK):
                raise PermissionError(f"Cannot clean protected directory: {current}. Restore its original permissions first.")
            if current != root and '.ucagent' in directories:
                identity = current / '.ucagent/workspace.json'
                if (current / "global/.ucagent/global.json").exists():
                    raise ValueError(f"Nested workspace must be cleaned separately first: {current}")
                if identity.is_symlink() or (identity.exists() and read_workspace_identity(current)["mode"] != "super"):
                    raise ValueError(f"Nested workspace must be cleaned separately first: {current}")
            for name in files:
                if name not in {'controller.lock', 'writer.lock', 'workspace.lock'} and not name.endswith('.import.lock'):
                    continue
                lock = current / name
                if lock.is_symlink():
                    raise ValueError(f"Runtime lease must not be a symlink: {lock}")
                stream = locks.enter_context(lock.open('rb'))
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise RuntimeError(f"Workspace is in use: {lock}; stop its controllers and tasks before cleaning") from error
        if errors:
            raise errors[0]
        shutil.rmtree(root)
    return True
