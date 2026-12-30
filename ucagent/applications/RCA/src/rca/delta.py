"""Archive only new files from an isolated native UCAgent task."""
from .runtime import receipt_context
import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfileobj, copymode

OUTPUTS = {
    "capture": "rtl2spec_output",
    "explore": "rtl2spec_output",
    "reproduce": "ut_project/results",
    "investigate": "rca_output",
    "collect": "rca_output",
}


def digest(path):
    h = sha256()
    with path.open("rb") as data:
        for chunk in iter(lambda: data.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory(root, exclude=None, *, directories=None):
    records = {}

    def visit(folder):
        for path in folder.iterdir():
            if path == exclude:
                continue
            if path.is_symlink():
                raise ValueError(f"Unexpected link {path}")
            if path.is_dir():
                if path.name in {".ucagent", ".pytest_cache", "__pycache__"}:
                    continue
                if directories is not None:
                    directories.add(path.relative_to(root))
                visit(path)
            elif path.is_file():
                records[path.relative_to(root).as_posix()] = digest(path)
            else:
                raise ValueError(f"Unexpected file type {path}")

    visit(root)
    return records


def stage(source, destination):
    """Copy prepared inputs into a fresh job, leaving the baseline outside UCAgent."""
    if source.is_symlink() or destination.is_symlink():
        raise ValueError("Unexpected link")
    source = source.resolve(strict=True)
    destination = destination.resolve()
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        raise ValueError("Overlapping job and inputs")
    directories = set()
    before = inventory(source, directories=directories)
    if "claim.json" not in before:
        raise ValueError("Missing claim.json")
    destination.mkdir(parents=True, exist_ok=False)
    work = destination / "work"
    for directory in sorted(directories):
        (work / directory).mkdir(parents=True, exist_ok=True)
    for name in sorted(before):
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with (source / name).open("rb") as src, path.open("xb") as dst:
            copyfileobj(src, dst)
        copymode(source / name, path)
    if inventory(work) != before or inventory(source) != before:
        raise ValueError("Inputs changed during staging")
    baseline = destination / "baseline.json"
    with baseline.open("x") as stream:
        json.dump(before, stream, sort_keys=True)
    baseline.chmod(0o444)
    return work


def describe(source, task, baseline=None):
    cfg = receipt_context(task)
    app, workflow = cfg["launch_context"]["workflow_ref"].split(":")
    output = OUTPUTS[workflow]
    if (app not in {"rca", "rca-inquiry"} or (app == "rca" and workflow == "investigate")
            or (app == "rca-inquiry" and workflow == "collect")) or cfg["OUT"] != output.split("/")[0]:
        raise ValueError("Unexpected workflow or output")
    before = inventory(source, task)
    if baseline is not None and (baseline.is_symlink() or json.loads(baseline.read_bytes()) != before):
        raise ValueError("Inputs differ from pre-run baseline")
    after = inventory(task)
    for name, expected in before.items():
        if after.get(name) != expected:
            raise ValueError(f"Missing or changed input {name}")
    added = {name: value for name, value in after.items() if name not in before}
    if not added or any(not name.startswith(output + "/") for name in added):
        raise ValueError("Empty or out-of-scope increment")
    return dict(schema=1, dut=cfg["DUT"], workflow=workflow, claim=before["claim.json"],
                inputs=before, added=added)


def archive(source, task, destination, *, verify=False, baseline=None):
    if source.is_symlink() or task.is_symlink():
        raise ValueError("Unexpected link")
    source, task = source.resolve(strict=True), task.resolve(strict=True)
    if destination.is_symlink():
        raise ValueError("Unexpected archive link")
    destination = destination.resolve()
    if (source == task or source.is_relative_to(task)
            or (task.is_relative_to(source) and task.parent != source)
            or any(destination.is_relative_to(root) or root.is_relative_to(destination)
                   for root in (source, task))):
        raise ValueError("Overlapping source, task or archive")
    manifest = describe(source, task, baseline)
    packed = destination / "files"
    receipt = destination / "manifest.json"
    raw = json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2).encode()
    if not verify:
        destination.mkdir(parents=True, exist_ok=False)
        for name in sorted(manifest["added"]):
            output = packed / name
            output.parent.mkdir(parents=True, exist_ok=True)
            with (task / name).open("rb") as src, output.open("xb") as dst:
                copyfileobj(src, dst)
            output.chmod(0o444)
        if inventory(packed) != manifest["added"] or describe(source, task, baseline) != manifest:
            raise ValueError("Inputs or increment changed during copy")
        with receipt.open("xb") as stream:
            stream.write(raw)
        receipt.chmod(0o444)
    if (receipt.is_symlink() or packed.is_symlink() or receipt.read_bytes() != raw
            or inventory(packed) != manifest["added"]):
        raise ValueError("Increment does not match source task")
    return dict(workflow=manifest["workflow"], claim=manifest["claim"], files=len(manifest["added"]),
                manifest=sha256(raw).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("task", type=Path, nargs="?")
    parser.add_argument("destination", type=Path)
    parser.add_argument("--stage", action="store_true")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.stage:
        if args.task or args.verify or args.baseline:
            parser.error("--stage requires only SOURCE and a fresh job directory")
        print(stage(args.source, args.destination))
    elif args.task is None:
        parser.error("Archive requires SOURCE TASK DESTINATION")
    else:
        print(json.dumps(archive(args.source, args.task, args.destination,
                                 verify=args.verify, baseline=args.baseline)))
