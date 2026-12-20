"""Canonical project paths and identities shared by CLI and Web launchers."""
from contextlib import contextmanager
from pathlib import Path
import json
import re
from ucagent.util.persistence import DirectoryLease, atomic_json


def project_path(workspace=None):
    """Resolve one project root independently of the installed package location."""
    return Path(workspace or Path.cwd() / "workspace").expanduser().resolve()


def global_workspace(root):
    """Reserve one local controller directory beneath the management root."""
    target = Path(root) / "global"
    if target.is_symlink():
        raise ValueError(f"Global workspace must not be a symlink: {target}")
    return target


def controller_lock(root, mode):
    owner = global_workspace(root) if mode == "multi" else Path(root)
    return owner / ".ucagent/controller.lock"


def validate_task_name(name):
    """A user chooses one suffix, never a path or an automatically allocated ID."""
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name)
            or name.isdigit() or name.lower().startswith("task-")):
        raise ValueError("Use 1–80 letters, digits, _ or - for task_name, without task- or a numeric-only name")
    return name


def format_task_id(sequence):
    """Format a workspace-wide task sequence without padding."""
    if not isinstance(sequence, int) or sequence < 1:
        raise ValueError("Task sequence must be a positive integer")
    return f"task-{sequence}"


def is_numbered_task_id(value):
    """Recognize an unpadded positive task ID."""
    return isinstance(value, str) and bool(re.fullmatch(r"task-[1-9][0-9]*", value))


def task_directories(root, task_id):
    """Find direct task directories whose first @-delimited field is the full ID."""
    return (path for path in Path(root).glob(task_id + "@*") if path.is_symlink() or path.is_dir())


def task_directory(root, task_id, dut_name, workflow, task_name=None):
    """Name a Single or Super task using the resolved application workflow."""
    if not is_numbered_task_id(task_id):
        raise ValueError(f"Invalid task ID: {task_id}")
    if not isinstance(dut_name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$-]*", dut_name):
        raise ValueError(f"Invalid DUT name: {dut_name}")
    if not isinstance(workflow, str) or not re.fullmatch(r"[A-Za-z0-9._-]+:[A-Za-z0-9._-]+", workflow):
        raise ValueError(f"Invalid application workflow: {workflow}")
    application, workflow_name = workflow.split(":")
    parts = [task_id, dut_name, application, workflow_name]
    if task_name is not None:
        parts.append(validate_task_name(task_name))
    return Path(root) / "@".join(parts)


def allocate_task_workspace(root, dut_name, workflow, task_name=None):
    """Allocate the shared task ID and canonical workspace path for one task."""
    task_directory(root, "task-1", dut_name, workflow, task_name)
    task_id = allocate_task_id(root)
    return task_id, task_directory(root, task_id, dut_name, workflow, task_name)


@contextmanager
def _task_sequence(root):
    """Serialize CLI allocation and imported task reservations before either becomes visible."""
    metadata = root / ".ucagent"
    lease = DirectoryLease(metadata / "task_sequence.lock", timeout=5)
    try:
        path = metadata / "task_sequence.json"
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"last": 0}
        yield path, state
    finally:
        lease.close()


def allocate_task_id(root):
    """Allocate one monotonically increasing ID shared by every task mode in a workspace."""
    root = project_path(root)
    with _task_sequence(root) as (path, state):
        sequence = state["last"]
        for child in root.iterdir():
            task_id, separator, _ = child.name.partition("@")
            if separator and is_numbered_task_id(task_id) and (child.is_dir() or child.is_symlink()):
                sequence = max(sequence, int(task_id.removeprefix("task-")))
        while format_task_id(sequence + 1) in state.get("external", {}):
            sequence += 1
        state["last"] = sequence + 1
        atomic_json(path, state)
        return format_task_id(state["last"])


def reserve_project_tasks(root, projects, *, registered=False):
    """Keep imported numbers out of local allocation, including before directory creation."""
    root = project_path(root)
    with _task_sequence(root) as (path, state):
        external = state.setdefault("external", {})
        changed = False
        for task_id, directory in projects:
            workspace = Path(directory)
            owner = external.get(task_id)
            local = workspace.parent == root
            # A local CLI may already have its number but no directory yet. Only a
            # previously registered import can predate the persisted reservations.
            if ((owner and owner != str(workspace))
                    or (not local and not owner and not registered
                        and int(task_id.removeprefix("task-")) <= state["last"])
                    or any(other != workspace for other in task_directories(root, task_id))):
                raise ValueError(f"{task_id} belongs to another project. Open it in a separate Master.")
            if not local and not owner:
                external[task_id] = str(workspace)
                changed = True
        if changed:
            atomic_json(path, state)


def source_roots(workspace, configured):
    """Resolve the management root and configured DUT source roots in policy order."""
    root = project_path(workspace)
    return tuple(dict.fromkeys([root, *((root / path).resolve() for path in configured)]))


def workspace_exclusions(root, workspaces):
    """Keep managed state and sibling projects out of DUT source fingerprints."""
    root = project_path(root)
    paths = {global_workspace(root), root / ".ucagent", root / "log"}
    paths.update(path for path in root.iterdir() if (path / ".ucagent/project.json").is_file()
                 and not path.is_symlink())
    paths.update(Path(row["workspace_dir"]).resolve() for row in workspaces if row.get("workspace_dir"))
    return tuple(sorted(path for path in paths if not root.is_relative_to(path)))


def read_project(workspace):
    """Read a declared project without guessing its mode from generated files."""
    root = project_path(workspace)
    path = root / ".ucagent/project.json"
    if not path.exists():
        path = global_workspace(root) / ".ucagent/global.json"
        if not path.exists():
            return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("version") != 2
            or not isinstance(data.get("mode"), str) or data["mode"] not in {"single", "multi", "super"}
            or (path.name == "global.json") != (data["mode"] == "multi")
            or data.get("workspace") != str(root)):
        raise ValueError(f"Invalid or relocated project identity: {path}. Open the original project directory.")
    if data["mode"] in {"single", "super"}:
        task_id = data.get("task_id")
        workflow = data.get("workflow")
        task_name = data.get("task_name")
        if (not isinstance(data.get("config_is_input", False), bool)
                or not is_numbered_task_id(task_id) or not isinstance(workflow, str)
                or root.name != task_directory(root.parent, task_id, data.get("dut"), workflow, task_name).name):
            raise ValueError(f"Invalid task identity or directory name: {path}. Recreate the task using the current naming rule.")
    launch = data.get("launch", {})
    if (not isinstance(launch, dict) or set(launch) - {"config", "backend", "applications", "output", "override"}
            or any(not isinstance(launch[key], str) for key in ("config", "backend", "output") if key in launch)
            or not isinstance(launch.get("applications", []), list)
            or any(not isinstance(item, str) for item in launch.get("applications", []))
            or not isinstance(launch.get("override", {}), dict)
            or set(launch.get("override", {})) - {"multi.global.policy.workspace_roots"}
            or not isinstance(launch.get("override", {}).get("multi.global.policy.workspace_roots", []), list)
            or any(not isinstance(value, str) or not Path(value).is_absolute()
                   for value in launch.get("override", {}).get("multi.global.policy.workspace_roots", []))):
        raise ValueError(f"Invalid project launch settings: {path}")
    return data


def declare_project(workspace, mode, dut=None, *, launch=None, task_id=None, task_name=None, workflow=None, prepared=None,
                    config_is_input=None):
    """Validate and persist identity under a short lock, without claiming execution."""
    if not isinstance(mode, str) or mode not in {"single", "multi", "super"}:
        raise ValueError("Expected single, multi or an internal super task")
    if mode in {"single", "super"} and (not is_numbered_task_id(task_id) or not dut or not workflow):
        raise ValueError("A task workspace requires its numbered task ID, DUT and application workflow")
    if mode in {"single", "super"}:
        expected = task_directory(Path(workspace).parent, task_id, dut, workflow, task_name)
        if Path(workspace).name != expected.name:
            raise ValueError("A task workspace directory must match its task ID, DUT, workflow and optional task name")
    if dut is not None and (not isinstance(dut, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$-]*", dut)):
        raise ValueError("Project DUT must be a module name")
    root = project_path(workspace)
    if mode == "multi" and (global_workspace(root) / ".ucagent/project.json").exists():
        raise ValueError("Global directory is already occupied by a task")
    if mode == "single" and root.name in {"global", "log", ".ucagent"}:
        raise ValueError("Select a dedicated Single task directory outside reserved management paths")
    if mode != "multi" and ((root / ".ucagent/master_db").exists() or (root / ".ucagent/global.json").exists()):
        raise ValueError("Select a dedicated task directory, not the management or Global workspace")
    path = (global_workspace(root) / ".ucagent/global.json" if mode == "multi"
            else root / ".ucagent/project.json")
    lease = DirectoryLease(root / ".ucagent/project.lock")
    try:
        data = read_project(root)
        if data is not None:
            if (data["mode"] != mode or (mode != "multi" and dut and data.get("dut") not in (None, dut))
                    or (mode in {"single", "super"} and (data["task_id"] != task_id
                        or data["workflow"] != workflow
                        or (task_name is not None and data.get("task_name") != task_name)))):
                raise ValueError(f"Project {root} is declared as {data['mode']} with DUT {data.get('dut')!r}; use its existing identity or a different workspace.")
        else:
            data = {"version": 2, "workspace": str(root), "mode": mode}
            if mode in {"single", "super"}:
                data.update(task_id=task_id, workflow=workflow, task_name=task_name, prepared=False)
        if config_is_input is not None:
            data["config_is_input"] = config_is_input
        if prepared is not None:
            data["prepared"] = prepared
        if mode != "multi" and dut:
            data["dut"] = dut
        if launch is not None:
            data["launch"] = launch
        atomic_json(path, data)
        return data
    finally:
        lease.close()
