"""Generic Diff-Driven incremental verification contracts for ToffeeUT."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Name = Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z_0-9]*$")]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Run = Annotated[str, Field(pattern=r"^results/[a-zA-Z0-9][a-zA-Z0-9_.-]*$")]
DocumentRole = Literal["authoritative_spec", "verification_supplement"]


class DiffHunk(Contract):
    old_start: int = Field(ge=0)
    old_count: int = Field(ge=0)
    new_start: int = Field(ge=0)
    new_count: int = Field(ge=0)


class FileDiff(Contract):
    path: str = Field(min_length=1)
    status: Literal["added", "removed", "modified", "unchanged"]
    baseline_sha256: Hash | None = None
    current_sha256: Hash | None = None
    added_lines: int = Field(default=0, ge=0)
    removed_lines: int = Field(default=0, ge=0)
    hunks: list[DiffHunk] = Field(default_factory=list)
    changed_line_numbers: list[int] = Field(default_factory=list)
    excerpt: str = Field(default="", max_length=2400)


class DocDiff(FileDiff):
    doc_role: DocumentRole = "authoritative_spec"


class PortSignatureDiff(Contract):
    module: str = Field(min_length=1)
    added_ports: list[str] = Field(default_factory=list)
    removed_ports: list[str] = Field(default_factory=list)
    changed_ports: list[str] = Field(default_factory=list)
    changed_parameters: list[str] = Field(default_factory=list)
    interface_changed: bool = False


class ProtectionPolicy(Contract):
    allow_modify_existing_confirmed_reqs: bool
    allow_modify_existing_passing_tests: bool
    require_new_or_updated_tests: bool


class DiffReport(Contract):
    """Deterministic comparison between read-only inputs/baseline and current RTL/docs."""

    schema_version: Literal[1] = 1
    dut: Name
    baseline_run: str | None = None
    baseline_seed: int = Field(ge=1)
    baseline_simulator: str | None = None
    baseline_passing_nodes: list[str] = Field(default_factory=list)
    baseline_failing_nodes: list[str] = Field(default_factory=list)
    baseline_line_coverage_pct: float | None = None
    baseline_functional_coverage_pct: float | None = None
    has_rtl_changes: bool
    has_authoritative_doc_changes: bool
    has_supplement_doc_changes: bool
    has_parameter_overrides: bool
    has_any_change: bool
    rtl_diffs: list[FileDiff] = Field(default_factory=list)
    doc_diffs: list[DocDiff] = Field(default_factory=list)
    interface_diffs: list[PortSignatureDiff] = Field(default_factory=list)
    parameter_overrides: dict[str, str] = Field(default_factory=dict)
    rtl_defines: list[str] = Field(default_factory=list)
    parameter_override_build_note: str | None = None
    protection_policy: ProtectionPolicy


class TestChangeIntent(Contract):
    __test__ = False
    target: str = Field(min_length=1, max_length=300, description="Exact pytest nodeid or test file path.")
    action: Literal["add", "modify", "remove"]
    reason: str = Field(min_length=1, max_length=1000)
    linked_diff_paths: list[str] = Field(min_length=1, max_length=16)


class ImpactPlan(Contract):
    """Agent-authored incremental scope derived strictly from diff-report.json."""

    diff_report_sha256: Hash
    summary: str = Field(min_length=1, max_length=2000)
    no_change_justified: bool = False
    affected_requirements: list[str] = Field(default_factory=list, max_length=64)
    new_scenarios_or_hazards: list[str] = Field(default_factory=list, max_length=64)
    planned_env_changes: list[str] = Field(default_factory=list, max_length=64)
    planned_test_changes: list[TestChangeIntent] = Field(default_factory=list, max_length=64)


class FirstDeviation(Contract):
    run: Run
    nodeid: str = Field(min_length=3)
    signal: str = Field(min_length=1, max_length=200)
    tick: int = Field(ge=0)
    expected: str = Field(min_length=1, max_length=400)
    actual: str = Field(min_length=1, max_length=400)

    @model_validator(mode="after")
    def check_node(self):
        if "::" not in self.nodeid:
            raise ValueError("first_deviation.nodeid must be an exact pytest nodeid")
        return self


class ItemVerdict(Contract):
    """Per-item verdict when one incremental run covers multiple independent scenarios, requirements, or supplement items."""

    ref: str = Field(min_length=1, max_length=200)
    nodes: list[str] = Field(min_length=1, max_length=64)
    verdict: Literal[
        "no_violation_observed",
        "confirmed_rtl_defect",
        "candidate_rtl_fix",
        "incremental_env_or_stimulus_issue",
        "spec_ambiguity",
        "inconclusive",
    ]
    summary: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def check_nodes(self):
        if len(set(self.nodes)) != len(self.nodes) or any("::" not in n for n in self.nodes):
            raise ValueError("item_verdicts.nodes must list distinct exact pytest nodeids")
        return self


class IncrementalAssessment(Contract):
    """Agent-authored triage distinguishing RTL defects, fixes, TB errors, and spec ambiguities."""

    diff_report_sha256: Hash
    verdict: Literal[
        "no_change",
        "no_violation_observed",
        "confirmed_rtl_defect",
        "candidate_rtl_fix",
        "incremental_env_or_stimulus_issue",
        "spec_ambiguity",
        "inconclusive",
    ]
    executed_target_nodes: list[str] = Field(default_factory=list, max_length=64)
    rationale: str = Field(min_length=1, max_length=4000)
    independent_requirement: str | None = Field(default=None, max_length=400)
    first_deviation: FirstDeviation | None = None
    item_verdicts: list[ItemVerdict] = Field(default_factory=list, max_length=32)
    remaining_questions: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def check_verdict_evidence(self):
        if len(set(self.executed_target_nodes)) != len(self.executed_target_nodes) or any(
            "::" not in n for n in self.executed_target_nodes
        ):
            raise ValueError("executed_target_nodes must list distinct exact pytest nodeids")
        refs = [iv.ref for iv in self.item_verdicts]
        if len(set(refs)) != len(refs):
            raise ValueError("item_verdicts entries must have unique ref identifiers")
        if self.verdict == "confirmed_rtl_defect":
            if not self.independent_requirement or not self.independent_requirement.strip():
                raise ValueError("confirmed_rtl_defect requires an independent_requirement citation")
            if self.first_deviation is None:
                raise ValueError("confirmed_rtl_defect requires a concrete first_deviation witness")
        return self
