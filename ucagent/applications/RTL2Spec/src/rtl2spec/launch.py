"""Generate or reuse a DUT's design and verification documents from YAML."""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .evidence import output_root
from .fmagent_workflow import ANALYSIS_WORKFLOW, FMAgentSettings, check_analysis_selector

INIT_TEMPLATES = {
    "generic": "generic.yaml",
    "xiangshan": "xiangshan.yaml",
    ANALYSIS_WORKFLOW: "xiangshan_fmagent_analysis.yaml",
}


class Specification(BaseModel):
    """Only the source selection has a schema. The selected document does not."""

    model_config = ConfigDict(extra="forbid", strict=True)
    path: str
    kind: Literal["spec", "standard", "reference"] = "spec"

    @model_validator(mode="before")
    @classmethod
    def from_path(cls, value):
        return {"path": str(value)} if isinstance(value, (str, Path)) else value

    @field_validator("path")
    @classmethod
    def check_path(cls, value):
        path = Path(value)
        if (not path.parts or path.is_absolute() or path.as_posix() != value
                or any(part.startswith(".") for part in path.parts)
                or any(char in "\\:" or ord(char) < 32 for char in value)
                or "fm_agent" in path.parts or path.suffix.lower() in {".v", ".sv", ".vh", ".svh", ".scala"}):
            raise ValueError("Use a workspace-relative document path, not RTL, FM-Agent output or a hidden path")
        return value


class LaunchSettings(BaseModel):
    """Define only startup arguments; all other YAML sections belong to UCAgent."""

    model_config = ConfigDict(extra="forbid", strict=True)
    workspace: str = Field(min_length=1)
    module: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    workflow: Literal[
        "generic-design-document",
        "xiangshan-design-document",
        "xiangshan-fmagent-analysis",
    ]
    output: str = Field(default="outputs", min_length=1)
    mode: Literal["run", "reuse"] = "run"
    export_docs: bool = True
    source: str | None = Field(default=None, min_length=1)
    specifications: list[Specification] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_selection(self):
        if self.specifications:
            if self.mode == "reuse":
                raise ValueError("Initial specifications require rtl2spec.mode: run; reuse only copies existing documents")
            if len({item.path for item in self.specifications}) != len(self.specifications):
                raise ValueError("Select each initial specification only once")
            if Path(self.output).parts[:1] in {("initial-spec",), ("spec-review",)}:
                raise ValueError("Output overlaps the initial specifications or their review")
        return self

    def workspace_path(self, config_file: Path) -> Path:
        """Resolve the management workspace relative to the launch YAML."""
        return (config_file.parent / Path(self.workspace).expanduser()).resolve()


def read_settings(config_file: Path) -> tuple[dict, LaunchSettings]:
    """Validate launch switches without resolving optional FM-Agent execution settings."""
    data = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "rtl2spec" not in data:
        raise ValueError("Expected a YAML mapping with an rtl2spec section; create one with --init")
    settings = LaunchSettings.model_validate(data["rtl2spec"])
    for section in ("toffee_ut", "unitytest"):
        if section in data:
            raise ValueError(f"Remove the unsupported {section} section. RTL2Spec only produces documents.")
    check_analysis_selector(data.get("fmagent", {}), f"rtl2spec:{settings.workflow}")
    if settings.mode == "reuse" and (not settings.source or not settings.export_docs):
        raise ValueError("rtl2spec.mode reuse requires rtl2spec.source and rtl2spec.export_docs: true")
    return data, settings


def _prepare_task(workspace: Path, module: str, workflow: str) -> Path:
    from ucagent import prepare_new_task
    from .plugin import get_plugin

    descriptor = next(item for item in get_plugin().workflows if item.name == workflow)
    task = prepare_new_task(workspace_root=workspace, source=workspace, dut=module,
                            workflow_ref=f"rtl2spec:{workflow}", workflow=descriptor)
    print(f"RTL2Spec task: {task}", flush=True)
    return task


def _task_command(task: Path, module: str, selected: str, config_file: Path | None,
                  output: str, flags: list[str], *, reuse: bool = True) -> list[str]:
    target = ["--standalone", str(task)] if reuse else [str(task), "--root", str(task)]
    return [
        sys.executable, "-P", "-m", "ucagent", "run", *target, "--dut", module,
        "--app", selected, *(["--config", str(config_file)] if config_file else []),
        "--output", output, *flags, "--mcp", "full",
    ]


def generation_command(config_file: Path, *, prepare: bool, specifications=None) -> tuple[Path, str, list[str]]:
    """Resolve startup paths relative to the YAML and preserve UCAgent's config loader."""
    config_file = config_file.expanduser().resolve(strict=True)
    data, settings = read_settings(config_file)
    if specifications is not None:
        if settings.specifications:
            raise ValueError("Select specifications once, in YAML or Python, with rtl2spec.mode: run")
        settings = LaunchSettings.model_validate(dict(data["rtl2spec"], specifications=specifications))
    fmagent = FMAgentSettings.model_validate(data.get("fmagent", {}))
    workflow = settings.workflow
    if workflow != ANALYSIS_WORKFLOW and fmagent.enabled:
        workflow += "-fmagent"
    workspace = settings.workspace_path(config_file)
    output_root(workspace, settings.output)
    from ucagent import read_workspace_identity
    from .specifications import snapshot, stage_specifications

    selected = f"rtl2spec:{workflow}"
    identity = read_workspace_identity(workspace)
    reuse = bool(identity) or prepare or bool(files)
    flags: list[str] = []
    if identity and identity.get("agent_mode") == "multi":
        raise ValueError("A Super task cannot be used as a Single task workspace")
    if identity and identity.get("agent_mode") == "single" and settings.specifications:
        raise ValueError("Initial specifications require a fresh management workspace, not a single task")
    files = snapshot(workspace, settings.specifications)
    if identity and identity.get("agent_mode") == "single":
        launch = identity.get("launch", {})
        if (not identity.get("prepared") or identity["dut"] != settings.module or identity["workflow"] != selected
                or launch.get("config", str(config_file)) != str(config_file)
                or launch.get("output", settings.output) != settings.output):
            raise ValueError("Resume requires the original task directory, module, workflow, config and output")
        pass
    elif prepare or files:
        workspace = _prepare_task(workspace, settings.module, workflow)
        flags.extend(stage_specifications(workspace, files))
    command = _task_command(workspace, settings.module, selected, config_file, settings.output, flags, reuse=reuse)
    return workspace, selected, command


def build_command(config_file: Path) -> list[str]:
    """Let a standalone UCAgent command allocate its own task when no handoff needs the path."""
    return generation_command(config_file, prepare=False)[2]


def generate_documents(config_file: str | Path, *, specifications: list[str | Path | dict] | None = None) -> Path:
    """Generate documents, optionally analyzing workspace-relative human specifications before RTL."""
    path = Path(config_file).expanduser().resolve(strict=True)
    return _generate_documents(path, *read_settings(path), specifications=specifications)


def _run_task(workspace: Path, module: str, command: list[str]) -> None:
    """Require a fresh completed mission, including when the child exits with status 1."""
    from ucagent.util.functions import load_ucagent_info

    run_info = workspace / ".ucagent/ucagent_info.json"
    before = run_info.stat().st_mtime_ns if run_info.exists() else None
    command = [*command, "--loop", "--exit-on-completion", "--mcp-server-port", "-1"]
    result = subprocess.run(command, check=False)
    info = load_ucagent_info(str(workspace))
    updated = run_info.exists() and run_info.stat().st_mtime_ns != before
    completed = (updated and isinstance(info, dict) and info.get("all_completed") is True
                 and info.get("dut_name") == module and info.get("stages_info"))
    if result.returncode not in (0, 1) or not completed:
        raise subprocess.CalledProcessError(
            result.returncode or 1, command,
            stderr=f"No current completed document mission for {module}. Inspect {run_info}.",
        )


def _generate_documents(config_file: Path, data: dict, settings: LaunchSettings, *, specifications=None) -> Path:
    """Run a numbered task when needed, validate its output, and export one document package."""
    from .delivery import delivery_files

    workspace_root = settings.workspace_path(config_file)
    destination = workspace_root / f"{settings.module}_Doc"

    def protect(directory: Path) -> None:
        """Reject overlap before either starting a producer or writing the exported documents."""
        if settings.export_docs:
            resolved, protected = destination.resolve(), directory.resolve()
            if resolved.is_relative_to(protected) or protected.is_relative_to(resolved):
                raise ValueError(f"Document directory overlaps source or output: {destination}; {protected}")

    protect(workspace_root / settings.output)
    if settings.mode == "run":
        task_workspace, _, command = generation_command(config_file, prepare=True, specifications=specifications)
        source = output_root(task_workspace, settings.output)
        protect(source)
        _run_task(task_workspace, settings.module, command)
    else:
        if specifications is not None:
            raise ValueError('Initial specifications require rtl2spec.mode: run')
        task_workspace = workspace_root
        source = (config_file.parent / Path(settings.source).expanduser()).resolve()
        protect(source)

    delivery = delivery_files(
        source,
        settings.module,
        include_specs=settings.workflow != ANALYSIS_WORKFLOW,
    )
    if settings.mode == "run":
        from .review import validate_acceptance

        validate_acceptance(task_workspace, settings.module, delivery.config, settings.output)
    if not settings.export_docs:
        return source
    delivery.copy_to(destination)
    return destination


def main(argv: list[str] | None = None) -> int:
    """Create a template or start UCAgent from a configuration file."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["fmagent"]:
        from .fmagent import main as fmagent_main
        return fmagent_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__, prog="rtl2spec", epilog="FM-Agent management: rtl2spec fmagent {fetch,install,bind,status} --help")
    parser.add_argument("--config", type=Path, default=Path("rtl2spec.yaml"), help="Run configuration (default: rtl2spec.yaml)")
    parser.add_argument("--init", choices=INIT_TEMPLATES, help="Write a bundled configuration template without overwriting files")
    args = parser.parse_args(argv)
    try:
        if args.init:
            template = Path(__file__).parent / "launch_configs" / INIT_TEMPLATES[args.init]
            content = template.read_text(encoding="utf-8")
            target = args.config.expanduser()
            with target.open("x", encoding="utf-8") as stream:
                stream.write(content)
            print(f"Created {target}. Edit its workspace/module, prepare the input, then run rtl2spec --config {shlex.quote(str(target))}.")
            return 0
        config_file = args.config.expanduser().resolve(strict=True)
        data, settings = read_settings(config_file)
        if settings.export_docs:
            directory = _generate_documents(config_file, data, settings)
            print(f"RTL2Spec documents: {directory}", flush=True)
        else:
            os.execv(sys.executable, generation_command(config_file, prepare=False)[2])
    except subprocess.CalledProcessError as exc:
        print(f"rtl2spec: {exc.stderr}", file=sys.stderr)
        return exc.returncode
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        parser.exit(2, f"rtl2spec: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
