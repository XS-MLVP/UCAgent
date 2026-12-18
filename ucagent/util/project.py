"""Canonical project paths and identities shared by CLI and Web launchers."""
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


def super_directory(root, task_id, task_name=None):
    return Path(root) / (f"task-{validate_task_name(task_name)}" if task_name is not None else task_id)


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


def declare_project(workspace, mode, dut=None, *, launch=None, task_id=None, task_name=None):
    """Validate and persist identity under a short lock, without claiming execution."""
    if not isinstance(mode, str) or mode not in {"single", "multi", "super"}:
        raise ValueError("Expected single, multi or an internal super task")
    if mode == "super" and (not task_id or not dut):
        raise ValueError("A Super workspace requires its Master task ID and DUT")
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
                    or (mode == "super" and (data["task_id"] != task_id
                        or (task_name is not None and data["task_name"] != task_name)))):
                raise ValueError(f"Project {root} is declared as {data['mode']} with DUT {data.get('dut')!r}; use its existing identity or a different workspace.")
        else:
            data = {"version": 2, "workspace": str(root), "mode": mode}
            if mode == "super":
                data.update(task_id=task_id, task_name=task_name)
        if mode != "multi" and dut:
            data["dut"] = dut
        if launch is not None:
            data["launch"] = launch
        atomic_json(path, data)
        return data
    finally:
        lease.close()
