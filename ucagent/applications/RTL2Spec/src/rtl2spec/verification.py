"""Sequence independent document export and a separately selected ToffeeUT mission."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

from .evidence import output_root
from .fmagent_workflow import ANALYSIS_WORKFLOW
from .launch import LaunchSettings, ToffeeUTSettings, build_command
from .verification_prepare import handoff_documents, prepare_hardware

SHARED_CONFIG_KEYS = (
    "common.agent", "single.agent", "single.launch",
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
    analysis = settings.workflow == ANALYSIS_WORKFLOW
    if settings.export_docs:
        resolved_destination = destination.resolve()
        for protected in (source, output, verification):
            if resolved_destination.is_relative_to(protected) or protected.is_relative_to(resolved_destination):
                raise ValueError(f"Document directory overlaps source/output/verification: {destination}; {protected}")
    if toffee_ut.enabled:
        project = (workspace / ("inputs" if settings.workflow.startswith("generic") else "third_party/XiangShan")).resolve()
        for protected in (workspace, project, output, source):
            if protected.is_relative_to(verification) or (verification.is_relative_to(protected) and protected != workspace):
                raise ValueError(f"ToffeeUT workspace overlaps inputs/output: {verification}; {protected}")
        for name in (".ucagent", "ut_project", settings.module, f"{settings.module}_RTL", f"{settings.module}_Doc",
                     ".rtl2spec-toffee-ut", ".rtl2spec-preparation"):
            if (verification / name).exists() or (verification / name).is_symlink():
                raise ValueError(f"Existing verification state: {verification / name}; choose a new workspace")

        from ucagent import Config, resolve_agent_config
        from ucagent.util.config import get_config

        workflow_file = Path(__file__).parent / "workflows" / f"{settings.workflow.replace('-', '_')}.yaml"
        cfg = get_config(str(config_file), workspace=str(workspace), workflow_config_file=str(workflow_file))
        field = "GENERIC_CONFIG" if settings.workflow.startswith("generic") else "XS_CONFIG"
        config = cfg.get_value(f"template_overwrite.{field}")
        if not isinstance(config, str) or not config:
            raise ValueError(f"Missing resolved template_overwrite.{field}")
        shared_cfg = Config({"common": {}, "single": {}, "multi": {}})
        for key in SHARED_CONFIG_KEYS:
            value = cfg.get_value(key)
            if value is not None:
                shared_cfg.set_value(key, value.as_dict() if hasattr(value, "as_dict") else value)
        # A workflow baseline may define runtime_options that the child owns;
        # only carry values explicitly declared outside the selected baseline.
        baseline = workflow_file.resolve()
        runtime_data = {}
        pending = [("", cfg.runtime_options.as_dict())]
        while pending:
            prefix, values = pending.pop()
            for name, value in values.items():
                dotted_key = f"{prefix}.{name}" if prefix else name
                if isinstance(value, dict) and value:
                    pending.append((dotted_key, value))
                    continue
                source_file = cfg._config_sources.get(f"runtime_options.{dotted_key}")
                if source_file and Path(source_file).resolve() != baseline:
                    target = runtime_data
                    parts = dotted_key.split(".")
                    for part in parts[:-1]:
                        target = target.setdefault(part, {})
                    target[parts[-1]] = value
        shared_cfg.set_value("runtime_options", runtime_data)
        # Preserve explicit false/zero values without replacing the next workflow's defaults.
        framework = Path(cfg._config_layers[0]["source"])
        for key, value in cfg.single.direct.as_dict().items():
            source_file = cfg._config_sources.get(f"single.direct.{key}")
            if source_file and Path(source_file) not in (framework, workflow_file):
                shared_cfg.set_value(f"single.direct.{key}", value)
        options = shared_cfg.get_value("runtime_options", None)
        if not isinstance(options, Config):
            raise ValueError("runtime_options must be a mapping for ToffeeUT handoff")
        module = settings.module
        if module.lower() == "shared" or module in {"ut_project", "guide_doc"}:
            raise ValueError(f"Reserved ToffeeUT module name: {module}")
        for key in ("ut_native_build_recipe", "ut_dut_package", "ut_task_stages"):
            if options.get_value(key, None) is not None:
                raise ValueError(f"RTL2Spec prepares a fresh full verification; unset runtime_options.{key}")
        if options.get_value("ut_document_mode", "auto") not in ("auto", "provided"):
            raise ValueError("runtime_options.ut_document_mode must use the generated documents (auto or provided)")
        task = options.get_value("ut_task", "")
        if not isinstance(task, str) or task.strip():
            raise ValueError("Unset runtime_options.ut_task for full verification; use ToffeeUT directly for scoped tasks")
        options.set_value("ut_task", "")
        for key, paths in (("ut_documents", [f"{module}_Doc", f"{module}/README.md"]),
                           ("ut_rtl_dirs", [f"{module}_RTL"])):
            selected = options.get_value(key, None)
            if selected is None:
                selected = paths
            if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
                raise ValueError(f"runtime_options.{key} must be a list of generated paths or null")
            # Equivalent spellings and ordering do not change the input inventory.
            normalized = {Path(item).as_posix() for item in selected}
            if paths[0] not in normalized or not normalized.issubset(paths) or len(normalized) != len(selected):
                raise ValueError(f"runtime_options.{key} conflicts with generated inputs; unset it or use {paths}")
            options.set_value(key, selected)
        options.set_value("ut_document_mode", "provided")
        options.set_value("ut_dut_package", module)
        simulator = options.get_value("ut_simulator", None)
        if simulator is None:
            simulator = "verilator"
        if simulator not in ("verilator", "vcs", "uvs"):
            raise ValueError("runtime_options.ut_simulator must be verilator, vcs or uvs for SystemVerilog handoff")
        options.set_value("ut_simulator", simulator)
        coverage = options.get_value("ut_line_coverage", None)
        if coverage is None:
            coverage = simulator != "uvs"
        if type(coverage) is not bool or coverage and simulator == "uvs":
            raise ValueError(f"runtime_options.ut_line_coverage must be boolean or null; {simulator} selected (uvs has no line gate)")
        thresholds = options.get_value("ut_native_coverage_thresholds", None)
        if hasattr(thresholds, "as_dict"):
            thresholds = thresholds.as_dict()
        if not coverage and thresholds and thresholds != "default":
            raise ValueError("runtime_options.ut_native_coverage_thresholds requires line coverage")
        followup = options.get_value("ut_case_followup", "none")
        if followup not in ("none", "reproduce", "fix"):
            raise ValueError("runtime_options.ut_case_followup must be none, reproduce or fix")
        if followup != "none" and resolve_agent_config(shared_cfg).agent.backend.key_name not in ("langchain", "blank", "opencode"):
            raise ValueError("runtime_options.ut_case_followup requires a langchain, blank or opencode backend")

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

    if analysis:
        for suffix in ('design_document_zh', 'verification_plan_zh'):
            path = source / f'{settings.module}_{suffix}.md'
            if not path.is_file():
                raise ValueError(f'Document source is not a file: {path}')
    if settings.export_docs:
        handoff_documents(source, destination, settings.module, include_specs=not analysis)
        print(f"RTL2Spec documents: {source} -> {destination}", flush=True)
    if not toffee_ut.enabled:
        return 0

    hardware_options = {}
    if analysis:
        scala_map = cfg.get_value('fmagent.analysis.scala_map')
        hardware_options['scala_map'] = scala_map.as_dict() if hasattr(scala_map, 'as_dict') else scala_map
    prepare_hardware(workspace, verification, source, settings.module, config,
                     generic=settings.workflow.startswith("generic"), fresh=settings.mode == "run",
                     simulator=simulator, **hardware_options)
    handoff_documents(source, verification / f"{settings.module}_Doc", settings.module, include_specs=not analysis)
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
