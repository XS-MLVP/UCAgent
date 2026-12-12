"""Thin local/MCP supervisor tools over the core multi-agent service."""

import asyncio
from typing import Any, Literal
from pydantic import Field

from ucagent.core.multi_agent.super_agent.contracts import StrictModel, TaskPlan
from ucagent.core.tools.uctool import UCTool
from ucagent.core.multi_agent.super_agent.recovery import InputRequest, RecoveryPlanRequired
from ucagent.core.multi_agent.super_agent.requirements import Requirement


class NoArgs(StrictModel):
    """Reject client-supplied identities on server-bound control tools."""


class PlanArgs(StrictModel):
    """Select one already admitted plan."""

    plan_id: str


class StatusArgs(StrictModel):
    """Inspect one plan or the complete run queue."""

    plan_id: str | None = None


class HistoryArgs(StrictModel):
    """Read a bounded history page or an exact archived entry."""

    kind: Literal["subs", "plans", "instructions", "recovery"]
    after: str = Field(default="", description="Cursor returned by the previous history page.")
    limit: int = Field(default=20, ge=1, le=100)
    entry_id: str | None = Field(default=None, description="Exact entry ID for a full detail read.")


class WaitArgs(PlanArgs):
    """Bound a poll independently of the sub runtime budget."""

    timeout: float = Field(default=30, ge=0, le=60, allow_inf_nan=False)


class WorkflowArgs(StrictModel):
    """Start model-led planning and bounded execution for the current workflow."""

    instruction: str | None = Field(default=None, max_length=32000)


class PauseArgs(StrictModel):
    """Request a pause for a runtime-verified necessary external dependency."""

    reason: str = Field(min_length=1, max_length=2000)
    planning_token: str | None = None
    kind: Literal["input", "environment", "capability"] = "input"
    next_action: str = Field(default="Reply with the missing information or decision.", min_length=1, max_length=2000)

    sub_id: str | None = Field(default=None, description="Current stopped sub whose actual validation and capabilities should be inspected.")
    conditions: list[Requirement] = Field(default_factory=list, max_length=20, description="Nonempty registered conditions are required for an admitted pause; necessity and absence are verified by runtime.")
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    input_request: InputRequest | None = Field(default=None, description="Explain the required authoritative input; this explanation alone never authorizes pausing.")
    coordination: str = Field(min_length=1, max_length=2000, pattern=r"\S", description=
        "Explain why correcting delegation, continuing work or using another authorized Sub profile cannot resolve this prerequisite.")


class StageIssueArgs(StrictModel):
    """Send a suspected stage problem to Global from a planning turn."""

    kind: Literal["stage_definition", "checker", "stage_contract"]
    summary: str = Field(min_length=1, max_length=1000)
    evidence: str = Field(min_length=1, max_length=2000, description="Exact diagnostic, step, or relevant artifact and location")
    next_action: str = Field(min_length=1, max_length=1000)
    planning_token: str | None = None


class SupervisorTool(UCTool):
    """Keep orchestration implementation out of the transport adapter."""

    service: Any = Field(exclude=True)
    action: str = Field(exclude=True)
    delegate: Any = Field(default=None, exclude=True)

    def display_result(self, content):
        """Use readable orchestration output while preserving read-tool bodies."""
        from ucagent.core.multi_agent.super_agent.display import control_result
        return control_result(self.action, content)

    def _run(self, **kwargs):
        """Dispatch actions and count consecutive Super tool exceptions."""
        self.service.charge_planning_tool(self.action)
        try:
            result = self._dispatch(kwargs)
        except Exception as error:
            category = ("supervisor_recovery" if isinstance(error, RecoveryPlanRequired)
                        or (self.action == "pause_workflow" and isinstance(error, ValueError)) else "supervisor_tool")
            if self.service.observe_supervisor_failure(category, error=error, phase=self.action):
                from ucagent.core.multi_agent.super_agent.recovery import ExecutionCircuitOpen
                raise ExecutionCircuitOpen(category) from error
            if isinstance(error, RecoveryPlanRequired):
                return {"accepted": False, "error_code": "RECOVERY_PLAN_REQUIRED", "next_action": str(error)}
            if self.action == "pause_workflow" and isinstance(error, ValueError):
                return {"paused": False, "error_code": "PAUSE_NOT_JUSTIFIED", "next_action": str(error)}
            raise
        self.service.observe_supervisor_success("supervisor_tool")
        if self.action in {"submit", "pause_workflow"} and result.get("accepted") is not False:
            self.service.observe_supervisor_success("supervisor_recovery")
        return result

    def _dispatch(self, kwargs):
        """Keep the per-tool action routing clear of circuit bookkeeping."""
        if self.delegate is not None:
            return self.delegate.invoke(kwargs)
        if self.action == "submit":
            try:
                return self.service.submit(kwargs)
            except ValueError as exc:
                if isinstance(exc, RecoveryPlanRequired):
                    raise
                if self.service.planning is None:
                    raise
                return {"accepted": False, "error": str(exc),
                        "next_action": "Correct the plan and resubmit within this planning turn"}
        if self.action == "profiles":
            from ucagent.core.backends import get_backend_class
            from ucagent.core.multi_agent.super_agent.contracts import profile_backend_config
            return {name: {"description": profile.description, "backend": profile.backend,
                           "allowed_tools": sorted(set(profile.allowed_tools) & self.service.agent.multi_agent_business_names),
                           "budgets": {"model_rounds": not profile.command and get_backend_class(
                               profile_backend_config(self.service.agent.cfg, profile)).capabilities.model_rounds,
                                       "mcp_tool_calls": True,
                                       "absolute_timeout": self.service.settings.limits.sub_timeout_seconds > 0},
                           "parallel_scope": "managed file tasks"}
                    for name, profile in self.service.settings.profiles.items()}
        if self.action == "tips":
            return self.service.planning_context()
        return getattr(self.service, self.action)(**kwargs)

    async def ainvoke(self, input, config=None, **kwargs):
        """Preserve capability errors across MCP and retain synchronous task locking."""
        arguments = dict(input)
        arguments.pop("ctx", None)
        return await asyncio.to_thread(self.invoke, arguments, config, **kwargs)


def supervisor_tools(agent):
    """Use one authoritative supervisor view for local and MCP invocation."""
    readonly = {"ReadTextFile", "PathList", "SearchText", "FindFiles", "GetFileInfo", "RoleInfo"}
    tools = [SupervisorTool(name=tool.name, description=tool.description, args_schema=tool.args_schema,
                            service=agent.multi_agent, action="read", delegate=tool)
             for tool in agent.test_tools if tool.name in readonly]
    definitions = [
        ("SubAgentTool", "Submit one plan and end this planning turn when accepted. Subs start after the turn ends. Use auto for continuous substages in one sub. See CurrentTips.delegation before narrowing scope.", TaskPlan, "submit"),
        ("TaskStatus", "Read current task results or one named plan. Older records are available through TaskHistory.", StatusArgs, "status"),
        ("TaskHistory", "Read archived sub results, plans, operator guidance or recovery decisions. Follow the cursor when has_more is true.", HistoryArgs, "history"),
        ("WaitTasks", "Check a submitted plan. Returns immediately while an accepted planning turn ends. Otherwise waits up to 60 seconds.", WaitArgs, "wait"),
        ("CancelTask", "Cancel a plan; capacity is retained until its subs exit.", PlanArgs, "cancel"),
        ("ListSubProfiles", "List configured Sub profiles and their available capabilities.", NoArgs, "profiles"),
        ("CurrentTips", "Read the active stage and trusted split-task acceptance contracts.", NoArgs, "tips"),
        ("ReportStageIssue", "Report a suspected stage definition, Checker, or contract problem to Global and continue authorized work.", StageIssueArgs, "report_stage_issue"),
        ("StartWorkflow", "Start the configured Super model's planning/execution loop. Requires a non-blank supervisor backend.", WorkflowArgs, "start_workflow"),
        ("PauseWorkflow", "Request an external pause after checking delegation and authorized alternatives. Supply conditions whose necessity and absence can be verified from the task contract, actual Checker result or a registered trusted probe. A missing preference or self-reported difficulty is not an external dependency. Unsupported requests keep planning active.", PauseArgs, "pause_workflow"),
    ]
    if getattr(agent, "workflow_handoff_settings", None) is not None:
        from ucagent.core.workflow.contracts import NextWorkflow, EndChain
        definitions.extend([
            ("ListWorkflows", "List permitted successor workflows and required inputs.", NoArgs, "list_workflows"),
            ("RequestNextWorkflow", "Request a successor during handoff. Accepted means queued; yield after success.", NextWorkflow, "request_next_workflow"),
            ("CompleteWorkflowChain", "End the chain after accepted deliverables satisfy the original goal.", EndChain, "complete_workflow_chain"),
            ("WorkflowTransitionStatus", "Inspect chain progress and lifecycle errors without advancing it.", NoArgs, "workflow_transition_status"),
        ])
    return tools + [SupervisorTool(name=name, description=description, args_schema=schema,
                                  service=agent.multi_agent, action=action)
                    for name, description, schema, action in definitions]
