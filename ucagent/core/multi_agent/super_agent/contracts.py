"""Validated multi-agent configuration and task contracts, independent of transport."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from ucagent.core.task.contracts import SubConcurrency
from ucagent.core.agent.settings import agent_patch, resolve_agent_config, execution_config


class StrictModel(BaseModel):
    """Reject ambiguous fields instead of silently weakening a task contract."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Limits(StrictModel):
    """Optional work-volume fuses and mandatory consecutive-failure circuits."""

    # A zero work-volume limit disables that fuse. These values are metrics unless
    # an operator explicitly configures a positive cap.
    super_backend_turns: int = Field(default=0, ge=0, strict=True)
    sub_backend_turns: int = Field(default=0, ge=0, strict=True)
    super_model_rounds: int = Field(default=0, ge=0, le=100, strict=True)
    super_tool_calls: int = Field(default=0, ge=0, le=1000, strict=True)
    super_timeout_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    sub_model_rounds: int = Field(default=0, ge=0, strict=True)
    sub_tool_calls: int = Field(default=0, ge=0, strict=True)
    sub_timeout_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    task_max_attempts: int = Field(default=5, gt=0, le=10, strict=True)
    planning_revisions: int = Field(default=0, ge=0, le=20, strict=True)
    tool_error_streak: int = Field(default=8, gt=0, le=100, strict=True)
    backend_error_streak: int = Field(default=5, gt=0, le=100, strict=True)


class SubProfile(StrictModel):
    """A trusted Sub profile supplies a prompt, backend and business-tool allowlist."""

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
        """The resolved backend selection of this profile."""
        return self.agent.get("backend", {}).get("key_name")

    @model_validator(mode="after")
    def valid_prompt_and_backend(self):
        """Require one prompt source and an explicit command for external subs."""
        if bool(self.system.strip()) == bool(self.system_file):
            raise ValueError("A profile requires exactly one of system or system_file")
        if self.backend == "command" and not self.command:
            raise ValueError("A command profile requires a nonempty argv command")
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
    allowed_profiles: list[str] = Field(default_factory=list)


class IsolatedTasks(StrictModel):
    """One independent task per named contract, sharing only a fixed file selection."""

    contracts: list[str] = Field(min_length=1, max_length=128)
    inputs: list[str] = Field(min_length=1)

    def bind(self, plan):
        """Reject widened plans before reserving a lease, budget or output."""
        names = [task.contract for task in plan.tasks]
        if plan.scope != "task" or len(names) != len(self.contracts) or set(names) != set(self.contracts):
            raise ValueError(f"Use scope=task with exactly one task per contract: {self.contracts}")
        for task in plan.tasks:
            if task.depends_on or (task.inputs and sorted(task.inputs) != sorted(self.inputs)):
                raise ValueError("Isolated tasks require independent work and the exact configured inputs")
            task.inputs = list(self.inputs)


class ScopedStage(StrictModel):
    """Bind an exclusive tool stage to a prepared subdirectory and a single profile."""

    directory: str
    profile: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_directory(self):
        path = Path(self.directory)
        if (not path.parts or path.is_absolute() or str(path) != self.directory
                or any(part.startswith(".") for part in path.parts)
                or any(c in self.directory for c in "*?[]\\\r\n\x00")):
            raise ValueError("A scoped stage needs a literal relative workspace directory")
        return self

    def bind(self, plan):
        if plan.scope == "task" or len(plan.tasks) != 1:
            raise ValueError("Use one exclusive stage task for this workspace")
        task, = plan.tasks
        if task.profile not in (None, self.profile) or task.inputs or task.outputs or task.contract:
            raise ValueError(f"Use profile {self.profile} without extra file declarations")
        task.profile = self.profile


class DelegationSettings(StrictModel):
    """Run-level concurrency and profile settings; loaded only in multi mode."""

    max_parallel_subs: SubConcurrency = 5
    default_profile: str = "default"
    delegation_scope: Literal["auto", "stage", "subtree"] = "auto"
    limits: Limits = Field(default_factory=Limits)
    stage_profiles: dict[str, str] = Field(default_factory=dict)
    task_contracts: dict[str, TaskContract] = Field(default_factory=dict)
    isolated_stages: dict[str, IsolatedTasks] = Field(default_factory=dict)
    scoped_stages: dict[str, ScopedStage] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_isolated_stages(self):
        """Keep evidence disjoint from the outputs that will be published."""
        roots = []
        for name, scope in self.scoped_stages.items():
            path = Path(scope.directory)
            if (not name.strip() or name in self.isolated_stages
                    or any(path.is_relative_to(other) or other.is_relative_to(path) for other in roots)):
                raise ValueError("Scoped stages require distinct stages and disjoint working directories")
            roots.append(path)
        for name, group in self.isolated_stages.items():
            if (not name.strip() or not all(key.strip() for key in group.contracts)
                    or len(set(group.contracts)) != len(group.contracts)
                    or set(group.contracts) - self.task_contracts.keys()):
                raise ValueError("Isolated stages require distinct, registered task contracts")
            outputs = [rule.path for key in group.contracts for rule in self.task_contracts[key].rules]
            paths = [*group.inputs, *outputs]
            if (len(paths) != len(set(paths))
                    or any(not path.strip() or path == "." or str(Path(path)) != path
                           or Path(path).is_absolute() or ".." in Path(path).parts for path in paths)):
                raise ValueError("Isolated task inputs and outputs must be distinct relative file paths")
        return self


class Settings(DelegationSettings):
    """Resolved delegation policy with the separate Sub profile catalog attached."""

    profiles: dict[str, SubProfile]

    @model_validator(mode="after")
    def known_default(self):
        """Reject a fallback profile that cannot be constructed."""
        if self.default_profile not in self.profiles:
            raise ValueError("multi.super.delegation.default_profile must name a configured profile")
        if any(scope.profile not in self.profiles for scope in self.scoped_stages.values()):
            raise ValueError("A scoped stage must name a registered profile")
        if set(self.stage_profiles.values()) - self.profiles.keys():
            raise ValueError("stage_profiles contains an unknown profile")
        return self


class TaskSpec(StrictModel):
    """Planner-provided file ownership and dependencies; stage gates remain authoritative."""

    task_ref: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$",
                           description="Plan-local dependency reference; defaults to sub-01, sub-02, and so on. "
                           "Not the sub ID: admission assigns stage-NNN-<stage-name>-sub-NNN.")
    instruction: str = Field(min_length=1, max_length=32000, description=
        "Work to accomplish within this scope: focus, inputs, expected outputs, and relevant prior feedback. "
        "Do not restate or override the workflow's tool sequence or completion rules.")
    profile: str | None = None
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
        "Use auto for an entire stage group in one sub session. stage limits work to the current step. "
        "task provides file-only subs without Check, stage journals or Skill tools.")
    scope_reason: str | None = Field(default=None, min_length=1, max_length=2000, description=
        "Required when narrowing the default subtree to stage/task: explain the single-step boundary "
        "or independent file split, and how required stage/Skill gates will be fulfilled.")
    tasks: list[TaskSpec] = Field(min_length=1, max_length=128)


    @model_validator(mode="after")
    def assign_task_references(self):
        """Fill omitted plan-local references without choosing runtime sub identities."""
        for index, task in enumerate(self.tasks, 1):
            if task.task_ref is None:
                task.task_ref = f"sub-{index:02d}"
        if len({task.task_ref for task in self.tasks}) != len(self.tasks):
            raise ValueError("Task references must be unique within the plan")
        return self


def profile_backend_config(cfg, profile):
    """Resolve a profile's inherited backend and model settings."""
    return resolve_agent_config(cfg, "sub", profile_agent=profile.agent)


def load_settings(cfg, workspace):
    """Resolve delegation settings for a Super that can dispatch Subs."""
    from ucagent.core.agent.mode import agent_role
    if agent_role(cfg) != "super":
        return None
    cfg = execution_config(cfg)
    raw = cfg.get_value("multi.super.delegation", {})
    raw = raw.as_dict() if hasattr(raw, "as_dict") else dict(raw)
    profiles = cfg.get_value("multi.sub.profiles", {})
    raw["profiles"] = profiles.as_dict() if hasattr(profiles, "as_dict") else profiles
    settings = Settings.model_validate(raw)
    root = Path(workspace).resolve()
    selected = cfg.get_value("agent.backend.key_name", "opencode")
    from ucagent.core.backends import get_backend_class
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    if not get_backend_class(cfg).capabilities.managed_sessions:
        raise ValueError(f"Super backend {selected!r} does not implement managed Agent sessions")
    for name, profile in settings.profiles.items():
        resolved = profile_backend_config(cfg, profile)
        profile.agent.setdefault("backend", {})["key_name"] = resolved.agent.backend.key_name
        backend_class = UCAgentCmdLineBackend if profile.command else get_backend_class(resolved)
        if not backend_class.capabilities.managed_sessions:
            raise ValueError(f"Backend {profile.backend!r} does not implement managed Agent sessions")
        if profile.system_file:
            source = Path(profile.system_file)
            source = source if source.is_absolute() else root / source
            profile.system = source.read_text(encoding="utf-8")
            if not profile.system.strip():
                raise ValueError("Sub profile system_file must not be empty")
    return settings
