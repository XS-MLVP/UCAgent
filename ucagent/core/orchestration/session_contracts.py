"""Global-only task selection, reuse and controller settings."""
from typing import Literal

from pydantic import Field
from ucagent.core.agent.settings import plain
from ucagent.core.task.catalog import WorkflowFilter
from ucagent.core.task.contracts import ID_PATTERN, StrictContract, WorkflowRequest
from ucagent.core.task.profiles import ManagementPolicy, WorkflowLaunchSettings


class OrchestrationRequest(WorkflowRequest):
    """Select compatible work or explicitly request an independent task."""
    agent_mode: Literal["single", "multi"] = Field(default="multi", description="Use single for one Agent, multi for a Super with delegated Subs.")
    launch_profile: str = Field(default="standard", min_length=1)
    task_id: str | None = Field(default=None, pattern=ID_PATTERN, description="Explicit existing Master task to continue.")
    workspace_id: str | None = Field(default=None, pattern=ID_PATTERN, description="Existing Web workspace to continue in place.")
    independent: bool = Field(default=False, description="Create a separate task only when the user explicitly requests independent work.")


class GlobalPolicy(WorkflowFilter):
    """Optional per-session limits, bounded by the Master's admission policy."""

    max_parallel_supers: int | None = Field(default=None, ge=1, le=32)
    max_runs_per_request: int | None = Field(default=None, ge=1, le=1000)


class GlobalSettings(StrictContract):
    """Assemble validated inputs for an active orchestration session."""

    policy: GlobalPolicy = Field(default_factory=GlobalPolicy)
    management: ManagementPolicy
    launch: WorkflowLaunchSettings

    def execution_policy(self):
        """An individual session can only reduce operator-defined concurrency and budgets."""
        limits = self.management.execution_policy()
        for key in ("max_parallel_supers", "max_runs_per_request"):
            value = getattr(self.policy, key)
            if value is not None:
                limits[key] = min(limits[key], value)
        return limits


def load_global_settings(cfg):
    """Resolve session inputs only for the explicitly selected controller role."""
    from ucagent.core.agent.mode import agent_role
    if agent_role(cfg) != "global":
        return None
    management = ManagementPolicy.from_config(cfg)
    return GlobalSettings(policy=GlobalPolicy.model_validate(plain(cfg.get_value("global.policy", {}))),
                          management=management, launch=WorkflowLaunchSettings.from_config(cfg, management))
