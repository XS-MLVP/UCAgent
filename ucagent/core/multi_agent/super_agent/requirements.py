"""Trusted prerequisite observations shared by pause admission and operator recovery."""

from fnmatch import fnmatchcase

from pydantic import Field
from .contracts import StrictModel


class Requirement(StrictModel):
    """Name a prerequisite to inspect; models cannot supply its necessity or outcome."""

    kind: str = Field(min_length=1, max_length=100)
    value: str = Field(min_length=1, max_length=2000)


class RequirementObservation(StrictModel):
    """Trusted probe result: absence alone does not prove a necessary external dependency."""

    satisfied: bool | None = Field(strict=True)
    required_by: str | None = Field(default=None, min_length=1, max_length=1000)
    external: bool = Field(default=False, strict=True)
    recovery_tools: list[str] = Field(default_factory=list, max_length=20)
    next_action: str = Field(default="", max_length=2000)


class RequirementChecks:
    """Evaluate trusted checks and separate task dependencies from model preferences."""

    def __init__(self):
        """Install task-aware file and actual-tool checks without parsing error prose."""
        self.checks = {}
        self.register("file_exists", self._file_exists)
        self.register("file_writable", self._writable)
        self.register("tool_available", self._tool)
        self.register("capability_available", self._capability)

    def register(self, kind, check):
        """Register a trusted read-only probe returning a RequirementObservation or its mapping."""
        if not kind or kind in self.checks or not callable(check):
            raise ValueError("Requirement checks need a unique name and callable")
        self.checks[kind] = check

    @staticmethod
    def required_by(service, record, kind, value):
        """Use exact stage contracts or the current actual Checker diagnostic as necessity evidence."""
        stage = service.agent.stage_manager.get_current_stage()
        if stage is None:
            return None
        patterns = (stage.reference_file_patterns if kind == "file_exists" else
                    stage.output_files if kind == "file_writable" else [])
        # Matching an arbitrary filename against a glob does not make that file required.
        if value in patterns:
            return f"{stage.name}: {kind} {value}"
        validation = record.validation if record is not None else None
        if validation and validation.get("failed") and validation["stage_index"] == service.agent.stage_manager.stage_index:
            for condition in validation.get("prerequisites", []):
                if condition == {"kind": kind, "value": value}:
                    return f"{stage.name}: {validation['error_code']}"
        return None

    @staticmethod
    def owners(service, value):
        """Identify real publishing tools from declarations, never from their instruction text."""
        from ucagent.util.file_policy import managed_artifact_action
        return sorted({tool.name for tool in service.agent.tool_list_base + service.agent.tool_list_file + service.agent.tool_list_task
                       + service.agent.tool_list_plugin + service.agent.tool_list_ext
                       if managed_artifact_action(value, tool.managed_artifacts, tree=True)})

    def _file_exists(self, service, record, value):
        """A declared source without an internal producer remains external even in a writable directory."""
        required = self.required_by(service, record, "file_exists", value)
        owners = self.owners(service, value)
        produced = any(fnmatchcase(value, pattern) for stage in service.agent.stage_manager.stages
                       for pattern in stage.output_files)
        return RequirementObservation(satisfied=service.path(value).is_file(), required_by=required,
            external=bool(required and (owners or not produced)), recovery_tools=owners,
            next_action=(f"Provide the required source file {value}." if required and not produced and not owners else
                         f"Produce or repair {value} using the authorized workflow actions."))

    def _writable(self, service, record, value):
        """Separate user write policy from task scope and publishing-tool ownership."""
        required = self.required_by(service, record, "file_writable", value)
        try:
            service.path(value, writing=True, allow_managed=True)
        except PermissionError:
            return RequirementObservation(satisfied=False, required_by=required, external=True,
                next_action=f"Authorize writing the required output {value}, then restart with the updated policy.")
        owners = self.owners(service, value)
        scoped = record is None or not record.split or value in record.spec.outputs
        return RequirementObservation(satisfied=scoped and not owners, required_by=required, external=bool(owners),
            recovery_tools=owners, next_action=(f"Use {', '.join(owners)} to publish or repair {value}." if owners else
                                              f"Correct the delegated scope for {value}."))

    def _tool(self, service, record, value):
        """Missing tools are external only when required and absent from all authorized Sub profiles."""
        tools = {tool.name for tool in service.agent.multi_agent_business_tools}
        available = record.available_tools if record is not None else {
            name for profile in service.settings.profiles.values() for name in profile.allowed_tools if name in tools}
        return RequirementObservation(satisfied=value in available,
            required_by=self.required_by(service, record, "tool_available", value), external=True,
            recovery_tools=[value], next_action=f"Make the required tool {value} available to an authorized Sub profile.")

    def _capability(self, service, record, value):
        """Resolve a capability through every actual declared tool, including alternate implementations."""
        tools = [tool.name for tool in service.agent.multi_agent_business_tools if value in tool.capabilities]
        available = bool(record.capabilities.get(value)) if record is not None else any(
            name in profile.allowed_tools for name in tools for profile in service.settings.profiles.values())
        return RequirementObservation(satisfied=available,
            required_by=self.required_by(service, record, "capability_available", value), external=True,
            recovery_tools=tools, next_action=f"Provide the required capability {value} to an authorized Sub profile.")

    def evaluate(self, service, record, conditions):
        """Return observations; failed probes remain unverified and cannot authorize an external pause."""
        rows = []
        for raw in conditions:
            condition = Requirement.model_validate(raw)
            check = self.checks.get(condition.kind)
            observation = RequirementObservation(satisfied=None)
            if check is not None:
                try:
                    observation = RequirementObservation.model_validate(check(service, record, condition.value))
                except OSError as error:
                    observation = RequirementObservation(satisfied=None,
                        next_action=f"Cannot inspect {condition.kind} {condition.value}: {type(error).__name__}. Diagnose the probe before declaring a missing dependency.")
            rows.append({**condition.model_dump(), **observation.model_dump(), "source": "runtime"})
        return rows
