"""Prepare independent, cleanup-compatible Adder workspaces for the comparison."""

import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory


def project_root():
    """Resolve the task management root used for this comparison."""
    value = os.environ["PROJECT_ROOT"]
    if not value.strip() or value.startswith(("-", "~")):
        raise SystemExit("Choose a non-empty PROJECT_ROOT path.")
    path = Path(value).absolute()
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise SystemExit("PROJECT_ROOT must not contain symlinks.")
    path = path.resolve()
    source = Path("../Adder").resolve()
    if (Path.home().resolve().is_relative_to(path) or Path.cwd().resolve().is_relative_to(path)
            or path.is_relative_to(Path.cwd().resolve()) or (path / '.git').exists()
            or path.is_relative_to(source)
            or {'.git', '.ucagent'}.intersection(path.parts)):
        raise SystemExit(f"Refusing to use {path} as PROJECT_ROOT.")
    return path


def main(action):
    """Reserve a fresh directory before staging, or validate the selected revision for resume."""
    root = project_root()
    from ucagent.util.workspace_identity import allocate_task_workspace, read_workspace_identity, write_workspace_identity

    baseline_name, changed_name = os.environ["BASELINE_NAME"], os.environ["CHANGED_NAME"]
    inputs = {"Adder.v": Path("Adder_new.v"), "README.md": Path("Adder_new_README.md")}
    task_name = baseline_name if action in ("baseline", "resume_baseline") else changed_name
    matches = [path for path in root.glob(f"task-*@Adder@toffee-ut@ut@{task_name}") if path.is_dir()]
    if len(matches) > 1:
        raise SystemExit(f"Multiple task directories use task name {task_name!r} under {root}.")
    workspace = matches[0] if matches else None
    if action in ("resume_baseline", "verify"):
        if workspace is None or not (workspace / '.ucagent').is_dir():
            raise SystemExit(f"Expected a prepared task named {task_name!r} under {root}.")
        identity = read_workspace_identity(workspace)
        if not identity or not identity.get("prepared") or identity["mode"] != "single" or identity["task_name"] != task_name:
            raise SystemExit(f"Task identity does not match {workspace}.")
        if action == "resume_baseline":
            inputs = {name: Path('../Adder') / name for name in inputs}
        for name, source in inputs.items():
            target = workspace / "Adder" / name
            if (target.is_symlink() or target.parent.is_symlink() or not target.is_file()
                    or target.read_bytes() != source.read_bytes()):
                raise SystemExit(f"Expected unchanged prepared input {target}. Check the selected revision and path.")
        print(workspace)
        return

    if workspace is not None:
        resume = 'resume_baseline' if action == 'baseline' else 'verify'
        raise SystemExit(f"Task {workspace} already exists. Run make {resume} or choose another task name.")

    from ucagent.launcher.prepare_workspace import prepare_workflow_workspace

    task_id, workspace = allocate_task_workspace(root, "Adder", "toffee-ut:ut", task_name)
    with TemporaryDirectory() as temporary:
        source = Path("../Adder")
        if action == "prepare":
            source = Path(temporary) / "Adder"
            source.mkdir()
            for name, original in inputs.items():
                shutil.copyfile(original, source / name)
        prepare_workflow_workspace(application="toffee-ut:ut", source=source, workspace=workspace, dut="Adder")
    write_workspace_identity(workspace, "single", "Adder", task_id=task_id, workflow="toffee-ut:ut",
                             task_name=task_name, prepared=True)
    print(workspace)


if __name__ == "__main__":
    main(sys.argv[1])
