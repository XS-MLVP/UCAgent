"""Workspace-bound commands for the XiangShan and generic RTL workflows."""

from __future__ import annotations

import os
import json
from datetime import datetime, timezone
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, ValidationInfo, field_validator

from ucagent import PluginContext, UCTool, load_runtime_config
from ucagent.util.file_policy import is_file_writeable, wildcard_entry_overlaps, write_entry_has_wildcards

from .documents import artifact_paths
from .expert_review import bundle_name
from .figures import export_enabled
from .evidence import local_path, output_root
from .fmagent_workflow import ANALYSIS_REF, FMAgentAnalysisSettings, probe_analysis_version, settings_from_cfg


class RTL2SpecCommandArgs(BaseModel):
    """Select a plugin action and its exact module/configuration inputs."""

    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "preflight",
        "evidence",
        "related_sources",
        "metadata",
        "validate",
        "lint",
        "ports",
        "scaffold",
        "review",
        "finalize",
        "generic_preflight",
        "generic_evidence",
        "generic_related_sources",
        "generic_metadata",
        "generic_validate",
        "generic_lint",
        "generic_ports",
        "generic_scaffold",
        "generic_review",
        "generic_finalize",
        "knowledge",
        "instantiate",
        "generic_instantiate",
        "model_init",
        "generic_model_init",
        "model_render",
        "generic_model_render",
    ] = Field(
        description="preflight/evidence operate on XiangShan; generic_preflight/generic_evidence "
        "capture Verilog/SystemVerilog under inputs/{module}; metadata, validate and lint "
        "operate on the matching workflow. ports generates the exact I/O scaffold; scaffold creates missing design and quality drafts after modeling; review prepares source-review records; "
        "finalize validates, writes validation.json and publishes the expert review ZIP. validate checks a draft; lint also checks review records. "
        "related_sources records XiangShan Scala evidence; "
        "generic_related_sources records input file evidence. knowledge lists or looks up reusable "
        "patterns. instantiate and generic_instantiate propose design and verification text from verified evidence. "
        "Use model_init to create a missing DVSpec YAML file and model_render to validate and publish the plan and index. Prefix generic_ for generic RTL."
    )
    module: str = Field(
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
        description="Exact top-level module identifier, e.g. Sbuffer or uart_rx.",
    )
    config: str = Field(
        default="DefaultConfig",
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
        description="Workflow configuration label; XiangShan uses a configuration class, generic RTL uses a source label.",
    )
    related_modules: list[str] = Field(
        default_factory=list,
        max_length=64,
        description="For related_sources: XiangShan Scala class/object/trait names whose source supports the document.",
    )
    related_files: list[str] = Field(
        default_factory=list,
        max_length=64,
        description="For generic_related_sources: POSIX paths relative to inputs/{module} for source files read as evidence.",
    )
    knowledge_id: str | None = Field(
        default=None, max_length=80,
        description="For knowledge: one topic, behavior or scenario ID. Omit to list IDs.",
    )
    operation: dict | None = Field(
        default=None,
        description="For instantiate/generic_instantiate: kind, ports, source, basis and scenarios as in guide_doc/verification_plan_guide.md.",
    )

    @field_validator("related_modules")
    @classmethod
    def validate_related_modules(cls, values: list[str]) -> list[str]:
        """Reject ambiguous, duplicated, or path-like related module arguments."""
        if len(set(values)) != len(values) or any(
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) for value in values
        ):
            raise ValueError("related_modules must contain unique identifier-only names")
        return values

    @field_validator("related_files")
    @classmethod
    def validate_related_files(cls, values: list[str]) -> list[str]:
        """Reject duplicate, absolute, or escaping generic source paths."""
        if len(set(values)) != len(values) or any(
            not value
            or Path(value).is_absolute()
            or "\\" in value
            or "\x00" in value
            or ".." in Path(value).parts
            for value in values
        ):
            raise ValueError("related_files must contain unique workspace-relative POSIX paths")
        return values


class RTL2SpecAnalysisCommandArgs(RTL2SpecCommandArgs):
    """Expose the signal port table action only in the XiangShan analysis workflow."""

    action: Literal[*get_args(RTL2SpecCommandArgs.model_fields['action'].annotation), 'fill_ports'] = Field(
        description=RTL2SpecCommandArgs.model_fields['action'].description
        + ' fill_ports writes the canonical signal port index using verified ports and interface mappings.'
    )
    port_rules_file: str | None = Field(default=None, description='For fill_ports, a workspace-relative POSIX path. Defaults to {OUT}/port_mapping.json.')

    @field_validator('port_rules_file')
    @classmethod
    def check_rules_path(cls, value: str | None, info: ValidationInfo) -> str | None:
        """Allow a custom mapping only on the workspace-local fill_ports action."""
        if value is not None and info.data.get('action') != 'fill_ports':
            raise ValueError('port_rules_file is only valid with fill_ports')
        return value


class RTL2SpecCommand(UCTool):
    """Run the plugin's packaged commands with bounded output and progress."""

    name: str = "RTL2SpecCommand"
    description: str = (
        "Run XiangShan or generic RTL2Spec actions in the active workspace. XiangShan actions "
        "use third_party/XiangShan; generic actions capture a supplied Verilog/SystemVerilog "
        "module under inputs/{module}. All artifacts use the selected --output directory. Start with an empty output directory; "
        "For existing output, select a new directory or ask the user to archive and clear it. Generate or capture evidence "
        "before drafting. Use ports for the I/O scaffold. Use model_init, "
        "edit the DVSpec YAML and run model_render. For expert review use metadata to refresh facts and inline SVGs "
        "before review, and finalize before Complete. "
        "When configured, finalize includes an offline figure atlas in the expert ZIP."
    )
    args_schema: type[BaseModel] = RTL2SpecCommandArgs
    workspace: str
    output_dir: str = "outputs"
    export_figures: bool = False
    write_dirs: list[str] = Field(default_factory=list)
    un_write_dirs: list[str] = Field(default_factory=list)
    command_timeout: int = Field(default=3600, gt=0)
    analysis: FMAgentAnalysisSettings | None = None
    probe_fmagent_analysis: bool = False
    _analysis_prechecked: bool = PrivateAttr(default=False)
    _analysis_probe_failure: dict | None = PrivateAttr(default=None)

    def _run(
        self,
        action: str,
        module: str,
        config: str = "DefaultConfig",
        related_modules: list[str] | None = None,
        related_files: list[str] | None = None,
        port_rules_file: str | None = None,
        knowledge_id: str | None = None,
        operation: dict | None = None,
    ) -> dict:
        """Validate paths/policy, execute one fixed action, and return bounded diagnostics."""
        try:
            args = self.args_schema(
                action=action,
                module=module,
                config=config,
                related_modules=related_modules or [],
                related_files=related_files or [],
                knowledge_id=knowledge_id,
                operation=operation,
                **({'port_rules_file': port_rules_file} if port_rules_file is not None else {}),
            )
        except ValidationError:
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "Invalid action, module, or config arguments.",
                "next_action": "Use an action from the schema and identifier-only module/config values.",
            }
        generic = action.startswith("generic_")
        model_action = action.removeprefix('generic_').startswith('model_')
        mapping = action in {"instantiate", "generic_instantiate"}
        if (args.knowledge_id is not None and action != "knowledge") or mapping != (args.operation is not None):
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "knowledge_id is only for knowledge; operation is required exclusively for instantiate/generic_instantiate.",
                "next_action": "Use the matching action and fields from guide_doc/verification_plan_guide.md.",
            }
        related_action = "generic_related_sources" if generic else "related_sources"
        if action != related_action and (args.related_modules or args.related_files):
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "Related source arguments are only valid for the matching related_sources action.",
                "next_action": (
                    "Read the related input files, then call generic_related_sources with their paths."
                    if generic
                    else "Read the related Scala modules, then call related_sources with their class names."
                ),
            }
        if generic and args.related_modules:
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "related_modules is only valid for the XiangShan related_sources action.",
                "next_action": "Use related_files with generic_related_sources.",
            }
        if not generic and args.related_files:
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "related_files is only valid for generic_related_sources.",
                "next_action": "Use related_modules with the XiangShan related_sources action.",
            }
        if action == related_action and not (args.related_modules or args.related_files):
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": f"{action} requires at least one related source.",
                "next_action": "Provide the source names or paths actually used by the document.",
            }
        workspace = Path(self.workspace).resolve()
        if not workspace.is_dir():
            return {
                "ok": False,
                "error_code": "WORKSPACE_MISSING",
                "error": "Workspace does not exist.",
                "next_action": (
                    "Create the workspace and put the top-level RTL under inputs/{module}."
                    if generic
                    else "Create the workspace and put the XiangShan source under third_party/XiangShan."
                ),
            }
        if action == "knowledge":
            from ._standard import lookup

            try:
                return {"ok": True, "action": action, **lookup(args.knowledge_id)}
            except ValueError as exc:
                return {"ok": False, "error_code": "UNKNOWN_KNOWLEDGE_ID", "error": str(exc),
                        "next_action": "Call knowledge without knowledge_id to list available IDs."}
        # Each action has a fixed write footprint; resolved paths must stay in the workspace.
        try:
            folder = output_root(workspace, self.output_dir)
            evidence = local_path(workspace, folder / "evidence").relative_to(workspace).as_posix()
            documents = [
                path.relative_to(workspace).as_posix()
                for path in artifact_paths(workspace, module, self.output_dir)
            ]
        except ValueError as exc:
            return {
                "ok": False,
                "error_code": "PATH_OUTSIDE_WORKSPACE",
                "error": str(exc),
                "artifact": self.output_dir,
                "next_action": "Select a workspace-local --output subdirectory and remove external symlinks.",
            }
        targets = [".cache"] if action in {"preflight", "evidence"} else []
        if generic:
            targets = []
        if action == "evidence":
            targets += [
                evidence,
                "third_party/XiangShan/out",
                "third_party/XiangShan/build",
                "third_party/XiangShan/src/main/resources/espresso",
            ]
        elif action == "related_sources":
            targets.append(evidence)
        elif action in {"generic_evidence", "generic_related_sources"}:
            targets.append(evidence)
        elif action in {"metadata", "generic_metadata", "scaffold", "generic_scaffold"}:
            targets += [documents[0], documents[2]]
            if action in {"metadata", "generic_metadata"}:
                targets.append(self.output_dir + '/diagrams')
        elif action in {"ports", "generic_ports"}:
            targets.append(evidence + "/ports.md")
        elif action == 'fill_ports':
            targets.append(documents[0])
        elif action in {"review", "generic_review"}:
            targets.append(self.output_dir + "/semantic_review.json")
        elif action in {"finalize", "generic_finalize"}:
            targets += [*documents, self.output_dir + "/validation.json", self.output_dir + "/expert_review.json",
                        f"{self.output_dir}/{bundle_name(module)}"]
        if model_action:
            from ._standard import model_files

            files = model_files(module)
            targets.extend(f'{self.output_dir}/{name}' for name in (files[:1] if action.endswith('init') else files[2:]))
        elif not mapping and action not in {"preflight", "generic_preflight"}:
            targets.append(self.output_dir + "/logs/actions.jsonl")
        for name in [
            *targets,
            self.output_dir,
            evidence,
            f"inputs/{module}",
            "third_party/XiangShan",
            ".ucagent/.rtl2spec_receipt_key",
        ]:
            if not (workspace / name).resolve().is_relative_to(workspace):
                return {
                    "ok": False,
                    "error_code": "PATH_OUTSIDE_WORKSPACE",
                    "error": "An input or artifact path resolves outside the workspace.",
                    "artifact": name,
                    "next_action": "Use workspace-local files and directories; remove the external symlink.",
                }
        if mapping:
            from .knowledge_mapping import instantiate

            try:
                candidates = instantiate(workspace, module, config, self.output_dir, generic=generic,
                                         analysis=self.analysis is not None, operation=args.operation)
            except ValidationError as exc:
                issue = exc.errors(include_url=False, include_input=False)[0]
                field = ".".join(map(str, ("operation", *issue["loc"])))
                return {"ok": False, "error_code": "INVALID_KNOWLEDGE_MAPPING",
                        "error": f"{field}: {issue['msg']}"[:400],
                        "next_action": "Correct the operation fields as shown in guide_doc/verification_plan_guide.md."}
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                return {"ok": False, "error_code": "INVALID_KNOWLEDGE_MAPPING", "error": str(exc)[:800],
                        "next_action": "Check the current evidence, module, config and port roles against guide_doc/verification_plan_guide.md; correct the mapping or describe the operation separately."}
            return {"ok": True, "action": action, "module": module, **candidates,
                    "next_action": "Review the proposed semantics and cited basis against the current sources. Record unresolved items as OPEN-*; these are not verification results."}
        # Existing children may themselves redirect subprocess writes, even when
        # their parent directory is local. Internal tool-install symlinks are valid.
        for name in targets:
            for directory, dirs, files in os.walk(workspace / name, followlinks=False):
                for entry in (*dirs, *files):
                    path = Path(directory) / entry
                    if path.is_symlink() and not path.resolve().is_relative_to(
                        workspace
                    ):
                        return {
                            "ok": False,
                            "error_code": "PATH_OUTSIDE_WORKSPACE",
                            "error": "A writable tree contains an external symlink.",
                            "artifact": str(path.relative_to(workspace)),
                            "next_action": "Replace the external symlink with a workspace-local path before retrying.",
                        }
        for name in targets:
            permitted, reason = is_file_writeable(
                name, self.un_write_dirs, self.write_dirs
            )
            resolved_name = (workspace / name).resolve().relative_to(workspace).as_posix()
            resolved_permitted, resolved_reason = is_file_writeable(
                resolved_name, self.un_write_dirs, self.write_dirs
            )
            if not resolved_permitted:
                permitted, reason = False, resolved_reason
            protected_children = []
            for path in self.un_write_dirs:
                if write_entry_has_wildcards(path):
                    if wildcard_entry_overlaps(path, name) or wildcard_entry_overlaps(
                        path, resolved_name
                    ):
                        protected_children.append(path)
                elif (workspace / path).resolve().is_relative_to(
                    (workspace / name).resolve()
                ):
                    protected_children.append(path)
            if not permitted or protected_children:
                return {
                    "ok": False,
                    "error_code": "WRITE_POLICY_DENIED",
                    "error": reason
                    if not permitted
                    else "The action would write beneath a protected path.",
                    "artifact": name,
                    "next_action": "Select the matching XiangShan or generic RTL2Spec workflow and allow writes to the selected --output without conflicting protected paths.",
                }

        if model_action:
            from .model_workflow import run_model

            return run_model(workspace, module, config, self.output_dir, generic=generic,
                             analysis=self.analysis is not None, preview=False, action=action.split('_')[-1])

        if action in {
            "preflight",
            "evidence",
            "generic_preflight",
            "generic_evidence",
        }:
            from .documents import require_clean_output

            try:
                require_clean_output(workspace, self.output_dir)
            except (OSError, ValueError) as exc:
                return {
                    "ok": False,
                    "error_code": "OUTPUT_DIRECTORY_NOT_CLEAN",
                    "error": str(exc),
                    "next_action": "Stop and ask the user to package/archive and clear the selected output directory, or select a new --output and restart.",
                }

        if action == "evidence" and self.probe_fmagent_analysis:
            if not self._analysis_prechecked:
                self._analysis_probe_failure = probe_analysis_version()
                self._analysis_prechecked = True
            if self._analysis_probe_failure is not None:
                return self._analysis_probe_failure.copy()

        command = [
            sys.executable,
            "-P",
            "-m",
            "rtl2spec.runtime",
            action,
            "--module",
            module,
            "--config",
            config,
            "--output",
            self.output_dir,
        ]
        if self.export_figures and action in {'finalize', 'generic_finalize'}:
            command.append('--export-figures')
        if action in {'preflight', 'evidence', 'review', 'validate', 'lint', 'finalize', 'fill_ports'} and self.analysis is not None:
            command.extend(["--analysis", self.analysis.model_dump_json(by_alias=True)])
        if port_rules_file is not None:
            if '\x00' in port_rules_file:
                return {"ok": False, "error_code": "INVALID_ARGUMENTS",
                        "error": "port_rules_file cannot contain NUL",
                        "next_action": "Pass a workspace-relative POSIX path to fill_ports."}
            command.append(f'--port-rules-file={port_rules_file}')
        for related in args.related_modules:
            command.extend(["--related-module", related])
        for related in args.related_files:
            command.extend(["--related-file", related])
        env = os.environ.copy()
        # Bind imports and runtime locations to this loaded package and workspace.
        import_root = str(Path(__file__).resolve().parent.parent)
        other_paths = [
            item
            for item in env.get("PYTHONPATH", "").split(os.pathsep)
            if item and item != import_root
        ]
        env.update(
            PYTHONPATH=os.pathsep.join([import_root, *other_paths]),
            PYTHONSAFEPATH="1",
            PYTHONDONTWRITEBYTECODE="1",
            RTL2SPEC_WORKSPACE=str(workspace),
            RTL2SPEC_PYTHON=sys.executable,
            XIANGSHAN_ROOT=str(workspace / "third_party/XiangShan"),
            RTL2SPEC_CACHE=str(workspace / ".cache"),
        )
        started_at = datetime.now(timezone.utc).isoformat()
        started = time.monotonic()
        timed_out = False
        self.put_alive_data(f"Starting {action} for {module}")
        try:
            with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
                process = subprocess.Popen(
                    command,
                    cwd=workspace,
                    env=env,
                    stdout=stdout,
                    stderr=stderr,
                    start_new_session=True,
                )
                try:
                    while process.poll() is None:
                        remaining = self.command_timeout - (time.monotonic() - started)
                        if remaining <= 0 or self.is_force_exit():
                            timed_out = True
                            break
                        try:
                            process.wait(timeout=min(5, remaining))
                        except subprocess.TimeoutExpired:
                            self.put_alive_data(
                                f"{action}: running for {int(time.monotonic() - started)} seconds"
                            )
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                output = {}
                for key, stream in (("stdout", stdout), ("stderr", stderr)):
                    size = stream.seek(0, os.SEEK_END)
                    stream.seek(max(0, size - 12000))
                    output[key] = stream.read().decode("utf-8", errors="replace")
                    output[f"{key}_truncated"] = size > 12000
        except OSError as exc:
            return {
                "ok": False,
                "error_code": "COMMAND_UNAVAILABLE",
                "error": str(exc),
                "next_action": "Check Python/Bash availability and the named input or file permission, then retry.",
            }
        result = {
            "ok": not timed_out and process.returncode == 0,
            "action": action,
            "module": module,
            "returncode": process.returncode,
            **output,
        }
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        if result['ok'] and action == 'review' and self.analysis is not None:
            review = json.loads(result['stdout'])
            result.update({key: review[key] for key in ('reset_observation', 'next_action')})
        if not result["ok"]:
            result.update(
                error_code="COMMAND_TIMEOUT"
                if timed_out
                else "RTL2SPEC_COMMAND_FAILED",
                error=f"{action} did not complete successfully.",
                next_action="Inspect stdout/stderr, repair the named environment or artifact problem, then rerun this action.",
            )
        # Persist only public operation facts; subprocess output can contain unrelated context.
        if (action not in {"preflight", "generic_preflight"} and folder.exists()
                and (result["ok"] or action not in {"scaffold", "generic_scaffold"})):
            log = folder / "logs/actions.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            record = {"action": action, "module": module, "config": config, "started_at": started_at,
                      "elapsed_seconds": result["elapsed_seconds"], "ok": result["ok"], "returncode": result["returncode"]}
            with log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, sort_keys=True) + "\n")
        return result


def create_tools(context: PluginContext) -> list[UCTool]:
    """Bind the tool to the active workspace and its resolved write policy."""
    from .plugin import get_plugin

    runtime_root = getattr(context, "task_workspace", None) or context.workspace
    launch = load_runtime_config(str(runtime_root)).get("launch_context") or {}
    selector = launch.get("workflow_ref")
    applications = launch.get("applications", [])
    # The core records the owner by its qualified workflow and additional apps by bare ID.
    additional = ("rtl2spec" in applications and selector in applications
                  and ":" in selector and not selector.startswith("rtl2spec:"))
    if not additional and selector not in {f"rtl2spec:{workflow.name}" for workflow in get_plugin().workflows}:
        raise ValueError(f"launch_context.workflow_ref must identify an RTL2Spec workflow; found {selector!r}")
    analysis = settings_from_cfg(context.cfg, selector) if selector == ANALYSIS_REF else None
    return [
        RTL2SpecCommand(
            workspace=str(context.workspace),
            output_dir=context.output_dir,
            export_figures=export_enabled(context.cfg),
            write_dirs=list(context.write_dirs),
            un_write_dirs=list(context.un_write_dirs),
            call_time_out=3660,
            args_schema=RTL2SpecAnalysisCommandArgs if analysis else RTL2SpecCommandArgs,
            analysis=analysis.analysis if analysis else None,
            probe_fmagent_analysis=analysis is not None and analysis.mode == "run",
        )
    ]
