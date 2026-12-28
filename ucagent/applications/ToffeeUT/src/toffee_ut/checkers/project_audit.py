"""Apply the selected phase rule to the verification project and resolved task options."""

from dataclasses import dataclass, replace
from functools import cached_property

from ..workspace.layout import project_layout
from ..waveforms.readers import configured_readers, reader_scope
from .results import CONTRACT_ERRORS, exception_failure, failure, internal_failure, success


@dataclass(frozen=True)
class StageCheckContext:
    """Lazily resolve the inputs used by one phase check.

    Resolve specifications only when requested: checking a package or fixture
    must not implicitly require a later scenario plan.
    """

    workspace: str
    project: str
    dut: str
    phase: str
    line_coverage_required: bool | None = None
    thresholds: dict | str | None = None
    seed: int | None = None
    random_required: bool = False
    build_options: dict | None = None
    enabled_stages: frozenset[str] | None = None
    wave_readers: dict | None = None
    rtl_dirs: list[str] | None = None
    documents: list[str] | None = None
    document_mode: str | None = None
    lemma_packs: tuple[str, ...] | None = None
    lemma_pack_paths: tuple[str, ...] | None = None

    @classmethod
    def from_config(cls, workspace, project, dut, phase, cfg):
        """Apply identical task options to stage Check/Complete and tool audits."""
        if cfg is None:
            return cls(workspace, project, dut, phase)
        from ..simulation.native_coverage import configured_thresholds
        from ..simulation.pytest_runner import configured_seed

        needs_random = phase in {"review", "final"} and any(
            stage.name == "generate_random_test_cases" and not stage.get_value("skip", False)
            and not stage.get_value("ignore", False) for stage in cfg.get_value("stage", []))
        enabled_stages = None
        if cfg.get_value('runtime_options.ut_task_stages', None) is not None:
            remaining = list(cfg.get_value('stage', []))
            enabled = set()
            while remaining:
                stage = remaining.pop()
                if not (stage.get_value('skip', False) or stage.get_value('ignore', False)):
                    if stage.get_value('checker', []):
                        enabled.add(stage.name)
                    remaining.extend(stage.get_value('stage', []))
            enabled_stages = frozenset(enabled)
        line_coverage = cfg.get_value("runtime_options.ut_line_coverage", None)
        thresholds = configured_thresholds(cfg)
        seed = configured_seed(cfg)
        build_options = None
        if phase in {"inputs", "requirements", "wrapper", "final"}:
            from ..tools.build_toffee_dut import registered_build_options

            build_options = registered_build_options(cfg)
        raw_lemma_packs = cfg.get_value("runtime_options.ut_lemma_packs", None)
        lemma_packs = tuple(raw_lemma_packs) if raw_lemma_packs is not None else ()
        raw_lemma_paths = cfg.get_value("runtime_options.ut_lemma_pack_paths", None)
        lemma_pack_paths = tuple(raw_lemma_paths) if raw_lemma_paths is not None else None
        return cls(workspace, project, dut, phase, line_coverage_required=line_coverage, thresholds=thresholds,
                   seed=seed, random_required=needs_random, enabled_stages=enabled_stages, build_options=build_options,
                   wave_readers=configured_readers(cfg), rtl_dirs=cfg.get_value("runtime_options.ut_rtl_dirs", None),
                   documents=cfg.get_value("runtime_options.ut_documents", None),
                   document_mode=cfg.get_value("runtime_options.ut_document_mode", None),
                   lemma_packs=lemma_packs, lemma_pack_paths=lemma_pack_paths)

    @cached_property
    def lemma_catalog(self):
        """Resolve the task's selected rules only when the design uses them."""
        if not self.design.get('lemma_dispositions'):
            return None
        from ..lemmas import lemma_catalog

        return lemma_catalog(self.lemma_packs, self.lemma_pack_paths)

    @property
    def valid_lemma_ids(self):
        """Use all selected layers for validation, irrespective of initial screening."""
        return self.lemma_catalog.keys() if self.lemma_catalog is not None else None

    @cached_property
    def layout(self):
        """Return the registered project and testbench paths."""
        return project_layout(self.workspace, self.dut, self.project)

    @property
    def root(self):
        """Return the project root shared by file-oriented stage checks."""
        return self.layout["root"]

    @cached_property
    def requirements(self):
        """Load and validate the design requirements when a stage needs them."""
        from ..workspace.specifications import contracts

        return contracts(self.workspace, self.dut, self.project)[1]

    @cached_property
    def design(self):
        """Read the maintained design contract for the selected DUT."""
        from ..workspace.specifications import read_spec

        return read_spec(self.root / self.layout["design_spec"], "design", self.dut)

    @cached_property
    def verification_optional(self):
        """Read the maintained verification contract when present without requiring scenarios yet."""
        from ..workspace.specifications import read_spec

        path = self.root / self.layout["verification_spec"]
        return read_spec(path, "verification", self.dut, required=False) if path.is_file() else None

    @cached_property
    def scenarios(self):
        """Return scenario obligations after validating them against requirements."""
        from ..workspace.specifications import verification_plan

        return verification_plan(self.root, self.dut, self.requirements)

    def audit(self, phase: str) -> dict:
        """Evaluate an explicit prerequisite in the same task and policy context."""
        return replace(self, phase=phase).check()

    def success(self, **details) -> dict:
        """Return one machine-readable success result for this exact phase."""
        return success(self.phase, **details)

    def failure(self, error_code: str, error: str, next_action: str, **details) -> dict:
        """Return one structured, actionable failure without inferring evidence."""
        return failure(self.phase, error_code, error, next_action, **details)

    def selection_failure(self, inventory=None):
        """Keep a changed operator selection from inheriting earlier audit credit."""
        from ..workspace.spec_sources import InputChanged, check_input_selection

        try:
            check_input_selection(self.workspace, self.dut, self.project, self.documents, self.rtl_dirs,
                                  self.document_mode, layout=self.layout, inventory=inventory)
        except InputChanged as error:
            return exception_failure(self.phase, "UT_INPUT_CHANGED", error)
        except CONTRACT_ERRORS as error:
            return exception_failure(self.phase, "UT_INPUT_SELECTION_CHANGED", error,
                                     "核对当前资料和 RTL 路径，调用 UTProject(action='inspect') 重新盘点并复审受影响的内容。",
                                     artifact=f"{self.project}/results/input_inventory.json")

    def check(self) -> dict:
        """Dispatch one rule, translating missing or malformed inputs into a bounded diagnostic."""
        from .rules import PHASE_MODULE, stage_rule

        if self.phase not in PHASE_MODULE:
            return self.failure("UT_ARTIFACT_INVALID", f"没有名为 {self.phase!r} 的项目检查。",
                                "从 UTProject(action='audit') 列出的阶段中选择 phase。")
        # Source gates validate selection with the same inventory they use to resolve mappings.
        # Inputs and requirements check the recipe first so omitted build files retain their diagnostics.
        if self.phase in {"design", "plan", "final"} or (
                self.phase not in {"requirements", "line_map", "specification_review"}
                and PHASE_MODULE[self.phase] in {"specification", "static_rtl"}):
            if failure := self.selection_failure():
                return failure
        rule = stage_rule(self.phase)
        try:
            with reader_scope(self.wave_readers or configured_readers(None)):
                result = rule(self)
        except CONTRACT_ERRORS as error:
            return exception_failure(self.phase, "UT_STAGE_EVIDENCE_MISSING", error, artifact=self.project)
        except Exception as error:
            return internal_failure(self.phase, error)
        return {**result, "phase": self.phase}


def audit_project(workspace, dut, project="ut_project", phase="tests", *, line_coverage_required=None,
                  build_options=None, thresholds=None, random_required=False, seed=None):
    """Apply the requested phase rule with the supplied execution and coverage policy."""
    return StageCheckContext(workspace, project, dut, phase, line_coverage_required=line_coverage_required,
                             thresholds=thresholds, seed=seed, random_required=random_required,
                             build_options=build_options).check()
