"""Validated multi-agent configuration and task contracts, independent of transport."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from ucagent.core.agent.model_config import ModelConnection, resolve_agent_model_config


class StrictModel(BaseModel):
    """Reject ambiguous fields instead of silently weakening a task contract."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


HandoffText = Annotated[str, Field(min_length=1, max_length=600)]


class TaskHandoff(StrictModel):
    """Carry bounded Sub-reported notes without replacing Checker evidence."""

    key_points: list[HandoffText] = Field(default_factory=list, max_length=6)
    evidence_refs: list[HandoffText] = Field(default_factory=list, max_length=8)
    open_items: list[HandoffText] = Field(default_factory=list, max_length=6)
    next_step: str | None = Field(default=None, max_length=800)


class AcceptedTaskHandoff(StrictModel):
    """Persist a scope-accepted report and its exact stage and artifact provenance."""

    source_task_id: str = Field(min_length=1)
    source_plan_id: str = Field(min_length=1)
    source_stage_index: int = Field(ge=0, strict=True)
    source_stage_name: str
    scope_stages: dict[int, str | None] = Field(min_length=1)
    handoff: TaskHandoff
    artifacts: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(max_length=12)
    artifacts_truncated: bool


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
    checker_repeat_failures: int = Field(default=8, gt=0, le=100, strict=True)


class Role(StrictModel):
    """A trusted role supplies a prompt, backend and business-tool allowlist."""

    description: str = ""
    backend: str | None = None
    system: str = ""
    system_file: str | None = None
    model_connection: ModelConnection = Field(default_factory=ModelConnection, repr=False)
    model_overrides: dict = Field(default_factory=dict, repr=False)
    allowed_tools: list[str] = Field(default_factory=lambda: [
        "ReadTextFile", "PathList", "SearchText", "FindFiles", "GetFileInfo",
        "EditTextFile", "ReplaceStringInFile", "DeleteTextLines", "CreateDirectory",
    ])
    command: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_prompt_and_backend(self):
        """Require one prompt source and an explicit command for external workers."""
        if bool(self.system.strip()) == bool(self.system_file):
            raise ValueError("A role requires exactly one of system or system_file")
        if self.backend == "command" and not self.command:
            raise ValueError("A command role requires a nonempty argv command")
        if self.backend != "command" and self.command:
            raise ValueError("command is only valid for backend=command")
        if set(self.model_overrides) - {"model_type", "openai", "anthropic", "google_genai",
                                        "rate_limiter", "conversation_summary"}:
            raise ValueError("model_overrides may only change model provider and context settings")
        if self.model_overrides and self.backend not in (None, "langchain"):
            raise ValueError("model_overrides is only valid for backend=langchain")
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


class CLISettings(StrictModel):
    """Time allowed for a CLI to save its state after a submitted MCP response."""

    yield_timeout_seconds: float = Field(default=5, ge=0, le=60, strict=True)


class Settings(StrictModel):
    """Run-level concurrency and role settings; loaded only in multi mode."""

    max_workers: int = Field(default=0, ge=0, le=128, strict=True)
    cli: CLISettings = Field(default_factory=CLISettings)
    default_role: str = "worker"
    delegation_scope: Literal["auto", "stage", "subtree"] = "auto"
    limits: Limits = Field(default_factory=Limits)
    roles: dict[str, Role]
    stage_roles: dict[str, str] = Field(default_factory=dict)
    task_contracts: dict[str, TaskContract] = Field(default_factory=dict)

    @model_validator(mode="after")
    def known_default(self):
        """Reject a fallback role that cannot be constructed."""
        if self.default_role not in self.roles:
            raise ValueError("multi_agent.default_role must name a configured role")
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
    handoff_from: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=8, description=
        "Exact source_task_id values from accepted_task_handoffs to include in this Sub's context. "
        "These are accepted worker IDs, not plan-local dependency references. Declare files separately in inputs.")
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
    resolved = resolve_agent_model_config(cfg, "sub", connection=role.model_connection,
                                          model_overrides=role.model_overrides)
    resolved.set_value("backend.key_name", role.backend)
    return resolved


def load_settings(cfg, workspace):
    """Resolve delegation settings for a Super that can dispatch Subs."""
    from ucagent.core.multi_agent.mode import agent_role
    if agent_role(cfg) != "super":
        return None
    raw = cfg.get_value("multi_agent", None)
    if raw is None:
        return None
    max_workers = raw.get_value("max_workers", 0)
    if type(max_workers) is int and max_workers == 0:
        return None
    settings = Settings.model_validate(raw.as_dict() if hasattr(raw, "as_dict") else raw)
    root = Path(workspace).resolve()
    selected = cfg.get_value("backend.key_name", "opencode")
    from ucagent.core.backends import get_backend_class
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    if selected != "blank" and not get_backend_class(cfg).capabilities.managed_sessions:
        raise ValueError(f"Super backend {selected!r} does not implement managed Agent sessions")
    for name, role in settings.roles.items():
        if selected == "blank" and role.backend is None:
            raise ValueError(f"Role {name}: blank has no worker backend; set an explicit registered backend")
        role.backend = role.backend or selected
        if role.backend == "blank":
            raise ValueError(f"Role {name}: blank cannot execute a worker")
        if role.model_overrides and role.backend != "langchain":
            raise ValueError(f"Role {name}: model_overrides require the langchain backend")
        resolved = role_backend_config(cfg, role)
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
