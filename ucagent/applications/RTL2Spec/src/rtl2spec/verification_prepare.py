"""Prepare Picker inputs and a byte-preserving document handoff for ToffeeUT."""

from __future__ import annotations

import json
import ast
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ucagent.core.workspace.preparation import picker_export_command

from .documents import diagram_paths
from .evidence import local_path, read_json
from .generic_evidence import generic_input_preflight
from .runtime import SCRIPTS, preflight_environment


def handoff_documents(source: Path, destination: Path, module: str, *, include_specs: bool = True) -> None:
    """Preflight all flattened names and conflicts before copying any document bytes."""
    if destination.is_symlink() or destination.exists() and not destination.is_dir():
        raise ValueError(f"Document directory conflict: {destination}")
    design = source / f"{module}_design_document_zh.md"
    if not design.is_file():
        raise ValueError(f"Missing design document: {design}")
    specs = sorted((source / 'specs').rglob('*_spec.md')) if include_specs else []
    diagrams = diagram_paths(design)
    documents = [*specs, design, source / f"{module}_verification_plan_zh.md", *diagrams]
    copies = {}
    for path in documents:
        if not path.is_file():
            raise ValueError(f"Document source is not a file: {path}")
        target = destination / (path.relative_to(source) if path in diagrams else path.name)
        if target.parent.is_symlink() or (target.parent.exists() and not target.parent.is_dir()):
            raise ValueError(f"Document directory conflict: {target.parent}")
        if target in copies:
            raise ValueError(f"Flattened document name collision: {copies[target]} and {path}")
        if target.is_symlink() or target.exists() and (not target.is_file() or target.read_bytes() != path.read_bytes()):
            raise ValueError(f"Document target conflict: {path} -> {target}")
        copies[target] = path
    for target, path in copies.items():
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(path.read_bytes())


def run_logged(command: list[str], cwd: Path, log: Path, *, env: dict | None = None) -> None:
    """Run one external operation without retry, retaining its complete diagnostic output."""
    with log.open("xb") as stream:
        result = subprocess.run(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise ValueError(f"Command exited {result.returncode}; preserved log: {log}; command: {shlex.join(command)}")


def generation_inputs(workspace: Path, module: str, config: str, fresh: bool,
                      logs: Path, *, scala_map: object = None) -> tuple[Path, Path]:
    """Use the current explicit generation result, invoking its entry at most once for reuse."""
    result_path = local_path(workspace, f".cache/generation-{module}.json")
    available = False
    if result_path.is_file():
        result = read_json(result_path)
        rtl = local_path(workspace, result["rtl"])
        if rtl.name != f"{module}.sv" or not rtl.is_relative_to(workspace / ".cache"):
            raise ValueError(f"Generation result does not identify current module/cache: {result_path}")
        if shlex.split(result.get("command", ""))[-2:] != ["--config", config]:
            raise ValueError(f"Generation result configuration differs from {config}: {result_path}")
        filelist = rtl.parent / "filelist.f"
        available = rtl.is_file() and filelist.is_file()
    if not available:
        if fresh:
            raise ValueError(f"Fresh mission has no usable generation result/filelist: {result_path}")
        result_path.parent.mkdir(parents=True, exist_ok=True)
        if scala_map is not None and not isinstance(scala_map, dict):
            raise ValueError('fmagent.analysis.scala_map must map RTL modules to Scala declarations')
        env = preflight_environment(workspace, module, {'scala_map': scala_map or {}})
        env.update(RTL2SPEC_WORKSPACE=str(workspace), XIANGSHAN_ROOT=str(workspace / "third_party/XiangShan"),
                   RTL2SPEC_CACHE=str(workspace / ".cache"), RTL2SPEC_PYTHON=sys.executable)
        run_logged(["bash", str(SCRIPTS / "generate_rtl.sh"), "--module", module, "--config", config,
                    "--result", str(result_path)], workspace, logs / "generation.log", env=env)
        return generation_inputs(workspace, module, config, True, logs)
    return rtl, filelist


def prepare_hardware(workspace: Path, verification: Path, source: Path, module: str,
                     config: str, *, generic: bool, fresh: bool, simulator="verilator", scala_map: object = None) -> None:
    """Build the selected SystemVerilog backend, preserving the original compilation inputs."""
    if simulator not in ("verilator", "vcs", "uvs"):
        raise ValueError("RTL2Spec hands off SystemVerilog to verilator/vcs/uvs; use ToffeeUT directly for GSim FIRRTL inputs")
    environment = os.environ.copy()
    environment["PATH"] = str(Path(sys.executable).parent) + os.pathsep + environment.get("PATH", "")
    if sys.prefix != sys.base_prefix:
        environment["VIRTUAL_ENV"] = sys.prefix
    for tool in ("picker", simulator):
        if not shutil.which(tool, path=environment["PATH"]):
            raise ValueError(f"Required executable not found in PATH: {tool}")
    logs = verification / ".rtl2spec-preparation"
    if logs.exists() or logs.is_symlink():
        raise ValueError(f"Existing preparation: {logs}; preserve it and choose a new ToffeeUT workspace")
    analysis = verification / f"{module}_RTL"
    if analysis.is_symlink():
        raise ValueError(f"Analysis directory is redirected: {analysis}")
    logs.mkdir(parents=True)
    if generic:
        facts = generic_input_preflight(workspace, module)
        compilation = facts["compilation"]
        base = workspace / f"inputs/{module}"
        files = [local_path(base, name) for name in compilation["files"]]
        analysis_files = files
        includes = [local_path(base, name) for name in compilation["include_dirs"]]
        lines = [json.dumps("-I" + str(path)) for path in includes]
        lines += [json.dumps(f"+define+{name}={value}") for name, value in compilation["defines"].items()]
        lines += [json.dumps(str(path)) for path in files]
        filelist = logs / "compilation.f"
        filelist.write_text("\n".join(lines) + "\n", encoding="utf-8")
        parameters = compilation["parameters"]
    else:
        rtl, filelist = generation_inputs(workspace, module, config, fresh, logs, scala_map=scala_map)
        base = workspace
        manifest = source / "evidence/manifest.json"
        related = read_json(manifest).get("related_sources", []) if manifest.is_file() else []
        analysis_files = [rtl, *[local_path(workspace, record["path"]) for record in related]]
        parameters = {}
    copies = {}
    for path in analysis_files:
        target = local_path(analysis, path.relative_to(base))
        if not path.is_file():
            raise ValueError(f"Analysis source is missing in current project: {path}")
        if target.is_symlink() or target.exists() and (not target.is_file() or target.read_bytes() != path.read_bytes()):
            raise ValueError(f"Analysis source target conflict: {target}; choose a new workspace")
        copies[target] = path
    for target, path in copies.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            with target.open("xb") as stream:
                stream.write(path.read_bytes())
    command = picker_export_command(verification, module, module, "", simulator, filelist_path=filelist)
    for name, value in parameters.items():
        command.extend(["--rtl-param", f"{name}={value}"])
    run_logged(command, workspace, logs / "picker.log", env=environment)
    package = verification / module
    readme = package / "README.md"
    entry, library = package / "__init__.py", package / f"libUT{module}.so"
    failure = f"Expected Picker DUT{module} ({simulator}) and {library}; inspect {logs / 'picker.log'}"
    if (any(path.is_symlink() for path in (package, entry, library, readme))
            or not entry.is_file() or not library.is_file()):
        raise ValueError(failure)
    try:
        wrapper_tree = ast.parse(entry.read_text(encoding="utf-8"), filename=str(entry))
    except (OSError, SyntaxError) as error:
        raise ValueError(f"{failure}: invalid Picker wrapper") from error
    classes = [node for node in wrapper_tree.body
               if isinstance(node, ast.ClassDef) and node.name == f"DUT{module}"]
    class_assignments = [node.value for cls in classes for node in cls.body
                         if isinstance(node, (ast.Assign, ast.AnnAssign))
                         and any(isinstance(target, ast.Name) and target.id == "SIMULATOR"
                                 for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))]
    module_assignments = [node.value for node in wrapper_tree.body
                          if isinstance(node, (ast.Assign, ast.AnnAssign))
                          and any(isinstance(target, ast.Name) and target.id == "SIMULATOR"
                                  for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))]
    selected_assignment = (class_assignments[-1] if class_assignments else
                           module_assignments[-1] if module_assignments else None)
    declared_simulator = (selected_assignment.value if isinstance(selected_assignment, ast.Constant)
                          and isinstance(selected_assignment.value, str) else None)
    if len(classes) != 1 or declared_simulator != simulator:
        raise ValueError(f"{failure}: static SIMULATOR declaration does not match selected backend")
    # An early exit from wrapper initialization is not a successful import.
    log = logs / "package-import.log"
    probe = [sys.executable, "-P", "-B", str(Path(__file__).with_name("package_probe.py")),
             str(package), simulator]
    with log.open("xb") as stream, tempfile.TemporaryFile() as receipt:
        try:
            result = subprocess.run([*probe, str(receipt.fileno())], cwd=verification, env=environment,
                                    pass_fds=(receipt.fileno(),), stdout=stream, stderr=subprocess.STDOUT,
                                    check=False, timeout=60)
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"Picker package import timed out. Inspect {log}") from error
        receipt.seek(0)
        if result.returncode or receipt.read(3) != b"OK":
            raise ValueError(f"{failure} and {log}")
    requirement = f"\n# {module}\n\nTarget: {module}\n\nConfiguration: {config}\n\nDocuments: ../{module}_Doc/\n\nAnalysis sources: ../{module}_RTL/\n".encode()
    with readme.open("ab") as stream:
        stream.write(requirement)
    if generic and (base / "README.md").is_file():
        with readme.open("ab") as stream:
            stream.write(b"\n\n" + (base / "README.md").read_bytes())
