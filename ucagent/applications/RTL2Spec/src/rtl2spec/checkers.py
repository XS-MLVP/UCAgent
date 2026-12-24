"""Stage-local gates for template structure and evidence integrity."""

from pathlib import Path
import json

from ucagent import Checker
from ucagent.util.file_policy import is_file_writeable

from .tools import RTL2SpecCommandArgs
from .validation import validate
from .figures import export_enabled
from .evidence import XIANGSHAN_SCHEMA_VERSION, local_path, output_root, read_json
from .interface_definitions import definition_path


class TimedChecker(Checker):
    """Record one completion event for each RTL2Spec authoring or verification stage."""

    def __init__(self):
        super().__init__()
        self._timing_registered = False

    def on_init(self):
        if self.stage is not None and not self._timing_registered:
            self.stage.append_on_complete_callback(self.record_stage_timing)
            self._timing_registered = True
        return super().on_init()

    def record_stage_timing(self, stage):
        """Publish the core's actual completion timing without logging runtime secrets."""
        root = Path(self.workspace).resolve()
        path = local_path(root, output_root(root, self.output_dir) / "logs/stages.jsonl")
        cfg = getattr(self, "cfg", None)
        write_dirs = cfg.get_value("write_dirs", [self.output_dir]) if cfg is not None else [self.output_dir]
        un_write_dirs = cfg.get_value("un_write_dirs", []) if cfg is not None else []
        allowed, reason = is_file_writeable(path.relative_to(root).as_posix(), un_write_dirs, write_dirs)
        if not allowed:
            raise ValueError(f"Stage timing path is not writable: {reason}")
        path.parent.mkdir(parents=True, exist_ok=True)
        value = {"stage": stage.name, "phase": self.phase, "started_at": stage.time_start,
                 "completed_at": stage.time_end, "elapsed_seconds": round(stage.get_time_cost(), 3)}
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(value, sort_keys=True) + "\n")


class RTL2SpecArtifactsChecker(TimedChecker):
    """Validate real evidence and current artifacts at each stage boundary."""

    def __init__(
        self,
        module: str,
        config: str = "DefaultConfig",
        phase: str = "final",
        *,
        output_dir: str = "outputs",
        cfg=None,
        evidence_schema: int = 2,
    ):
        """Store static inputs; inspect no workspace state during construction."""
        super().__init__()
        RTL2SpecCommandArgs(action="validate", module=module, config=config)
        if phase not in {"evidence", "draft", "review", "final"}:
            raise ValueError("a valid evidence/draft/review/final phase is required")
        self.module, self.config, self.phase = module, config, phase
        self.output_dir = output_dir
        self.cfg = cfg
        self.evidence_schema = evidence_schema

    def on_init(self):
        """Register newly generated references when their consuming stage becomes active."""
        root = Path(self.workspace).resolve()
        files = []
        try:
            folder = output_root(root, self.output_dir)
            if self.phase == "draft":
                files = [f"{self.output_dir}/evidence/manifest.json", f"{self.output_dir}/evidence/ports.md"]
            elif self.phase == "review":
                files = [f"{self.output_dir}/evidence/manifest.json",
                         f"{self.output_dir}/{self.module}_design_document_zh.md",
                         f"{self.output_dir}/{self.module}_verification_plan_zh.md"]
                manifest = local_path(root, folder / "evidence/manifest.json")
                if manifest.is_file():
                    records = read_json(manifest)
                    if not isinstance(records.get("related_sources"), list):
                        raise ValueError("manifest related_sources must be a list")
                    files.append(f"{self.output_dir}/evidence/{self.module}.sv")
                    if "source_baseline" in records or self.evidence_schema == XIANGSHAN_SCHEMA_VERSION:
                        files.append(f"{self.output_dir}/evidence/{self.module}.preprocessed.sv")
                    if self.evidence_schema == XIANGSHAN_SCHEMA_VERSION:
                        for record in records.get("modules", [])[1:]:
                            if not isinstance(record, dict) or not isinstance(record.get("rtl_name"), str):
                                continue
                            name = record["rtl_name"]
                            files.extend(f"{self.output_dir}/evidence/{name}{suffix}"
                                         for suffix in (".sv", ".preprocessed.sv", ".ports.csv"))
                    for record in records["related_sources"]:
                        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                            raise ValueError("manifest related_sources contains a record without path")
                        relative = local_path(root, record["path"]).relative_to(root).as_posix()
                        files.append(relative)
            if self.phase in {'evidence', 'draft', 'review'}:
                relative = definition_path(self.module)
                if (root / relative).resolve() == root / relative:
                    files.append(relative)
        except (OSError, ValueError, TypeError):
            # Reference discovery is best effort. The live validator diagnoses
            # damaged inputs on each Check, so repairs never leave a stale gate.
            pass
        if self.stage is not None:
            for name in files:
                try:
                    path = local_path(root, name)
                except ValueError:
                    continue
                if path.is_file():
                    self.stage.add_reference_files([name])
        return super().on_init()

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple[bool, dict]:
        """Revalidate source, evidence and artifacts; no generation or rewriting occurs during Check."""
        root = Path(self.workspace).resolve()
        result = validate(
            root,
            self.module,
            self.config,
            self.phase,
            export_figures=export_enabled(self.cfg),
            output_dir=self.output_dir,
            analysis=self.evidence_schema == XIANGSHAN_SCHEMA_VERSION,
        )
        return result["ok"], result


class RTL2SpecGenericArtifactsChecker(RTL2SpecArtifactsChecker):
    """Validate evidence and documents captured by the generic RTL workflow."""

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple[bool, dict]:
        """Revalidate user-supplied RTL evidence and generic document artifacts."""

        result = validate(
            Path(self.workspace).resolve(),
            self.module,
            self.config,
            self.phase,
            export_figures=export_enabled(self.cfg),
            output_dir=self.output_dir,
            generic=True,
        )
        return result["ok"], result
