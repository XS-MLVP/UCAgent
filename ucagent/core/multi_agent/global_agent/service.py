"""Core policy facade; the application injects the session runtime."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
from ucagent.core.multi_agent.global_agent.catalog import GlobalWorkflowCatalog

CURRENT_REQUEST = ContextVar("global_request", default=None)

class GlobalAgentService:
    """Expose workflow policy while the injected runtime owns transport."""
    def __init__(self, agent, settings, *, catalog=None):
        """Retain the resolved catalog and policy without launching a process."""
        self.agent = agent
        self.settings = settings
        self.catalog = catalog or GlobalWorkflowCatalog(agent.cfg, plugins=getattr(agent, "plugins", ()))
        self.runtime = None
        self.delivery = None

    def attach_runtime(self, runtime):
        """Attach the shared management client after application assembly."""
        self.runtime = runtime

    def list_workflows(self):
        """Describe authorized workflows, declared inputs and preparation options."""
        from ucagent.core.workspace.preparation import PreparationOptions
        workflows = []
        for entry in self.catalog.entries.values():
            schema = getattr(entry.workflow, "preparation_schema", None) or PreparationOptions
            workflows.append({"workflow": entry.ref, **{key: value for key, value in entry.describe().items() if key != "workflow_ref"}, "preparation": schema.model_json_schema()})
        return {"workflows": workflows,
                "unavailable_plugins": getattr(self.catalog, "errors", []),
                "launch_profiles": self.list_launch_profiles()}

    def list_launch_profiles(self):
        """Return profile names and safe operator-defined execution limits."""
        return {name: value.describe() for name, value in self.settings.launch_profiles.items()}

    @contextmanager
    def delivering(self, item):
        """Bind serialized local and MCP calls to the live inbox turn, never a server thread's context."""
        if self.delivery is not None:
            raise RuntimeError("A Global conversation turn is already active")
        self.delivery = {key: item[key] for key in ("id", "request_id", "event_id")}
        try:
            yield
        finally:
            self.delivery = None

    def dispatch(self, action, **arguments):
        """Bind task mutations to their originating persistent request budget."""
        if self.runtime is None:
            raise RuntimeError("Agent session runtime is not ready")
        if action in {"start_super", "continue_super", "pause_super", "cancel_super", "message_super"}:
            delivery = self.delivery
            if delivery is None:
                return {"accepted": False, "error_code": "NO_ACTIVE_USER_TURN",
                        "error": "No user instruction is being processed.",
                        "next_action": "Submit a new user instruction before starting, continuing, pausing or ending a task."}
            if delivery["event_id"] is not None and action != "start_super":
                return {"accepted": False, "error_code": "USER_INSTRUCTION_REQUIRED",
                        "error": "A task notification does not authorize task control.",
                        "next_action": "Report the task state and wait for an explicit user instruction."}
            arguments.update(request_id=delivery["request_id"], control_id=delivery["id"])
            if action == "start_super":
                arguments["allow_continue"] = delivery["event_id"] is None
        return getattr(self.runtime, action)(**arguments)

    def planning_context(self):
        """Present existing task facts before selecting or launching work."""
        return ("Use ListAgents to identify Single and Super tasks by name and ID. Ask when a name is ambiguous. "
                "Only control a Single on explicit request. It stays independent and cannot be converted to a Super. "
                "Use task_name only when the user names a new Super. "
                "Respond to the current user request. Inspect existing Master tasks and reuse compatible work before creating a new task. "
                "Use PauseSuper for stop or pause; use CancelSuper only for an explicit end, cancel, terminate or process shutdown. Apply each verb to its own task. If pause is unavailable, report the state without ending or restarting the task. "
                "Use ContinueSuper for requests to continue, restart, recover or retry an existing task. Their status and accepted results arrive automatically; distinguish pending continuation from running work. Do not poll or declare completion early.\n"
                + json.dumps({"catalog": self.list_workflows(), "tasks": self.runtime.context_tasks(self.delivery["request_id"] if self.delivery else None) if self.runtime else {}}, ensure_ascii=False))
