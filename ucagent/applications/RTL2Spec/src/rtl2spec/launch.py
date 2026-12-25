"""Launch the existing UCAgent workflow from one user-owned YAML configuration."""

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

from .fmagent_workflow import FMAgentSettings
from .evidence import output_root


class LaunchSettings(BaseModel):
    """Define only startup arguments; all other YAML sections belong to UCAgent."""

    model_config = ConfigDict(extra="forbid", strict=True)
    workspace: str = Field(min_length=1)
    module: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    workflow: Literal["generic-design-document", "xiangshan-design-document"]
    output: str = Field(default="outputs", min_length=1)
    mode: Literal["run", "reuse"] = "run"
    export_docs: bool = True
    source: str | None = Field(default=None, min_length=1)


class ToffeeUTSettings(BaseModel):
    """Select an independent ToffeeUT verification mission."""

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    workspace: str = Field(default="verification", min_length=1)


def read_settings(config_file: Path) -> tuple[dict, LaunchSettings, ToffeeUTSettings]:
    """Validate launch switches without resolving optional FM-Agent execution settings."""
    data = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "rtl2spec" not in data:
        raise ValueError("Expected a YAML mapping with an rtl2spec section; create one with --init")
    settings = LaunchSettings.model_validate(data["rtl2spec"])
    verification = ToffeeUTSettings.model_validate(data.get("toffee_ut", {}))
    if settings.mode == "reuse" and (not settings.source or not (settings.export_docs or verification.enabled)):
        raise ValueError("rtl2spec.mode reuse requires source and export_docs or toffee_ut.enabled")
    return data, settings, verification


def generation_command(config_file: Path, *, prepare: bool) -> tuple[Path, str, list[str]]:
    """Resolve startup paths relative to the YAML and preserve UCAgent's config loader."""
    config_file = config_file.expanduser().resolve(strict=True)
    data, settings, _ = read_settings(config_file)
    fmagent = FMAgentSettings.model_validate(data.get("fmagent", {}))
    workflow = settings.workflow + ("-fmagent" if fmagent.enabled else "")
    workspace = Path(settings.workspace).expanduser()
    if not workspace.is_absolute():
        workspace = config_file.parent / workspace
    workspace = workspace.resolve()
    output_root(workspace, settings.output)
    from ucagent import prepare_new_task, read_workspace_identity

    selected = f"rtl2spec:{workflow}"
    identity = read_workspace_identity(workspace)
    reuse = bool(identity) or prepare
    if identity and identity.get("agent_mode") == "multi":
        raise ValueError("A Super task cannot be used as a Single task workspace")
    if identity and identity.get("agent_mode") == "single":
        launch = identity.get("launch", {})
        if (not identity.get("prepared") or identity["dut"] != settings.module or identity["workflow"] != selected
                or launch.get("config", str(config_file)) != str(config_file)
                or launch.get("output", settings.output) != settings.output):
            raise ValueError("Resume requires the original task directory, module, workflow, config and output")
    elif prepare:
        from .plugin import get_plugin

        descriptor = next(item for item in get_plugin().workflows if item.name == workflow)
        workspace = prepare_new_task(workspace_root=workspace, source=workspace, dut=settings.module,
                                     workflow_ref=selected, workflow=descriptor)
        print(f"RTL2Spec task: {workspace}", flush=True)
    target = ["--standalone", str(workspace)] if reuse else [str(workspace), "--root", str(workspace)]
    command = [
        sys.executable, "-P", "-m", "ucagent", "run", *target, "--dut", settings.module,
        "--app", selected, "--config", str(config_file), "--output", settings.output,
        "--mcp", "full",
    ]
    return workspace, selected, command


def build_command(config_file: Path) -> list[str]:
    """Let a standalone UCAgent command allocate its own task when no handoff needs the path."""
    return generation_command(config_file, prepare=False)[2]


def main(argv: list[str] | None = None) -> int:
    """Create a template or start UCAgent from a configuration file."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["fmagent"]:
        from .fmagent import main as fmagent_main
        return fmagent_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__, prog="rtl2spec", epilog="FM-Agent management: rtl2spec fmagent {fetch,install,bind,status} --help")
    parser.add_argument("--config", type=Path, default=Path("rtl2spec.yaml"), help="Run configuration (default: rtl2spec.yaml)")
    parser.add_argument("--init", choices=("generic", "xiangshan"), help="Write a bundled configuration template without overwriting files")
    args = parser.parse_args(argv)
    try:
        if args.init:
            template = Path(__file__).parent / "launch_configs" / f"{args.init}.yaml"
            content = template.read_text(encoding="utf-8")
            target = args.config.expanduser()
            with target.open("x", encoding="utf-8") as stream:
                stream.write(content)
            print(f"Created {target}. Edit its workspace/module, prepare the input, then run rtl2spec --config {shlex.quote(str(target))}.")
            return 0
        config_file = args.config.expanduser().resolve(strict=True)
        _, settings, verification = read_settings(config_file)
        if settings.export_docs or verification.enabled:
            from .verification import continue_to_toffee_ut

            return continue_to_toffee_ut(config_file, settings, verification)
        command = build_command(config_file)
        os.execv(sys.executable, command)
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        parser.exit(2, f"rtl2spec: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
