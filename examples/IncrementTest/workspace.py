"""Prepare independent, cleanup-compatible Adder projects for the comparison."""

import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory


def destination(key):
    """Reject paths that can select an unintended workspace or bypass cleanup guards."""
    value = os.environ[key]
    if not value.strip() or value.startswith(("-", "~")):
        raise SystemExit(f"Choose a non-empty, explicit {key} path.")
    path = Path(value).absolute()
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise SystemExit(f"{key} must not contain symlinks.")
    path = path.resolve()
    standard = Path('../../workspace/Adder').resolve()
    if (Path.cwd().is_relative_to(path) or Path.home().is_relative_to(path)
            or path.is_relative_to(standard) or standard.is_relative_to(path)
            or path.is_relative_to(Path('../Adder').resolve()) or (path / '.git').exists()
            or {'.git', '.ucagent'}.intersection(path.parts) or (path / '.ucagent').is_symlink()):
        raise SystemExit(f"Refusing to use {path} as {key}.")
    return path


def main(action):
    """Reserve a fresh directory before staging, or validate the selected revision for resume."""
    baseline, changed = destination("BASELINE"), destination("WORKSPACE")
    if baseline.is_relative_to(changed) or changed.is_relative_to(baseline):
        raise SystemExit("BASELINE and WORKSPACE must be independent directories.")
    inputs = {"Adder.v": Path("Adder_new.v"), "README.md": Path("Adder_new_README.md")}
    workspace = baseline if action in ("baseline", "resume_baseline") else changed
    if action in ("resume_baseline", "verify"):
        if not (workspace / '.ucagent').is_dir():
            raise SystemExit(f"Expected a prepared workspace at {workspace}.")
        if action == "resume_baseline":
            inputs = {name: Path('../Adder') / name for name in inputs}
        for name, source in inputs.items():
            target = workspace / "Adder" / name
            if (target.is_symlink() or target.parent.is_symlink() or not target.is_file()
                    or target.read_bytes() != source.read_bytes()):
                raise SystemExit(f"Expected unchanged prepared input {target}. Check the selected revision and path.")
        return

    from ucagent.launcher.prepare_workspace import prepare_workflow_workspace

    try:
        workspace.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        resume = 'resume_baseline' if action == 'baseline' else 'verify'
        raise SystemExit(f"{workspace} already exists. Choose a new path or run make {resume} to resume.") from None
    with TemporaryDirectory() as temporary:
        source = Path("../Adder")
        if action == "prepare":
            source = Path(temporary) / "Adder"
            source.mkdir()
            for name, original in inputs.items():
                shutil.copyfile(original, source / name)
        prepare_workflow_workspace(application="toffee-ut:ut", source=source, workspace=workspace, dut="Adder")


if __name__ == "__main__":
    main(sys.argv[1])
