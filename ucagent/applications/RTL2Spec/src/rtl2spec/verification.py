"""Sequence independent document export and a separately selected ToffeeUT mission."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

from .evidence import output_root
from .launch import LaunchSettings, ToffeeUTSettings, build_command
from .verification_prepare import handoff_documents, prepare_hardware

SHARED_CONFIG_KEYS = (
    "common.agent", "single.agent", "single.direct", "single.launch",
    "multi.global.agent", "multi.super.agent", "multi.sub.agent", "lang", "runtime_options",
)


def continue_to_toffee_ut(config_file: Path, settings: LaunchSettings,
                          toffee_ut: ToffeeUTSettings) -> int:
    """Export completed documents and optionally exec the independent ToffeeUT mission."""
    workspace = Path(settings.workspace).expanduser()
    workspace = (config_file.parent / workspace).resolve()
    output = output_root(workspace, settings.output)
    source = output if settings.mode == "run" else (config_file.parent / Path(settings.source).expanduser()).resolve()
    verification = (workspace / Path(toffee_ut.workspace).expanduser()).resolve()
    destination = workspace / f"{settings.module}_Doc"
    if settings.export_docs:
        resolved_destination = destination.resolve()
        for protected in (source, output, verification):
            if resolved_destination.is_relative_to(protected) or protected.is_relative_to(resolved_destination):
                raise ValueError(f"Document directory overlaps source/output/verification: {destination}; {protected}")
    if toffee_ut.enabled:
        project = workspace / (f"inputs/{settings.module}" if settings.workflow.startswith("generic") else "third_party/XiangShan")
        for protected in (workspace, project, output, source):
            if protected.is_relative_to(verification) or (verification.is_relative_to(protected) and protected != workspace):
                raise ValueError(f"ToffeeUT workspace overlaps inputs/output: {verification}; {protected}")
        for name in (".ucagent", "ut_project", settings.module, f"{settings.module}_RTL", f"{settings.module}_Doc",
                     ".rtl2spec-toffee-ut", ".rtl2spec-preparation"):
            if (verification / name).exists() or (verification / name).is_symlink():
                raise ValueError(f"Existing verification state: {verification / name}; choose a new workspace")

    if settings.mode == "run":
        from ucagent.util.functions import load_ucagent_info

        info_path = workspace / ".ucagent/ucagent_info.json"
        before = info_path.stat().st_mtime_ns if info_path.exists() else None
        command = [*build_command(config_file), "--loop", "--exit-on-completion", "--mcp-server-port", "-1"]
        result = subprocess.run(command, check=False)
        info = load_ucagent_info(str(workspace))
        updated = info_path.exists() and info_path.stat().st_mtime_ns != before
        completed = updated and isinstance(info, dict) and info.get("all_completed") is True and info.get("dut_name") == settings.module and bool(info.get("stages_info"))
        if result.returncode not in (0, 1) or not completed:
            print(f"RTL2Spec stopped (exit status {result.returncode}); no current completed mission for {settings.module}. Preserve {workspace} and inspect .ucagent/ucagent_info.json.", file=sys.stderr)
            return result.returncode or 1
        print(f"RTL2Spec completed (upstream exit status {result.returncode})", flush=True)

    if settings.export_docs:
        handoff_documents(source, destination, settings.module)
        print(f"RTL2Spec documents: {source} -> {destination}", flush=True)
    if not toffee_ut.enabled:
        return 0

    from ucagent.util.config import get_config

    workflow_file = Path(__file__).parent / "workflows" / f"{settings.workflow.replace('-', '_')}.yaml"
    cfg = get_config(str(config_file), workspace=str(workspace), workflow_config_file=str(workflow_file))
    field = "GENERIC_CONFIG" if settings.workflow.startswith("generic") else "XS_CONFIG"
    config = cfg.get_value(f"template_overwrite.{field}")
    if not isinstance(config, str) or not config:
        raise ValueError(f"Missing resolved template_overwrite.{field}")
    from ucagent import Config
    shared_cfg = Config({"common": {}, "single": {}, "multi": {}})
    for key in SHARED_CONFIG_KEYS:
        value = cfg.get_value(key)
        if value is not None:
            shared_cfg.set_value(key, value.as_dict() if hasattr(value, "as_dict") else value)
    for key in ("ut_native_build_recipe", "ut_dut_package"):
        if shared_cfg.get_value(f"runtime_options.{key}", None) is not None:
            raise ValueError(f"RTL2Spec handoff prepares its own native package; unset runtime_options.{key}")
    shared_cfg.set_value("runtime_options.ut_dut_package", settings.module)
    if shared_cfg.get_value("runtime_options.ut_rtl_dirs", None) is None:
        shared_cfg.set_value("runtime_options.ut_rtl_dirs", [f"{settings.module}_RTL"])
    prepare_hardware(workspace, verification, source, settings.module, config,
                     generic=settings.workflow.startswith("generic"), fresh=settings.mode == "run",
                     simulator=shared_cfg.get_value("runtime_options.ut_simulator", None) or "verilator")
    handoff_documents(source, verification / f"{settings.module}_Doc", settings.module)
    runtime_dir = verification / ".rtl2spec-toffee-ut"
    runtime_dir.mkdir(mode=0o700)
    downstream_config = runtime_dir / "config.yaml"
    shared = shared_cfg.as_dict()
    with open(downstream_config, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
        yaml.safe_dump(shared, stream)
    command = [sys.executable, "-P", "-m", "ucagent", str(verification), settings.module,
               "--application", "toffee-ut:ut", "--config", str(downstream_config), "--mcp-server",
               "--loop", "--exit-on-completion", "--mcp-server-port", "-1"]
    os.execv(sys.executable, command)
    return 0
