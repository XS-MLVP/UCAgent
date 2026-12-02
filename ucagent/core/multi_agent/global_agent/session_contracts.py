"""Strict contracts for long-lived Global sessions and on-demand Supers."""
from __future__ import annotations

from typing import Any
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from ucagent.core.workflow.contracts import canonical_file

ID_PATTERN = r"^[A-Za-z0-9_-]{1,80}$"
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})
PROTECTED_OVERRIDES = frozenset({
    "workflow", "runtime_options", "runtime_options.agent_mode", "agent_run", "agent_run.role",
    "runtime_options.workflow_handoff_enabled", "agent_run.task_id", "agent_run.client_id", "agent_run.workspace_id",
    "agent_run.result_path", "agent_run.session_dir",
})

class StrictContract(BaseModel):
    """Reject undeclared fields and coercion at the shared task boundary."""
    model_config = ConfigDict(extra="forbid", strict=True)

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
    source_workspace: str | None = Field(default=None, description="Exact DUT source from ListDUTs, or a project-relative directory.")
    dut_name: str | None = Field(default=None, min_length=1, pattern=r"^[A-Za-z_][A-Za-z0-9_$-]*$", description="Concrete DUT module name; required when the source contains multiple DUTs.")
    preparation: dict[str, Any] = Field(default_factory=dict, description="Workflow preparation options from ListWorkflows; omit to use defaults.")
    task_id: str | None = Field(default=None, pattern=ID_PATTERN, description="Explicit existing Master task to continue.")
    workspace_id: str | None = Field(default=None, pattern=ID_PATTERN, description="Existing Web workspace to continue in place.")
    independent: bool = Field(default=False, description="Create a separate task only when the user explicitly requests independent work.")
    inputs: dict[str, AgentArtifactRef] = Field(default_factory=dict)

    @field_validator("inputs")
    @classmethod
    def check_inputs(cls, value):
        """Restrict copied accepted inputs to declared inputs paths."""
        for path in value:
            canonical_file(path, inputs_only=True)
        return value

class SuperSpec(SuperRequest):
    """Bind a selected workflow to its stable Master task identity."""
    plugin: list[str] = Field(min_length=1)
    task_id: str = Field(pattern=ID_PATTERN)

class SuperProfile(StrictContract):
    """Store operator-controlled execution and failure-budget policy."""
    backend: str = Field(default="opencode", min_length=1)
    max_subagents: int = Field(default=2, ge=0, le=128)
    max_attempts: int = Field(default=2, ge=1, le=10)
    preparation_timeout: int = Field(default=900, ge=1, le=86400)
    config: str | None = None
    no_embed_tools: bool = False
    resources: list[str] = Field(default_factory=list)
    override: dict[str, Any] = Field(default_factory=dict, repr=False)

    @model_validator(mode="after")
    def validate_profile(self):
        """Reject protected identity overrides and invalid execution policies."""
        if not self.backend.strip() or self.backend == "blank":
            raise ValueError("A Super requires a model backend")
        if len(set(self.resources)) != len(self.resources):
            raise ValueError("Profile resources must be unique")
        if any(key == protected or (protected != "runtime_options" and key.startswith(protected + "."))
               for key in self.override for protected in PROTECTED_OVERRIDES):
            raise ValueError("Profile override protected Agent session settings")
        return self

    def describe(self):
        """Expose safe profile limits without credentials or arbitrary overrides."""
        return {"backend": self.backend, "max_subagents": self.max_subagents,
                "max_attempts": self.max_attempts, "preparation_timeout": self.preparation_timeout, "resources": list(self.resources)}

class GlobalSettings(StrictContract):
    """Configure allowed discovery and bounded cross-workflow execution."""
    plugin_selectors: list[str] = Field(default_factory=list)
    allowed_workflows: list[str] = Field(default_factory=list)
    target_configs: dict[str, str] = Field(default_factory=dict)
    launch_profiles: dict[str, SuperProfile] = Field(min_length=1)
    resources: dict[str, int] = Field(default_factory=dict)
    workspace_roots: list[str] = Field(default_factory=list)
    root: str | None = None
    project_root: str | None = None
    max_parallel_supers: int = Field(default=2, ge=1, le=32)
    max_runs_per_request: int = Field(default=12, ge=1, le=1000)

    @model_validator(mode="after")
    def validate_policy(self):
        """Require unique workflow choices and declared positive resource capacities."""
        allowed = set(self.allowed_workflows)
        if len(allowed) != len(self.allowed_workflows) or any(x.count(":") != 1 for x in allowed):
            raise ValueError("allowed_workflows must contain unique plugin:workflow references")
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
    if cfg.get_value("runtime_options.workflow_handoff_enabled", False):
        raise ValueError("Multi workflow chaining belongs to Global; disable workflow_handoff_enabled")
    import copy
    raw = cfg.get_value("global_agent", {})
    raw = copy.deepcopy(raw.as_dict() if hasattr(raw, "as_dict") else raw)
    for profile in raw.get("launch_profiles", {}).values():
        if profile.get("backend") is None:
            profile["backend"] = cfg.get_value("backend.key_name", "opencode")
    return GlobalSettings.model_validate(raw)
