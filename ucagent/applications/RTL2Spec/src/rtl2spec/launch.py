"""Generate or reuse a DUT's design and verification documents from a YAML configuration."""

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

INIT_TEMPLATES = {"generic": "generic.yaml", "xiangshan": "xiangshan.yaml",
                  ANALYSIS_WORKFLOW: "xiangshan_fmagent_analysis.yaml"}


class LaunchSettings(BaseModel):
    """Define only startup arguments; all other YAML sections belong to UCAgent."""

    model_config = ConfigDict(extra="forbid", strict=True)
    workspace: str = Field(min_length=1)
    module: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    workflow: Literal["generic-design-document", "xiangshan-design-document", "xiangshan-fmagent-analysis"]
    output: str = Field(default="outputs", min_length=1)
    mode: Literal["run", "reuse"] = "run"
    export_docs: bool = True
    source: str | None = Field(default=None, min_length=1)

    def workspace_path(self, config_file: Path) -> Path:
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


def build_command(config_file: Path) -> list[str]:
    """Resolve startup paths relative to the YAML and preserve UCAgent's config loader."""
    config_file = config_file.expanduser().resolve(strict=True)
    return _command(config_file, *read_settings(config_file))


def _command(config_file: Path, data: dict, settings: LaunchSettings) -> list[str]:
    workflow = settings.workflow
    if workflow != ANALYSIS_WORKFLOW:
        fmagent = FMAgentSettings.model_validate(data.get("fmagent", {}))
        if fmagent.enabled:
            workflow += "-fmagent"
    workspace = settings.workspace_path(config_file)
    output_root(workspace, settings.output)
    return [
        sys.executable, "-P", "-m", "ucagent", str(workspace), settings.module,
        "--application", f"rtl2spec:{workflow}", "--config", str(config_file), "--output", settings.output,
        "--no-history", "--mcp-server-no-file-tools",
    ]


def generate_documents(config_file: str | Path) -> Path:
    """Run the document step synchronously and return its absolute directory without replacing the caller."""
    path = Path(config_file).expanduser().resolve(strict=True)
    return _generate_documents(path, *read_settings(path))


def _generate_documents(config_file: Path, data: dict, settings: LaunchSettings) -> Path:
    from .delivery import delivery_files

    workspace = settings.workspace_path(config_file)
    output = output_root(workspace, settings.output)
    source = output if settings.mode == "run" else (config_file.parent / Path(settings.source).expanduser()).resolve()
    destination = workspace / f"{settings.module}_Doc"
    if settings.export_docs:
        resolved = destination.resolve()
        for protected in (source, output):
            if resolved.is_relative_to(protected) or protected.is_relative_to(resolved):
                raise ValueError(f"Document directory overlaps source or output: {destination}; {protected}")

    if settings.mode == "run":
        from ucagent.util.functions import load_ucagent_info

        info_path = workspace / ".ucagent/ucagent_info.json"
        before = info_path.stat().st_mtime_ns if info_path.exists() else None
        command = [*_command(config_file, data, settings), "--loop", "--exit-on-completion", "--mcp-server-port", "-1"]
        result = subprocess.run(command, check=False)
        info = load_ucagent_info(str(workspace))
        updated = info_path.exists() and info_path.stat().st_mtime_ns != before
        completed = (updated and isinstance(info, dict) and info.get("all_completed") is True
                     and info.get("dut_name") == settings.module and info.get("stages_info"))
        if result.returncode not in (0, 1) or not completed:
            raise subprocess.CalledProcessError(result.returncode or 1, command, stderr=(
                f"No current completed document mission for {settings.module}. Inspect {info_path}."))

    delivery = delivery_files(source, settings.module,
                              include_specs=settings.export_docs and settings.workflow != ANALYSIS_WORKFLOW)
    if settings.mode == "run":
        from .review import validate_acceptance

        validate_acceptance(workspace, settings.module, delivery.config, settings.output)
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
            os.execv(sys.executable, _command(config_file, data, settings))
    except subprocess.CalledProcessError as exc:
        print(f"rtl2spec: {exc.stderr}", file=sys.stderr)
        return exc.returncode
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        parser.exit(2, f"rtl2spec: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
