"""Validated multi-agent configuration and task contracts, independent of transport."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from ucagent.core.agent.settings import AgentSettings, agent_patch, resolve_agent_config, execution_config


class StrictModel(BaseModel):
    """Reject ambiguous fields instead of silently weakening a task contract."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Limits(StrictModel):
    """Optional work-volume fuses and mandatory consecutive-failure circuits."""

    # A zero work-volume limit disables that fuse. These values are metrics unless
    # an operator explicitly configures a positive cap.
    supervisor_backend_turns: int = Field(default=0, ge=0, strict=True)
    worker_backend_turns: int = Field(default=0, ge=0, strict=True)
    supervisor_model_rounds: int = Field(default=0, ge=0, le=100, strict=True)
    supervisor_tool_calls: int = Field(default=0, ge=0, le=1000, strict=True)
    supervisor_timeout_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    worker_model_rounds: int = Field(default=0, ge=0, strict=True)
    worker_tool_calls: int = Field(default=0, ge=0, strict=True)
    worker_timeout_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    task_max_attempts: int = Field(default=2, gt=0, le=10, strict=True)
    planning_revisions: int = Field(default=0, ge=0, le=20, strict=True)
    tool_error_streak: int = Field(default=8, gt=0, le=100, strict=True)
    backend_error_streak: int = Field(default=3, gt=0, le=100, strict=True)


class Role(StrictModel):
    """A trusted role supplies a prompt, backend and business-tool allowlist."""

    description: str = ""
    agent: dict = Field(default_factory=dict, repr=False)
    system: str = ""
    system_file: str | None = None
    allowed_tools: list[str] = Field(default_factory=lambda: [
        "ReadTextFile", "PathList", "SearchText", "FindFiles", "GetFileInfo",
        "EditTextFile", "ReplaceStringInFile", "DeleteTextLines", "CreateDirectory",
    ])
    command: list[str] = Field(default_factory=list)

    @property
    def backend(self):
        """The resolved backend selection of this role."""
        return self.agent.get("backend", {}).get("key_name")

    @model_validator(mode="after")
    def valid_prompt_and_backend(self):
        """Require one prompt source and an explicit command for external workers."""
        if bool(self.system.strip()) == bool(self.system_file):
            raise ValueError("A role requires exactly one of system or system_file")
        if self.backend == "command" and not self.command:
            raise ValueError("A command role requires a nonempty argv command")
        if self.backend not in (None, "command") and self.command:
            raise ValueError("command is only valid for backend=command")
        self.agent = agent_patch(self.agent)
        return self


class ArtifactRule(StrictModel):
    """Workflow-authored validation for one exact task output."""

    path: str
    min_bytes: int = Field(default=1, ge=0, strict=True)
    contains: list[str] = Field(default_factory=list)
    json_keys: list[str] | None = None


class TaskContract(StrictModel):
    """Trusted split-task rules prevent a planner inventing its own acceptance gate."""

    rules: list[ArtifactRule] = Field(min_length=1)
    allowed_roles: list[str] = Field(default_factory=list)


class DelegationSettings(StrictModel):
    """Run-level concurrency and role settings; loaded only in multi mode."""

    max_subagents: int = Field(default=5, ge=1, le=128, strict=True)
    default_role: str = "worker"
    delegation_scope: Literal["auto", "stage", "subtree"] = "auto"
    limits: Limits = Field(default_factory=Limits)
    stage_roles: dict[str, str] = Field(default_factory=dict)
    task_contracts: dict[str, TaskContract] = Field(default_factory=dict)

class Settings(DelegationSettings):
    """Resolved delegation policy with the separate Sub role catalog attached."""

    roles: dict[str, Role]

    @model_validator(mode="after")
    def known_default(self):
        """Reject a fallback role that cannot be constructed."""
        if self.default_role not in self.roles:
            raise ValueError("multi.super.delegation.default_role must name a configured role")
        if set(self.stage_roles.values()) - self.roles.keys():
            raise ValueError("stage_roles contains an unknown role")
        return self


class TaskSpec(StrictModel):
    """Planner-provided file ownership and dependencies; stage gates remain authoritative."""

    id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$",
                           description="Plan-local dependency reference; defaults to sub-01, sub-02, and so on. "
                           "Not the worker ID: admission assigns stage-NNN-<stage-name>-sub-NNN.")
    instruction: str = Field(min_length=1, max_length=32000, description=
        "Work to accomplish within this scope: focus, inputs, expected outputs, and relevant prior feedback. "
        "Do not restate or override the workflow's tool sequence or completion rules.")
    role: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list, description=
        "Exact existing input files; no globs or directories. Stage/auto/subtree scopes inherit workflow "
        "file permissions and may update writable inputs without listing them as outputs. In task scope, "
        "inputs are read-only unless also listed as outputs. Producers in other tasks must be explicit dependencies.")
    outputs: list[str] = Field(default_factory=list, description=
        "Exact output files; no globs or directories. Required and write-restricting for task scope. "
        "Stage/auto/subtree scopes may omit or partially list outputs; workflow file permissions and "
        "the stage Checker remain authoritative.")
    contract: str | None = None
    resources: list[str] = Field(default_factory=list)


class TaskPlan(StrictModel):
    """One stage or subtree plan, with optional independently validated split tasks."""

    plan_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    planning_token: str | None = Field(default=None, description="CurrentTips planning_token for a managed MCP planning turn; omit for external manual plans.")
    scope: Literal["auto", "stage", "subtree", "task"] = Field(default="auto", description=
        "Use auto for an entire stage group in one worker session. stage limits work to the current step. "
        "task provides file-only workers without Check, stage journals or Skill tools.")
    scope_reason: str | None = Field(default=None, min_length=1, max_length=2000, description=
        "Required when narrowing the default subtree to stage/task: explain the single-step boundary "
        "or independent file split, and how required stage/Skill gates will be fulfilled.")
    tasks: list[TaskSpec] = Field(min_length=1, max_length=128)


    @model_validator(mode="after")
    def assign_task_references(self):
        """Fill omitted plan-local references without choosing runtime worker identities."""
        for index, task in enumerate(self.tasks, 1):
            if task.id is None:
                task.id = f"sub-{index:02d}"
        if len({task.id for task in self.tasks}) != len(self.tasks):
            raise ValueError("Task references must be unique within the plan")
        return self


def role_backend_config(cfg, role):
    """Resolve a role's inherited backend and model settings."""
    return resolve_agent_config(cfg, "sub", role_agent=role.agent)


def load_settings(cfg, workspace):
    """Resolve delegation settings for a Super that can dispatch Subs."""
    from ucagent.core.multi_agent.mode import agent_role
    if agent_role(cfg) != "super" or cfg.get_value("runtime_options.agent_mode", "single") == "single":
        return None
    cfg = execution_config(cfg)
    raw = cfg.get_value("multi.super.delegation", {})
    raw = raw.as_dict() if hasattr(raw, "as_dict") else dict(raw)
    roles = cfg.get_value("multi.sub.roles", {})
    raw["roles"] = roles.as_dict() if hasattr(roles, "as_dict") else roles
    settings = Settings.model_validate(raw)
    root = Path(workspace).resolve()
    selected = cfg.get_value("agent.backend.key_name", "opencode")
    from ucagent.core.backends import get_backend_class
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    if selected != "blank" and not get_backend_class(cfg).capabilities.managed_sessions:
        raise ValueError(f"Super backend {selected!r} does not implement managed Agent sessions")
    for name, role in settings.roles.items():
        resolved = role_backend_config(cfg, role)
        role.agent.setdefault("backend", {})["key_name"] = resolved.agent.backend.key_name
        if role.backend == "blank":
            raise ValueError(f"Role {name}: blank cannot execute a worker")
        backend_class = UCAgentCmdLineBackend if role.command else get_backend_class(resolved)
        if not backend_class.capabilities.managed_sessions:
            raise ValueError(f"Backend {role.backend!r} does not implement managed Agent sessions")
        if role.system_file:
            source = Path(role.system_file)
            source = source if source.is_absolute() else root / source
            role.system = source.read_text(encoding="utf-8")
            if not role.system.strip():
                raise ValueError("Role system_file must not be empty")
    return settings
