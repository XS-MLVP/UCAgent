"""Canonical project paths and identities shared by CLI and Web launchers."""
from pathlib import Path
import json
import re

from ucagent.util.persistence import DirectoryLease, atomic_json


def project_path(workspace=None):
    """Resolve one project root independently of the installed package location."""
    return Path(workspace or Path.cwd() / "workspace").expanduser().resolve()


def read_project(workspace):
    """Read a declared project without guessing its mode from generated files."""
    root = project_path(workspace)
    path = root / ".ucagent/project.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("version") != 1
            or not isinstance(data.get("mode"), str) or data["mode"] not in {"single", "multi"}
            or data.get("workspace") != str(root)):
        raise ValueError(f"Invalid or relocated project identity: {path}. Open the original project directory.")
    launch = data.get("launch", {})
    if (not isinstance(launch, dict) or set(launch) - {"config", "backend", "applications", "output", "override"}
            or any(not isinstance(launch[key], str) for key in ("config", "backend", "output") if key in launch)
            or not isinstance(launch.get("applications", []), list)
            or any(not isinstance(item, str) for item in launch.get("applications", []))
            or not isinstance(launch.get("override", {}), dict)
            or set(launch.get("override", {})) - {"multi.global.policy.root", "multi.global.policy.workspace_roots"}
            or ("multi.global.policy.root" in launch.get("override", {})
                and not isinstance(launch["override"]["multi.global.policy.root"], str))
            or not isinstance(launch.get("override", {}).get("multi.global.policy.workspace_roots", []), list)
            or any(not isinstance(value, str) or not Path(value).is_absolute()
                   for value in launch.get("override", {}).get("multi.global.policy.workspace_roots", []))):
        raise ValueError(f"Invalid project launch settings: {path}")
    return data


def declare_project(workspace, mode, dut=None, *, launch=None):
    """Validate and persist identity under a short lock, without claiming execution."""
    if not isinstance(mode, str) or mode not in {"single", "multi"}:
        raise ValueError("Project mode must be single or multi")
    if dut is not None and (not isinstance(dut, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$-]*", dut)):
        raise ValueError("Project DUT must be a module name")
    root = project_path(workspace)
    lease = DirectoryLease(root / ".ucagent/project.lock")
    try:
        data = read_project(root)
        if data is not None:
            if data["mode"] != mode or (mode == "single" and dut and data.get("dut") not in (None, dut)):
                raise ValueError(f"Project {root} is declared as {data['mode']} with DUT {data.get('dut')!r}; use its existing identity or a different workspace.")
        else:
            data = {"version": 1, "workspace": str(root), "mode": mode}
        if mode == "single" and dut:
            data["dut"] = dut
        if launch is not None:
            data["launch"] = launch
        atomic_json(root / ".ucagent/project.json", data)
        return data
    finally:
        lease.close()
