"""Workspace-safe paths, input fingerprints and atomic JSON files."""

from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile


def local_path(workspace, relative, *, allow_root=False):
    """Resolve a relative path without permitting lexical or symlink escapes."""
    root = Path(workspace).resolve()
    if not isinstance(relative, str) or not relative.strip() or "\x00" in relative or "\\" in relative:
        raise ValueError(f"Expected a workspace-relative path: {relative!r}")
    part = Path(relative)
    if part.is_absolute() or ".." in part.parts:
        raise ValueError(f"Expected a workspace-relative path: {relative!r}")
    target = root / part
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError(f"Cannot resolve workspace path: {relative}") from error
    if not resolved.is_relative_to(root) or (resolved == root and not allow_root):
        raise ValueError(f"Path escapes the allowed workspace: {relative}")
    return target


def direct_path(path):
    """Reject symbolic aliases and traversal, including inside a workspace."""
    path = Path(path).absolute()
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError(f'Cannot resolve path: {path}') from error
    if path != resolved or '..' in path.parts:
        raise ValueError(f'Use the original path, without traversal or symbolic links: {path}')
    return path


def review_source(workspace, document, reference):
    """Resolve a cited workspace file without allowing the review to cite itself."""
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError("Cite an existing workspace file in source, optionally with a section anchor")
    source = local_path(workspace, reference.split("#", 1)[0])
    if not source.is_file() or source.resolve() == document.resolve() or (document.exists() and source.samefile(document)):
        raise ValueError(f"Cite an existing independent source file: {reference}")
    return source


def write_once(path, content):
    """Publish complete bytes at a new name, without replacing concurrent contents."""
    with tempfile.NamedTemporaryFile(dir=path.parent) as draft:
        draft.write(content)
        draft.flush()
        os.link(draft.name, path)


def digest(path):
    """Hash actual file bytes, including empty files."""
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def file_revision(path):
    """Identify a regular file revision, including changes that preserve its mtime."""
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Expected a regular file: {path}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def digest_revision(path, revision):
    """Read a file's hash and reject a revision that changed during the read."""
    result = digest(path)
    if file_revision(path) != revision:
        raise ValueError(f"File changed while reading: {path}")
    return result


_cached_digest = lru_cache(maxsize=8192)(digest_revision)


def cached_digest(path, revision=None):
    """Reuse a content digest while the same file revision is visible."""
    path = Path(path).resolve(strict=True)
    return _cached_digest(path, file_revision(path) if revision is None else revision)


def write_json(path, data):
    """Replace a JSON file atomically without leaving a partially written record."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(handle, "w") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def verification_sources(project, bench='.'):
    """Enumerate Python verification sources, not native assets or generated artifacts."""
    project = Path(project)
    start = project / bench
    excluded = {'docs', 'dut', 'results', 'rtl', 'inputs', 'guide_doc', 'tools', 'build', 'output'}
    for directory, dirs, files in os.walk(start):
        base = Path(directory)
        dirs[:] = sorted(n for n in dirs if n != '__pycache__' and not n.startswith('.')
                         and (base != project or n not in excluded))
        yield from (base / name for name in sorted(files) if name.endswith('.py'))


def source_identity(project, workspace=None, extra_paths=(), *, file_digest=cached_digest):
    """Identify source assets and declared inputs, reusing unchanged file digests."""
    project = Path(project).resolve()
    workspace = Path(workspace or project).resolve()
    files = {}
    grouped = (project / 'testbenches').is_dir()
    code = ('testbenches',) if grouped else ('env', 'tests')
    for folder in (*code, "docs/spec", "rtl", "dut", "tools"):
        root = project / folder
        if not root.exists():
            continue
        visited = set()
        for directory, dirs, names in os.walk(root, followlinks=True):
            resolved = Path(directory).resolve()
            if not resolved.is_relative_to(workspace) or resolved in visited:
                raise ValueError(f"Source directory escapes the workspace or repeats through a link: {directory}")
            visited.add(resolved)
            dirs[:] = sorted(name for name in dirs if name not in {"__pycache__", ".pytest_cache"})
            for name in sorted(names):
                path = Path(directory) / name
                if not path.resolve().is_relative_to(workspace):
                    raise ValueError(f"Source file escapes the workspace: {path}")
                if path.suffix not in {".pyc", ".pyo"}:
                    files[path.relative_to(project).as_posix()] = file_digest(path)
    if not grouped:
        for path in verification_sources(project):
            relative = path.relative_to(project).as_posix()
            if not path.resolve().is_relative_to(project):
                raise ValueError(f'Python input escapes its project: {relative}')
            if relative not in files:
                files[relative] = file_digest(path)
    for name in ("__init__.py", "conftest.py", "pytest.ini", "workspace.json", "ucv.json", "toffee.toml", "requirements.txt",
                 "results/input_inventory.json"):
        path = project / name
        if path.is_file():
            if not path.resolve().is_relative_to(workspace):
                raise ValueError(f"Project input escapes the workspace: {name}")
            files[name] = file_digest(path)
    inventory = project / "results/input_inventory.json"
    if inventory.is_file():
        value = json.loads(inventory.read_text())
        for key in ("documents", "rtl"):
            for relative in value[key]:
                files["workspace:" + relative] = file_digest(local_path(workspace, relative))
    for relative in extra_paths:
        key = "workspace:" + relative
        if key not in files:
            files[key] = file_digest(local_path(workspace, relative))
    return files
