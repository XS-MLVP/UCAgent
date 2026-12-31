"""Bounded Master queries over a single management store and its queue."""
from copy import deepcopy
from pathlib import Path
import re

from ucagent.core.task.contracts import ID_PATTERN
from ucagent.runtime.agent_view import DISPLAY_FIELDS, freeze_display, label_sub_agents, project_sub_status, task_summary
from ucagent.runtime.task_contracts import TaskNotFound, task_controls
from ucagent.util.log_files import read_text_log, sub_log_path
from ucagent.util.redaction import redact_config


class ManagementViews:
    """Read published records without owning publication, authentication or processes."""

    def __init__(self, store, queue):
        """Bind the current database and queue, including after a Master restart."""
        self.store = store
        self.queue = queue

    def agents(self, *, page, page_size, sort_by, sort_desc, include_offline, include_self, cutoff, q):
        """Select registered instances by indexed heartbeat facts, independent of process status."""
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        valid_sort = {"id", "host", "status", "last_seen", "first_seen", "current_stage_index"}
        if sort_by not in valid_sort:
            sort_by = "last_seen"
        waiting_task_count = self.store.count("tasks", status="waiting")
        selection = self.store.agent_page(page=page, page_size=page_size, sort_by=sort_by,
            descending=sort_desc, include_offline=include_offline, include_self=include_self,
            cutoff=cutoff, query=q)
        return {**selection, "waiting_task_count": waiting_task_count, "page_size": page_size,
                "sort_by": sort_by, "sort_desc": sort_desc}

    def _summary(self, task):
        """Use one bounded projection for dashboards, queue pages and live changes."""
        row = task_summary(task)
        row["management_root"] = str(self.store.root.parent.parent)
        row["actions"] = task_controls(row)
        if task.get("process_status") == "waiting":
            row["queue_position"] = self.store.queue_position(task)
        return row

    def dashboard(self, *, scope, page, page_size, sort_by, sort_desc, include_offline, include_self,
                  client_status, cutoff, q, registered_agent):
        """Keep task state independent of an optional registration on every dashboard row."""
        selection = self.store.dashboard_page(scope=scope, page=page, page_size=page_size, sort_by=sort_by,
            descending=sort_desc, include_offline=include_offline, include_self=include_self,
            client_status=client_status, cutoff=cutoff, query=q)
        rows = []
        for task_id, agent_id, connection in selection.pop("keys"):
            task = self.store.tasks[task_id] if task_id else None
            summary = self._summary(task) if task else None
            agent = self.store.agents[agent_id] if agent_id else None
            if agent:
                status = "exit" if agent.get("client_exit") else connection
                agent = registered_agent(agent, status, task)
            elif task:
                # Discovered Singles publish stage flags even without a Master heartbeat.
                stages = task.get("runtime_snapshot", {}).get("stages", [])
                summary["stages"] = [{key: stage[key] for key in ("is_completed", "is_skipped") if key in stage}
                                     for stage in stages]
            rows.append({"task": summary, "agent": agent})
        return {**selection, "rows": rows, "waiting_task_count": self.store.count("tasks", status="waiting")}

    @staticmethod
    def agent(agent, status, launch_task, launch_task_id, completed_sub_workspace):
        """Detach common instance and managed-task fields for detail and list views."""
        tl = agent.get("task_list") or {}
        launch_task_exists = bool(launch_task)
        launch_task_status = str(launch_task.get("process_status") or "") if launch_task else ""
        return {
            "id": agent["id"],
            "host": agent["host"],
            "version": agent["version"],
            "cmd_api_tcp": agent["cmd_api_tcp"],
            "cmd_api_sock": agent["cmd_api_sock"],
            "status": status,
            "client_exit": bool(agent.get("client_exit")),
            "exited_at": agent.get("exited_at", 0),
            "exit_reason": agent.get("exit_reason", ""),
            "last_seen": agent["last_seen"],
            "first_seen": agent["first_seen"],
            "mission": tl.get("mission_name", ""),
            "task_index": tl.get("task_index", -1),
            "current_stage_index": agent.get("current_stage_index", -1),
            "total_stage_count": agent.get("total_stage_count", 0),
            "is_mission_complete": agent.get("is_mission_complete", False),
            "current_stage_name": agent.get("current_stage_name", ""),
            "mcp_running": agent.get("mcp_running", False),
            "is_break": agent.get("is_break", False),
            "last_cmd": agent.get("last_cmd", ""),
            "run_time": agent.get("run_time", ""),
            "meta": deepcopy(agent.get("meta", {})) if isinstance(agent.get("meta"), dict) else {},
            "task_list": deepcopy(agent.get("task_list")),
            "launch": bool(launch_task_id),
            "launch_task_exists": launch_task_exists,
            "launch_task_id": launch_task_id,
            "launch_task_status": launch_task_status,
            "launch_task_finished": launch_task_status in {"stopped", "failed"},
            "completed_sub_workspace": completed_sub_workspace,
        }

    def tasks(self, *, status=(), dut="", q="", after="", before="", limit=50, workflow="",
              source="", business="", owner="", client="", search="", filter_by=""):
        """Use one ordering and predicate for the bounded page and both edge probes."""
        if after and before:
            raise ValueError("Use either after or before")
        if filter_by not in ("", "active", "ended", "waiting_human", "single", "super"):
            raise ValueError("Invalid task filter")
        status = list(dict.fromkeys(value for value in status if value))
        empty_filter = False
        if filter_by in ("active", "waiting_human"):
            allowed = ("waiting", "preparing", "starting", "running", "stopping")
            status = [value for value in status if value in allowed] if status else list(allowed)
            empty_filter = not status
        elif filter_by == "ended":
            allowed = ("failed", "stopped")
            status = [value for value in status if value in allowed] if status else list(allowed)
            empty_filter = not status
        filters = {key: value for key, value in (("status", status), ("dut", dut), ("workflow", workflow),
                   ("source", source), ("business", business), ("owner", owner), ("client", client)) if value}
        # Search is an explicit historical query, never the background refresh path.
        watermark = self.store.watermark()
        queued = status == ["waiting"] and not any((dut, q, workflow, source, business, owner, client, search, filter_by))
        term = search.strip().casefold()

        def matching_tasks(*, after="", before="", limit):
            """Apply the same ordering and search predicate to page rows and boundary probes."""
            if empty_filter:
                return
            if queued:
                boundary = self.store.tasks.get(before or after) if before or after else None
                position = (self.queue.order(boundary), boundary["task_id"]) if boundary and "queue_seq" in boundary else None
                yield from self.store.waiting(limit=limit, after=position if not before else None,
                                              before=position if before else None)
                return
            count = 0
            for task in self.store.tasks.select(after=after, before=before, key_length_order=True, **filters):
                if q and q.lower() not in " ".join(str(task.get(key, "")) for key in ("task_id", "task_name", "dut_name", "workspace_dir")).lower():
                    continue
                if term and not any(term in str(task.get(key, "")).casefold()
                                    for key in ("task_id", "task_name", "dut_name", "workflow")):
                    continue
                if filter_by in ("single", "super") and task.get("agent_role") != filter_by:
                    continue
                if filter_by in ("active", "waiting_human") and (
                        task.get("task_outcome") is not None or task.get("process_status") not in
                        {"waiting", "preparing", "starting", "running", "stopping"}):
                    continue
                if filter_by == "waiting_human" and task_summary(task)["status"] != "waiting_human":
                    continue
                if filter_by == "ended" and task.get("process_status") not in ("failed", "stopped"):
                    continue
                yield task
                count += 1
                if count == limit:
                    return

        selected = list(matching_tasks(after=after, before=before, limit=limit + 1))
        overflow = len(selected) > limit
        selected = selected[:limit]
        if before:
            selected.reverse()
        rows = [self._summary(task) for task in selected]
        first = rows[0]["task_id"] if rows else before or after
        cursor = rows[-1]["task_id"] if rows else before or after
        previous = overflow if before else bool(first and next(matching_tasks(before=first, limit=1), None))
        more = bool(next(matching_tasks(after=cursor, limit=1), None)) if before else overflow
        return {"tasks": rows, "count": len(rows), "cursor": cursor, "first": first,
                "has_previous": previous, "has_more": more, "watermark": watermark,
                "total_count": self.store.count("tasks"),
                "waiting_count": self.store.count("tasks", status="waiting")}

    def changes(self, after, *, limit=100):
        """Project the ordered change feed at the caller's publication boundary."""
        with self.store.published():
            page = self.store.changes(after, limit=limit)
            summaries = {}
            for change in page["changes"]:
                key = change["task_id"]
                if key not in summaries:
                    task = self.store.published_task(key)
                    summaries[key] = self._summary(task) if task else None
                change["deleted"] = summaries[key] is None
                if not change["deleted"]:
                    change["task"] = summaries[key]
            return page

    def status_batch(self, task_ids):
        """Project only notification facts, without launch inputs, secrets, logs or Sub histories."""
        from ucagent.runtime.agent_view import project_task_status

        with self.store.published():
            tasks = [(key, self.store.published_task(key)) for key in task_ids]
            watermark = self.store.watermark()
        # Projection and redaction can be expensive. The JSON rows above are detached.
        rows, missing = [], []
        for key, task in tasks:
            if task is None:
                missing.append(key)
                continue
            row = task_summary(task)
            projected = project_task_status(task)
            for name in ("artifacts", "stage_issues", "recovery", "warnings"):
                if name in projected:
                    row[name] = redact_config(projected[name])
            rows.append(row)
        return {"tasks": rows, "missing": missing, "watermark": watermark}

    def history(self, task_id, *, after="", before="", limit=50):
        """Page over execution summaries without expanding their presentation data."""
        rows = self.store.executions(task_id, after=after, before=before, limit=limit)
        first = task_id + "/" + rows[0]["client_id"] if rows else before or after
        last = task_id + "/" + rows[-1]["client_id"] if rows else before or after
        return {"history": [task_summary(row) for row in rows], "cursor": last, "first": first,
                "has_more": bool(self.store.executions(task_id, after=last, limit=1)),
                "has_previous": bool(first and self.store.executions(task_id, before=first, limit=1))}

    def execution(self, task_id, client_id, public_task):
        """Expose a selected execution only through the management redaction policy."""
        return public_task(self.store.resolve_execution(task_id, client_id))

    def presentation(self, task):
        """Read only matched display fields, hydrating each Sub from its own execution."""
        key = task["task_id"] + "/" + task["client_id"]
        display = self.store.displays.get(key)
        if not display or (display["task_id"], display["client_id"]) != (task["task_id"], task["client_id"]):
            return None
        result = redact_config({field: display[field] for field in DISPLAY_FIELDS - {"children"} if field in display})
        result["children"] = [project_sub_status(self.store.subs.get(key + "/" + child["sub_id"], child), task)
                              for child in display.get("children", [])]
        if task.get("process_status") in {"stopped", "failed"}:
            freeze_display(result)
        return result

    def children(self, task_id, *, after="", before="", limit=50):
        """Distinguish current display children from older archived identities."""
        task = self.store.resolve_execution(task_id)
        display = self.store.display_children.get(task_id + "/" + task["client_id"], {})
        page = self.subs(task_id, after=after, before=before, limit=limit)
        keys = {(task["client_id"], child["sub_id"]) for child in display.get("children", [])}
        children = [{**row, "historical": row.get("historical", False)
                     or (row["client_id"], row["sub_id"]) not in keys} for row in page.pop("subs")]
        return {"children": children, "complete": self.store.presentation_complete(task), **page}

    def subs(self, task_id, *, client_id="", after="", before="", limit=50):
        """Read the indexed summary columns shared by tree navigation and history."""
        return self.store.sub_page(task_id, client_id=client_id, after=after, before=before, limit=limit, summary=True)

    def sub_detail(self, task_id, client_id, sub_id, attempt=None):
        """Freeze the selected archived Sub regardless of the current execution."""
        key = task_id + "/" + client_id + "/" + sub_id
        row = self.store.subs.get(key)
        if attempt is not None and row and row.get("sub_attempt") != attempt:
            row = self.store.subs.get(key + "/" + str(attempt))
        if row is None or (attempt is not None and row.get("sub_attempt") != attempt):
            raise TaskNotFound("Sub history not found")
        task = self.store.tasks.get(task_id, {})
        if task.get("client_id") != client_id:
            task = self.store.execution(task_id, client_id) or {}
        row = project_sub_status(row, task)
        label_sub_agents([row])
        freeze_display(row)
        return {**row, "historical": True, "readonly": True, "connected": False}

    def historical_events(self, task_id, client_id, view, after, **selection):
        """Resolve an exact registered execution before reading either channel."""
        from ucagent.runtime.transcript import saved_events
        if not re.fullmatch(ID_PATTERN, task_id) or not re.fullmatch(ID_PATTERN, client_id) or after < 0:
            raise ValueError("Invalid task/client/cursor")
        task = self.store.resolve_execution(task_id, client_id)
        if task.get("agent_role") == "single":
            from ucagent.runtime.executions import run_directory
            root = run_directory(task["workspace_dir"], client_id)
        else:
            root = self.store.root / "task_history" / task_id / client_id
        page = saved_events(root, view, after=None if selection.pop("recent", False) else after, **selection)
        if not page["available"] and view == "console" and not selection.get("sub_id"):
            preparation = self.log(task, "preparation", sub_id="", sub_attempt=1, backup=0, download=False)
            if preparation["available"]:
                page["message"] = "Workspace preparation\n" + preparation["text"]
        return page

    @staticmethod
    def log(task, channel, *, sub_id, sub_attempt, backup, download):
        """Read only the selected execution's registered log channel."""
        if channel not in {"system", "messages", "preparation"}:
            raise ValueError("Log channel must be system, messages or preparation")
        files = task.get("output_logs", {})
        if channel == "preparation":
            if sub_id:
                raise ValueError("Preparation belongs to the Super execution, not a Sub")
            if backup:
                raise ValueError("Preparation logs have no rotation backups")
            if not task.get("preparation_log_path"):
                return {"available": False, "reason": "missing",
                        "message": "This execution has no workspace preparation log."}
            files = {"preparation": task["preparation_log_path"]}
        if not files:
            return {"available": False, "reason": "disabled",
                    "message": "Logging was not enabled for this execution. No optional text logs are available."}
        path = Path(files[channel])
        if sub_id:
            path = sub_log_path(path, sub_id, sub_attempt)
        return read_text_log(path, backup=backup, download=download)
