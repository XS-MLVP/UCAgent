"""Strict workflow inputs, task identities and execution receipts."""
from __future__ import annotations

from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

YAML_WORKFLOW = "ucagent:yaml"
ID_PATTERN = r"^[A-Za-z0-9_-]{1,80}$"


def canonical_file(value, *, inputs_only=False):
    """Return a canonical relative file path, excluding credentials and framework resources."""
    path = PurePosixPath(value)
    if (not value or "\\" in value or path.is_absolute() or path.as_posix() != value
            or ".." in path.parts or not path.parts or any(p.startswith(".") for p in path.parts)
            or path.parts[0] == "guide_doc" or (inputs_only and (len(path.parts) < 2 or path.parts[0] != "inputs"))):
        raise ValueError("Use canonical relative data files; target files must be under inputs/")
    return path


class StrictContract(BaseModel):
    """Reject undeclared fields and coercion at the shared task boundary."""
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


# None represents omission inside Python. Tool schemas advertise only explicit values.
_T = TypeVar("_T")
_ResumeOption = Annotated[_T | SkipJsonSchema[None], Field(default_factory=lambda: None)]


MAX_PARALLEL_SUBS = 128
SubConcurrency = Annotated[StrictInt, Field(ge=1, le=MAX_PARALLEL_SUBS)]


class SuperResumeOptions(StrictContract):
    """Execution settings a caller can explicitly supply when restarting a Super."""

    backend: _ResumeOption[str]
    model: _ResumeOption[str]
    sub_backend: _ResumeOption[str]
    sub_model: _ResumeOption[str]
    max_subs: _ResumeOption[SubConcurrency]
    force_stage_index: _ResumeOption[Annotated[StrictInt, Field(ge=0)]]
    loop: _ResumeOption[StrictBool]
    log: _ResumeOption[StrictBool]
    exit_on_completion: _ResumeOption[StrictBool]
    embed_tools: _ResumeOption[Literal["auto", "on", "off"]]
    override: _ResumeOption[dict[str, Any]] = Field(
        description="Only adjustable runtime settings, using dotted keys or nested mappings.")
    reload_config: _ResumeOption[StrictBool]
    config: _ResumeOption[str]

    @model_validator(mode="after")
    def check_explicit_options(self):
        """Only omitted options inherit their values from the previous execution."""
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"Supply a value for {name} or omit it to inherit")
        if self.config is not None and not self.config.strip():
            raise ValueError("config must be a file path")
        if self.reload_config and self.config is not None:
            raise ValueError("Choose either --reload-config or --config FILE")
        return self


class AgentArtifactRef(StrictContract):
    """Pin an input to one accepted task execution and relative artifact path."""
    task_id: str = Field(pattern=ID_PATTERN)
    client_id: str = Field(pattern=ID_PATTERN)
    path: str = Field(min_length=1)

    @field_validator("path")
    @classmethod
    def check_path(cls, value):
        """Require a canonical artifact path within its accepted snapshot."""
        canonical_file(value)
        return value


class WorkflowRequest(StrictContract):
    """Validate the normalized workflow fields shared by all submitters."""
    agent_mode: Literal["single", "multi"]
    workflow: str = Field(pattern=r"^[^:]+:[^:]+$")
    instruction: str = Field(min_length=1, max_length=32000)
    source_workspace: str | None = Field(default=None, description="DUT source directory under an authorized source root. Use an absolute path when ambiguous.")
    dut_name: str | None = Field(default=None, min_length=1, pattern=r"^[A-Za-z_][A-Za-z0-9_$-]*$", description="Concrete DUT module name; required when the source contains multiple DUTs.")
    preparation: dict[str, Any] = Field(default_factory=dict, description="Workflow preparation options from ListWorkflows; omit to use defaults.")
    task_name: str | None = Field(default=None, description="Optional unique task name.")
    inputs: dict[str, AgentArtifactRef] = Field(default_factory=dict)

    @field_validator("task_name")
    @classmethod
    def check_name(cls, value):
        from ucagent.util.workspace_identity import validate_task_name
        return validate_task_name(value) if value is not None else None

    @field_validator("inputs")
    @classmethod
    def check_inputs(cls, value):
        """Restrict copied accepted inputs to declared inputs paths."""
        for path in value:
            canonical_file(path, inputs_only=True)
        return value


class WorkflowSpec(WorkflowRequest):
    """Bind a selected workflow to its stable Master task identity."""
    applications: list[str]
    application_sources: list[str] = Field(default_factory=list)
    task_id: str = Field(pattern=ID_PATTERN)

    @model_validator(mode="after")
    def validate_workflow_origin(self):
        """A configuration-defined workflow has no application owner."""
        if (self.workflow == YAML_WORKFLOW) != (not self.applications):
            raise ValueError("Workflow reference and selected applications disagree")
        return self


class ArtifactReceipt(StrictContract):
    """One runtime-produced artifact digest used by the parent verifier."""

    path: str
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("path")
    @classmethod
    def valid_path(cls, value: str):
        canonical_file(value)
        return value


class StageReceipt(StrictContract):
    """Compact evidence that a workflow stage reached completion."""

    index: int = Field(ge=0)
    name: str = Field(min_length=1)
    completed: bool
    skipped: bool = False


class WorkflowRunResult(StrictContract):
    """Runtime-authored result of one Single or Multi execution."""

    task_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    workflow: str = Field(pattern=r"^[^:]+:[^:]+$")
    client_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    workspace_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    status: Literal["succeeded", "failed", "cancelled"]
    stages: list[StageReceipt] = Field(default_factory=list)
    artifacts: list[ArtifactReceipt] = Field(default_factory=list)
    error: str | None = None

    @model_validator(mode="after")
    def unique_artifacts(self):
        """Require one digest per relative artifact path."""
        paths = [item.path for item in self.artifacts]
        if len(paths) != len(set(paths)):
            raise ValueError("Run result artifacts must have unique paths")
        return self
