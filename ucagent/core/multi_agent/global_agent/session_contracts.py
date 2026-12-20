"""Strict contracts for long-lived Global sessions and on-demand Supers."""
from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from ucagent.core.agent.settings import AgentSettings, LaunchSettings, agent_patch
from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings

ID_PATTERN = r"^[A-Za-z0-9_-]{1,80}$"
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})
PROTECTED_OVERRIDES = frozenset({
    "applications", "workflow_config_file", "plugin", "plugin.selectors", "runtime_options", "runtime_options.agent_mode", "agent_run", "agent_run.agent_role",
    "agent_run.task_id", "agent_run.client_id", "agent_run.workspace_id",
    "agent_run.result_path", "agent_run.session_dir",
})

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

class SuperRequest(StrictContract):
    """Select compatible work or explicitly request an independent task."""
    workflow: str = Field(pattern=r"^[^:]+:[^:]+$")
    instruction: str = Field(min_length=1, max_length=32000)
    launch_profile: str = Field(default="standard", min_length=1)
    source_workspace: str | None = Field(default=None, description="Exact DUT source from ListDUTs, or a directory relative to the project or its source roots. Use an absolute path when ambiguous.")
    dut_name: str | None = Field(default=None, min_length=1, pattern=r"^[A-Za-z_][A-Za-z0-9_$-]*$", description="Concrete DUT module name; required when the source contains multiple DUTs.")
    preparation: dict[str, Any] = Field(default_factory=dict, description="Workflow preparation options from ListWorkflows; omit to use defaults.")
    task_id: str | None = Field(default=None, pattern=ID_PATTERN, description="Explicit existing Master task to continue.")
    task_name: str | None = Field(default=None, description="Only when explicitly named by the user. A new name creates independent work. Repeating the name selects that exact task.")
    workspace_id: str | None = Field(default=None, pattern=ID_PATTERN, description="Existing Web workspace to continue in place.")
    independent: bool = Field(default=False, description="Create a separate task only when the user explicitly requests independent work.")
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

class SuperSpec(SuperRequest):
    """Bind a selected workflow to its stable Master task identity."""
    applications: list[str] = Field(min_length=1)
    application_sources: list[str] = Field(default_factory=list)
    task_id: str = Field(pattern=ID_PATTERN)

class SuperOverrides(StrictContract):
    """Sparse Super settings using the same execution/delegation/launch definitions."""
    agent: AgentSettings = Field(default_factory=AgentSettings, repr=False)
    delegation: DelegationSettings = Field(default_factory=DelegationSettings)
    launch: LaunchSettings = Field(default_factory=LaunchSettings)


class SuperProfile(StrictContract):
    """Store operator-controlled execution and failure-budget policy."""
    super: SuperOverrides = Field(default_factory=SuperOverrides)
    max_attempts: int = Field(default=2, ge=1, le=10)
    preparation_timeout: int = Field(default=900, ge=1, le=86400)
    config: str | None = None
    resources: list[str] = Field(default_factory=list)
    task: dict[str, Any] = Field(default_factory=dict, repr=False)

    @model_validator(mode="after")
    def validate_profile(self):
        """Reject protected identity overrides and invalid execution policies."""
        if self.super.agent.backend.get("key_name") == "blank":
            raise ValueError("A Super requires a model backend")
        if len(set(self.resources)) != len(self.resources):
            raise ValueError("Profile resources must be unique")
        if any(key == protected or (protected != "runtime_options" and key.startswith(protected + "."))
               for key in self.task for protected in PROTECTED_OVERRIDES):
            raise ValueError("Profile override protected Agent session settings")
        if any(key.split(".")[0] in {"common", "single", "multi", "agent"} for key in self.task):
            raise ValueError("Profile task accepts workflow settings; put Agent settings in profile.super")
        return self

    def config_overrides(self):
        """Project this profile into canonical config paths without filling sparse defaults."""
        from ucagent.util.config import flatten_config_values
        overrides = dict(self.task)
        overrides.update(flatten_config_values(self.super.model_dump(exclude_unset=True), "multi.super"))
        return overrides

    def describe(self):
        """Expose safe profile limits without credentials or arbitrary overrides."""
        return {"backend": self.super.agent.backend.get("key_name"),
                "max_parallel_subs": (self.super.delegation.max_parallel_subs
                                  if "max_parallel_subs" in self.super.delegation.model_fields_set else None),
                "max_attempts": self.max_attempts, "preparation_timeout": self.preparation_timeout,
                "resources": list(self.resources)}

class GlobalSettings(StrictContract):
    """Configure allowed discovery and bounded cross-workflow execution."""
    application_selectors: list[str] = Field(default_factory=list)
    allowed_workflows: list[str] = Field(default_factory=list)
    target_configs: dict[str, str] = Field(default_factory=dict)
    launch_profiles: dict[str, SuperProfile] = Field(min_length=1)
    resources: dict[str, int] = Field(default_factory=dict)
    workspace_roots: list[str] = Field(default_factory=list)
    launch_root: str | None = None
    max_parallel_supers: int = Field(default=2, ge=1, le=32)
    max_runs_per_request: int = Field(default=12, ge=1, le=1000)

    def execution_policy(self):
        """Publish the same scheduling limits for Global and manual Super submissions."""
        return self.model_dump(include={"max_parallel_supers", "max_runs_per_request", "resources"})

    @model_validator(mode="after")
    def validate_policy(self):
        """Require unique workflow choices and declared positive resource capacities."""
        allowed = set(self.allowed_workflows)
        if len(allowed) != len(self.allowed_workflows) or any(x.count(":") != 1 for x in allowed):
            raise ValueError("allowed_workflows must contain unique application-ID:workflow-name references")
        if allowed and set(self.target_configs) - allowed:
            raise ValueError("target_configs references an unknown workflow")
        if any(not k.strip() or type(v) is not int or v < 1 for k, v in self.resources.items()):
            raise ValueError("resources must have positive integer capacities")
        for name, profile in self.launch_profiles.items():
            if not name.strip() or set(profile.resources) - self.resources.keys():
                raise ValueError("Invalid profile name or unknown profile resource")
        return self

def load_global_settings(cfg):
    """Resolve Global policy only for the root of a multi session."""
    from ucagent.core.multi_agent.mode import agent_role
    if agent_role(cfg) != "global":
        return None
    return global_policy(cfg)


def global_policy(cfg):
    """Validate policy and profile resources independently of the controller role."""
    import copy
    raw = cfg.get_value("multi.global.policy", {})
    raw = copy.deepcopy(raw.as_dict() if hasattr(raw, "as_dict") else raw)
    profiles = cfg.get_value("multi.global.launch_profiles", {})
    raw["launch_profiles"] = profiles.as_dict() if hasattr(profiles, "as_dict") else profiles
    return GlobalSettings.model_validate(raw)
