"""Core policy facade; the application injects the session runtime."""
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

    def dispatch(self, action, **arguments):
        """Bind task mutations to their originating persistent request budget."""
        if self.runtime is None:
            raise RuntimeError("Agent session runtime is not ready")
        if action in {"start_super", "continue_super"}:
            arguments["request_id"] = CURRENT_REQUEST.get() or "operator"
        return getattr(self.runtime, action)(**arguments)

    def planning_context(self):
        """Present existing task facts before selecting or launching work."""
        return ("Respond to the current user request. Inspect existing Master tasks and reuse compatible work before creating a new task. "
                "Use ContinueSuper for requests to continue, restart, recover or retry an existing task. Their status and accepted results arrive automatically; distinguish pending continuation from running work. Do not poll or declare completion early.\n"
                + json.dumps({"catalog": self.list_workflows(), "tasks": self.runtime.context_tasks(CURRENT_REQUEST.get()) if self.runtime else {}}, ensure_ascii=False))
