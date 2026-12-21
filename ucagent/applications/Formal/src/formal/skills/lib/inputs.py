"""Resolve the same Formal input files for stage references and proof generation."""

import json
import os
from pathlib import Path
import re

from ucagent import read_workspace_identity

SELECTION = ".ucagent/formal_inputs.json"


def selected_files(root, dut, categories):
    """Validate Web labels and return the exact main RTL, dependencies and design documents."""
    main = [path for path, role in categories.items() if role == "main_verilog"]
    needs = [path for path, role in categories.items() if role == "requirement"]
    if len(main) != 1 or Path(main[0]).name not in {f"{dut}.v", f"{dut}.sv"}:
        raise ValueError(f"Select {dut}.v or {dut}.sv as Main RTL")
    if len(needs) > 1:
        raise ValueError("Select at most one Verification Needs file for Formal")
    extra = [path for path, role in categories.items() if role == "rtl_extra"]
    docs = needs + [path for path, role in categories.items() if role == "spec"]
    for path in main + extra + docs:
        file = root / path
        if (Path(path).is_absolute() or ".." in Path(path).parts or file.is_symlink()
                or not file.resolve().is_relative_to(root.resolve()) or not file.is_file()):
            raise ValueError(f"Missing or invalid selected Formal input: {path}")
        if categories[path] == "rtl_extra" and file.suffix not in {".v", ".sv", ".vh", ".svh"}:
            raise ValueError(f"Select .v, .sv, .vh or .svh files as Formal RTL dependencies: {path}")
    return main[0], extra, docs


def formal_inputs(workspace, dut):
    """Use staged Web selections when present, otherwise the CLI's top-level RTL layout."""
    workspace = Path(workspace)
    selection = workspace / SELECTION
    if selection.is_symlink():
        raise ValueError(f"Invalid Formal selection path: {selection}")
    if selection.exists():
        data = json.loads(selection.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("dut") != dut or not isinstance(data.get("files"), dict):
            raise ValueError(f"Invalid Formal selection for {dut}: {selection}")
        for name, role in data["files"].items():
            if not name.startswith(f"{dut}/") or role not in ("main_verilog", "rtl_extra", "requirement", "spec"):
                raise ValueError(f"Invalid selected Formal file for {dut}: {name}")
        return selected_files(workspace, dut, data["files"])
    if (read_workspace_identity(workspace) or {}).get("has_source_selection"):
        raise ValueError(f"Missing Formal input selection {SELECTION}. Restore the original file or create a new task.")
    root = workspace / dut
    files = sorted(path.relative_to(workspace).as_posix() for path in root.iterdir()
                   if path.is_file() and path.suffix in {".v", ".sv"}) if root.is_dir() else []
    main = [name for name in files if Path(name).stem == dut]
    if len(main) > 1:
        raise ValueError(f"Ambiguous Formal top-level RTL for {dut}: {main}")
    docs = [f"{dut}/README.md"] if (root / "README.md").is_file() else []
    return main[0] if main else None, [name for name in files if name not in main], docs


# Consume comments and quoted strings as tokens so examples inside them are not directives.
_INCLUDE = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'
    r'(?P<directive>`include\b)(?:\s|/\*.*?\*/)*(?:"(?P<file>[^"\\\n]+)")?', re.S)


def include_dependencies(root, units, *, exec_dir=None):
    """Follow literal SystemVerilog includes without adding them to the translation unit list."""
    base = Path(root)
    root = base.resolve()
    pending = [(path, path.parent) for path in units]
    seen, dependencies = set(), set()
    while pending:
        path, unit_dir = pending.pop()
        if (path, unit_dir) in seen:
            continue
        seen.add((path, unit_dir))
        text = path.read_text(encoding="utf-8")
        for token in _INCLUDE.finditer(text):
            if not token["directive"]:
                continue
            name = token["file"]
            line = text.count("\n", 0, token.start()) + 1
            where = f"{path.name}:{line}"
            if not name or Path(name).is_absolute() or "`" in name:
                raise ValueError(f"{where}: use a literal, DUT-relative filename for `include.")
            # An execution-directory shadow or a conflicting source-relative match
            # cannot be assigned to one dependency without a compiler trace.
            bases = {path.parent, unit_dir, root}
            if exec_dir is not None:
                bases.add(Path(exec_dir))
            candidates = [folder / name for folder in bases if (folder / name).is_file()]
            matches = {item.resolve() for item in candidates}
            if (len(matches) != 1 or any(not match.is_relative_to(root) for match in matches)
                    or any(Path(os.path.abspath(item)) not in matches for item in candidates)):
                raise ValueError(f"{where}: cannot resolve `include \"{name}\" uniquely inside {root}. "
                                 "Supply the referenced file and remove conflicting copies.")
            child = matches.pop()
            dependencies.add(child)
            pending.append((child, unit_dir))
    return {base / path.relative_to(root) for path in dependencies}
