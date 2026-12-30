"""Snapshot source evidence and export additions to a fresh, disjoint directory."""

import json
from pathlib import Path
from shutil import copyfileobj

from .delta import digest, inventory
from .intervention.contract import write

IGNORED = {".git", ".ucagent", ".pytest_cache", "__pycache__", ".ruff_cache"}


def sources(root, dut, documents):
    """Hash existing results as well as inputs. Never follow external links or private runtime state."""
    files = {}
    links = {}
    dirs = []
    for name in (dut + "_RTL", "specification.md", "ut_project", "rca_output", "rtl2spec_output", "reports"):
        base = root / name
        if base.is_symlink():
            raise ValueError("Source root cannot be a link")
        if not base.exists():
            continue
        for path in [base, *sorted(base.rglob("*"))]:
            key = path.relative_to(root)
            if IGNORED.intersection(key.parts):
                continue
            if path.is_symlink():
                target = path.resolve(strict=True)
                package = root / "ut_project/dut" / dut
                if not (path.is_relative_to(package) and target.is_relative_to(package) and target.is_file()):
                    raise ValueError(f"Unexpected source link {key}")
                links[key.as_posix()] = target.relative_to(root).as_posix()
            if path.is_file():
                files[key.as_posix()] = digest(path)
            elif path.is_dir():
                dirs.append(key.as_posix())
            else:
                raise ValueError(f"Unexpected source entry {key}")
    external = {}
    for p in documents:
        path = Path(p).absolute()
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("Unexpected document link")
        external[str(path)] = digest(path)
    return dict(root=str(root), dut=dut, files=files, links=links, directories=dirs, documents=external)


def recheck_sources(folder, expected):
    path = folder / "sources.json"
    if path.is_symlink() or digest(path) != expected:
        raise ValueError("Changed pre-run source receipt")
    before = json.loads(path.read_bytes())
    root = Path(before["root"])
    if root.resolve(strict=True) != root or sources(root, before["dut"], before["documents"]) != before:
        raise ValueError("Original project, previously recorded outputs or external documents changed")


def additions(job, task):
    original = inventory(job / "prepared")
    if original != json.loads((job / "input.json").read_bytes()):
        raise ValueError("Prepared source changed")
    all_files = inventory(task)
    if any(all_files.get(name) != sha for name, sha in original.items()):
        raise ValueError("Original artifact removed or overwritten")
    new = {k: v for k, v in all_files.items() if k not in original}
    if not new or not all(
        k.startswith(("rca_output/", "ut_project/results/", "ut_project/evidence/")) for k in new
    ):
        raise ValueError("Empty or unregistered evidence increment")
    return dict(schema=1, baseline=digest(job / "input.json"), added=new)


def export(job, *, verify=False):
    """Seal a content-only delta once. Failure never deletes or replaces an earlier attempt."""
    (task,) = (job / "work").glob("task-*@*")
    dest = job / "increment"
    if any(p.resolve() != p.absolute() for p in (job, task, dest)):
        raise ValueError("Linked job or increment")
    manifest = additions(job, task)
    payload = dest / "files"
    if not verify:
        dest.mkdir(mode=0o700, exist_ok=False)
        for name in sorted(manifest["added"]):
            path = payload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with (task / name).open("rb") as src, path.open("xb") as out:
                copyfileobj(src, out)
            path.chmod(0o444)
        if inventory(payload) != manifest["added"] or additions(job, task) != manifest:
            raise ValueError("Changed during incremental archive")
        write(dest / "manifest.json", manifest)
    if (
        payload.is_symlink()
        or (dest / "manifest.json").is_symlink()
        or json.loads((dest / "manifest.json").read_bytes()) != manifest
        or inventory(payload) != manifest["added"]
    ):
        raise ValueError("Released artifacts differ from the source increment")
    return dict(sha256=digest(dest / "manifest.json"), count=len(manifest["added"]))
