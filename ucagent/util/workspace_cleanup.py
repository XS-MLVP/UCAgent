"""Bounded deletion of stopped workspaces and repository development caches."""
import argparse
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import shutil

from ucagent.util.persistence import directory_scope
from ucagent.util.project import read_project


def _walk(root):
    """Walk within a tree without following links or suppressing filesystem errors."""
    errors = []
    yield from os.walk(root, followlinks=False, onerror=errors.append)
    if errors:
        raise errors[0]


def clean_project(workspace):
    """Delete one stopped workspace, including inputs, state, outputs and logs.

    A nonempty target must have a real .ucagent directory. If declared, its
    project identity must match. Never follow a workspace symlink or delete
    nested independent projects. Missing targets are successful no-ops.
    """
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
    if not root.exists():
        return False
    if not root.is_dir():
        raise ValueError(f"Workspace is not a directory: {root}")
    with directory_scope(root, exclusive=True, create=False), ExitStack() as locks:
        runtime = root / '.ucagent'
        if runtime.is_symlink() or (any(root.iterdir()) and not runtime.is_dir()):
            raise ValueError(f"Not a managed workspace: {root}; expected a real .ucagent directory")
        if (runtime / 'project.json').is_symlink():
            raise ValueError(f"Project identity must not be a symlink: {runtime / 'project.json'}")
        read_project(root)  # Validate an existing identity; preparation/Master roots have none.
        # Honor runtime file leases as well as the directory gate. Hold every
        # lease until deletion finishes; never unlink a live lock inode.
        for current, directories, files in _walk(root):
            current = Path(current)
            if current != root and '.ucagent' in directories:
                identity = current / '.ucagent/project.json'
                if (current / "global/.ucagent/global.json").exists():
                    raise ValueError(f"Nested project must be cleaned separately first: {current}")
                if identity.is_symlink() or (identity.exists() and read_project(current)["mode"] != "super"):
                    raise ValueError(f"Nested project must be cleaned separately first: {current}")
            for name in files:
                if name not in {'controller.lock', 'writer.lock', 'project.lock'} and not name.endswith('.import.lock'):
                    continue
                lock = current / name
                if lock.is_symlink():
                    raise ValueError(f"Runtime lease must not be a symlink: {lock}")
                stream = locks.enter_context(lock.open('rb'))
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise RuntimeError(f"Workspace is in use: {lock}; stop its controllers and tasks before cleaning") from error
        shutil.rmtree(root)
    return True


def clean_repository_cache(repository):
    """Remove named build outputs and Python caches in source/test trees only."""
    root = Path(repository).resolve()
    if not (root / 'Makefile').is_file() or not (root / 'ucagent/__init__.py').is_file():
        raise ValueError(f"Not a UCAgent source repository: {root}")
    targets = [root / name for name in (
        '.pytest_cache', '__pycache__', 'UCAgent.egg-info', 'build', 'dist', 'site',
    )]
    for source in ('ucagent', 'tests'):
        if (root / source).is_symlink() or not (root / source).exists():
            continue
        for current, directories, files in _walk(root / source):
            if '.ucagent' in directories or 'pyvenv.cfg' in files:
                directories[:] = []
                continue
            directories[:] = [name for name in directories
                              if name not in {'.git', '.venv', 'venv'}
                              and not (Path(current) / name).is_symlink()]
            if '__pycache__' in directories:
                targets.append(Path(current) / '__pycache__')
                directories.remove('__pycache__')
    removed = []
    for target in targets:
        if target.is_symlink() or not target.exists():
            continue
        # Skip even an active project at a reserved build path before attempting
        # an exclusive cache lease. Check again under the lease before deletion.
        if any('.ucagent' in directories or 'pyvenv.cfg' in files
               for _, directories, files in _walk(target)):
            continue
        with directory_scope(target, exclusive=True, create=False):
            # A custom project can be named build/site/etc.; its name is not
            # authorization to delete it during cache-only cleanup.
            if any('.ucagent' in directories or 'pyvenv.cfg' in files
                   for _, directories, files in _walk(target)):
                continue
            shutil.rmtree(target)
        removed.append(str(target))
    return removed


def main(argv=None):
    """Provide Make with cleanup commands requiring only the Python standard library."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    project = commands.add_parser('project', help='Delete one stopped workspace in full')
    project.add_argument('--workspace', required=True)
    cache = commands.add_parser('cache', help='Remove bounded repository development artifacts')
    cache.add_argument('--repository', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'project':
            removed = clean_project(args.workspace)
            print(f"{'Removed workspace' if removed else 'Workspace already absent'}: {args.workspace}")
        else:
            for path in clean_repository_cache(args.repository):
                print(f'Removed development artifact: {path}')
    except (OSError, ValueError, RuntimeError) as error:
        print(f'Cleanup refused or failed: {error}')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
