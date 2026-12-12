"""Run native FM-Agent preparation or analysis and preserve the original artifacts."""

from __future__ import annotations

import ctypes
import errno
import os
import re
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .evidence import DEFAULT_MAX_DEPTH, DEFAULT_MAX_MODULES, XIANGSHAN_SCHEMA_VERSION, output_root, read_json, validate_evidence
from .handoff import HANDOFF_FILENAME, PORTS_SUMMARY_FILENAME
from . import fmagent, fmagent_config

ANALYSIS_WORKFLOW = "xiangshan-fmagent-analysis"
ANALYSIS_REF = f"rtl2spec:{ANALYSIS_WORKFLOW}"


class ScalaMapping(BaseModel):
    """Identify a Scala declaration in a workspace-relative XiangShan source file."""

    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1)
    class_name: str = Field(alias="class", min_length=1)


class FMAgentAnalysisSettings(BaseModel):
    """Configure hierarchy capture and analysis-specific review."""

    model_config = ConfigDict(extra="forbid", strict=True)
    max_depth: int = Field(default=DEFAULT_MAX_DEPTH, ge=0)
    max_modules: int = Field(default=DEFAULT_MAX_MODULES, ge=1)
    scala_map: dict[str, ScalaMapping] = Field(default_factory=dict)
    review_states: bool = True
    review_reset_port: str = "reset"

    @field_validator("review_reset_port")
    @classmethod
    def nonblank_reset_port(cls, value: str) -> str:
        """Reject an empty port name before starting any work."""
        if not value.strip():
            raise ValueError("review_reset_port must be nonempty")
        return value


class FMAgentSettings(BaseModel):
    """Accept only the current task-level FM-Agent switches."""

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    mode: Literal["run", "reuse"] = "run"
    resume: bool = False
    isolate: bool = False
    submodule: str = "."

    @model_validator(mode="after")
    def validate_options(self):
        """Reject escaping scope and meaningless reuse options."""
        scope = Path(self.submodule)
        if not self.submodule.strip() or scope.is_absolute() or ".." in scope.parts:
            raise ValueError("submodule must be a project-relative directory")
        if self.mode == "reuse" and (self.resume or self.isolate):
            raise ValueError("reuse cannot enable resume or isolate")
        return self


class FMAgentAnalysisRunSettings(FMAgentSettings):
    """Extend native run settings with the analysis workflow's own configuration."""

    analysis: FMAgentAnalysisSettings = Field(default_factory=FMAgentAnalysisSettings)


def check_analysis_selector(value, selector: str) -> None:
    """Reject an explicit analysis section on another workflow before filling defaults."""
    if (isinstance(value, dict) and "analysis" in value
            and selector != ANALYSIS_REF):
        raise ValueError(f"{selector} conflicts with fmagent.analysis; select {ANALYSIS_WORKFLOW}")


def settings_for_workflow(value, selector: str) -> FMAgentSettings:
    """Validate explicit settings against the selected workflow before filling defaults."""
    check_analysis_selector(value, selector)
    if selector != ANALYSIS_REF:
        return FMAgentSettings.model_validate(value)
    settings = FMAgentAnalysisRunSettings.model_validate(value)
    if not settings.enabled or settings.submodule != ".":
        raise ValueError(f'{selector} requires fmagent.enabled: true and fmagent.submodule: "."')
    return settings


def settings_from_cfg(cfg, selector: str | None = None) -> FMAgentSettings:
    """Read resolved runtime configuration without consulting task YAML or bindings."""
    value = cfg.get_value("fmagent", {}) if cfg is not None else {}
    if hasattr(value, "as_dict"):
        value = value.as_dict()
    return settings_for_workflow(value, selector) if selector else FMAgentSettings.model_validate(value)


def probe_analysis_version() -> dict | None:
    """Return a diagnostic if the bound FM-Agent cannot run chip analysis."""
    root = python = None
    try:
        paths = fmagent_config.resolve_paths()
        root, python = str(paths.root), str(paths.python)
        if not fmagent.source_present(paths.root):
            observed = f"FM-Agent source missing/incomplete at {paths.root}"
        elif not paths.python.is_file() or not os.access(paths.python, os.X_OK):
            observed = f"Interpreter missing or not executable: {paths.python}"
        else:
            result = subprocess.run(
                [python, str(paths.root / "main.py"), "--list-plugin"],
                cwd=paths.root,
                env=fmagent.isolated_environment(),
                timeout=10,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode:
                observed = f"--list-plugin exited with status {result.returncode}"
            else:
                rows = [line.split() for line in result.stdout.splitlines()]
                chip = [row for row in rows if row and row[0] == "chip"]
                if len(chip) != 1:
                    observed = f"expected one chip row, found {len(chip)}"
                else:
                    version = chip[0][1] if len(chip[0]) > 1 else ""
                    match = re.fullmatch(r"V([0-9]+)\.([0-9]+)", version)
                    if match and (int(match[1]), int(match[2])) >= (0, 2):
                        return None
                    observed = f"chip version {version[:120]!r}"
    except subprocess.TimeoutExpired:
        observed = "--list-plugin timed out after 10 seconds"
    except (OSError, RuntimeError, ValueError) as exc:
        observed = str(exc)
    return {
        "ok": False,
        "error_code": "FMAGENT_CHIP_VERSION_UNAVAILABLE",
        "error": "The bound FM-Agent must expose a chip plugin at V0.2 or newer.",
        "root": root,
        "python": python,
        "observed": observed,
        "expected": "V0.2 or newer",
        "next_action": "Correct the FM-Agent root/Python binding, then restart the task.",
    }


def workflow_paths(workspace: Path, module: str, output: str, kind: str, *,
                   require_empty_output: bool = True) -> tuple[Path, Path, Path]:
    """Protect outputs against input-project and actual Git-root overlap."""
    workspace = workspace.resolve()
    project = workspace / (f"inputs/{module}" if kind == "generic" else "third_party/XiangShan")
    if project.is_symlink() or not project.is_dir():
        raise ValueError(f"Input project must be an existing ordinary directory: {project}")
    project = project.resolve()
    if not project.is_relative_to(workspace):
        raise ValueError(f"Input project escapes workspace: {project}")
    for raw in (workspace / output, workspace / (output + "-fmagent")):
        current = workspace
        for part in raw.relative_to(workspace).parts:
            current /= part
            if current.is_symlink():
                raise ValueError(f"Output path redirects through a symlink: {current}")
    folder = output_root(workspace, output)
    native = output_root(workspace, output + "-fmagent")
    result = subprocess.run(["git", "-C", str(project), "rev-parse", "--show-toplevel"],
                            capture_output=True, text=True, timeout=10, env=fmagent.isolated_environment())
    input_root = Path(result.stdout.strip()).resolve() if result.returncode == 0 else project
    for target in (folder, native):
        if target.is_relative_to(input_root) or input_root.is_relative_to(target) or target.is_relative_to(project) or project.is_relative_to(target):
            raise ValueError(f"Output overlaps input project/repository: {target}; input: {input_root}")
        must_be_empty = target == native or require_empty_output
        if target.exists() and (not target.is_dir() or (must_be_empty and any(target.iterdir()))):
            raise FileExistsError(f"Output must be absent or empty: {target}; preserve it and choose a new output")
    return project, folder, native


def validate_runtime_dirs(project: Path) -> None:
    """Reject redirected or Git-tracked runtime data before launching or moving it."""
    for name in ("fm_agent", ".codegraph"):
        source = project / name
        if source.is_symlink() or (source.exists() and not source.is_dir()):
            raise ValueError(f"Runtime path must be an ordinary directory: {source}")
        result = subprocess.run(["git", "-C", str(project), "ls-files", "-z", "--", name],
                                capture_output=True, timeout=10, env=fmagent.isolated_environment())
        if result.returncode == 0 and result.stdout:
            raise ValueError(f"Runtime path contains Git-tracked data: {source}; preserve it and select an untracked runtime directory")


def rename_no_replace(source: Path, target: Path) -> None:
    """Atomically move on the same filesystem without replacing even an empty directory."""
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        operation = library.renamex_np
        operation.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = operation(os.fsencode(source), os.fsencode(target), 4)
    elif sys.platform.startswith("linux"):
        operation = library.renameat2
        operation.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = operation(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    else:
        raise OSError(errno.ENOTSUP, "Atomic no-replace rename is unavailable", str(source))
    if result:
        error = ctypes.get_errno()
        raise OSError(error, f"Cannot move {source} to {target}: {os.strerror(error)}")


def move_runtime_dirs(project: Path, native: Path) -> None:
    """Preserve both actual directories, reporting every partial location on failure."""
    if native.is_symlink() or native.resolve() != native or not native.is_dir():
        raise ValueError(f"Native destination redirected or missing; preserve runtime data at {project}: {native}")
    validate_runtime_dirs(project)
    errors = []
    for name in ("fm_agent", ".codegraph"):
        source, target = project / name, native / name
        if source.exists():
            try:
                rename_no_replace(source, target)
            except OSError as exc:
                errors.append(str(exc))
    if errors:
        locations = {name: {"source": str(project / name), "source_exists": (project / name).exists(),
                            "destination": str(native / name), "destination_exists": (native / name).exists()}
                     for name in ("fm_agent", ".codegraph")}
        raise OSError(f"Runtime move failed: {errors}; preserved locations: {locations}")


def group_is_running(group: int) -> bool:
    """Exclude zombies when checking whether process-group writers remain alive."""
    result = subprocess.run(["ps", "-eo", "pgid=,stat="], capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise RuntimeError("Cannot confirm FM-Agent process-group shutdown")
    return any(len(fields := line.split()) == 2 and fields[0] == str(group) and not fields[1].startswith("Z")
               for line in result.stdout.splitlines())


def stop_writers(process: subprocess.Popen) -> None:
    """Reap the native parent and stop all remaining same-group writers with bounded waits."""
    for signum in (signal.SIGTERM, signal.SIGKILL):
        if not group_is_running(process.pid):
            process.wait(timeout=2)
            return
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            process.poll()
            if not group_is_running(process.pid):
                process.wait(timeout=2)
                return
            time.sleep(0.05)
    raise RuntimeError(f"FM-Agent writers may still be active (group {process.pid}); runtime data not moved")


def preserve_native_run(project: Path, native: Path, settings: FMAgentSettings, arguments: list[str],
                        *, env_overrides: dict[str, str] | None = None) -> None:
    """Run or reuse native data, stop writers, and preserve the original directories."""
    command, cwd = None, None
    if settings.mode == "reuse":
        if not (project / "fm_agent").is_dir():
            raise ValueError(f"reuse requires existing {project / 'fm_agent'}; restore a copy manually or choose run")
    else:
        paths = fmagent_config.resolve_paths()
        state, detail = fmagent.local_status(paths)
        if state != "ready":
            raise ValueError(f"FM-Agent environment unavailable: {detail}; use rtl2spec fmagent fetch/install/bind/status")
        cwd = paths.root
        command = [str(paths.python), str(cwd / "main.py"), str(project), *arguments]
        if settings.resume:
            command.append("--resume")
        if settings.isolate:
            command.append("--isolate")
    native.mkdir(parents=True, exist_ok=True)
    process = None
    previous = {}
    permissions = []
    failure = None

    def cancel(signum, frame):
        """Turn a catchable termination into cancellation with local cleanup."""
        raise KeyboardInterrupt(f"FM-Agent preparation cancelled by signal {signum}")

    try:
        if threading.current_thread() is threading.main_thread():
            for signum in (signal.SIGINT, signal.SIGTERM):
                previous[signum] = signal.signal(signum, cancel)
        entries = [project]
        for name in ("fm_agent", ".codegraph"):
            source = project / name
            if source.exists():
                entries.extend([source, *source.rglob("*")])
        for path in entries:
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                continue
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise ValueError(f"Runtime operation path must be a regular file or directory: {path}")
            if not mode & stat.S_IWUSR:
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                permissions.append((descriptor, stat.S_IMODE(os.fstat(descriptor).st_mode), path))
                os.fchmod(descriptor, stat.S_IMODE(mode) | stat.S_IWUSR)
        if command:
            with (native / "pipeline.log").open("xb") as log:
                env = fmagent.isolated_environment()
                env.update(env_overrides or {})
                process = subprocess.Popen(command, cwd=cwd, env=env,
                                           stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                code = process.wait()
                if code:
                    raise RuntimeError(f"FM-Agent exited with status {code}; inspect {native / 'pipeline.log'}")
    except BaseException as exc:
        failure = exc
    finally:
        try:
            for signum in previous:
                signal.signal(signum, signal.SIG_IGN)
            try:
                if process is not None:
                    stop_writers(process)
            except BaseException as exc:
                if failure is None:
                    failure = exc
                else:
                    failure.add_note(str(exc))
            else:
                try:
                    move_runtime_dirs(project, native)
                except BaseException as exc:
                    if failure is None:
                        failure = exc
                    else:
                        failure.add_note(str(exc))
        finally:
            restoration_errors = []
            for descriptor, mode, original in reversed(permissions):
                try:
                    os.fchmod(descriptor, mode)
                except OSError as exc:
                    restoration_errors.append(f"{original}: {exc}")
                finally:
                    os.close(descriptor)
            for signum, handler in previous.items():
                signal.signal(signum, handler)
            if restoration_errors:
                error = OSError(f"Cannot restore preserved runtime permissions: {restoration_errors}")
                if failure is None:
                    failure = error
                else:
                    failure.add_note(str(error))
    if failure is not None:
        raise failure


def prepare(workspace: Path, module: str, output: str, kind: str, settings: FMAgentSettings) -> dict:
    """Execute run/reuse once and collect the original specification references."""
    project, folder, native = workflow_paths(workspace, module, output, kind)
    scope = project / settings.submodule
    if not scope.is_dir() or not scope.resolve().is_relative_to(project):
        raise ValueError(f"submodule must resolve to a directory within {project}: {scope}")
    validate_runtime_dirs(project)
    arguments = ["--plugin", "chip", "--only-spec"]
    if settings.submodule != ".":
        arguments += ["--submodule", settings.submodule]
    preserve_native_run(project, native, settings, arguments)
    extracted = native / "fm_agent/extracted_functions"
    references, specs = [], []
    if extracted.exists():
        if extracted.is_symlink() or not extracted.is_dir():
            raise ValueError(f"Artifact root must be an ordinary directory: {extracted}")
        for path in sorted(extracted.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Artifact paths must not redirect: {path}")
            if path.is_file() and (path.name.endswith("_spec.md") or path.name.endswith("_info.md")):
                references.append(path.relative_to(workspace).as_posix())
                if path.name.endswith("_spec.md"):
                    specs.append(path)
    return {"project": project, "output": folder, "native": native, "extracted": extracted,
            "specs": specs, "references": references}


def run_analysis(workspace: Path, module: str, config: str, output: str, settings: FMAgentSettings) -> dict:
    """Run chip analysis against signed XiangShan evidence and collect native references."""
    if settings.submodule != ".":
        raise ValueError(f"xiangshan-fmagent-analysis takes its scope from {HANDOFF_FILENAME}; "
                         'set fmagent.submodule: "."')
    workspace = workspace.resolve()
    validate_evidence(workspace, module, config, output, expected_schema=XIANGSHAN_SCHEMA_VERSION)
    evidence = output_root(workspace, output) / "evidence"
    handoff_path = evidence / HANDOFF_FILENAME
    ports_summary_path = evidence / PORTS_SUMMARY_FILENAME
    handoff = read_json(handoff_path)
    root = next(record for record in handoff["modules"] if record["rtl_name"] == handoff["root_module"])
    if root["scala"]["status"] == "unresolved":
        raise ValueError(f"{handoff_path}: root module {module} needs a resolved Scala mapping; "
                         "configure fmagent.analysis.scala_map for the root module and regenerate evidence")
    project, folder, native = workflow_paths(workspace, module, output, "xiangshan", require_empty_output=False)
    validate_runtime_dirs(project)
    if settings.mode == "reuse":
        mode = project / "fm_agent/chip/mode.json"
        snapshot = project / "fm_agent/chip_analysis/handoff_snapshot.json"
        for path in (mode, snapshot):
            if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
                raise ValueError(f"FM-Agent analysis reuse requires a regular file without symlinks: {path}")
        if read_json(mode).get("mode") != "analysis":
            raise ValueError(f"{mode}: FM-Agent reuse requires mode 'analysis'")
        if snapshot.read_bytes() != handoff_path.read_bytes():
            raise ValueError(f"{snapshot}: saved handoff differs from {handoff_path}; restore the matching analysis or choose run")
    arguments = ["--plugin", "chip", "--only-spec", "--domain-knowledge", str(ports_summary_path.resolve())]
    preserve_native_run(project, native, settings, arguments,
                        env_overrides={"RTL2SPEC_FMAGENT_HANDOFF": str(handoff_path.resolve())})

    runtime = native / "fm_agent"
    prompts = runtime / "spec_prompts"
    context = prompts / "domain_context"
    extracted = runtime / "extracted_functions"
    if extracted.is_symlink() or (extracted.exists() and not extracted.is_dir()):
        raise ValueError(f"Artifact root must be an ordinary directory: {extracted}")
    domain_context, analysis_cards, constraints = [], [], []
    for name in ("engine_overview.txt", "phase_01_types.txt"):
        path = context / name
        if path.is_file():
            domain_context.append(path.relative_to(workspace).as_posix())
    for path in sorted(extracted.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Artifact paths must not redirect: {path}")
        if path.is_file():
            if path.name.endswith("_analysis.md"):
                analysis_cards.append(path.relative_to(workspace).as_posix())
            elif path.name.endswith("_constraints.md"):
                constraints.append(path.relative_to(workspace).as_posix())
    return {"project": project, "output": folder, "native": native, "extracted": extracted,
            "domain_context": domain_context, "analysis_cards": analysis_cards, "constraints": constraints,
            "references": domain_context + sorted(analysis_cards + constraints)}


def export_specs(prepared: dict) -> dict:
    """Copy the cached spec set byte-for-byte without overwriting any export directory."""
    target = prepared["output"] / "specs"
    if prepared["output"].resolve() != prepared["output"]:
        raise ValueError(f"Spec output parent redirects: {prepared['output']}")
    target.mkdir(parents=True, exist_ok=False)
    for source in prepared["specs"]:
        if source.is_symlink() or not source.resolve().is_relative_to(prepared["extracted"]):
            raise ValueError(f"Spec path redirects outside original artifacts: {source}")
        destination = target / source.relative_to(prepared["extracted"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as reader, destination.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
    return {"spec_count": len(prepared["specs"]), "output": str(target)}
