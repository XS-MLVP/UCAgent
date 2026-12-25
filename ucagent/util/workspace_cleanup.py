"""Remove workspaces and repository artifacts for Make and the clean-workspace CLI."""
import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import os
from pathlib import Path
import shutil

from ucagent.util.persistence import directory_scope
from ucagent.util.workspace_identity import is_numbered_task_id, read_workspace_identity, task_directories, task_directory


def _workspace_path(workspace):
    """Reject unsafe deletion boundaries before resolving any '..' components."""
    if workspace is None or not str(workspace).strip() or '\n' in str(workspace):
        raise ValueError("Expected a non-empty, single-line workspace path")
    supplied = Path(workspace).expanduser().absolute()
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


def _walk_error(error):
    """Propagate traversal failures instead of treating unreadable trees as empty."""
    raise error


@contextmanager
def removal_guard(root, *, scope, force=False):
    """Apply the selected root, task or CLI policy while holding all deletion locks."""
    root = _workspace_path(root)
    if not root.exists():
        yield False
        return
    with ExitStack() as locks:
        if not force:
            locked = locks.enter_context(directory_scope(root, exclusive=True, create=False))
            if locked != root:
                raise RuntimeError(f"Workspace changed during cleanup: {root}")
        if scope != 'root':
            if scope == 'cli' and any(root.iterdir()) and not (root / '.ucagent').is_dir():
                raise ValueError(f"Not a managed workspace: {root}. Expected a real .ucagent directory")
            try:
                identity = read_workspace_identity(root)  # Prepared directories may have no identity yet.
                if scope == 'task' and identity and identity['kind'] == 'global':
                    raise ValueError("Expected a Single or Super task")
            except ValueError as error:
                raise ValueError(f"Invalid workspace identity at {root}: {error}") from error

        if not os.access(root.parent, os.W_OK | os.X_OK):
            raise PermissionError(f"Cannot remove workspace from its parent: {root}")
        for current, directories, files in os.walk(root, onerror=_walk_error):
            current = Path(current)
            if (directories or files) and not os.access(current, os.W_OK | os.X_OK):
                raise PermissionError(f"Cannot clean protected directory: {current}. Restore its original permissions first.")
            if scope != 'root' and current != root and '.ucagent' in directories:
                identity = current / '.ucagent/workspace.json'
                if ((current / 'global/.ucagent/global.json').exists() or identity.is_symlink()
                        or (identity.exists() and (scope == 'task' or read_workspace_identity(current).get('agent_mode') != 'multi'))):
                    raise ValueError(f"Nested workspace must be cleaned separately first: {current}")
            if force:
                continue
            # Keep every file lease until removal finishes, including file-only writers.
            for name in {'controller.lock', 'writer.lock', 'workspace.lock'}.intersection(files + directories):
                lock = current / name
                if lock.is_symlink() or not lock.is_file():
                    raise ValueError(f"Invalid runtime lease: {lock}")
                fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                locks.callback(os.close, fd)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise RuntimeError(f"Workspace is in use: {lock}. Stop its controllers and tasks before cleaning") from error
                if not os.path.samestat(os.fstat(fd), lock.lstat()):
                    raise RuntimeError(f"Runtime lease changed during cleanup: {lock}")
        yield True


def _remove_workspace(root, *, scope, force=False):
    """Delete only while the directory and all nested writer leases are held."""
    with removal_guard(root, scope=scope, force=force) as present:
        if present:
            shutil.rmtree(root)
        return present


def has_task_store(root):
    """Route numbered tasks with durable management state through the sole writer."""
    path = Path(root) / '.ucagent/master_db/management.sqlite3'
    if any(entry.is_symlink() for entry in (path, path.parent, path.parent.parent)):
        raise ValueError(f"Management metadata must not contain symlinks: {path}")
    if path.is_file() and path.stat().st_size > 0:
        return True
    if any((path.parent / name).exists() for name in ('writer.lock', 'connection.json')):
        raise ValueError(f"Management database unavailable: {path}")
    return False


def clean_workspace(workspace):
    """Delete one stopped, managed workspace without deleting independent nested workspaces."""
    target = _workspace_path(workspace)
    if is_numbered_task_id(target.name.partition('@')[0]) and has_task_store(target.parent):
        raise ValueError(f"Use ucagent delete {target.name} --root {target.parent} for a managed task")
    return _remove_workspace(target, scope='cli')


def task_cleanup_target(workspace, name):
    """Resolve a single canonical directory without accepting a path or ambiguous task number."""
    root = _workspace_path(workspace)
    task_id = name.partition('@')[0]
    if not is_numbered_task_id(task_id) or '/' in name:
        raise ValueError(f"Expected task-N or a full task directory name: {name!r}")
    matches = list(task_directories(root, task_id))
    if len(matches) > 1:
        raise ValueError(f"Multiple workspace paths for {task_id}: {', '.join(p.name for p in matches)}")
    target = matches[0] if matches else root / name
    if name not in {task_id, target.name}:
        raise ValueError(f"Task directory does not match: {name}")
    # Preparation can leave a directory without identity metadata. Its name must
    # still satisfy the same contract as a newly allocated task.
    if target.name == task_id:
        return target
    parts = target.name.split('@')
    if len(parts) not in (4, 5):
        raise ValueError(f"Invalid task directory name: {target.name}")
    target = task_directory(root, task_id, parts[1], f"{parts[2]}:{parts[3]}", *parts[4:])
    return _workspace_path(target)


_CACHE_DIRS = {'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache'}
_PROTECTED = {'.ucagent', '.git', 'pyvenv.cfg'}


def _contains_project(target):
    """Keep an entire artifact directory if removal would destroy a project or environment."""
    for _, directories, files in os.walk(target, onerror=_walk_error):
        if (_PROTECTED.intersection(directories) or _PROTECTED.intersection(files)
                or {'.venv', 'venv'}.intersection(directories)):
            return True
    return False


def _clean_development_cache(root, *, plugin):
    """Apply the same artifact rules to a checkout and to standalone plugin packages."""
    packages = {root}
    removed = []
    for current, directories, files in os.walk(root, onerror=_walk_error):
        current = Path(current)
        if current != root and (_PROTECTED.intersection(directories) or _PROTECTED.intersection(files)):
            directories.clear()
            continue

        if not plugin and current.parent in {root / 'ucagent/applications', root / 'ucagent/plugins'} and 'ucagent-plugin.toml' in files:
            packages.add(current)
        package = current in packages
        package_src = current.name == 'src' and current.parent in packages
        for name in directories.copy():
            target = current / name
            if name in {'.venv', 'venv', 'output', 'log'} or target.is_symlink():
                directories.remove(name)
                continue
            if (name in _CACHE_DIRS or (package and name in {'build', 'dist', 'htmlcov'})
                    or (not plugin and current == root and name == 'site')
                    or ((package or package_src) and name.endswith('.egg-info'))):
                directories.remove(name)
                # Skip live projects even before taking the exclusive lock. Recheck
                # under the lock in case a project was created during discovery.
                if _contains_project(target):
                    continue
                with directory_scope(target, exclusive=True, create=False) as locked:
                    if locked != target:
                        raise RuntimeError(f"Artifact changed during cleanup: {target}")
                    if _contains_project(target):
                        continue
                    shutil.rmtree(target)
                removed.append(target)
            elif not plugin and current == root and name not in {'ucagent', 'tests', 'examples'}:
                directories.remove(name)

        for name in files:
            if (name.endswith(('.pyc', '.pyo'))
                    or (package and (name in {'.coverage', 'coverage.xml'} or name.startswith('.coverage.')))):
                target = current / name
                if not target.is_symlink() and target.is_file():
                    target.unlink()
                    removed.append(target)
    for path in removed:
        print(f"Removed development artifact: {path}")
    print(f"Removed {len(removed)} development artifacts")


def main(argv=None):
    """Run a Make cleanup target without starting an Agent or loading its dependencies."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    clean = commands.add_parser('clean', allow_abbrev=False)
    clean.add_argument('--workspace', required=True)
    clean.add_argument('--force', action='store_true')
    task = commands.add_parser('task', allow_abbrev=False)
    task.add_argument('--workspace', required=True)
    task.add_argument('--name', required=True)
    commands.add_parser('cache')
    for command in ('output', 'plugin'):
        commands.add_parser(command).add_argument('makefile')
    args = parser.parse_args(argv)
    root = Path.cwd()
    try:
        if args.command in {'output', 'plugin'}:
            if Path(args.makefile).resolve(strict=True) != root / 'Makefile':
                raise ValueError("Run cleanup from the project directory with make -C")
            if args.command == 'plugin' and not (root / 'ucagent-plugin.toml').is_file():
                raise ValueError(f"Not a plugin root: {root}")
            directories = ('output', 'log') if args.command == 'plugin' else ('output',)
            for name in directories:
                target = _workspace_path(root / name)
                if _remove_workspace(target, scope='root'):
                    print(f"Removed directory: {target}")
            if args.command == 'plugin':
                _clean_development_cache(root, plugin=True)
            return 0

        if not (root / 'Makefile').is_file() or not (root / 'ucagent/__init__.py').is_file():
            raise ValueError(f"Not a UCAgent source repository: {root}")
        if args.command != 'cache':
            if args.command == 'task':
                import sys
                target = task_cleanup_target(args.workspace, args.name)
                if has_task_store(target.parent):
                    # The standalone cleaner starts with -S. Re-enter the checkout with
                    # normal dependencies for an authenticated request to its Master.
                    os.execv(sys.executable, [sys.executable, "-B", "-m", "ucagent", "delete",
                                              args.name, "--root", str(target.parent), "--yes"])
                removed = target.name != args.name.partition('@')[0] and _remove_workspace(target, scope='task')
            else:
                target = _workspace_path(args.workspace)
                removed = _remove_workspace(target, scope='root', force=args.force)
            print(f"{'Removed workspace' if removed else 'Workspace already absent'}: {target}")
        if args.command != 'task':
            _clean_development_cache(root, plugin=False)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Cleanup refused or failed: {error}")
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
