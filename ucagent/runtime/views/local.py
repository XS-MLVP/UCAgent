"""Read one local runtime or an explicitly selected saved workspace."""
import os

from ucagent.runtime import agent_view
from ucagent.runtime.control.controller import ControlError, recent_files
from ucagent.runtime.views.contracts import EventPage, PanelSnapshot
from ucagent.runtime.workspace.access import WorkspaceTarget, load_info


class LocalViews:
    """Share the owner's controller, operations and output without opening a session."""

    def __init__(self, controller, operations, events, *, host=None):
        """Bind only resources already owned by the host or standalone CMD server."""
        self.controller = controller
        self.operations = operations
        self.buffer = events
        self.host = host
        self.saved = controller.workspace_queries

    def panel(self) -> PanelSnapshot:
        """Read a lightweight local mission, statistics and tool counters."""
        return agent_view.panel_snapshot(self.controller)

    def activity(self, target: WorkspaceTarget | None = None, *, sessions=()):
        """Read active metadata, limiting saved views to their own command sessions."""
        operations = self.operations.list(active=True, details=False)
        if target and target.is_sub:
            return {"instance": "historical", "execution": "idle",
                    "operations": [item for item in operations if item["session_id"] in sessions]}
        state = self.host.snapshot() if self.host else {"instance": "ready", "execution": "idle"}
        return {**state, "operations": operations}

    def operation(self, target: WorkspaceTarget, operation_id, *, sessions=()):
        """Apply the activity scope to an explicit operation result as well."""
        row = self.controller.operation_status(operation_id)
        if target.is_sub and row["session_id"] not in sessions:
            raise ControlError("unknown_operation", "Operation does not belong to this workspace.")
        return row

    def snapshot(self, target: WorkspaceTarget, *, details=True, sessions=()):
        """Include live stages, children and files only for a running host."""
        if target.is_sub or self.host is None:
            return self.activity(target, sessions=sessions)
        state = agent_view.runtime_agent_snapshot(self.host, include_outcomes=details)
        return {**state, "operations": self.operations.list(active=True, details=False)}

    def sub_snapshot(self, sub_id):
        """Read only the requested live Sub, which requires a host."""
        if self.host is None:
            raise KeyError(sub_id)
        return agent_view.runtime_sub_snapshot(self.host, sub_id)

    def statistics(self, target: WorkspaceTarget):
        """Keep saved statistics structured until the transport formats them."""
        if target.is_sub:
            return self.saved.statistics(target.root, load_info(target.root))
        return self.controller.status()

    def mission(self, target: WorkspaceTarget, *, include_outcomes=True):
        """Read stage rows and optionally their historical outcomes."""
        if target.is_sub:
            return self.saved.mission_info(target.root, load_info(target.root), include_outcomes=include_outcomes)
        mission = self.controller.mission_info(include_outcomes=include_outcomes)
        return {**mission, "client_id": self.buffer.identity.get("client_id")}

    def stages(self, target: WorkspaceTarget):
        """List workflow stages, independent of managed Master tasks."""
        if target.is_sub:
            return self.saved.task_list(target.root, load_info(target.root))
        return self.controller.task_status()

    def stage_detail(self, target: WorkspaceTarget, index):
        """Read one selected stage without synchronizing history."""
        if target.is_sub:
            return self.saved.stage_detail(target.root, load_info(target.root), index)
        return self.controller.task_detail(index)

    def stage_file(self, target: WorkspaceTarget, index, path, *, current):
        """Read a recorded file or compare its current contents without committing."""
        if target.is_sub:
            return self.saved.stage_file(target.root, load_info(target.root), index, path, current=current)
        read = self.controller.stage_cfile_content if current else self.controller.stage_file_content
        return read(path, index)

    def tools(self, target: WorkspaceTarget, *, include_schema=True):
        """Saved workspaces have no running tools."""
        return [] if target.is_sub else self.controller.tool_list(include_schema=include_schema)

    def changed_files(self, count, *, target: WorkspaceTarget | None = None):
        """Scan the live output or selected saved root, preserving relative paths."""
        if target and target.is_sub:
            return recent_files(target.root, count)
        return self.controller.changed_files(count)

    def output_directory(self, target: WorkspaceTarget):
        """Identify the base of paths in changed-file rows."""
        return "" if target.is_sub else os.path.relpath(self.controller.agent.output_dir, target.root)

    def events(self, target: WorkspaceTarget, view, **selection) -> EventPage:
        """Read a non-consuming cursor without crossing the workspace boundary."""
        if target.is_sub:
            return {"available": False, "data": [],
                    "message": "No saved execution transcript is available for this workspace."}
        return {"available": True, **self.buffer.read(view, **selection)}
