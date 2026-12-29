"""Core policy facade; the application injects the session runtime."""
import json


class GlobalAgentService:
    """Expose workflow policy while the injected runtime owns transport."""
    def __init__(self, settings, catalog):
        """Expose only the catalog and the two capabilities supplied by the launcher."""
        self.settings = settings
        self.catalog = catalog
        self.execute = None
        self.context_tasks = None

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
        return {name: value.describe() for name, value in self.settings.launch.profiles.items()}

    def planning_context(self):
        """Present existing task facts before selecting or launching work."""
        return ("Use ListAgents to identify Single and Super tasks by name and ID. Ask when a name is ambiguous. "
                "Only control tasks marked orchestrated. Other tasks are visible for observation. "
                "Use task_name only when the user names a new task. "
                "Respond to the current user request. Inspect existing Master tasks and reuse compatible work before creating a new task. "
                "Use PauseWorkflowTask for stop or pause; use CancelWorkflowTask only for an explicit end, cancel, terminate or process shutdown. Apply each verb to its own task. If pause is unavailable, report the state without ending or restarting the task. "
                "Use ContinueWorkflowTask for live Supers and Single tasks. Use ResumeWorkflowTask for an exited Super. Their status and accepted results arrive automatically; distinguish pending continuation from running work. Do not poll or declare completion early.\n"
                + json.dumps({"catalog": self.list_workflows(), "tasks": self.context_tasks() if self.context_tasks else {}}, ensure_ascii=False))
