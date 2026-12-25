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
from pydantic import BaseModel, ConfigDict, Field

from .evidence import output_root
from .fmagent_workflow import ANALYSIS_WORKFLOW, FMAgentSettings, check_analysis_selector

INIT_TEMPLATES = {
    "generic": "generic.yaml",
    "xiangshan": "xiangshan.yaml",
    ANALYSIS_WORKFLOW: "xiangshan_fmagent_analysis.yaml",
}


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


def generation_command(config_file: Path, *, prepare: bool) -> tuple[Path, str, list[str]]:
    """Resolve startup paths relative to the YAML and preserve UCAgent's config loader."""
    config_file = config_file.expanduser().resolve(strict=True)
    data, settings = read_settings(config_file)
    fmagent = FMAgentSettings.model_validate(data.get("fmagent", {}))
    workflow = settings.workflow
    if workflow != ANALYSIS_WORKFLOW and fmagent.enabled:
        workflow += "-fmagent"
    workspace = Path(settings.workspace).expanduser()
    if not workspace.is_absolute():
        workspace = config_file.parent / workspace
    workspace = workspace.resolve()
    output_root(workspace, settings.output)
    from ucagent import prepare_new_task, read_workspace_identity

    selected = f"rtl2spec:{workflow}"
    identity = read_workspace_identity(workspace)
    flags = ["--no-history"]
    if identity and identity["mode"] == "super":
        raise ValueError("A Super task cannot be used as a Single task workspace")
    if identity and identity["mode"] == "single":
        launch = identity.get("launch", {})
        if (not identity.get("prepared") or identity["dut"] != settings.module or identity["workflow"] != selected
                or launch.get("config", str(config_file)) != str(config_file)
                or launch.get("output", settings.output) != settings.output):
            raise ValueError("Resume requires the original task directory, module, workflow, config and output")
        flags = []
    elif prepare:
        from .plugin import get_plugin

        descriptor = next(item for item in get_plugin().workflows if item.name == workflow)
        workspace = prepare_new_task(workspace_root=workspace, source=workspace, dut=settings.module,
                                     workflow_ref=selected, workflow=descriptor)
        print(f"RTL2Spec task: {workspace}", flush=True)
    else:
        flags.extend(["--source", str(workspace)])
    command = [
        sys.executable, "-P", "-m", "ucagent", str(workspace), settings.module,
        "--application", selected, "--config", str(config_file), "--output", settings.output,
        *flags, "--mcp-server",
    ]
    return workspace, selected, command


def build_command(config_file: Path) -> list[str]:
    """Let a standalone UCAgent command allocate its own task when no handoff needs the path."""
    return generation_command(config_file, prepare=False)[2]


def generate_documents(config_file: str | Path) -> Path:
    """Run the document workflow and return its artifact or exported document directory."""
    path = Path(config_file).expanduser().resolve(strict=True)
    return _generate_documents(path, *read_settings(path))


def _generate_documents(config_file: Path, data: dict, settings: LaunchSettings) -> Path:
    """Run a numbered task when needed, validate its output, and export one document package."""
    from .delivery import delivery_files

    workspace_root = settings.workspace_path(config_file)
    if settings.mode == "run":
        task_workspace, _, command = generation_command(config_file, prepare=True)
        source = output_root(task_workspace, settings.output)
        run_info = task_workspace / ".ucagent/ucagent_info.json"
        before = run_info.stat().st_mtime_ns if run_info.exists() else None
        command = [*command, "--loop", "--exit-on-completion", "--mcp-server-port", "-1"]
        result = subprocess.run(command, check=False)
        from ucagent.util.functions import load_ucagent_info

        info = load_ucagent_info(str(task_workspace))
        updated = run_info.exists() and run_info.stat().st_mtime_ns != before
        completed = (updated and isinstance(info, dict) and info.get("all_completed") is True
                     and info.get("dut_name") == settings.module and info.get("stages_info"))
        if result.returncode not in (0, 1) or not completed:
            raise subprocess.CalledProcessError(
                result.returncode or 1,
                command,
                stderr=f"No current completed document mission for {settings.module}. Inspect {run_info}.",
            )
    else:
        task_workspace = workspace_root
        source = (config_file.parent / Path(settings.source).expanduser()).resolve()

    destination = workspace_root / f"{settings.module}_Doc"
    if settings.export_docs:
        resolved = destination.resolve()
        for protected in (source, workspace_root / settings.output):
            if resolved.is_relative_to(protected) or protected.resolve().is_relative_to(resolved):
                raise ValueError(f"Document directory overlaps source or output: {destination}; {protected}")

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
