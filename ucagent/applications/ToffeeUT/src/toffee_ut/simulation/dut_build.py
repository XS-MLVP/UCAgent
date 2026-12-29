"""Build supplied RTL with bounded Picker options and checked input identities."""

import ast
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
from typing import Literal
from uuid import uuid4

from ucagent.core.workspace.preparation import PICKER_SIMULATORS, simulator_rw_mode

from ..workspace.paths import cached_digest, has_content, local_path, write_json
from ..workspace.launch_inputs import check_main_source
from ..workspace.layout import project_layout
from .process import execute
from .build_receipts import package_files, workspace_origin


Simulator = Literal["verilator", "vcs", "gsim", "uvs"]
LINE_COVERAGE_SIMULATORS = {"verilator", "vcs"}


def package_entry(workspace, layout, native=None, *, projected=None):
    """Select the same workspace package as project initialization."""
    from ..workspace.project_setup import has_layout

    entry = layout["root"] / "dut" / layout["dut"] / "__init__.py"
    if projected is not None:
        if entry not in projected and (native or not has_layout(layout["root"], includes=projected.__contains__)):
            entry = local_path(workspace, native or layout["dut"]) / "__init__.py"
        return projected.get(entry)
    if not entry.is_file() and (native or not has_layout(layout['root'])):
        entry = local_path(workspace, native or layout["dut"]) / "__init__.py"
    if entry.is_file():
        return local_path(workspace, entry.relative_to(Path(workspace).resolve()).as_posix())
    return None


def resolve_simulator(entry, export_name, *, configured=None, declared=None):
    """Reconcile explicit choices with Picker's static declaration without importing the package."""
    choices = set()
    for choice in (configured, declared):
        if choice is not None:
            if not isinstance(choice, str) or choice not in PICKER_SIMULATORS:
                raise ValueError(f"ut_simulator must be one of {', '.join(PICKER_SIMULATORS)} or null")
            choices.add(choice)
    if entry is not None:
        try:
            module = ast.parse(entry.read_text())
        except SyntaxError as error:
            raise ValueError(f"Cannot parse native package: {entry}") from error
        classes = [node for node in module.body if isinstance(node, ast.ClassDef)
                   and node.name == 'DUT' + export_name]
        for scope in [*classes, module]:
            for node in reversed(scope.body):
                if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(target, ast.Name) and target.id == 'SIMULATOR' for target in targets):
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        if node.value.value not in PICKER_SIMULATORS:
                            raise ValueError(f"Unsupported SIMULATOR declaration in {entry}")
                        choices.add(node.value.value)
                    break
            else:
                continue
            # A class declaration overrides the module, including a dynamic value.
            break
        if not choices:
            raise ValueError(f"Cannot identify the simulator for {entry}; set runtime_options.ut_simulator "
                             "or pass --simulator to toffee-ut run.")
    if len(choices) > 1:
        raise ValueError("The selected simulator, build recipe and compiled DUT package disagree")
    return next(iter(choices), 'verilator')


def _filelist_text(includes, sources, render_path):
    """Render a Picker filelist with its declared path convention."""
    return ("".join(f'"+incdir+{render_path(path)}"\n' for path in includes)
            + "".join(f'"{render_path(path)}"\n' for path in sources))


def _validate_rtl_defines(defines):
    """Require unique names and single-token RTL literals in command order."""
    seen = set()
    for entry in defines:
        name, equal, value = entry.partition("=")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or (equal and not value):
            raise ValueError(f"Invalid rtl_defines entry {entry!r}; use NAME or NAME=VALUE with a nonempty value")
        if name in seen:
            raise ValueError(f"Duplicate rtl_defines macro: {name}")
        seen.add(name)
        # Picker forwards values through Make and CMake. Keep single-token SV
        # literals, but reject separators/expansions rather than adding flags.
        if any(ord(char) < 32 or char.isspace() or char in '\x00$;"`\\#+' for char in value):
            raise ValueError(f"Unsafe rtl_defines value for {name}: {value!r}; use a single-token RTL literal")
        for match in re.finditer("'", value):
            rest = value[match.end():]
            if not re.match(r"(?:[sS]?[bBoOdDhH]|[01xXzZ]|\{)", rest) and not (
                    rest.startswith("(") and match.start() > 0 and re.match(r"[A-Za-z0-9_\]]", value[match.start() - 1])):
                raise ValueError(f"Unsafe rtl_defines apostrophe for {name}: {value!r}; use an RTL literal")


def _picker_command(picker, source, recipe, destination, wave, options, render_path=str):
    """Describe the same build for execution and receipt validation."""
    command = [picker, "export", render_path(source)]
    if recipe is not None:
        command.extend(["--fs", render_path(recipe)])
    if options["timing"]:
        command.extend(["-V", "--timing"])
    for define in options["rtl_defines"]:
        command.extend(["--rtl-define", define])
    simulator = options.get("simulator", "verilator")
    access = simulator_rw_mode(simulator)
    command.extend(["--sim", simulator, "--rw", access, "--sname", options["top"],
                    "--tname", options["export_name"], "--tdir", render_path(destination)])
    if wave is not None:
        command.extend(["-c", "-w", render_path(wave)])
    return [*command, "-j", str(options["jobs"])]


def _checked_path(workspace, path):
    """Reject escapes and characters reinterpreted by Picker's generated build files."""
    path = Path(path)
    if any(ord(char) < 32 or char in "\"'\\#$`;+,<>&|(){}!*?[]" for char in str(path)):
        raise ValueError(f"Picker input/output path contains unsupported characters: {path}")
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError(f"Cannot resolve build input/output path: {path}") from error
    if not resolved.is_relative_to(workspace):
        raise ValueError(f"Build input/output path escapes the workspace: {path}")
    return path


def _input_snapshot(workspace, sources, include_dirs, cwd):
    """Hash include trees and literal include closure, rejecting unsafe or opaque inputs."""
    inputs, targets, directories = {}, {}, {}
    pending = list(sources)

    def visit(directory, ancestors):
        """Follow workspace-local directory links without permitting recursive aliases."""
        directory = _checked_path(workspace, directory)
        resolved = directory.resolve()
        if resolved in ancestors:
            raise ValueError(f"Recursive include directory link: {directory}")
        directories[directory.relative_to(workspace).as_posix()] = resolved.relative_to(workspace).as_posix()
        for path in sorted(directory.iterdir()):
            _checked_path(workspace, path)
            if path.is_dir():
                visit(path, ancestors | {resolved})
            elif path.is_file():
                pending.append(path)
            else:
                raise ValueError(f"Include input must be a regular file or directory: {path}")

    for directory in include_dirs:
        visit(directory, set())
    parsed = set(sources)
    scanned = set()
    while pending:
        path = _checked_path(workspace, pending.pop())
        relative = path.relative_to(workspace).as_posix()
        if relative not in inputs:
            if not path.is_file():
                raise ValueError(f"Build input is missing or not a regular file: {path}")
            inputs[relative] = cached_digest(path)
            targets[relative] = path.resolve().relative_to(workspace).as_posix()
        if path not in parsed and path.suffix not in {".v", ".sv", ".vh", ".svh"}:
            continue
        if relative in scanned:
            continue
        scanned.add(relative)
        # This is a conservative dependency scan, not a preprocessor: inactive
        # literal includes are checked too; computed includes fail closed.
        text = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"',
                      lambda match: match[0] if match[0].startswith('"') else " ",
                      path.read_text(), flags=re.S)
        for match in re.finditer(r'"(?:\\.|[^"\\])*"|`include\b([^\r\n]*)', text):
            if match[1] is None:
                continue
            literal = re.fullmatch(r'\s*"([^"\r\n]+)"\s*', match[1])
            if literal is None:
                raise ValueError(f"Build input requires a literal `include path for fingerprinting: {path}")
            name = Path(literal[1])
            if name.is_absolute():
                raise ValueError(f"Absolute `include path is not allowed: {path}: {name}")
            found = []
            for directory in dict.fromkeys((path.parent, path.resolve().parent, *include_dirs, cwd)):
                candidate = directory / name
                _checked_path(workspace, candidate)
                # Lexically deleting '..' would change symlink/.. semantics.
                # Retain the lookup target as evidence, then scan its real path.
                targets[candidate.relative_to(workspace).as_posix()] = candidate.resolve().relative_to(workspace).as_posix()
                if ".." in candidate.parts:
                    candidate = candidate.resolve()
                if candidate.is_file():
                    found.append(candidate)
            if not found:
                raise ValueError(f"Literal `include input not found: {path}: {name}; declare include_dirs")
            pending.extend(found)
            parsed.update(found)
    return {"inputs": inputs, "input_targets": targets, "include_directories": directories}


class BuildInputError(ValueError):
    """Carry the same bounded input problem through tools and stage audits."""

    def __init__(self, code, message, **details):
        """Identify the affected paths and the operator action required."""
        super().__init__(message)
        self.diagnostic = dict(error_code=code, error=message, **details,
                               next_action="请操作者核对源目录、工作区、ut_rtl_dirs 和构建配方，修正后重新盘点输入。")


def build_paths(workspace, root, source_file, filelist, include_dirs, simulator):
    """Resolve declared inputs without invoking the compiler or examining generated outputs."""
    sources, includes, missing, absent_dirs = [], [], [], []
    for field, names in (("source_file", [source_file]), ("filelist", filelist or []),
                         ("include_dirs", include_dirs or [])):
        for name in names:
            try:
                path = _checked_path(workspace, local_path(workspace, name))
            except ValueError as error:
                raise BuildInputError("UT_BUILD_INPUT_PATH", f"{field}: {str(error)[:500]}",
                                      artifact=str(name)[:300]) from error
            directory = field == "include_dirs"
            if not path.exists():
                (absent_dirs if directory else missing).append(name)
                continue
            if directory:
                if not path.is_dir() or any(path.resolve().is_relative_to(out.resolve())
                        or out.resolve().is_relative_to(path.resolve()) for out in (root / "dut", root / "results")):
                    raise BuildInputError("UT_BUILD_INPUT_DIRECTORY",
                                          f"include_dirs requires an existing directory outside dut/results: {name}",
                                          artifact=name)
                includes.append(path)
            else:
                suffixes = {".fir"} if simulator == "gsim" else {".v", ".sv"}
                if not path.is_file() or path.suffix not in suffixes:
                    raise BuildInputError("UT_BUILD_INPUT_TYPE",
                                          f"{field} requires a regular {' or '.join(sorted(suffixes))} file: {name}",
                                          artifact=name)
                if not has_content(path):
                    raise BuildInputError("UT_BUILD_INPUT_EMPTY", f"{field} 指定的 RTL 输入 {name} 为空。",
                                          artifact=name)
                sources.append(path)
    if missing or absent_dirs:
        count = len(missing) + len(absent_dirs)
        first = (missing or absent_dirs)[0]
        raise BuildInputError("UT_BUILD_INPUT_MISSING", f"构建缺少 {count} 个输入，首项为 {first}。",
                              artifact=first, missing_count=count, missing_files=missing[:12],
                              missing_directories=absent_dirs[:12])
    return sources, includes


def check_build_inventory(workspace, root, options, inventory, rtl_dirs):
    """Require every build source in the inventory unless outside an explicit review scope."""
    if options is None:
        return {}
    workspace = Path(workspace).resolve()
    sources, _ = build_paths(workspace, root, options["source_file"], options.get("filelist"),
                             options.get("include_dirs"), options.get("simulator", "verilator"))
    if not isinstance(inventory, dict) or not isinstance(inventory.get("rtl"), dict):
        return {}  # The inputs gate reports missing/malformed inventories separately.
    omitted = sorted({p.relative_to(workspace).as_posix() for p in sources} - inventory["rtl"].keys())
    if not omitted:
        return {}
    selectors = [local_path(workspace, name, allow_root=True) for name in rtl_dirs or []]
    missing = [name for name in omitted if not selectors or any(
        (workspace / name).is_relative_to(path) for path in selectors)]
    if missing:
        raise BuildInputError("UT_BUILD_INPUT_UNREVIEWED", f"RTL 盘点遗漏 {len(missing)} 个构建输入，首项为 {missing[0]}。",
                              artifact=missing[0], missing_count=len(missing), missing_files=missing[:12])
    return {"outside_review_count": len(omitted), "outside_review_files": omitted[:12]}


def build_diagnostic(workspace, log, report):
    """Read bounded compiler output, keeping cancellation and input failures authoritative."""
    options = report["options"]
    diagnostic = {"error_code": "DUT_BUILD_FAILED", "error": report["error"][:500],
                  "next_action": "查看本次构建日志并修正输入。保留日志，如有残留包先请操作者归档再重试。",
                  "artifact": report["logs"] + "/build.json"}
    if report.get("interrupted") or report.get("source_changed") or report.get("execution_error"):
        return diagnostic
    for name in ("stderr.log", "stdout.log"):
        path = local_path(workspace, (log / name).relative_to(workspace).as_posix())
        if not path.is_file() or path.resolve() != path:
            continue
        with path.open("rb") as stream:
            lines = stream.read(1024 * 1024).decode("utf-8", "replace").splitlines()
        for line in lines:
            line = line.strip()[:600]
            if not re.search(r"^%Error\b|(?:^|\s)(?:fatal )?error[:\[]|^fatal:", line, re.I):
                continue
            diagnostic.update(error=line.replace(str(workspace) + "/", ""), artifact=report["logs"] + "/" + name)
            match = re.match(r"%Error(?:-([\w-]+))?: (.+?):(\d+):(\d+):", line)
            if match:
                code, source, row, column = match.groups()
                relative = source.removeprefix(str(workspace) + "/")
                if relative in report["inputs"]:
                    diagnostic.update(artifact=relative, line=int(row), column=int(column))
                if code == "NEEDTIMINGOPT" and options["simulator"] == "verilator" and options["timing"] is False:
                    diagnostic.update(error_code="UT_BUILD_TIMING_REQUIRED", observed={"timing": False},
                                      next_action="请操作者确认延时语义和配方 timing: true，保留日志并归档残留包后重新构建。")
            return diagnostic
    return diagnostic


def build_dut(workspace, dut, project, source_file, *, top=None, filelist=None, jobs=2,
              simulator: Simulator = "verilator", timing=False, rtl_defines=None, include_dirs=None,
              timeout=1200, cancelled=lambda: False, progress=lambda message: None):
    """Export new RTL with optional timing, canonical macros and workspace-local includes."""
    if type(timeout) is not int or not 1 <= timeout <= 14400:
        raise ValueError("Build timeout must be an integer in 1..14400 seconds")
    if not isinstance(simulator, str) or simulator not in PICKER_SIMULATORS:
        raise ValueError(f"simulator must be one of {', '.join(PICKER_SIMULATORS)}")
    workspace = Path(workspace).resolve()
    layout = project_layout(workspace, dut, project)
    check_main_source(workspace, dut, source_file)
    top = layout["top"] if top is None else top
    if (not isinstance(top, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", top)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", layout["export_name"])
            or type(jobs) is not int or not 1 <= jobs <= 32):
        raise ValueError("top/export_name must be identifiers and jobs must be an integer in 1..32")
    if type(timing) is not bool:
        raise ValueError("timing must be a boolean")
    if timing and simulator != "verilator":
        raise ValueError("timing is a Verilator option; omit it for this simulator")
    lists = {"filelist": filelist, "rtl_defines": rtl_defines, "include_dirs": include_dirs}
    for name, value in lists.items():
        if value is not None and (not isinstance(value, list) or any(not isinstance(item, str) for item in value)):
            raise ValueError(f"{name} must be a list of strings")
    if simulator == "gsim" and any(lists.values()):
        raise ValueError("GSim takes one complete .fir source, without filelist, include_dirs or rtl_defines")
    defines = list(rtl_defines or [])
    _validate_rtl_defines(defines)
    root = _checked_path(workspace, layout["root"])
    destination = local_path(workspace, (Path(project) / "dut" / dut).as_posix())
    if destination.exists() or destination.is_symlink():
        raise ValueError("DUT package already exists; use it or ask the operator to archive it before rebuilding")
    for directory in (destination.parent, root / "results"):
        _checked_path(workspace, directory)
        if directory.is_symlink() or not directory.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Build outputs must remain in the project's own dut/results directories: {directory}")
        if directory.exists() and not directory.is_dir():
            raise ValueError(f"Build output directory is not a directory: {directory}")
    sources, includes = build_paths(workspace, root, source_file, filelist, include_dirs, simulator)
    source = sources[0]
    before = _input_snapshot(workspace, sources, includes, root)
    options = {"simulator": simulator, "timing": timing, "rtl_defines": defines, "include_dirs": list(include_dirs or []),
               "source_file": source_file, "filelist": list(filelist or []), "top": top,
               "export_name": layout["export_name"], "jobs": jobs}
    picker = shutil.which("picker")
    if picker is None:
        raise ValueError("Picker is unavailable; ask the operator to install the native toolchain")
    destination.parent.mkdir(parents=True, exist_ok=True)
    log = local_path(root, "results/build-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
    log.mkdir(parents=True, exist_ok=False)
    recipe = None
    if sources[1:] or includes:
        # Picker resolves entries relative to the filelist, independently of cwd.
        recipe = log / "inputs.f"
        recipe.write_text(_filelist_text(includes, sources[1:], lambda path: os.path.relpath(path, log)))
    suffix = PICKER_SIMULATORS[simulator]["waveform_suffix"]
    wave = log / f"layout.{suffix}" if suffix else None
    command = _picker_command(picker, source, recipe, destination, wave, options)
    receipt_command = _picker_command("picker", source, recipe, destination, wave, options,
                                      lambda path: path.relative_to(workspace).as_posix())
    generated = {"inputs.f": cached_digest(recipe)} if recipe is not None else {}
    execution_error, input_error = "", ""
    returncode, interrupted = None, ""
    try:
        if cancelled():
            interrupted = "cancelled"
        elif _input_snapshot(workspace, sources, includes, root) != before:
            input_error = "Build inputs changed before Picker was started"
        elif destination.exists() or destination.is_symlink():
            execution_error = "DUT package appeared before Picker was started; nothing was replaced"
        else:
            returncode, interrupted = execute(command, root, log / "stdout.log", log / "stderr.log",
                                              timeout, cancelled, progress)
    except (OSError, ValueError, RuntimeError) as error:
        execution_error = str(error)
    changed_inputs = []
    try:
        after = _input_snapshot(workspace, sources, includes, root)
        for kind in before:
            changed_inputs.extend(name for name in before[kind].keys() | after[kind].keys()
                                  if before[kind].get(name) != after[kind].get(name))
        changed_inputs.extend((log / name).relative_to(workspace).as_posix()
                              for name, identity in generated.items() if cached_digest(log / name) != identity)
        changed_inputs = sorted(set(changed_inputs))
        changed = bool(changed_inputs)
    except (OSError, ValueError, RuntimeError) as error:
        changed, input_error = True, str(error)
    changed = changed or bool(input_error)
    for name in ("stdout.log", "stderr.log"):
        (log / name).touch(exist_ok=True)
    ok = (not interrupted and not changed and not execution_error and returncode == 0
          and (destination / "__init__.py").is_file())
    report = {"ok": ok, "path_format": "workspace-relative", "cwd": root.relative_to(workspace).as_posix(),
               "workspace_origin": workspace_origin(workspace),
               "command": receipt_command, "timeout": timeout, "returncode": returncode, "interrupted": interrupted,
              "source_changed": changed, **before, "options": options, "generated_inputs": generated,
              "changed_inputs": changed_inputs,
              "execution_error": execution_error, "input_error": input_error, "top": top,
               "package": destination.relative_to(root).as_posix(), "logs": log.relative_to(root).as_posix()}
    if ok:
        try:
            report["package_files"] = package_files(workspace, destination)
        except (ValueError, OSError) as error:
            ok = report["ok"] = False
            execution_error = report["execution_error"] = f"Cannot fingerprint native build output: {error}"
    if not ok:
        report.update(error_code="DUT_BUILD_FAILED", error=(input_error or execution_error or
                      (f"Build inputs changed: {changed_inputs[:12]}" if changed else
                       f"Build failed: returncode={returncode}, interrupted={interrupted!r}; expected {destination / '__init__.py'}.")),
                       next_action="Read the build logs; fix inputs or ask the operator before replacing partial output.")
        report["diagnostic"] = build_diagnostic(workspace, log, report)
    write_json(log / "build.json", report)
    return report
