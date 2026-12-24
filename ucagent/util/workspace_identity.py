"""Canonical workspace paths and identities shared by CLI and Web launchers."""
from contextlib import contextmanager
from pathlib import Path
import json
import re
import time
from ucagent.util.persistence import DirectoryLease, atomic_json


def workspace_path(workspace=None):
    """Resolve one workspace root independently of the installed package location."""
    return Path(workspace or Path.cwd() / "workspace").expanduser().resolve()


def workspace_entry_path(workspace):
    """Resolve a user-selected Global controller directory to its declared project."""
    path = workspace_path(workspace)
    marker = path / ".ucagent/global.json"
    if marker.is_symlink():
        raise ValueError(f"Global identity must not be a symlink: {marker}")
    if not marker.exists():
        return path
    if marker.parent.is_symlink() or path != global_workspace(path.parent):
        raise ValueError(f"Invalid or relocated Global directory: {path}. Open the original management root.")
    identity = read_workspace_identity(path.parent)
    if not identity or identity["kind"] != "global":
        raise ValueError(f"Global identity conflicts with the management root: {path.parent}")
    return path.parent


def global_workspace(root):
    """Reserve one local controller directory beneath the management root."""
    target = Path(root) / "global"
    if target.is_symlink():
        raise ValueError(f"Global workspace must not be a symlink: {target}")
    return target


def controller_lock(root, role):
    """Global owns the project controller, each workflow owns its task controller."""
    if role not in ("global", "single", "super"):
        raise ValueError("Expected a Global, Single or Super controller")
    owner = global_workspace(root) if role == "global" else Path(root)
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
    """Serialize CLI allocation and Master reservations before either becomes visible."""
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
    root = workspace_path(root)
    with _task_sequence(root) as (path, state):
        sequence = state["last"]
        for child in root.iterdir():
            task_id, separator, _ = child.name.partition("@")
            if separator and is_numbered_task_id(task_id) and (child.is_dir() or child.is_symlink()):
                sequence = max(sequence, int(task_id.removeprefix("task-")))
        state["last"] = sequence + 1
        atomic_json(path, state)
        return format_task_id(state["last"])


def source_roots(workspace, configured):
    """Resolve the management root and configured DUT source roots in policy order."""
    root = workspace_path(workspace)
    return tuple(dict.fromkeys([root, *((root / path).resolve() for path in configured)]))


def workspace_exclusions(root, workspaces):
    """Keep managed state and sibling task directories out of DUT source fingerprints."""
    root = workspace_path(root)
    paths = {global_workspace(root), root / ".ucagent", root / "log"}
    paths.update(path for path in root.iterdir() if (path / ".ucagent/workspace.json").is_file()
                 and not path.is_symlink())
    paths.update(Path(row["workspace_dir"]).resolve() for row in workspaces if row.get("workspace_dir"))
    return tuple(sorted(path for path in paths if not root.is_relative_to(path)))


IDENTITY_VERSION = 3


def workspace_role(identity):
    """Map a validated directory identity to its controller role."""
    if identity["kind"] == "global":
        return "global"
    return {"single": "single", "multi": "super"}[identity["agent_mode"]]


def validate_management_root(root):
    """Check the root and task identities before opening a writer or a Global session."""
    root = workspace_path(root)
    identity = read_workspace_identity(root)
    if identity and identity["kind"] != "global":
        raise ValueError("Start Master at the management root, outside Single and Super task directories")
    for child in root.glob("task-*@*"):
        if not is_numbered_task_id(child.name.partition("@")[0]):
            continue
        if child.is_symlink():
            raise ValueError(f"Task directory must not be a symlink: {child}")
        # Preparation may have reserved a directory without publishing its identity yet.
        if child.is_dir():
            read_workspace_identity(child)


def read_workspace_identity(workspace):
    """Read declared directory purpose and workflow mode without inferring either from output."""
    root = workspace_path(workspace)
    path = root / ".ucagent/workspace.json"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"Workspace metadata must not be a symlink: {path}")
    if not path.exists():
        path = global_workspace(root) / ".ucagent/global.json"
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"Global metadata must not be a symlink: {path}")
        if not path.exists():
            return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid workspace identity at {path}. Restore the original file or use a new workspace.") from error
    is_global = path.name == "global.json"
    fields = {"version", "workspace", "kind", "launch"}
    if not is_global:
        fields.update({"agent_mode", "task_id", "dut", "workflow", "prepared", "task_name", "created_at",
                       "config_is_input", "has_source_selection", "resume_blocker"})
    if (not isinstance(data, dict) or set(data) - fields or type(data.get("version")) is not int
            or data["version"] != IDENTITY_VERSION or data.get("workspace") != str(root)
            or data.get("kind") != ("global" if is_global else "workflow")
            or (not is_global and data.get("agent_mode") not in ("single", "multi"))):
        raise ValueError(f"Invalid or relocated workspace identity: {path}. Open the original workspace.")
    if not is_global:
        task_id = data.get("task_id")
        workflow = data.get("workflow")
        task_name = data.get("task_name")
        if (type(data.get("created_at")) not in (float, int)
                or type(data.get("prepared")) is not bool
                or not isinstance(data.get("resume_blocker", ""), str)
                or not isinstance(data.get("config_is_input", False), bool)
                or not isinstance(data.get("has_source_selection", False), bool)
                or not is_numbered_task_id(task_id) or not isinstance(workflow, str)
                or root.name != task_directory(root.parent, task_id, data.get("dut"), workflow, task_name).name):
            raise ValueError(f"Invalid task identity or directory name: {path}. Recreate the task using the current naming rule.")
    _validate_launch(data.get("launch", {}), is_global, path)
    return data


def _validate_launch(launch, is_global, path):
    allowed = {"config", "backend", "applications", "workspace_roots" if is_global else "output"}
    if not is_global:
        allowed.add("application_sources")
    if (not isinstance(launch, dict) or set(launch) - allowed
            or not isinstance(launch.get("application_sources", []), list)
            or any(not isinstance(item, str) or not item.strip() for item in launch.get("application_sources", []))
            or any(not isinstance(launch[key], str) for key in ("config", "backend", "output") if key in launch)
            or not isinstance(launch.get("applications", []), list)
            or any(not isinstance(item, str) for item in launch.get("applications", []))
            or not isinstance(launch.get("workspace_roots", []), list)
            or any(not isinstance(value, str) or not Path(value).is_absolute()
                   for value in launch.get("workspace_roots", []))):
        raise ValueError(f"Invalid workspace launch settings: {path}")


def write_workspace_identity(workspace, role, dut=None, *, launch=None, task_id=None, task_name=None, workflow=None, prepared=None,
                    config_is_input=None, has_source_selection=None, resume_blocker=None):
    """Validate and persist identity under a short lock, without claiming execution."""
    if not isinstance(role, str) or role not in {"single", "global", "super"}:
        raise ValueError("Expected a Global, Single or Super controller")
    if role == "global" and any(value is not None for value in (
            dut, task_id, task_name, workflow, prepared, config_is_input, has_source_selection, resume_blocker)):
        raise ValueError("Global has no workflow identity. Only its launch settings can be saved.")
    if role in {"single", "super"} and (not is_numbered_task_id(task_id) or not dut or not workflow):
        raise ValueError("A task workspace requires its numbered task ID, DUT and application workflow")
    if role in {"single", "super"}:
        expected = task_directory(Path(workspace).parent, task_id, dut, workflow, task_name)
        if Path(workspace).name != expected.name:
            raise ValueError("A task workspace directory must match its task ID, DUT, workflow and optional task name")
    if dut is not None and (not isinstance(dut, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$-]*", dut)):
        raise ValueError("Workspace DUT must be a module name")
    root = workspace_path(workspace)
    if role == "global" and (global_workspace(root) / ".ucagent/workspace.json").exists():
        raise ValueError("Global directory is already occupied by a task")
    if role == "single" and root.name in {"global", "log", ".ucagent"}:
        raise ValueError("Select a dedicated Single task directory outside reserved management paths")
    if role != "global" and ((root / ".ucagent/master_db").exists() or (root / ".ucagent/global.json").exists()):
        raise ValueError("Select a dedicated task directory, not the management or Global workspace")
    path = (global_workspace(root) / ".ucagent/global.json" if role == "global"
            else root / ".ucagent/workspace.json")
    lease = DirectoryLease(root / ".ucagent/workspace.lock")
    try:
        data = read_workspace_identity(root)
        if data is not None:
            if (workspace_role(data) != role or (role != "global" and dut and data.get("dut") not in (None, dut))
                    or (role in {"single", "super"} and (data["task_id"] != task_id
                        or data["workflow"] != workflow
                        or (task_name is not None and data.get("task_name") != task_name)))):
                raise ValueError(f"Workspace {root} is declared as {workspace_role(data)} with DUT {data.get('dut')!r}; use its existing identity or a different workspace.")
        else:
            data = {"version": IDENTITY_VERSION, "workspace": str(root),
                    "kind": "global" if role == "global" else "workflow"}
            if role in {"single", "super"}:
                data.update(agent_mode="multi" if role == "super" else "single",
                            task_id=task_id, workflow=workflow, task_name=task_name, prepared=False, created_at=time.time())
        if resume_blocker:
            data["resume_blocker"] = resume_blocker
        if config_is_input is not None:
            data["config_is_input"] = config_is_input
        if has_source_selection is not None:
            data["has_source_selection"] = has_source_selection
        if prepared is not None:
            data["prepared"] = prepared
        if role != "global" and dut:
            data["dut"] = dut
        if launch is not None:
            _validate_launch(launch, role == "global", path)
            data["launch"] = launch
        atomic_json(path, data)
        return data
    finally:
        lease.close()
