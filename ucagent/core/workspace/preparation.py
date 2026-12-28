"""Workflow-owned preparation contracts and bounded workspace copying."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
import shutil
import hashlib
import json
import os
import stat

from pydantic import BaseModel, ConfigDict


IGNORED_SOURCE_NAMES = frozenset({
    ".ucagent", ".git", "__pycache__", ".venv", ".pytest_cache", ".mypy_cache", ".ruff_cache",
})


def _ignored_source(path):
    """Exclude only known tool state and bytecode, preserving business directories."""
    return path.name in IGNORED_SOURCE_NAMES or (path.name.endswith(".pyc") and path.is_file())


def _includes_source_path(relative, selected_paths):
    """Include a selected file and the directories needed to reach it."""
    return selected_paths is None or relative == "." or any(
        selected == relative or selected.startswith(relative + "/") for selected in selected_paths)


def preparation_source_paths(source, excluded_paths=(), check=None, selected_paths=None):
    """Enumerate exactly the ordinary input files accepted by workspace copying, including dotfiles."""
    root = Path(source).resolve()
    excluded = tuple(Path(path).resolve() for path in excluded_paths)
    pending = [root]
    while pending:
        if check is not None:
            check()
        path = pending.pop()
        if not _includes_source_path(path.relative_to(root).as_posix(), selected_paths):
            continue
        if any(path.resolve().is_relative_to(item) for item in excluded):
            continue
        if not path.resolve().is_relative_to(root):
            raise ValueError(f"Source symlink escapes workspace: {path}")
        if path.is_symlink() and path.is_dir():
            raise ValueError(f"Source directory symlink cannot be copied safely: {path}")
        if path.is_dir():
            pending.extend(reversed(sorted(child for child in path.iterdir()
                if not _ignored_source(child))))
        elif path.is_file():
            yield path
        else:
            raise ValueError(f"Source input must be a regular file or directory: {path}")


def preparation_manifest(source, excluded_paths=(), check=None, selected_paths=None):
    """Fingerprint the exact files selected for preparation, or the entire source tree."""
    root = Path(source).resolve()
    selected = {Path(path).as_posix() for path in selected_paths} if selected_paths is not None else None
    manifest = {}
    paths = preparation_source_paths(root, excluded_paths, check, selected)
    for path in paths:
        relative = path.relative_to(root).as_posix()
        if selected is not None and relative not in selected:
            continue
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                if check is not None:
                    check()
                digest.update(block)
                size += len(block)
        manifest[relative] = {"size": size, "sha256": digest.hexdigest()}
    if selected is not None and manifest.keys() != selected:
        missing = sorted(selected - manifest.keys())
        raise ValueError(f"Selected source files are missing or not regular files: {missing}")
    return manifest


def preparation_digest(manifest, *, config=None, source=None):
    """Hash business inputs; the selected config is separately covered by its resolved business digest."""
    excluded = None
    if config and source and Path(config).resolve().is_relative_to(Path(source).resolve()):
        excluded = Path(config).resolve().relative_to(Path(source).resolve()).as_posix()
    return hashlib.sha256(json.dumps({key: value for key, value in manifest.items() if key != excluded},
                                    sort_keys=True).encode()).hexdigest()


class PreparationOptions(BaseModel):
    """Reject undeclared workflow preparation options."""
    model_config = ConfigDict(extra="forbid", strict=True)


@dataclass
class WorkspacePreparation:
    """Give a workflow isolated paths and managed progress, cancellation and commands."""
    source: Path
    workspace: Path
    dut_name: str
    options: BaseModel
    progress: Callable[[str], None]
    check_cancelled: Callable[[], None]
    run_command: Callable
    cache: Path | None = None
    excluded_paths: tuple[Path, ...] = ()
    source_manifest: dict | None = None
    selected_paths: tuple[str, ...] | None = None

    source_categories: dict[str, str] = field(default_factory=dict)
    copied: dict[str, Path] = field(default_factory=dict)

    def includes(self, path):
        """Apply the same selection to layout discovery and recursive copying."""
        return _includes_source_path(Path(path).relative_to(self.source).as_posix(), self.selected_paths)

    def copy(self, source, destination):
        """Copy inputs without following directory links or importing runtime state."""
        source, destination = Path(source), Path(destination)
        relative = source.relative_to(self.source).as_posix()
        if not self.includes(source):
            return
        if not source.resolve().is_relative_to(self.source.resolve()):
            raise ValueError(f"Source symlink escapes workspace: {source.name}")
        if not destination.resolve().is_relative_to(self.workspace.resolve()):
            raise ValueError("Preparation destination escapes workspace")
        self.check_cancelled()
        if any(source.resolve().is_relative_to(path) for path in self.excluded_paths):
            return
        if source.is_symlink() and source.is_dir():
            raise ValueError(f"Source directory symlink cannot be copied safely: {source.name}")
        if source.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Copy in bounded chunks so large model libraries remain cancellable.
            expected = None
            if self.source_manifest is not None:
                expected = self.source_manifest.get(relative)
                if expected is None:
                    raise ValueError(f"Source input was added after submission: {relative}")
            digest, size = hashlib.sha256(), 0
            with source.open("rb") as src, destination.open("wb") as dst:
                if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                    raise ValueError(f"Source input is not a regular file: {source}")
                while data := src.read(1024 * 1024):
                    self.check_cancelled()
                    dst.write(data)
                    digest.update(data)
                    size += len(data)
            if expected is not None and expected != {"size": size, "sha256": digest.hexdigest()}:
                raise ValueError(f"Source input changed after submission: {relative}; submit the updated inputs again")
            shutil.copystat(source, destination)
            if relative in self.source_categories:
                self.copied[relative] = destination
            return
        destination.mkdir(parents=True, exist_ok=True)
        for child in sorted(source.iterdir()):
            if _ignored_source(child):
                continue
            self.copy(child, destination / child.name)


def rtl_source(source, dut_name):
    """Locate a unique RTL root in a raw DUT or a prepared verification workspace."""
    source = Path(source)
    roots = [source / f"{dut_name}_RTL", source, source / dut_name]
    for root in roots:
        if any((root / f"{dut_name}{suffix}").is_file() for suffix in (".v", ".sv")):
            return root
    raise ValueError(f"No {dut_name}.v or {dut_name}.sv found; select a DUT source with ListDUTs or provide source_workspace.")


PICKER_SIMULATORS = {
    "verilator": {"label": "Verilator", "access_mode": "mem_direct", "waveform_suffix": "fst"},
    "vcs": {"label": "VCS", "access_mode": "dpi", "waveform_suffix": "fsdb"},
    "gsim": {"label": "GSim", "access_mode": "mem_direct", "waveform_suffix": None},
    "uvs": {"label": "UVS", "access_mode": "dpi", "waveform_suffix": "usdb"},
}


def simulator_rw_mode(simulator):
    """Select the access mode required by the Picker backend."""
    if simulator not in PICKER_SIMULATORS:
        raise ValueError("Unsupported Picker simulator")
    return PICKER_SIMULATORS[simulator]["access_mode"]


def picker_export_command(workspace, dut_name, selected_module, main_verilog_path, simulator,
                          *, filelist_path="", f_filelist_paths=(), extra_args=()):
    """Build the common Picker export contract for Web compilation and workflow preparation."""
    access = simulator_rw_mode(simulator)
    suffix = PICKER_SIMULATORS[simulator]["waveform_suffix"]
    cmd = ["picker", "export"]
    if main_verilog_path:
        cmd.append(str(main_verilog_path))
    cmd.extend(["--sim", simulator, "--rw", access, "--sname", selected_module, "--tname", dut_name,
                "--tdir", str(Path(workspace)) + "/"])
    if suffix:
        cmd.extend(["-c", "-w", str(Path(workspace) / dut_name / f"{dut_name}.{suffix}")])
    if filelist_path and Path(filelist_path).is_file():
        cmd.extend(["--fs", str(filelist_path)])
    for path in f_filelist_paths:
        if path and Path(path).is_file():
            cmd.extend(["--filelist", str(Path(path).resolve())])
    cmd.extend(str(arg) for arg in extra_args if str(arg).strip())
    return cmd
