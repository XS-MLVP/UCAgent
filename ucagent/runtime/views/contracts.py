"""Detached query results shared by runtime consumers and transport adapters."""
from dataclasses import dataclass
from typing import NotRequired, TypedDict


class PanelSnapshot(TypedDict):
    """Facts collected once per refresh without a filesystem scan."""

    mission: dict
    statistics: dict
    backend: str
    use_skills: bool
    tools: list[dict]


class TaskSummary(TypedDict):
    """Bounded task-tree facts, independent of any expanded child page."""

    task_id: str
    client_id: str
    agent_mode: NotRequired[str]
    submission_source: NotRequired[str]
    orchestrated: NotRequired[bool]
    display_name: NotRequired[str]
    status: str
    process_status: str
    error: NotRequired[str]
    failure: NotRequired[dict]
    evidence_error: NotRequired[str]
    progress: NotRequired[dict]
    stage_count: int
    stage_index: NotRequired[int]
    stop_reason: NotRequired[str]
    pause_operation_id: NotRequired[str]
    management_root: NotRequired[str]
    queue_position: NotRequired[int]
    agent_model_enabled: NotRequired[bool]
    deleting: NotRequired[bool]
    actions: NotRequired[dict]
    awaiting_finalization: NotRequired[bool]
    child_count: int
    recovery: dict


class TaskSnapshot(TypedDict):
    """One identified actor, with presentation data only when observed."""

    task_id: str
    client_id: str
    agent_mode: NotRequired[str]
    submission_source: NotRequired[str]
    display_name: NotRequired[str]
    stream_id: str
    connected: bool
    readonly: bool
    live_events: bool
    status: str
    process_status: NotRequired[str]
    execution: NotRequired[str]
    task_outcome: NotRequired[str]
    evidence_status: NotRequired[str]
    history_complete: NotRequired[bool]
    final: NotRequired[bool]
    partial: NotRequired[bool]
    historical: NotRequired[bool]
    revision: NotRequired[int]
    control_revision: NotRequired[int]
    tools: NotRequired[list[dict]]
    changed_files: NotRequired[list[dict]]
    sub_id: NotRequired[str]
    sub_attempt: NotRequired[int]
    mission: NotRequired[dict]
    statistics: NotRequired[dict]
    children: NotRequired[list[dict]]
    connection_error: NotRequired[str]


class TaskChanges(TypedDict):
    """Differences for one scoped page, retaining the unfiltered source cursor."""

    updated: list[TaskSummary]
    removed: list[str]
    reload_page: bool
    cursor: int
    has_more: bool


@dataclass(frozen=True)
class Stream:
    """One execution or Sub attempt, independent of the selected output channel."""

    task_id: str
    client_id: str
    sub_id: str = ""
    sub_attempt: int | None = None

    @property
    def id(self):
        """Key page state by the complete actor identity."""
        parent = f"{self.task_id}/{self.client_id}"
        return f"{parent}/{self.sub_id}/{self.sub_attempt}" if self.sub_id else parent


class EventPage(TypedDict):
    """Only a live source supplies a generation and incremental position."""

    data: list[dict]
    client_id: NotRequired[str]
    available: NotRequired[bool]
    message: NotRequired[str]
    generation: NotRequired[str]
    cursor: NotRequired[int]
    gap: NotRequired[bool]
    reset: NotRequired[bool]
    has_more: NotRequired[bool]
