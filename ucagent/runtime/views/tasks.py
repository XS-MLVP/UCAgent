"""Project one Master's live actors and saved execution history without UI state."""
from copy import deepcopy
from dataclasses import dataclass
import shlex
import time

from ucagent.interfaces.server.api_client import RequestError
from ucagent.runtime.agent_view import freeze_display, label_sub_agents, project_task_status, sub_presentation, super_display_name
from ucagent.runtime.task_contracts import TaskClient, TaskUnavailable
from ucagent.runtime.views.contracts import EventPage, Stream, TaskSnapshot
from ucagent.util.redaction import redact_config


_SUB_TERMINAL_STATES = frozenset({"verified", "failed", "cancelled", "completed", "needs_attention"})
_SUB_PRESENTATION_FIELDS = ("mission", "statistics", "backend", "tools", "changed_files", "use_skills")
_SUB_SUMMARY_FIELDS = ("state", "status", "sub_attempt", "stage_index", "execution_started_at",
                       "sub_sequence", "final", "partial", "warnings", "display_name")


def _merge_sub_history(live, history, *, parent_ended):
    """Reconcile lifecycle summaries without discarding same-sub display details."""
    rows = {(child.get("client_id"), child["sub_id"]): child for child in live}
    for saved in history:
        key = (saved.get("client_id"), saved["sub_id"])
        current = rows.get(key)
        if current is None:
            rows[key] = {**saved, "historical": True, "readonly": True, "connected": False}
            continue

        live_attempt = int(current.get("sub_attempt") or 1)
        saved_attempt = int(saved.get("sub_attempt") or 1)
        live_state = current.get("state", current.get("status"))
        saved_state = saved.get("state", saved.get("status"))
        live_terminal = live_state in _SUB_TERMINAL_STATES
        saved_terminal = saved_state in _SUB_TERMINAL_STATES
        prefer_saved = (saved_attempt > live_attempt
                        or (saved_attempt == live_attempt and saved_terminal and not live_terminal)
                        or (saved_attempt == live_attempt and saved_terminal and live_terminal and parent_ended))
        if not prefer_saved:
            continue

        if saved_attempt > live_attempt:
            # Every display and result field belongs to the old attempt.
            rows[key] = {**saved, "historical": True, "readonly": True, "connected": False}
            continue
        merged = dict(current)
        for field in _SUB_SUMMARY_FIELDS:
            if field in saved and saved[field] is not None:
                merged[field] = saved[field]
        rows[key] = merged
    return list(rows.values())


@dataclass(frozen=True)
class HistoryPage:
    """Page-local cache input keyed by execution, pagination and delivery status."""

    key: tuple
    data: dict
    loaded_at: float


def disconnected(previous, error):
    """Retain only an observed snapshot on temporary transport failure."""
    if previous is None:
        raise error
    row = deepcopy(previous)
    row.update(connected=False, readonly=True, connection_error=str(error))
    freeze_display(row)
    return row


def project_super(row, previous=None) -> TaskSnapshot:
    """Copy display facts for the same execution and freeze unavailable clocks."""
    fields = ("task_id", "client_id", "workspace_id", "workspace_dir", "source_workspace", "dut_name", "task_name", "workflow",
              "display_name", "agent_role", "agent_mode", "submission_source",
              "process_status", "execution", "instance", "task_outcome",
              "status", "evidence_status", "evidence_revision", "artifacts", "stages", "stage_count",
              "stage_index", "stage_issues", "control_revision", "revision", "captured_at", "final",
              "partial", "history_complete", "recovery", "summary", "warnings", "error", "errors",
              "connection_error", "commands", "operations", "instructions", "child_count",
              "preparation_progress", "continuation", "action", "next_action", "subs_error",
              "subs_has_more", "subs_has_previous", *_SUB_PRESENTATION_FIELDS)
    result = redact_config({key: row[key] for key in fields if key in row})
    result.update(super_display_name(row))
    if "children" in row:
        result["children"] = [sub_presentation(child) for child in row["children"]]
    identity = Stream(row["task_id"], row["client_id"])
    if previous and previous["stream_id"] == identity.id:
        for key in _SUB_PRESENTATION_FIELDS:
            if key not in result and key in previous:
                result[key] = deepcopy(previous[key])
    connected = (row.get("process_status") not in {"stopped", "failed"}
                 and row.get("cmd_api", {}).get("status") == "running" and not row.get("connection_error"))
    # A stopped process can still expose its final buffered events through CMD.
    result.update(connected=connected, readonly=not connected or row.get("orchestrated") is False, stream_id=identity.id,
                  live_events=row.get("cmd_api", {}).get("status") == "running")
    if not connected:
        freeze_display(result)
    return result


class TaskViews:
    """Use either the Global session's scope or the independently attached Master."""

    def __init__(self, client: TaskClient, *, session=None):
        """Bind access to one Master, with no shared selection or cursor."""
        self.client = client
        self.session = session

    def initial_snapshot(self, task_id, seed=None) -> TaskSnapshot:
        """Use a selected tree row or the saved execution without polling CMD."""
        if seed is not None:
            if seed["task_id"] != task_id:
                raise ValueError("Selected row belongs to another task")
            if self.session:
                self.session.require_visible(seed)
            return project_super(seed)
        row = (self.session.agent_status(task_id, live=False) if self.session
               else project_task_status(self.client.task(task_id)))
        return project_super(row)

    def archived_super(self, task_id, client_id):
        return self.archived_execution(task_id, client_id, role="super")

    def archived_execution(self, task_id, client_id, *, role=None):
        """Return the selected Sub's original parent without borrowing live controls."""
        if self.session:
            self.session.require_visible(self.client.task(task_id))
        task = self.client.history(task_id, client_id=client_id)["task"]
        if ((task["task_id"], task["client_id"]) != (task_id, client_id)
                or task["agent_role"] not in {"single", "super"} or (role and task["agent_role"] != role)):
            raise ValueError("Saved task belongs to a different execution")
        if self.session:
            self.session.require_visible(task)
        row = project_super(project_task_status({**task, "cmd_api": {}}))
        row.update(readonly=True, historical=True, connected=False, live_events=False)
        return row

    def super_snapshot(self, task_id, *, previous=None, after="", before="", cache=None):
        """Return a detached detail and the caller's next bounded history cache."""
        try:
            row = self.session.agent_status(task_id) if self.session else self.client.status(task_id)
        except TaskUnavailable as error:
            if previous and previous["task_id"] != task_id:
                raise
            return disconnected(previous, error), cache
        if row.get("agent_role") == "single":
            return project_super(row, previous), None
        key = (task_id, row["client_id"], after, before, row.get("process_status"),
               row.get("revision") if row.get("final") else None, bool(row.get("final")),
               bool(row.get("history_complete")))
        if cache and cache.key != key:
            cache = None
        complete = row.get("history_complete") and row.get("final") and row.get("process_status") in {"stopped", "failed"}
        if cache is None or (not complete and time.monotonic() - cache.loaded_at >= 5):
            try:
                history = self.client.history(task_id, kind="subs", after=after, before=before, limit=50)
                cache = HistoryPage(key, history, time.monotonic())
            except TaskUnavailable as error:
                row = {**row, "subs_error": str(error)}
        if cache is None:
            return project_super(row, previous), None
        history = cache.data
        live = row.get("children", [])
        if history["has_more"] or history.get("has_previous"):
            page_keys = {(child["client_id"], child["sub_id"]) for child in history["subs"]}
            live = [child for child in live if (child["client_id"], child["sub_id"]) in page_keys]
        merged = _merge_sub_history(live, history["subs"], parent_ended=row.get("process_status") in {"stopped", "failed"})
        result = project_super({**row, "children": merged, "subs_has_more": history["has_more"],
                                "subs_has_previous": history.get("has_previous", False)}, previous)
        label_sub_agents(result["children"])
        return result, cache

    def sub_snapshot(self, parent, sub_id, client_id, *, live, previous=None, attempt=None) -> TaskSnapshot:
        """Select one execution and attempt without borrowing Super or sibling telemetry."""
        task_id = parent["task_id"]
        if self.session:
            self.session.require_visible(parent)
        if attempt is not None and not live:
            if parent.get("live_events") and client_id == parent["client_id"]:
                def matching_child(row):
                    return next((item for item in row.get("children", [])
                                 if item.get("client_id") == client_id and item.get("sub_id") == sub_id
                                 and item.get("sub_attempt") == attempt and not item.get("historical")), None)

                current = matching_child(parent)
                # Master heartbeats may omit live Sub details until their first archive.
                if not current:
                    try:
                        row = self.client.sub_status(task_id, sub_id, client_id)
                        if self.session:
                            self.session.require_visible(row)
                        current = matching_child(row)
                    except (TaskUnavailable, RequestError):
                        current = None
                if current:
                    return self.project_child(parent, current, client_id, sub_id)
            child = self.client.history(task_id, kind="subs", client_id=client_id, sub_id=sub_id,
                                        sub_attempt=attempt)["sub"]
            if child.get("sub_attempt") != attempt:
                raise ValueError("Requested Sub attempt is unavailable")
            frozen = self.project_child(parent, {**child, "historical": True}, client_id, sub_id)
            frozen["live_events"] = False
            return frozen
        # A final attempt can still be retried until its owning execution ends.
        if (previous and previous.get("historical") and previous.get("final") and not previous.get("partial")
                and (client_id != parent["client_id"] or previous.get("history_complete"))
                and (previous["task_id"], previous["client_id"], previous["sub_id"]) == (task_id, client_id, sub_id)):
            return deepcopy(previous)
        try:
            if live:
                row = self.client.sub_status(task_id, sub_id, client_id)
                if self.session:
                    self.session.require_visible(row)
                # A live read must never widen the selected parent's permissions.
                refreshed = project_super(row)
                refreshed["readonly"] |= parent["readonly"]
                parent = refreshed
            child = next((item for item in parent.get("children", [])
                          if item["sub_id"] == sub_id and item["client_id"] == client_id), None)
            if child is None or (not live and child.get("historical") and "mission" not in child):
                if self.session:
                    self.session.require_visible(self.client.task(task_id))
                child = self.client.history(task_id, kind="subs", client_id=client_id, sub_id=sub_id)["sub"]
        except TaskUnavailable as error:
            if previous and (previous["task_id"], previous["client_id"], previous["sub_id"]) != (task_id, client_id, sub_id):
                raise
            return disconnected(previous, error)
        if attempt is not None and child.get("sub_attempt") != attempt:
            raise ValueError("Sub attempt changed. Reopen the selected attempt from history.")
        return self.project_child(parent, child, client_id, sub_id, previous)

    @staticmethod
    def project_child(parent, child, client_id, sub_id, previous=None):
        """Project exactly the requested Sub without borrowing its parent's presentation."""
        task_id = parent["task_id"]
        if (child["client_id"], child["sub_id"]) != (client_id, sub_id):
            raise ValueError("Sub record belongs to another execution")
        stream = Stream(task_id, client_id, sub_id, child.get("sub_attempt", 1))
        historical = child.get("historical", False) or client_id != parent["client_id"]
        result = sub_presentation(child)
        for key in ("source_workspace", "workspace_dir"):
            if key in parent:
                result[key] = parent[key]
        if previous and previous["stream_id"] == stream.id:
            for key in _SUB_PRESENTATION_FIELDS:
                if key not in result and key in previous:
                    result[key] = deepcopy(previous[key])
        result.update(agent_role="sub", task_id=task_id, sub_attempt=stream.sub_attempt,
                      children=[], workflow=parent.get("workflow", ""), historical=historical,
                      readonly=historical or parent["readonly"], connected=not historical and parent["connected"],
                      live_events=parent["live_events"] and client_id == parent["client_id"],
                      parent_recovery={} if historical else parent.get("recovery", {}), stream_id=stream.id)
        if not historical and parent.get("connection_error"):
            result["connection_error"] = parent["connection_error"]
        if (historical and client_id == parent["client_id"] and parent.get("history_complete")
                and parent.get("process_status") in {"stopped", "failed"} and not result.get("partial")):
            result["history_complete"] = True
        if not result["connected"]:
            freeze_display(result)
        return result

    def events(self, stream: Stream, snapshot, *, view, after, generation) -> EventPage:
        """Reject even empty pages from a replacement execution before applying its cursor."""
        if self.session:
            self.session.require_visible(snapshot, sub_id=stream.sub_id)
        if snapshot["stream_id"] != stream.id:
            raise ValueError("Event selection does not match the selected execution")
        if snapshot.get("connection_error"):
            raise TaskUnavailable(snapshot["connection_error"])
        selection = dict(client_id=stream.client_id, sub_id=stream.sub_id, sub_attempt=stream.sub_attempt,
                         view=view, after=after, generation=generation)
        if snapshot["live_events"]:
            page = self.client.events_page(stream.task_id, live=True, **selection)
            if (page["client_id"] == stream.client_id and
                    all(item.get("client_id", stream.client_id) == stream.client_id
                        and item.get("task_id", stream.task_id) == stream.task_id
                        and (item.get("sub_id") or "") == stream.sub_id
                        and (not stream.sub_id or item.get("sub_attempt", 1) == stream.sub_attempt)
                        for item in page["data"])):
                return page
        return self.client.events_page(stream.task_id, live=False, **selection)

    def _verify_target(self, row):
        """Reauthorize a rendered selection before dispatching an operator action."""
        current = self.initial_snapshot(row["task_id"])
        if self.session and current["readonly"] and current["connected"]:
            raise ValueError("This task is visible only. Open its own operator controls.")
        if current["client_id"] != row["client_id"] or current["readonly"]:
            raise ValueError("Execution changed or ended. Reopen the task.")

    def send(self, row, text, *, command, session_id, foreground=True):
        """Route actor input to the pinned parent command owner."""
        self._verify_target(row)
        params = {"expected_client_id": row["client_id"]}
        if row.get("sub_id"):
            params.update(guide_sub=row["sub_id"], attempt=row["sub_attempt"])
            text = f"Regarding Sub {row['sub_id']}: {text}"
        line = text if command else ("chat " if row.get("agent_role") == "single" else "workflow_message ") + shlex.quote(text)
        return self.client.cmd(row["task_id"], "cmd", params=params, method="POST", body={"cmd": line, "session_id": session_id, "foreground": foreground})

    def recover(self, row, request):
        """Use the same interruption fence as the browser."""
        from uuid import uuid4
        self._verify_target(row)
        body = {**request, "client_id": row["client_id"], "expected_revision": row["control_revision"],
                "session_id": uuid4().hex}
        return self.client.cmd(row["task_id"], "runtime/recover", method="POST", body=body)

    def cancel_foreground(self, row, session_id):
        """Keep Ctrl+C local to this interactive page and its pinned execution."""
        self._verify_target(row)
        return self.client.cmd(row["task_id"], "operations/foreground/cancel-session", method="POST",
                               params={"expected_client_id": row["client_id"], "session_id": session_id})

    def pause(self, row):
        """Fence a local pause to the observed child process."""
        self._verify_target(row)
        return self.client.pause_task(row["task_id"], expected_client_id=row["client_id"])
