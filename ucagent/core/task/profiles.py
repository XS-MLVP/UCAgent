"""Operator-defined workflow launch profiles and protected settings."""
from typing import Any

from pydantic import Field, model_validator
from ucagent.core.agent.settings import AgentSettings, LaunchSettings, plain
from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings
from ucagent.core.task.contracts import StrictContract

_PROTECTED_SECTIONS = frozenset({
    "applications", "workflow_config_file", "plugin", "agent_run", "global", "management",
    "launch", "master_api", "cmd_api", "mcp_server", "web_terminal", "web_console",
})


def is_protected_override(key):
    """Reserve identity, service and operator fields while allowing workflow runtime options."""
    section, _, field = key.partition(".")
    if section.partition("[")[0] == "runtime_options":
        return not field or field.partition(".")[0].partition("[")[0] == "agent_mode"
    return section.partition("[")[0] in _PROTECTED_SECTIONS


class SuperOverrides(StrictContract):
    """Sparse Super settings using the same execution/delegation/launch definitions."""
    agent: AgentSettings = Field(default_factory=AgentSettings, repr=False)
    delegation: DelegationSettings = Field(default_factory=DelegationSettings)
    launch: LaunchSettings = Field(default_factory=LaunchSettings)


class WorkflowLaunchProfile(StrictContract):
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
        if len(set(self.resources)) != len(self.resources):
            raise ValueError("Profile resources must be unique")
        if any(is_protected_override(key) for key in self.task):
            raise ValueError("Profile override protected Agent session settings")
        if any(key.split(".")[0] in {"common", "single", "multi", "agent"} for key in self.task):
            raise ValueError("Profile task accepts workflow settings; put Agent settings in profile.super")
        return self

    def config_overrides(self, agent_mode):
        """Project this profile into canonical config paths without filling sparse defaults."""
        from ucagent.util.config import flatten_config_values
        overrides = dict(self.task)
        if agent_mode == "single":
            return overrides
        if agent_mode != "multi":
            raise ValueError("Select single or multi for a workflow launch profile")
        overrides.update(flatten_config_values(self.super.model_dump(exclude_unset=True), "multi.super"))
        return overrides

    def describe(self):
        """Expose safe profile limits without credentials or arbitrary overrides."""
        return {"backend": self.super.agent.backend.get("key_name"),
                "max_parallel_subs": (self.super.delegation.max_parallel_subs
                                  if "max_parallel_subs" in self.super.delegation.model_fields_set else None),
                "max_attempts": self.max_attempts, "preparation_timeout": self.preparation_timeout,
                "resources": list(self.resources)}


class ManagementPolicy(StrictContract):
    """Root-wide scheduling ceilings, independent of any submitting session."""

    resources: dict[str, int] = Field(default_factory=dict)
    workspace_roots: list[str] = Field(default_factory=list)
    max_parallel_supers: int = Field(default=2, ge=1, le=32)
    max_runs_per_request: int = Field(default=12, ge=1, le=1000)
    max_task_count: int = Field(default=100, ge=1)

    @model_validator(mode="after")
    def validate_resources(self):
        """Require usable capacity for every named resource."""
        if any(not name.strip() or value < 1 for name, value in self.resources.items()):
            raise ValueError("resources must have positive integer capacities")
        return self

    @classmethod
    def from_config(cls, cfg):
        """Read the current root limits without caching mutable configuration."""
        return cls.model_validate(plain(cfg.get_value("management", {})))

    def execution_policy(self):
        """Return only scheduling fields supported by task submissions."""
        return self.model_dump(include={"max_parallel_supers", "max_runs_per_request", "resources"})


class WorkflowLaunchSettings(StrictContract):
    """Shared operator presets, checked against the root's resource declarations."""

    profiles: dict[str, WorkflowLaunchProfile] = Field(min_length=1)
    target_configs: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def from_config(cls, cfg, management):
        """Read only workflow presets, without interpreting transport or UI settings."""
        settings = cls(profiles=plain(cfg.get_value("launch.profiles", {})),
                       target_configs=plain(cfg.get_value("launch.target_configs", {})))
        for name, profile in settings.profiles.items():
            if not name.strip() or set(profile.resources) - management.resources.keys():
                raise ValueError("Invalid profile name or unknown profile resource")
        allowed = cfg.get_value("launch.catalog.allowed_workflows", [])
        if allowed and set(settings.target_configs) - set(allowed):
            raise ValueError("launch.target_configs references a workflow outside the shared catalog")
        return settings
