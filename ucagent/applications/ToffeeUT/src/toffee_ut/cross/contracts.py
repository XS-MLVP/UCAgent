"""Public protocol-agnostic ToffeeUT baseline evidence summary contracts."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Name = Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z_0-9]*$")]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Run = Annotated[str, Field(pattern=r"^results/[a-zA-Z0-9][a-zA-Z0-9_.-]*$")]


class BuildSummary(Contract):
    simulator: str = Field(min_length=1)
    source_file: str = Field(min_length=1)
    top: Name
    export_name: Name
    filelist: list[str] = Field(default_factory=list)
    rtl_defines: list[str] = Field(default_factory=list)
    include_dirs: list[str] = Field(default_factory=list)
    timing: bool = False
    receipt_path: str | None = None
    receipt_sha256: Hash | None = None


class CaseSummary(Contract):
    nodeid: str = Field(min_length=3)
    status: Literal["PASS", "FAIL", "ERROR", "SKIPPED", "XFAIL", "XPASS"]
    selftest: bool
    waveforms: dict[str, Hash] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_paths(self):
        if "::" not in self.nodeid:
            raise ValueError("CaseSummary requires an exact pytest nodeid including '::'")
        for path in self.waveforms:
            if not path.startswith("results/") or any(part in ("", ".", "..") for part in path.split("/")) or "\\" in path:
                raise ValueError(f"Expected run-relative waveform path, got {path!r}")
        return self


class CrossEvidence(Contract):
    """Protocol-agnostic summary of a verified module's UT baseline, assets, and captures."""

    schema_version: Literal[2] = 2
    dut: Name
    run: Run
    seed: int = Field(ge=1)
    build: BuildSummary
    rtl_files: dict[str, Hash] = Field(min_length=1)
    sources: dict[str, Hash] = Field(min_length=1)
    spec_files: list[str] = Field(default_factory=list)
    env_files: list[str] = Field(default_factory=list)
    test_files: list[str] = Field(default_factory=list)
    cases: dict[str, CaseSummary] = Field(min_length=1)
    passing_nodes: list[str] = Field(default_factory=list)
    failing_nodes: list[str] = Field(default_factory=list)
    delivery_summary_sha256: Hash | None = None

    @model_validator(mode="after")
    def check_consistency(self):
        if len(set(self.passing_nodes)) != len(self.passing_nodes) or len(set(self.failing_nodes)) != len(self.failing_nodes):
            raise ValueError("Duplicate node IDs in passing_nodes or failing_nodes")
        if set(self.passing_nodes) & set(self.failing_nodes):
            raise ValueError("A node cannot be both passing and failing")
        for node, summary in self.cases.items():
            if summary.nodeid != node:
                raise ValueError(f"Case key {node!r} disagrees with summary.nodeid {summary.nodeid!r}")
            for wave in summary.waveforms:
                if not wave.startswith(self.run + "/"):
                    raise ValueError(f"{node}: waveform {wave!r} does not belong to {self.run}")
        if not set(self.passing_nodes) <= set(self.cases) or not set(self.failing_nodes) <= set(self.cases):
            raise ValueError("passing_nodes and failing_nodes must reference keys in cases")
        return self
