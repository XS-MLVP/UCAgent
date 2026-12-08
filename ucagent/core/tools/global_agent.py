"""Direct tools for persistent Global sessions."""
from typing import Any
from pydantic import Field
from ucagent.core.tools.uctool import UCTool, EmptyArgs
from ucagent.core.multi_agent.global_agent.session_contracts import SuperRequest, StrictContract

class DUTArgs(StrictContract):
    """Filter candidate DUT names without selecting a workflow."""
    query: str | None = Field(default=None, max_length=200, description="Optional DUT name filter, for example Adder.")

class AgentArgs(StrictContract):
    """Address a business task by its stable Master identifier."""
    task_id: str = Field(min_length=1, description="Stable task ID returned by StartSuper or ListAgents.")

class MessageArgs(AgentArgs):
    """Provide guidance without changing task execution authority."""
    message: str = Field(min_length=1, max_length=32000, description="Supplemental instruction for this Super.")

class ContinueArgs(AgentArgs):
    """Continue the original task; process recovery is selected by the runtime."""
    message: str = Field(default="", max_length=32000,
        description="User reply or new guidance to apply while continuing the task.")

class ArtifactArgs(AgentArgs):
    """Read a bounded artifact version from an accepted execution."""
    client_id: str = Field(min_length=1, description="Accepted execution client_id.")
    path: str = Field(min_length=1, description="Exact accepted artifact path from AgentStatus.")
    max_bytes: int = Field(default=65536, ge=1, le=1048576, description="Maximum returned UTF-8 content bytes.")

class GlobalTool(UCTool):
    """Adapt strict model arguments to the authorized Global service actions."""
    service: Any = Field(exclude=True)
    action: str = Field(exclude=True)

    def _run(self, **kwargs):
        """Return direct action results and bounded, actionable errors."""
        try:
            if self.action == "list_workflows": return self.service.list_workflows()
            if self.action == "list_launch_profiles": return self.service.list_launch_profiles()
            if self.action == "start_super": kwargs = {"request": SuperRequest.model_validate(kwargs)}
            return self.service.dispatch(self.action, **kwargs)
        except (ValueError, KeyError, RuntimeError) as error:
            return {"accepted": False, "error": str(error)[:2000],
                    "next_action": "Inspect ListDUTs, ListWorkflows or AgentStatus and correct the request."}

    def display_result(self, content):
        """Render shared task facts using the concise Global presentation."""
        from ucagent.core.multi_agent.global_agent.display import session_summary
        return session_summary(content)

def global_tools(agent):
    """Build the Global capability set without exposing arbitrary launch controls."""
    service = agent.global_service
    specs = [
        ("ListDUTs", "Find DUT sources and prepared workspaces. Use exact source_workspace when names are ambiguous.", DUTArgs, "list_duts"),
        ("ListWorkflows", "List available workflow purposes, inputs and outputs.", EmptyArgs, "list_workflows"),
        ("ListLaunchProfiles", "List trusted Super execution profiles.", EmptyArgs, "list_launch_profiles"),
        ("StartSuper", "Start the requested work. Reuse and continue a compatible unfinished task, reuse accepted results, or prepare a new task when needed. For a known task, use ContinueSuper. Status and completion arrive automatically; do not poll.", SuperRequest, "start_super"),
        ("ListAgents", "Inspect the current Agent tree when the user asks for progress.", EmptyArgs, "list_agents"),
        ("AgentStatus", "Inspect one Agent's stage, errors, execution history and accepted artifacts.", AgentArgs, "agent_status"),
        ("ContinueSuper", "Continue or restart the original task with saved progress. Running tasks keep running; exited processes are relaunched automatically. Supply any user reply in message. Follow-up status arrives automatically. Budget grants and reviews use operator controls.", ContinueArgs, "continue_super"),
        ("MessageSuper", "Queue guidance for the next planning boundary; this does not resume a paused task.", MessageArgs, "message_super"),
        ("CancelSuper", "Stop one task and its Subs, preserving files and history. ContinueSuper can continue it later; stopping is asynchronous.", AgentArgs, "cancel_super"),
        ("ReadAgentArtifact", "Read an accepted output, rechecking its digest.", ArtifactArgs, "read_agent_artifact"),
    ]
    return [GlobalTool(name=n, description=d, args_schema=s, action=a, service=service) for n,d,s,a in specs]
