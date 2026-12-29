"""Direct tools for persistent Global sessions."""
from typing import Any, Literal
from pydantic import Field
from ucagent.core.tools.uctool import UCTool, EmptyArgs
from ucagent.core.orchestration.session_contracts import OrchestrationRequest
from ucagent.core.task.contracts import StrictContract, SuperResumeOptions

class DUTArgs(StrictContract):
    """Filter candidate DUT names without selecting a workflow."""
    query: str | None = Field(default=None, max_length=200, description="Optional DUT name filter, for example Adder.")

class AgentListArgs(StrictContract):
    """Read a bounded task-summary page."""
    after: str = Field(default="", description="Continuation cursor from the preceding ListAgents result.")
    limit: int = Field(default=50, ge=1, le=100, description="Maximum number of task summaries to inspect.")

class AgentArgs(StrictContract):
    """Address a business task by its stable Master identifier."""
    task_id: str = Field(min_length=1, description="Stable task ID returned by StartWorkflowTask or ListAgents.")

class AgentStatusArgs(AgentArgs):
    """Read the current state and optionally one output channel."""
    view: Literal["message", "console"] | None = Field(default=None,
        description="Include up to 8192 recent characters from the selected channel when the user requests output.")

class AgentHistoryArgs(AgentArgs):
    """Select one bounded execution or Sub history page, or an exact detail."""
    kind: Literal["executions", "subs"] = "executions"
    after: str = Field(default="", description="Cursor from the preceding history page.")
    limit: int = Field(default=20, ge=1, le=100)
    client_id: str = Field(default="", description="Execution ID; required when selecting one sub.")
    sub_id: str = Field(default="", description="Optional exact sub ID for detailed archived results.")

class MessageArgs(AgentArgs):
    """Provide guidance without changing task execution authority."""
    message: str = Field(min_length=1, max_length=32000, description="Supplemental instruction for a Single or Super.")

class ContinueArgs(AgentArgs):
    """Continue a live Super in its current process or continue a Single."""
    message: str = Field(default="", max_length=32000,
        description="User reply or new guidance to apply while continuing the task.")

class ResumeArgs(ContinueArgs, SuperResumeOptions):
    """Restart a stopped Super with sparse execution options."""

class ArtifactArgs(AgentArgs):
    """Read a bounded artifact version from an accepted execution."""
    client_id: str = Field(min_length=1, description="Accepted execution client_id.")
    path: str = Field(min_length=1, description="Exact accepted artifact path from AgentStatus.")
    max_bytes: int = Field(default=65536, ge=1, le=1048576, description="Maximum returned UTF-8 content bytes.")

class GlobalTool(UCTool):
    """Adapt strict model arguments to the authorized Global service actions."""
    budget_category: str = Field(default="control", exclude=True)
    service: Any = Field(exclude=True)
    action: str = Field(exclude=True)

    def _run(self, **kwargs):
        """Return direct action results and bounded, actionable errors."""
        try:
            if self.action == "list_workflows": return self.service.list_workflows()
            if self.action == "list_launch_profiles": return self.service.list_launch_profiles()
            if self.action == "start_workflow": kwargs = {"request": OrchestrationRequest.model_validate(kwargs)}
            if self.action == "resume_workflow":
                # LangChain fills omitted options after the schema validates explicit inputs.
                kwargs = {name: value for name, value in kwargs.items() if value is not None}
            if self.service.execute is None:
                raise RuntimeError("Global session is not ready")
            return self.service.execute(self.action, **kwargs)
        except (ValueError, KeyError, RuntimeError) as error:
            return {"accepted": False, "error": str(error)[:2000],
                    "next_action": "Inspect ListDUTs, ListWorkflows or AgentStatus and correct the request."}

    def display_result(self, content):
        """Render shared task facts using the concise Global presentation."""
        from ucagent.core.orchestration.display import session_summary
        return session_summary(content)

def global_tools(service):
    """Build the Global capability set without exposing arbitrary launch controls."""
    specs = [
        ("ListDUTs", "Find DUT sources and prepared workspaces. Use exact source_workspace when names are ambiguous.", DUTArgs, "list_duts"),
        ("ListWorkflows", "List available workflow purposes, inputs and outputs.", EmptyArgs, "list_workflows"),
        ("ListLaunchProfiles", "List trusted workflow execution profiles.", EmptyArgs, "list_launch_profiles"),
        ("StartWorkflowTask", "Start a workflow in single or multi mode. A user-specified task_name selects or creates that named task. Reuse and continue a compatible unfinished task, reuse accepted results, or prepare a new task when needed. For a known Super, use ContinueWorkflowTask while live or ResumeWorkflowTask after exit. Status and completion arrive automatically; do not poll.", OrchestrationRequest, "start_workflow"),
        ("ListAgents", "Inspect Single and Super tasks. Match user names to the returned IDs and ask if ambiguous. Follow cursor when has_more is true; use AgentStatus for details.", AgentListArgs, "list_agents"),
        ("AgentStatus", "Inspect one Agent's current stage, errors, requested output and accepted artifacts.", AgentStatusArgs, "agent_status"),
        ("AgentHistory", "Read execution or Sub history in pages; select client_id and sub_id for an exact archived result.", AgentHistoryArgs, "agent_history"),
        ("ContinueWorkflowTask", "Continue a live Super or continue a Single. For an exited Super use ResumeWorkflowTask. Supply any user reply in message. Only a new user instruction authorizes continuation after cancellation. Follow-up status arrives automatically. Budget grants and reviews use operator controls.", ContinueArgs, "continue_workflow"),
        ("ResumeWorkflowTask", "Restart an exited Super in its workspace. Omit unchanged settings. Use reload_config or config only on explicit request. Completed work requires a user-selected force_stage_index (zero-based). Unfinished work can resume or rewind. Never stop a live task to restart it.", ResumeArgs, "resume_workflow"),
        ("PauseWorkflowTask", "Stop or pause current work while keeping the Single or Super process available. Use for stop, pause, or stop for now; the user need not explicitly ask to keep the process. Pausing interrupts active Subs. Use ContinueWorkflowTask while the paused process is live. If pause is unavailable, report that state; never substitute CancelWorkflowTask or restart the task to pause it. Notifications do not authorize pausing.", AgentArgs, "pause_workflow"),
        ("MessageWorkflowTask", "Queue guidance for the next planning boundary; this does not resume a paused task.", MessageArgs, "message_workflow"),
        ("CancelWorkflowTask", "End the current execution and shut down the Single or the Super and its Subs only when the user explicitly requests end, cancel, terminate, or process shutdown. A plain stop or pause request uses PauseWorkflowTask. Interpret each task separately in a mixed request. Files and history remain; ResumeWorkflowTask can restart an exited Super later. Shutdown is asynchronous; report the returned state. Notifications do not authorize ending execution.", AgentArgs, "cancel_workflow"),
        ("ReadAgentArtifact", "Read an accepted output, rechecking its digest.", ArtifactArgs, "read_agent_artifact"),
    ]
    return [GlobalTool(name=n, description=d, args_schema=s, action=a, service=service) for n,d,s,a in specs]
