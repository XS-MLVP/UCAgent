"""Run-wide task admission, durable budgets and verified stage delivery."""

from contextvars import ContextVar
from contextlib import nullcontext
import copy
from dataclasses import dataclass, field, asdict
import hashlib
from glob import has_magic
import json
import os
import re
import stat
from pathlib import Path
import threading
import time
from uuid import uuid4

from ucagent.util.log import log_msg, warning
from ucagent.util.file_policy import normalize_relative_path, is_file_writeable
from .contracts import TaskPlan
from .supervisor import StageDriver, StageLease
from .recovery import RecoveryControl, BudgetExhausted, ExecutionCircuitOpen


PLANNING_OWNER = ContextVar("multi_agent_planning_owner", default=None)


TERMINAL = {"verified", "failed", "cancelled", "needs_attention", "waiting_dependency"}


@dataclass
class TaskBudget:
    """Retain logical work budgets even when the planner changes plan/task identifiers."""

    attempts: int = 0
    backend_turns: int = 0
    calls: int = 0
    rounds: int = 0
    deadline: float | None = None
    grants: dict = field(default_factory=dict)
    failure_counts: dict = field(default_factory=dict)
    failure_streaks: dict = field(default_factory=dict)
    recovery_history: list = field(default_factory=list)


@dataclass
class TaskRecord:
    """Keep one logical task's bounded attempts and result private to the service."""

    key: str
    spec: object
    plan_id: str
    lease: object
    split: bool
    role: object
    state: str = "queued"
    attempt: int = 0
    budget: TaskBudget = field(default_factory=TaskBudget)
    result: dict | None = None
    error: str | None = None
    warnings: list = field(default_factory=list)
    feedback: object = None
    artifacts: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event)
    lock: object = field(default_factory=threading.RLock)
    thread: object = None
    started: float | None = None
    worker: object = field(default=None, repr=False)
    activity: str | None = None
    session_id: str | None = None
    model_rounds_available: bool = False
    display_state: dict = field(default_factory=dict)
    display_name: str = ""
    budget_error: object = None
    execution_issue: dict | None = None
    tool_evidence: list = field(default_factory=list)
    available_tools: list = field(default_factory=list)
    capabilities: dict = field(default_factory=dict)
    batch_advanced: bool = False
    batch_progress: dict | None = None
    stage_index: int | None = None
    validation: dict | None = None
    last_assistance_call: int = 0

    def budget_status(self, limits):
        """Report metrics and only show a limit when its optional fuse is enabled."""
        def limit(name):
            value = getattr(limits, name) + self.budget.grants.get(name, 0)
            return value or None
        return {"backend_turns_used": self.budget.backend_turns, "backend_turns_limit": limit("worker_backend_turns"),
                "model_rounds_used": self.rounds if self.model_rounds_available else None,
                "model_rounds_limit": limit("worker_model_rounds") if self.model_rounds_available else None,
                "tool_calls_used": self.calls, "tool_calls_limit": limit("worker_tool_calls"),
                "seconds_remaining": max(0, round(self.deadline - time.monotonic(), 2))
                    if self.deadline is not None else None,
                "failure_counts": dict(self.budget.failure_counts),
                "failure_streaks": dict(self.budget.failure_streaks)}

    @property
    def calls(self):
        """Expose cumulative tool charges across revisions of this work target."""
        return self.budget.calls

    @calls.setter
    def calls(self, value):
        """Charge the persistent target budget through the record interface."""
        self.budget.calls = value

    @property
    def rounds(self):
        """Expose cumulative worker model charges across plan identifiers."""
        return self.budget.rounds

    @rounds.setter
    def rounds(self, value):
        """Update the shared budget for the current logical work target."""
        self.budget.rounds = value

    @property
    def deadline(self):
        """Keep one absolute deadline from the target's first actual start."""
        return self.budget.deadline

    @deadline.setter
    def deadline(self, value):
        """Set the deadline only when the scheduler first starts this target."""
        self.budget.deadline = value


class MultiAgentService(RecoveryControl):
    """Share one queue and one stage owner across local, MCP and automatic callers."""

    def __init__(self, agent, settings, *, runner_factory=None):
        """Create no model or worker until a validated plan is submitted."""
        self.agent = agent
        self.settings = settings
        self.driver = StageDriver(agent.stage_manager)
        self.workspace = Path(agent.workspace).resolve()
        self.runner_factory = runner_factory
        self.endpoint_factory = None
        self.records = {}
        self._totals = {"plans": 0, "tasks": 0, "worker_starts": 0}
        self._budget_clock_base = self._budget_clock_paused = 0.0
        self._budget_clock_started = time.monotonic()
        self.plans = {}
        self._cv = threading.Condition(threading.RLock())
        self._closed = False
        self._running = 0
        self._validating = False
        self._scheduler = None
        self._scope_revisions = {}
        self._worker_sequences = {}
        self._task_budgets = {}
        self._replanned_execution_failures = set()
        self._events = []
        self.on_change = lambda: None
        self.event_sink = None
        self.worker_output_context = nullcontext
        self.workflow_thread = None
        self.workflow_state = "idle"
        self._workflow_lock = threading.Lock()
        self.planning = None
        self._planning_turns = {}
        self._supervisor_usage = {}
        self._supervisor_failure_streaks = {"supervisor_tool": 0, "supervisor_backend": 0, "supervisor_recovery": 0}
        self._workflow_stop = threading.Event()
        self._feedback = None
        self._stage_issues = {}
        self._instruction = agent.cfg.get_value("multi.super.launch.loop_msg", None)
        self.operator_instructions = []
        self._supervisor_question = None
        self.handoff = None
        self.init_recovery()
        self.execution_gate = lambda: None
        self._restored_worker_budgets = {}
        self._restored_workers = {}
        self._pending_submission = None
        self._checkpoint_stage = None
        from ucagent.util.record_store import RecordDatabase
        from uuid import uuid4
        saved = self.agent.stage_manager.ucagent_info.get("multi_agent")
        if saved is not None and saved.get("version") != 2:
            raise ValueError("Super checkpoint requires offline import: stop this Super, then run python -m ucagent.runtime.task_store import-super <progress_json_file>")
        if saved is not None:
            missing = {"previous_result", "pending_submission", "resume_required"} - saved.keys()
            if missing:
                raise ValueError("Super checkpoint lacks restart acceptance evidence: " + ", ".join(sorted(missing))
                                 + ". Keep the checkpoint and history; start an independent task to revalidate the workspace.")
        self.history_id = saved["history_id"] if saved else uuid4().hex
        if not re.fullmatch(r"[a-f0-9]{32}", self.history_id):
            raise ValueError("Invalid multi-agent history identity")
        self.history_db = RecordDatabase(self.workspace / ".ucagent" / "multi_agent" / "history" / (self.history_id + ".sqlite3"))
        self.past_workers = self.history_db.collection("workers", index=lambda row: {"owner": row["plan_id"], "client": row.get("client_id", ""), "business": row["task_id"]})
        self.history_meta = self.history_db.collection("metadata")
        self.past_plans = self.history_db.collection("plans")
        self.past_budgets = self.history_db.collection("budgets")
        self.past_recovery = self.history_db.collection("recovery")
        self.past_instructions = self.history_db.collection("instructions")


    def stage_key(self, stage):
        """Use the stable stage index for durable budgets instead of process-local object IDs."""
        if stage is None:
            return -1
        stages = self.agent.stage_manager.stages
        if stage in stages:
            return stages.index(stage)
        for index, candidate in enumerate(stages):
            parent = getattr(candidate, "parent", None)
            while parent is not None:
                if parent is stage:
                    return -index - 2
                parent = getattr(parent, "parent", None)
        raise ValueError("Stage is outside the current workflow")

    def allocate_worker_id(self, stage_index):
        """Allocate a stage-labelled identity under the admission lock, independent of planner names."""
        with self._cv:
            number = self._worker_sequences.get(stage_index, 0) + 1
            self._worker_sequences[stage_index] = number
            name = self.agent.stage_manager.stages[stage_index].name
            label = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].rstrip("-") or "task"
            return f"stage-{stage_index + 1:03d}-{label}-sub-{number:03d}"

    def budget_clock(self):
        """Count automatic execution/planning time while excluding human wait and stopped time."""
        now = self._paused_at if self._paused_at is not None else time.monotonic()
        return self._budget_clock_base + now - self._budget_clock_started - self._budget_clock_paused

    def save_state(self):
        """Save authority, consumption and pending decisions without serializing live threads."""
        with self._cv:
            manager = self.agent.stage_manager
            # Snapshot at stage boundaries, not on every tool event. A restored pause
            # must compare these files before checker initialization can change them.
            if self.issue is None and self._checkpoint_stage != manager.stage_index:
                self._accepted_at_pause, _ = self.accepted_files()
                self._checkpoint_stage = manager.stage_index
            latest_id = next(reversed(self.plans), None)
            if latest_id is not None:
                latest = self.plans[latest_id]
                self._pending_submission = (latest["tasks"][0] if latest["state"] != "completed"
                    and len(latest["tasks"]) == 1 and not self.records[latest["tasks"][0]].split else None)
            # Keep task feedback, not transient event/UI telemetry, in the next model turn.
            previous_result = {key: value for key, value in (self._feedback or {}).items()
                               if key not in {"events", "metrics", "recovery"}} or None
            if latest_id is not None:
                if previous_result and "plans" in previous_result and latest_id not in previous_result["plans"]:
                    previous_result = None
                snapshot = self.status(latest_id)
                previous_result = {**(previous_result or {}), **{key: snapshot[key] for key in
                                   ("plans", "tasks", "workflow_state")}}
            budgets = []
            now = self._paused_at if self._paused_at is not None else time.monotonic()
            for (stage, target), budget in self._task_budgets.items():
                data = asdict(budget)
                data["deadline"] = max(0, budget.deadline - now) if budget.deadline is not None else None
                budgets.append({"stage": stage, "target": list(target), "budget": data})
            worker_budgets = dict(self._restored_worker_budgets)
            for key, record in self.records.items():
                identity = next(([stage, list(target)] for (stage, target), row in self._task_budgets.items() if row is record.budget), None)
                if identity is not None:
                    worker_budgets[key] = identity
            workers = dict(self._restored_workers)
            for key, record in self.records.items():
                workers[key] = {"spec": record.spec.model_dump(), "split": record.split,
                                "stage_index": record.stage_index, "validation": record.validation,
                                "root": self.stage_key(record.lease.root),
                                "steps": [self.stage_key(stage) for stage in record.lease.steps]}
            usage = copy.deepcopy(self._supervisor_usage)
            turn = self.planning
            if turn is not None and not turn.get("chat"):
                usage[self.stage_key(self.agent.stage_manager.get_current_stage())] = {
                    "backend_turns": turn.get("backend_turns", 0), "rounds": turn["rounds"], "calls": turn["calls"],
                    "remaining": max(0, turn["deadline"] - now) if turn["deadline"] is not None else None}
            state = {"version": 2, "history_id": self.history_id, "totals": self._totals, "budget_clock": self.budget_clock(), "supervisor_usage": usage, "workers": workers,
                     "issue": self.issue, "recovery_history": self.recovery_history,
                     "stage_grants": self._stage_grants, "scope_revisions": self._scope_revisions,
                     "planning_turns": self._planning_turns, "worker_sequences": self._worker_sequences, "budgets": budgets, "worker_budgets": worker_budgets,
                     "stage_issues": list(self._stage_issues.values()), "instructions": self.operator_instructions,
                     "instruction": self._instruction, "accepted_at_pause": self._accepted_at_pause,
                     "previous_result": previous_result, "pending_submission": self._pending_submission,
                     "resume_required": self.workflow_state not in {"idle", "completed", "handoff"}
                         or self.has_active(),
                     "supervisor_failure_streaks": self._supervisor_failure_streaks,
                     "replanned_execution_failures": list(self._replanned_execution_failures)}
            for row in self.recovery_history[:-20]:
                self.past_recovery[row["issue_id"]] = row
            for row in self.operator_instructions[:-20]:
                if row["state"] != "queued":
                    self.past_instructions[row["id"]] = row
            for record in self.records.values():
                if record.state in {"verified", "failed", "cancelled", "completed", "needs_attention"} and record.display_state:
                    self._store_worker(record)
            self.history_db.flush()
            self.recovery_history = self.recovery_history[-20:]
            self._recovered = {row["issue_id"] for row in self.recovery_history}
            self.operator_instructions = [row for index, row in enumerate(self.operator_instructions)
                if row["state"] == "queued" or index >= len(self.operator_instructions) - 20]
            state["recovery_history"] = copy.deepcopy(self.recovery_history)
            state["instructions"] = copy.deepcopy(self.operator_instructions)
            manager = self.agent.stage_manager
            with manager.progress_update():
                manager.ucagent_info["multi_agent"] = copy.deepcopy(state)
                manager.save_stage_info()

    def restore_state(self):
        """Restore gates and budget balances; execution resumes only through normal admission."""
        manager = self.agent.stage_manager
        state = copy.deepcopy(manager.ucagent_info.get("multi_agent"))
        if state is None:
            return
        self._totals = state["totals"]
        self._budget_clock_base = state["budget_clock"]
        self._budget_clock_started = time.monotonic()
        self._budget_clock_paused = 0.0
        self.issue = state["issue"]
        self.recovery_history = state["recovery_history"]
        self._recovered = {row["issue_id"] for row in self.recovery_history}
        for name in ("stage_grants", "scope_revisions", "planning_turns", "accepted_at_pause", "supervisor_usage"):
            setattr(self, "_" + name, {int(key): value for key, value in state[name].items()})
        for item in state["budgets"]:
            data = item["budget"]
            if data["deadline"] is not None:
                data["deadline"] += time.monotonic()
            self._task_budgets[(item["stage"], tuple(item["target"]))] = TaskBudget(**data)
        self._restored_worker_budgets = state["worker_budgets"]
        self._restored_workers = state["workers"]
        self._pending_submission = state["pending_submission"]
        self._feedback = state["previous_result"]
        if self._feedback:
            for row in [*self._feedback.get("tasks", []), *self._feedback.get("plans", {}).values()]:
                if row.get("state") in {"queued", "running", "submitted", "cancelling"}:
                    row["state"] = "interrupted"
        self._checkpoint_stage = manager.stage_index
        for key in tuple(self._restored_workers):
            if (key != self._pending_submission and next(self.past_workers.keys_where(business=key, limit=1), None)
                    and (not self.issue or self.issue.get("task_id") != key)):
                self._restored_workers.pop(key)
                self._restored_worker_budgets.pop(key, None)
        self._worker_sequences = {int(key): value for key, value in state["worker_sequences"].items()}
        self._stage_issues = {(row["stage_index"], row["kind"], row["evidence"]): row for row in state["stage_issues"]}
        self.operator_instructions = state["instructions"]
        self._instruction = state["instruction"]
        self._supervisor_failure_streaks = state["supervisor_failure_streaks"]
        self._replanned_execution_failures = {tuple(key) for key in state["replanned_execution_failures"]}
        if not self.issue and (state["resume_required"] or self._pending_submission):
            self.set_issue("operator", "The previous execution stopped before completion.",
                           "Continue the saved work when ready.", task_id=self._pending_submission,
                           capture_files=False)
        if self.issue:
            self.workflow_state = "paused" if self.issue["kind"] == "operator" else "waiting_human"
            self.agent._need_human = True
            self._paused_at = time.monotonic()

    def queue_instruction(self, message):
        """Queue operator guidance for the next safe Super planning boundary."""
        from uuid import uuid4
        if not message.strip() or len(message) > 32000:
            raise ValueError("Instruction must contain 1..32000 characters")
        with self._cv:
            if sum(row["state"] == "queued" for row in self.operator_instructions) >= 100:
                raise ValueError("Operator guidance queue is full; wait for a planning boundary")
            item = {"id": uuid4().hex, "message": message, "state": "queued"}
            self.operator_instructions.append(item)
            self.past_instructions[item["id"]] = item
            self.save_state()
            self._cv.notify_all()
            return dict(item)

    def _consume_operator_instructions(self):
        """Incorporate guidance between plans without changing an active worker task."""
        with self._cv:
            for item in self.operator_instructions:
                if item["state"] != "queued":
                    continue
                item["state"] = "delivered"
                self.past_instructions[item["id"]] = item
                self.emit("instruction_delivered", instruction_id=item["id"])

    def _execution_failure_issue(self, category, count, threshold, *, subject, error_type=None):
        """Build a concise circuit notice without copying provider error payloads."""
        label = {"tool_failure": "tool invocation", "backend_failure": "backend request",
                 "checker_repeat": "identical Checker diagnostic", "supervisor_tool": "Super tool invocation",
                 "supervisor_backend": "Super backend request"}.get(category, category.replace("_", " "))
        detail = f" ({error_type})" if error_type else ""
        summary = f"{subject} {label} failed {count} consecutive times{detail}; the circuit threshold is {threshold}."
        action = ("Inspect the latest Sub message and failure evidence, correct the tool input or environment, "
                  "then resume. The same failure streak is cleared when you resume.")
        if category in {"recovery_stalled", "supervisor_recovery"}:
            summary = f"Unsubstantiated assistance or unchanged recovery requests repeated {count} times without verified progress."
            action = "Review the attempted actions and failed checks, then choose a different recovery strategy."
        if category == "checker_repeat":
            summary = f"The same Checker diagnostic repeated {count} times; automatic retries stopped to prevent a non-converging loop."
            action = "Inspect the Checker diagnostic and its evidence, make a different corrective change, then resume."
        return {"kind": "execution", "summary": summary, "next_action": action,
                "category": category, "source": "runtime"}

    def observe_worker_failure(self, record, category, *, subject, error=None):
        """Count consecutive Sub failures and stop only after the category threshold."""
        thresholds = {"tool_failure": self.settings.limits.tool_error_streak,
                      "backend_failure": self.settings.limits.backend_error_streak,
                      "recovery_stalled": self.settings.limits.tool_error_streak}
        count = record.budget.failure_counts.get(category, 0) + 1
        streak = record.budget.failure_streaks.get(category, 0) + 1
        record.budget.failure_counts[category] = count
        record.budget.failure_streaks[category] = streak
        threshold = thresholds[category]
        self.emit("execution_failure", task_id=record.key, category=category,
                  failure_count=count, consecutive=streak, threshold=threshold)
        if streak < threshold:
            return False
        issue = self._execution_failure_issue(category, streak, threshold,
                                              subject=subject, error_type=type(error).__name__ if error else None)
        record.execution_issue = issue
        record.error = issue["summary"]
        record.cancel.set()
        self.emit("execution_circuit_open", task_id=record.key, category=category,
                  consecutive=streak, threshold=threshold)
        return True

    def observe_worker_success(self, record, category):
        """Reset only the failure streak proven healthy by a successful operation."""
        if category == "recovery_stalled" and record.budget.recovery_history:
            record.budget.recovery_history[-1]["resolved"] = True
        if record.budget.failure_streaks.get(category, 0):
            record.budget.failure_streaks[category] = 0
            self.emit("execution_failure_streak_reset", task_id=record.key, category=category)

    def observe_checker_result(self, record, result, *, stage_index=None, progressed=False):
        """Retain trusted current validation and detect repeated identical Checker failures."""
        def find_diagnostic(value):
            """Locate an explicit diagnostic independently of the repeat-failure threshold."""
            if isinstance(value, dict):
                summary = value.get("failure_summary")
                if isinstance(summary, dict):
                    return summary
                for child in value.values():
                    found = find_diagnostic(child)
                    if found is not None:
                        return found
            elif isinstance(value, (list, tuple)):
                for child in value:
                    found = find_diagnostic(child)
                    if found is not None:
                        return found
            return None
        observed = find_diagnostic(result)
        checked = result.get("validation", result)
        passed = checked.get("check_pass") is True or checked.get("complete") is True
        summary = observed or {}
        from .requirements import Requirement
        prerequisites = summary.get("prerequisites", [])
        if not isinstance(prerequisites, list) or len(prerequisites) > 20:
            raise ValueError("Checker diagnostic prerequisites must be a list of at most 20 conditions")
        prerequisites = [Requirement.model_validate(row).model_dump() for row in prerequisites]
        record.validation = {"stage_index": self.agent.stage_manager.stage_index if stage_index is None else stage_index,
                             "failed": not (passed or progressed),
                             "error_code": "CHECK_PASSED" if passed else "BATCH_ADVANCED" if progressed else summary.get("error_code", "CHECK_NOT_PASSED"),
                             "prerequisites": prerequisites, "diagnostic": copy.deepcopy(summary),
                             "next_action": ("Finish the current submission requirements." if passed else "Continue the next authorized batch."
                                             if progressed else str(summary.get("next_action", "Repair the current artifacts and run Check."))[:2000])}
        if passed:
            self.observe_worker_success(record, "recovery_stalled")
        count = summary.get("repeat_failure_count")
        if type(count) is not int:
            return False
        threshold = self.agent.cfg.get_value("vmanager.checker_repeat_failures", 8)
        record.budget.failure_counts["checker_repeat"] = max(
            record.budget.failure_counts.get("checker_repeat", 0), count)
        record.budget.failure_streaks["checker_repeat"] = count
        if count < threshold:
            return False
        issue = self._execution_failure_issue("checker_repeat", count, threshold,
                                              subject="The current stage", error_type=None)
        issue["diagnostic"] = {key: summary[key] for key in
                               ("error_code", "error", "location", "artifact", "observed", "expected", "next_action")
                               if key in summary}
        diagnostic = summary.get("error_code") or summary.get("error")
        location = summary.get("location")
        if diagnostic or location:
            issue["summary"] += f" Diagnostic: {diagnostic or 'repeated failure'}"
            if location:
                issue["summary"] += f" at {location}"
        record.execution_issue = issue
        record.error = issue["summary"]
        record.cancel.set()
        self.emit("execution_circuit_open", task_id=record.key, category="checker_repeat",
                  consecutive=count, threshold=threshold)
        return True

    def observe_batch_progress(self, record, result):
        """Remember successful batch advancement so stale task instructions are never retried."""
        def find(value):
            if isinstance(value, dict):
                summary = value.get("progress_summary")
                if isinstance(summary, dict) and summary.get("status") == "batch_advanced":
                    return summary
                for child in value.values():
                    found = find(child)
                    if found is not None:
                        return found
            elif isinstance(value, (list, tuple)):
                for child in value:
                    found = find(child)
                    if found is not None:
                        return found
            return None

        summary = find(result)
        if summary is None:
            return False
        record.batch_advanced = True
        self.observe_worker_success(record, "recovery_stalled")
        record.batch_progress = {
            key: summary[key] for key in ("stage_index", "stage_name", "progress", "next_action")
            if key in summary
        }
        self.emit("task_batch_advanced", task_id=record.key,
                  stage_index=record.batch_progress.get("stage_index"),
                  stage_name=record.batch_progress.get("stage_name"))
        return True

    def observe_supervisor_failure(self, category, *, error=None, phase=None):
        """Apply the same error-streak policy to Super tools and backend requests."""
        threshold = (self.settings.limits.tool_error_streak if category in {"supervisor_tool", "supervisor_recovery"}
                     else self.settings.limits.backend_error_streak)
        streak = self._supervisor_failure_streaks[category] + 1
        self._supervisor_failure_streaks[category] = streak
        self.emit("execution_failure", category=category, consecutive=streak, threshold=threshold,
                  phase=phase)
        if streak < threshold:
            return False
        subject = f"Super {phase or 'execution'}"
        issue = self._execution_failure_issue(category, streak, threshold, subject=subject,
                                              error_type=type(error).__name__ if error else None)
        self._pending_execution_issue = issue
        self.emit("execution_circuit_open", category=category, consecutive=streak, threshold=threshold)
        return True

    def observe_supervisor_success(self, category):
        """Reset a Super error streak after its next successful operation."""
        if self._supervisor_failure_streaks.get(category, 0):
            self._supervisor_failure_streaks[category] = 0
            self.emit("execution_failure_streak_reset", category=category)

    def emit(self, kind, **data):
        """Retain bounded structured events and wake attached runtime views."""
        with self._cv:
            record = self.records.get(data.get("task_id"))
            identity = ({"backend": record.role.backend, "session_id": record.session_id,
                         "attempt": record.attempt} if record is not None else
                        {"backend": self.agent.cfg.agent.backend.key_name, "session_id": self.agent.session_id.hex})
            event = {"event": kind, "time": time.time(), **identity, **data}
            self._events.append(event)
            if self.handoff is not None and kind in {"plan_submitted", "task_started", "task_finished", "scope_validated"}:
                self.handoff.chain.event("workflow_" + kind, run_id=self.handoff.run["run_id"],
                    **{key: value for key, value in event.items() if key not in {"event", "time"}})
            from .view import worker_output
            with worker_output(self.agent, record) if record is not None else nullcontext():
                log_msg("multi_agent " + json.dumps(event, ensure_ascii=False, default=str))
            self._events = self._events[-500:]
            self._cv.notify_all()
            self.save_state()
        if self.event_sink is not None:
            # Only meaningful transitions enter the user-facing diagnostic stream.
            # Full scheduler telemetry remains in the checkpoint/debug log above.
            descriptions = {
                "task_started": ("INFO", "Execution started"),
                "task_finished": ("WARNING" if data.get("state") in {"failed", "needs_attention", "cancelled"} else "INFO",
                                  f"Execution finished: {data.get('state', '')}"),
                "task_timeout": ("WARNING", "Execution timed out"),
                "supervisor_paused": ("WARNING", f"Workflow paused: {data.get('reason', '')}"),
                "workflow_failed": ("ERROR", f"Workflow failed: {data.get('error', '')}"),
                "workflow_stopped": ("INFO", f"Workflow stopped: {data.get('state', '')}"),
                "plan_cancel_requested": ("INFO", "Cancellation requested"),
                "execution_recovery_started": ("INFO", "Execution recovery started"),
                "execution_circuit_open": ("WARNING", "Repeated execution failures; intervention required"),
                "accepted_evidence_changed": ("WARNING", data.get("message", "")),
            }
            if kind in descriptions:
                from .view import worker_actor
                from ucagent.util.output import AGENT_ACTOR
                level, text = descriptions[kind]
                actor = AGENT_ACTOR.set(worker_actor(self.agent, record) if record is not None else None)
                try:
                    self.event_sink(text, view="system", source="runtime", kind="state", level=level)
                finally:
                    AGENT_ACTOR.reset(actor)
        self.on_change()

    def path(self, relative, *, writing=False, creating=False, allow_managed=False):
        """Resolve each use afresh, rejecting traversal, symlinks and hidden state writes."""
        normalized = normalize_relative_path(relative)
        if normalized != relative or not normalized:
            raise ValueError("Task paths must be canonical workspace-relative file paths")
        relative = normalized
        path = self.workspace / relative
        if any(part.is_symlink() for part in [path, *path.parents] if part != self.workspace.parent):
            raise ValueError("Symlink task paths are not allowed")
        if not path.resolve().is_relative_to(self.workspace):
            raise ValueError("Task path escapes workspace")
        if writing:
            from ucagent.util.file_policy import managed_artifact_action
            action = managed_artifact_action(relative, self.agent.managed_artifacts, tree=not creating)
            if action and not allow_managed:
                raise PermissionError(action)
            if relative.split("/")[0] in {".ucagent", ".git"}:
                raise PermissionError("Task outputs cannot overwrite framework state")
            ok, reason = is_file_writeable(relative, self.agent.cfg.get_value("un_write_dirs", []),
                                           self.agent.cfg.get_value("write_dirs", []))
            if not ok:
                raise PermissionError(reason)
        return path

    def submit(self, plan):
        """Validate a complete plan atomically; duplicates never create extra workers."""
        if self.issue:
            raise RuntimeError("Workflow is paused; use recovery before submitting work")
        self.execution_gate()
        plan = TaskPlan.model_validate(plan)
        fingerprint = plan.model_dump_json(exclude={"planning_token"})
        with self._cv:
            if self.planning is not None:
                self.validate_planning(plan.planning_token, submitting=True)
            elif plan.planning_token is not None or self._workflow_lock.locked():
                raise PermissionError("No planning turn is accepting plans")
            if self._closed:
                raise RuntimeError("Multi-agent service is closing")
            if self.issue:
                raise RuntimeError("Workflow is paused; use the recovery controls before submitting work")
            previous_plan = self.plans.get(plan.plan_id) or self.past_plans.get(plan.plan_id)
            if previous_plan is not None:
                if previous_plan["fingerprint"] != fingerprint:
                    raise ValueError("plan_id already exists with different contents")
                return self.status(plan.plan_id)
            if self._validating:
                raise RuntimeError("Stage acceptance is in progress")
            submission_target = self._pending_scope_submission()
            _, default_steps = self.driver.resolve_scope(self.settings.delegation_scope)
            if default_steps and plan.scope in {"stage", "task"} and not (plan.scope_reason or "").strip():
                raise ValueError("Current work belongs to a stage subtree. Use scope=auto for continuous substages "
                                 "in one worker; stage/task requires scope_reason for intentional narrowing. "
                                 "scope=task has no Check, ListSkill, SetSkillUsage or stage journal tools.")
            split = plan.scope == "task"
            if not split and len(plan.tasks) != 1:
                raise ValueError("Multiple tasks require scope=task and explicit non-conflicting file outputs")
            if submission_target is not None:
                if split:
                    raise ValueError("The completed subtree still needs its aggregate submission; use scope=auto with one task.")
                for field in ("inputs", "outputs", "contract", "resources"):
                    value = getattr(plan.tasks[0], field)
                    if value and value != getattr(submission_target.spec, field):
                        raise ValueError("Aggregate submission preserves the original task artifacts and resources; "
                                         "omit these fields or repeat their original values.")
            active = [r for r in self.records.values() if r.lease is self.driver.active_lease]
            if active and (not split or any(not r.split for r in active)):
                raise RuntimeError("A stage/subtree delegation already owns this stage")
            ids = [t.id for t in plan.tasks]
            if len(set(ids)) != len(ids):
                raise ValueError("Task ids must be unique within a plan")
            specs = {t.id: t for t in plan.tasks}
            for task in plan.tasks:
                if task.id in task.depends_on or set(task.depends_on) - set(ids):
                    raise ValueError("Task dependencies must reference other tasks in the plan")
            pending = set(ids)
            while pending:
                ready = {key for key in pending if not (set(specs[key].depends_on) & pending)}
                if not ready:
                    raise ValueError("Task dependencies contain a cycle")
                pending -= ready
            resolved = []
            outputs = {p for r in active for p in r.spec.outputs}
            active_inputs = {p for r in active for p in r.spec.inputs}
            active_outputs = set(outputs)
            for task in plan.tasks:
                current = self.agent.stage_manager.get_current_stage()
                role_name = (task.role or (submission_target.spec.role if submission_target is not None else None)
                             or self.settings.stage_roles.get(getattr(current, "name", "")) or self.settings.default_role)
                task.role = role_name
                if role_name not in self.settings.roles:
                    raise ValueError(f"Unknown role {role_name}; available: {list(self.settings.roles)}")
                role = self.settings.roles[role_name]
                if split:
                    if not task.outputs:
                        raise ValueError("Split tasks require explicit file outputs")
                    contract = self.settings.task_contracts.get(task.contract)
                    if task.contract is not None and contract is None:
                        raise ValueError("Unknown workflow-authored task contract")
                    if contract is not None:
                        if contract.allowed_roles and role_name not in contract.allowed_roles:
                            raise PermissionError("Role is not allowed by the task contract")
                        if set(task.outputs) != {rule.path for rule in contract.rules}:
                            raise ValueError("Task outputs must exactly match the trusted contract")
                    # Configured artifact rules remain mandatory even when the planner
                    # omits a contract reference. Model-authored tasks cannot weaken them.
                    for configured in self.settings.task_contracts.values():
                        if set(task.outputs) & {rule.path for rule in configured.rules}:
                            if configured.allowed_roles and role_name not in configured.allowed_roles:
                                raise PermissionError("Role is not allowed by the output contract")
                for artifact in task.inputs + task.outputs:
                    path = self.path(artifact, writing=artifact in task.outputs, allow_managed=not split)
                    if has_magic(artifact) or path.is_dir():
                        raise ValueError("Task inputs/outputs require concrete file paths, not globs or directories: "
                                         f"{artifact}. Use FindFiles/PathList and list exact files; "
                                         "stage/auto outputs may be omitted when the stage Checker owns them.")
                for output in task.outputs:
                    if output in active_inputs:
                        raise ValueError("Cross-plan input/output conflicts require one explicit dependency plan")
                    if any(output == other or output.startswith(other + "/") or other.startswith(output + "/")
                           for other in outputs):
                        raise ValueError("Task output ownership conflicts with another task")
                    outputs.add(output)
                for source in task.inputs:
                    self.path(source)
                    if source in active_outputs:
                        raise ValueError("Cross-plan input producers require one explicit dependency plan")
                resolved.append((task, role))
            # A producer must be an explicit ancestor, not merely queued before its consumer.
            for task in plan.tasks:
                ancestors = set(task.depends_on)
                todo = list(ancestors)
                while todo:
                    for dep in specs[todo.pop()].depends_on:
                        if dep not in ancestors:
                            ancestors.add(dep)
                            todo.append(dep)
                for producer in plan.tasks:
                    if (producer.id != task.id and set(task.inputs) & set(producer.outputs)
                            and producer.id not in ancestors):
                        raise ValueError("An input producer must be an explicit task dependency")
            current = self.agent.stage_manager.get_current_stage()
            budget_root = current
            while getattr(budget_root, "parent", None) is not None:
                budget_root = budget_root.parent
            revision_key = self.stage_key(current)
            budget_key = self.stage_key(budget_root)
            revision = self._scope_revisions.get(revision_key, 0)
            revision_limit = self.supervisor_limit("planning_revisions")
            if revision_limit > 0 and revision >= revision_limit:
                raise self.interrupt_budget("planning_revisions", revision, revision_limit)
            scope_root, _ = self.driver.resolve_scope(self.settings.delegation_scope if plan.scope == "auto" else plan.scope)
            for task, role in resolved:
                target = tuple(sorted(task.outputs)) if split else ("stage", self.stage_key(scope_root))
                identity = json.dumps([budget_key, target], separators=(",", ":"))
                existing = self._task_budgets.get((budget_key, target))
                history = (submission_target.budget.recovery_history if submission_target is not None else
                           existing.recovery_history if existing else self.past_budgets.get(identity, {}).get("recovery_history", []))
                self.validate_recovery_plan(task, history)
            if submission_target is not None:
                self._queue_missing_submission(submission_target, plan=plan)
                self.plans[plan.plan_id]["fingerprint"] = fingerprint
                lease = self.plans[plan.plan_id]["lease"]
            else:
                lease = self.driver.active_lease or self.driver.acquire(
                    self.settings.delegation_scope if plan.scope == "auto" else plan.scope)
            self._totals["plans"] += 1
            self._totals["tasks"] += len(resolved)
            self._scope_revisions[revision_key] = revision + 1
            if submission_target is None:
                self.plans[plan.plan_id] = {"fingerprint": fingerprint, "state": "running", "lease": lease,
                                            "validation": None, "tasks": [], "task_refs": {}}
                for task, role in resolved:
                    key = self.allocate_worker_id(revision_key)
                    target = tuple(sorted(task.outputs)) if split else ("stage", self.stage_key(lease.root))
                    budget_identity = json.dumps([budget_key, target], separators=(",", ":"))
                    if (budget_key, target) not in self._task_budgets:
                        saved_budget = copy.deepcopy(self.past_budgets.get(budget_identity, {}))
                        if saved_budget.get("deadline") is not None:
                            saved_budget["deadline"] += time.monotonic() - self.budget_clock()
                        self._task_budgets[(budget_key, target)] = TaskBudget(**saved_budget)
                    budget = self._task_budgets[(budget_key, target)]
                    record = TaskRecord(key, task, plan.plan_id, lease, split, role,
                                        stage_index=revision_key, budget=budget,
                                        display_name=f"{revision_key + 1}-{current.name}-{self._worker_sequences[revision_key]}")
                    self.records[key] = record
                    self.plans[plan.plan_id]["tasks"].append(key)
                    self.plans[plan.plan_id]["task_refs"][task.id] = key
            self._ensure_scheduler()
            if self.planning is not None:
                self.planning["submitted"] = plan.plan_id
            self._archive_finished_plans(keep=plan.plan_id)
            self.emit("plan_submitted", plan_id=plan.plan_id, scope=plan.scope,
                      scope_root=lease.root.name, substages=[step.name for step in lease.steps])
            return self.status(plan.plan_id)

    def _archive_finished_plans(self, *, keep):
        """Archive drained, unreferenced plans before releasing their execution objects."""
        retiring = [name for name, plan in self.plans.items() if name != keep and plan["state"] != "running"
                    and all(self.records[key].worker is None
                            and (self.records[key].thread is None or not self.records[key].thread.is_alive())
                            and (not self.issue or self.issue.get("task_id") != key)
                            for key in plan["tasks"])]
        for name in retiring:
            plan = self.plans[name]
            rows = self.status(name)["tasks"]
            for row in rows:
                record = self.records[row["task_id"]]
                self._store_worker(record, row)
            self.past_plans[name] = {key: copy.deepcopy(value) for key, value in plan.items() if key != "lease"}
        retained = {id(record.budget) for record in self.records.values() if record.plan_id not in retiring}
        old_budgets = [key for key, budget in self._task_budgets.items() if id(budget) not in retained]
        now = self._paused_at if self._paused_at is not None else time.monotonic()
        for key in old_budgets:
            data = asdict(self._task_budgets[key])
            if data["deadline"] is not None:
                data["deadline"] = self.budget_clock() + data["deadline"] - now
            self.past_budgets[json.dumps(key, separators=(",", ":"))] = data
        self.history_db.flush()
        for name in retiring:
            for key in self.plans[name]["tasks"]:
                del self.records[key]
                self._restored_workers.pop(key, None)
                self._restored_worker_budgets.pop(key, None)
            del self.plans[name]
        for key in old_budgets:
            del self._task_budgets[key]

    def _store_worker(self, record, row=None):
        """Persist a final worker once its detached display is available."""
        if row is None:
            row = next(item for item in self.status(record.plan_id)["tasks"] if item["task_id"] == record.key)
        saved = {**row, "display_state": copy.deepcopy(record.display_state),
                 "client_id": self.agent.cfg.get_value("agent_run.client_id", "") or "",
                 "result": copy.deepcopy(record.result)}
        key = saved["client_id"] + "/" + record.key
        if self.past_workers.get(key) != saved:
            self.past_workers[key] = saved

    def worker_updates(self, after=0):
        """Export a bounded acknowledged page of final worker views for the Master archive."""
        with self._cv, self.history_db.lock:
            after = max(after, self.history_meta.get("export", {}).get("cursor", 0))
            rows = self.history_db.connection.execute(
                "SELECT seq,key FROM changes WHERE collection='workers' AND seq>? ORDER BY seq LIMIT 20",
                (after,)).fetchall()
            workers = []
            for sequence, key in rows:
                row = self.past_workers[key]
                view = {**copy.deepcopy(row.get("display_state", {})),
                        **{field: copy.deepcopy(row.get(field)) for field in
                           ("client_id", "plan_id", "stage_index", "attempt", "artifacts", "budget", "role", "display_name", "warnings")},
                        "worker_id": row["task_id"], "status": row["state"], "role": "sub",
                        "summary": str(row.get("summary") or "")[:4000],
                        "error": str(row.get("error") or "")[:2000]}
                workers.append(view)
            return {"workers": workers, "cursor": rows[-1][0] if rows else after,
                    "has_more": len(rows) == 20}

    def acknowledge_workers(self, cursor):
        """Persist only a Master-confirmed export position so a relaunch does not replay all history."""
        with self._cv:
            previous = self.history_meta.get("export", {}).get("cursor", 0)
            if cursor > previous:
                self.history_meta["export"] = {"cursor": cursor}
                self.history_db.flush()

    def history(self, kind, after="", limit=20, entry_id=None):
        """Expose paged durable history without retaining it in planning state."""
        collections = {"workers": self.past_workers, "plans": self.past_plans,
                       "instructions": self.past_instructions, "recovery": self.past_recovery}
        if kind not in collections or not 1 <= limit <= 100:
            raise ValueError("Invalid history kind or page limit")
        collection = collections[kind]
        if entry_id is not None:
            if entry_id not in collection:
                raise ValueError("History entry not found; inspect a history page first")
            return {"entry_id": entry_id, "entry": copy.deepcopy(collection[entry_id])}
        keys = list(collection.keys_where(after=after, limit=limit + 1))
        rows = [{"entry_id": key, **{field: str(collection[key][field])[:2000] for field in
                 ("state", "summary", "plan_id", "task_id", "message", "action") if field in collection[key]}}
                for key in keys[:limit]]
        return {"entries": rows, "cursor": keys[min(len(keys), limit) - 1] if keys else after,
                "has_more": len(keys) > limit}

    def worker_history_page(self, *, after="", limit=50, plan_id=None):
        """Read a bounded page of archived worker display records."""
        if not 1 <= limit <= 100:
            raise ValueError("Worker history page limit must be between 1 and 100")
        keys = list(self.past_workers.keys_where(after=after, limit=limit + 1, **({"owner": plan_id} if plan_id else {})))
        return {"workers": [copy.deepcopy(self.past_workers[key]) for key in keys[:limit]], "has_more": len(keys) > limit,
                "cursor": keys[min(len(keys), limit) - 1] if keys else after}

    def status(self, plan_id=None):
        """Return detached public state without leaking role connection configuration."""
        with self._cv:
            if plan_id is not None and plan_id not in self.plans:
                plan = self.past_plans.get(plan_id)
                if plan is None:
                    raise ValueError("Unknown plan_id")
                page = self.worker_history_page(plan_id=plan_id)
                return {"plans": {plan_id: copy.deepcopy(plan)}, "tasks": page["workers"],
                        "cursor": page["cursor"], "has_more": page["has_more"], "running": self._running,
                        "workflow_state": self.workflow_state}
            plans = {key: {"state": value["state"], "validation": value["validation"],
                            "tasks": list(value["tasks"]), "task_refs": dict(value["task_refs"])} for key, value in self.plans.items()
                     if plan_id is None or key == plan_id}
            tasks = [{"task_id": r.key, "plan_id": r.plan_id, "task_ref": r.spec.id, "display_name": r.display_name,
                      "stage_index": r.stage_index, "state": r.state, "attempt": r.attempt,
                      "instruction": r.spec.instruction,
                      "summary": (r.result or {}).get("summary"), "artifacts": dict(r.artifacts),
                      "issue": (r.result or {}).get("issue"),
                      "execution_issue": copy.deepcopy(r.execution_issue),
                      "batch_progress": r.batch_progress,
                      "validation": copy.deepcopy(r.validation),
                      "recovery_history": copy.deepcopy(r.budget.recovery_history[-5:]),
                      "evidence": list(r.tool_evidence[-10:]),
                      "error": r.error, "warnings": copy.deepcopy(r.warnings), "role": r.spec.role or self.settings.default_role,
                      "budget": r.budget_status(self.settings.limits),
                      "activity": r.activity or (r.worker.backend.requests.status() if r.worker is not None
                          and getattr(r.worker.backend, "requests", None) is not None else None)}
                     for r in self.records.values() if plan_id is None or r.plan_id == plan_id]
            return {"plans": plans, "tasks": tasks, "running": self._running,
                    "max_subagents": self.settings.max_subagents, "workflow_state": self.workflow_state,
                    "planning": self.planning is not None, "recovery": self.recovery_status(),
                    "metrics": {**self._totals, "hot_plans": len(self.plans), "hot_tasks": len(self.records),
                                "planning_turns": sum(self._planning_turns.values())},
                    "events": list(self._events[-30:])}

    def worker_snapshots(self, worker_id=None):
        """Capture scheduler facts and display data from the same worker attempt without locking file scans."""
        from .view import scope_mission, WorkerSnapshotChanged
        for _ in range(3):
            with self._cv:
                if worker_id is not None and worker_id not in self.records:
                    raise KeyError(worker_id)
                plan_id = self.records[worker_id].plan_id if worker_id is not None else None
                rows = self.status(plan_id)["tasks"]
                records = [(row, self.records[row["task_id"]], self.records[row["task_id"]].worker,
                            copy.deepcopy(self.records[row["task_id"]].display_state))
                           for row in rows if worker_id is None or row["task_id"] == worker_id]
            views = {}
            for row, record, worker, saved in records:
                view = worker.display.snapshot() if worker is not None else saved
                if not view:
                    view = {"mission": scope_mission(self.agent.stage_manager,
                        (record.lease.root, *record.lease.steps), time_costs={}), "tools": [], "changed_files": [],
                        "statistics": {}, "backend": record.role.backend}
                views[record.key] = {**view, **row}
            with self._cv:
                if all(self.records.get(record.key) is record and record.attempt == row["attempt"]
                       and record.state == row["state"] and record.worker is worker
                       for row, record, worker, _ in records):
                    return views
        raise WorkerSnapshotChanged("Sub execution changed during capture; refresh task status.")

    def wait(self, plan_id, timeout=30):
        """Provide bounded event waiting for MCP clients, never an unbounded tool call."""
        if not 0 <= timeout <= 60:
            raise ValueError("Wait timeout must be between 0 and 60 seconds")
        deadline = time.monotonic() + timeout
        with self._cv:
            if plan_id not in self.plans:
                return self.status(plan_id)
            # The scheduler waits for the planner response to drain before starting workers.
            # A wait from that same MCP turn must return the queue state immediately.
            while (self.plans[plan_id]["state"] == "running" and not self.yielded()
                   and time.monotonic() < deadline):
                self._cv.wait(deadline - time.monotonic())
            return self.status(plan_id)

    def cancel(self, plan_id, *, stop_workflow=True):
        """Request cancellation while retaining running slots until actual teardown."""
        with self._cv:
            if plan_id not in self.plans:
                raise ValueError("Unknown plan_id")
            cancelled = False
            for key in self.plans[plan_id]["tasks"]:
                r = self.records[key]
                if r.state not in TERMINAL and not r.cancel.is_set():
                    cancelled = True
                    r.cancel.set()
                    r.state = "cancelled" if r.state == "queued" else "cancelling"
                    if r.worker is not None and callable(getattr(r.worker.backend, "cancel", None)):
                        r.worker.backend.cancel()
            if cancelled and stop_workflow and self._workflow_lock.locked():
                self._workflow_stop.set()
            if cancelled:
                self.emit("plan_cancel_requested", plan_id=plan_id)
            return self.status(plan_id)

    def has_active(self):
        """Include validation and workflow driving in runtime shutdown decisions."""
        with self._cv:
            return (self._running > 0 or self._validating or self._workflow_lock.locked()
                    or self.workflow_state == "running"
                    or any(p["state"] == "running" for p in self.plans.values()))

    @property
    def execution_state(self):
        """Project workflow scheduling into execution facts for the runtime and its views."""
        with self._cv:
            # A submitted MCP plan interrupts its planning turn, not the workflow.
            stopping = self.agent._need_break or self._workflow_stop.is_set()
            if self.has_active():
                return "pausing" if stopping else "running"
            if self.workflow_state in {"idle", "waiting_plan", "paused"} and stopping:
                return "paused"
            return {"waiting_plan": "idle", "needs_attention": "waiting_human"}.get(
                self.workflow_state, self.workflow_state)

    def close(self, timeout=5):
        """Cancel and join workers; report pending owners instead of releasing live state."""
        deadline = time.monotonic() + timeout
        with self._cv:
            self._closed = True
            for name, plan in self.plans.items():
                if plan["state"] == "running":
                    self.cancel(name)
            self._cv.notify_all()
        thread = self._scheduler
        if thread and thread is not threading.current_thread():
            thread.join(max(0, deadline - time.monotonic()))
        workflow = self.workflow_thread
        if workflow and workflow is not threading.current_thread():
            workflow.join(max(0, deadline - time.monotonic()))
        with self._cv:
            closed = not self.has_active()
            if (closed and self.issue is None and self.workflow_state not in {"completed", "handoff"}
                    and (self._totals["plans"] or self._instruction or self.agent.stage_manager.stage_index)):
                latest = next(reversed(self.plans.values()), None)
                target = (latest["tasks"][0] if latest and latest["state"] != "completed"
                          and len(latest["tasks"]) == 1 else self._pending_submission)
                self.set_issue("operator", "Execution was stopped.", "Continue the saved work when ready.", task_id=target)
            return {"closed": closed}

    def drain(self):
        """Retain prepared resources until every outstanding worker has actually stopped."""
        while not self.close(timeout=1)["closed"]:
            pass

    def _ensure_scheduler(self):
        """Start the shared queue for both ordinary admission and recovered submissions."""
        if self._scheduler is None or not self._scheduler.is_alive():
            self._scheduler = threading.Thread(target=self._schedule, name="ucagent-task-queue", daemon=True)
            self._scheduler.start()

    def _schedule(self):
        """Reserve slots under one lock and never hold it during model/checker work."""
        while True:
            validation = None
            with self._cv:
                # A submitted plan freezes the planner, but its model/tool calls
                # must drain before workers can move the stage or write artifacts.
                if self.planning is not None:
                    self._cv.wait(0.1)
                    continue
                active = [r for r in self.records.values() if r.lease is self.driver.active_lease]
                for r in active:
                    if r.state != "queued":
                        continue
                    deps = [self.records[self.plans[r.plan_id]["task_refs"][d]] for d in r.spec.depends_on]
                    if any(d.state in TERMINAL - {"verified"} for d in deps):
                        r.state, r.error = "waiting_dependency", "Waiting for the prerequisite task to be repaired"
                        continue
                    busy_resources = {name for other in active if other.state in {"running", "submitted", "cancelling"}
                                      for name in other.spec.resources}
                    if self._running >= self.settings.max_subagents or set(r.spec.resources) & busy_resources:
                        continue
                    if not all(d.state == "verified" for d in deps):
                        continue
                    if r.budget.attempts >= self.worker_limit(r, "task_max_attempts"):
                        r.budget_error = self.interrupt_budget("task_max_attempts", r.budget.attempts,
                                                              self.worker_limit(r, "task_max_attempts"), r.key)
                        r.state = "needs_attention"
                        continue
                    self._running += 1
                    r.budget.attempts += 1
                    self._totals["worker_starts"] += 1
                    r.state, r.attempt = "running", r.attempt + 1
                    r.result, r.error = None, None
                    r.warnings = []
                    r.validation = None
                    r.display_state = {}
                    r.started = time.monotonic()
                    # A zero timeout disables the logical-task deadline. A configured
                    # positive fuse is absolute and is not reset by repair attempts.
                    worker_timeout = self.worker_limit(r, "worker_timeout_seconds")
                    if r.deadline is None and worker_timeout > 0:
                        r.deadline = r.started + worker_timeout
                    r.thread = threading.Thread(target=self._execute, args=(r,), name=f"worker-{r.key}", daemon=True)
                    r.thread.start()
                    self.emit("task_started", task_id=r.key, role=r.spec.role, attempt=r.attempt)
                if active and not self._running and all(r.state in TERMINAL for r in active):
                    self._validating = True
                    validation = active
                elif self._closed and not self._running:
                    return
                else:
                    self._cv.wait(0.1)
            if validation is not None:
                with self.agent.stage_manager.progress_update():
                    self._accept_scope(validation)

    def _execute(self, record):
        """Attribute the worker's whole lifetime, including construction and teardown logs."""
        from .view import worker_output
        with self.worker_output_context(), worker_output(self.agent, record):
            attempt = record.attempt
            try:
                self._execute_worker(record)
            finally:
                from ucagent.util.log import close_worker_logs
                close_worker_logs(record.key, attempt)

    def warn_worker(self, record, step, error):
        """Persist a nonessential worker failure separately from submitted and validated evidence."""
        entry = {"step": step, "message": str(error)[:2000]}
        with self._cv:
            if entry in record.warnings:
                return
            record.warnings.append(entry)
        warning(f"Sub {record.key} warning ({step}): {entry['message']}")

    def _execute_worker(self, record):
        """Retain capacity through construction, tool draining, and runner teardown."""
        from .worker import WorkerSession
        worker = timer = None
        state, error, error_type = "failed", "Worker did not start", None
        try:
            record.inputs = {name: hashlib.sha256(self.path(name).read_bytes()).hexdigest()
                             for name in record.spec.inputs}
            worker = WorkerSession(self, record)
            record.worker = worker
            if record.deadline is not None:
                timer = threading.Timer(max(0, record.deadline - time.monotonic()), worker.timeout)
                timer.daemon = True
                timer.start()
            try:
                worker.run(self.runner_factory)
            finally:
                # MCP requests can outlive a disconnected process. Drain the task
                # lock before accepting artifacts or releasing its execution slot.
                worker.close()
            if record.cancel.is_set():
                raise RuntimeError(record.error or "Task cancelled")
            if record.result is None:
                raise RuntimeError("Worker exited without SubmitTaskResult")
            if record.result.get("status") == "needs_attention":
                raise RuntimeError("Worker needs attention: " + record.result["summary"])
            # Tool ownership restricts generic writes, not authorized publisher updates.
            # Split input-only artifacts and workflow-protected inputs remain immutable.
            for name, digest in record.inputs.items():
                if record.split:
                    if name in record.spec.outputs:
                        continue
                else:
                    try:
                        self.path(name, writing=True, allow_managed=True)
                    except PermissionError:
                        pass
                    else:
                        continue
                if hashlib.sha256(self.path(name).read_bytes()).hexdigest() != digest:
                    raise RuntimeError("Input artifact changed while the task was running")
            contents = {name: worker.artifact_path(name).read_bytes() for name in record.spec.outputs}
            if record.split:
                if any(not content for content in contents.values()):
                    raise ValueError("Split task outputs must be nonempty files")
                rules = [rule for contract in self.settings.task_contracts.values()
                         for rule in contract.rules if rule.path in contents]
                for rule in rules:
                    content = contents[rule.path]
                    if len(content) < rule.min_bytes:
                        raise ValueError(f"Task contract failed: {rule.path} is too small")
                    if rule.contains and not all(word in content.decode("utf-8") for word in rule.contains):
                        raise ValueError(f"Task contract failed: missing required text in {rule.path}")
                    if rule.json_keys is not None:
                        data = json.loads(content)
                        if not isinstance(data, dict) or set(rule.json_keys) - data.keys():
                            raise ValueError(f"Task contract failed: required JSON keys in {rule.path}")
            if worker.isolated:
                with self.driver.ownership():
                    for name, baseline in worker.output_baselines.items():
                        target = self.path(name, writing=True)
                        current = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
                        if current != baseline:
                            raise RuntimeError("Output changed externally before isolated task publication")
                    for name, content in contents.items():
                        target = self.path(name, writing=True)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        temporary = target.with_name(target.name + "." + uuid4().hex + ".tmp")
                        try:
                            temporary.write_bytes(content)
                            if target.exists():
                                temporary.chmod(stat.S_IMODE(target.stat().st_mode))
                            os.replace(temporary, target)
                        finally:
                            temporary.unlink(missing_ok=True)
            record.artifacts = {name: hashlib.sha256(content).hexdigest() for name, content in contents.items()}
            state, error = "verified", None
        except Exception as exc:
            state, error, error_type = "failed", str(exc), type(exc).__name__
        finally:
            if timer is not None:
                timer.cancel()
            if worker is not None:
                try:
                    record.display_state = worker.display.snapshot(final=True)
                except Exception as display_error:
                    self.warn_worker(record, "display", display_error)
            if worker is not None and not worker.closed:
                try:
                    worker.close()
                except Exception as exc:
                    state, error, error_type = "failed", f"Worker cleanup failed: {exc}", type(exc).__name__
            with self._cv:
                record.state, record.error = state, error
                if record.budget_error is not None or record.execution_issue is not None:
                    record.state = "needs_attention"
                elif record.cancel.is_set():
                    record.state = "cancelled"
                elif (record.result or {}).get("status") == "needs_attention":
                    record.state = "needs_attention"
                # Construction/input failures have no running session to repair by retrying.
                elif (state == "failed" and worker is not None and not record.batch_advanced
                      and not any(row["task_id"] == record.key and row["attempt"] == record.attempt
                                  for row in record.budget.recovery_history)
                      and not getattr(self.agent, "_need_human", False)
                      and (record.result or {}).get("status") != "needs_attention"
                      and record.budget.attempts < self.worker_limit(record, "task_max_attempts")
                      and (record.deadline is None or time.monotonic() < record.deadline)):

                    record.feedback = error
                    record.state = "queued"
                elif (state == "failed" and record.batch_advanced
                      and not getattr(self.agent, "_need_human", False)
                      and (record.result or {}).get("status") != "needs_attention"
                      and record.budget.attempts < self.worker_limit(record, "task_max_attempts")
                      and (record.deadline is None or time.monotonic() < record.deadline)):
                    self.emit("task_retry_suppressed", task_id=record.key,
                              reason="batch_advanced", batch_progress=record.batch_progress)
                record.worker = None
                record.activity = None
                self._running -= 1
                self.emit("task_finished", task_id=record.key, state=record.state, attempt=record.attempt,
                          stage_index=self.agent.stage_manager.stage_index,
                          budget=record.budget_status(self.settings.limits),
                          **({"error": error, "error_type": error_type} if error else {}))

    def _accept_scope(self, records):
        """Recheck artifact digests and complete once all writers have stopped."""
        lease = records[0].lease
        result = {"complete": False, "error": "One or more delegated tasks did not pass"}
        try:
            if not self._closed and all(r.state == "verified" and not r.cancel.is_set() for r in records):
                for r in records:
                    for name, digest in r.artifacts.items():
                        if hashlib.sha256(self.path(name).read_bytes()).hexdigest() != digest:
                            raise ValueError("Output changed after task validation")
                timeout = max(self.agent.cfg.get_value("agent.call_time_out", 300),
                              *(r.result.get("timeout", 0) for r in records))
                result = self.driver.finish(lease, timeout,
                    summaries=[r.result["summary"] for r in records],
                    stage_args=records[0].result.get("stage_args") if len(records) == 1 else None)
                for record in records:
                    self.observe_batch_progress(record, result)
                if (result.get("complete") and self.handoff is not None
                        and all(stage.is_completed() or stage.is_skipped() for stage in self.agent.stage_manager.stages)):
                    self.handoff.record_artifacts()
        except Exception as exc:
            result = {"complete": False, "error": str(exc)}
        from .view import scope_mission
        with self._cv:
            for record in records:
                mission = record.display_state.get("mission", {})
                indices = {row["index"] for row in mission.get("stages", [])}
                stage_times = {row["index"]: row.get("time_cost_seconds", 0.0)
                               for row in mission.get("stages", [])}
                record.display_state = {**record.display_state, "mission": scope_mission(
                    self.agent.stage_manager,
                    [stage for i, stage in enumerate(self.agent.stage_manager.stages) if i in indices],
                    time_costs=stage_times)}
            retry_eligible = (not result.get("complete") and not self._closed
                              and not getattr(self.agent, "_need_human", False)
                              and all(r.state == "verified" and r.budget.attempts < self.worker_limit(r, "task_max_attempts")
                                      and (r.deadline is None or time.monotonic() < r.deadline) for r in records))
            retry = retry_eligible and not any(r.batch_advanced for r in records)
            if retry:
                # Parent repair is a new bounded attempt on the same lease. The
                # worker may repair the parent but still cannot complete it.
                if self.agent.stage_manager.get_current_stage() is lease.root:
                    lease.steps = ()
                for r in records:
                    r.state, r.feedback = "queued", result
            else:
                if retry_eligible and any(r.batch_advanced for r in records):
                    self.emit("task_retry_suppressed", task_id=records[0].key,
                              reason="batch_advanced", batch_progress=records[0].batch_progress)
                for name in {r.plan_id for r in records}:
                    self.plans[name]["state"] = ("completed" if result.get("complete") else
                        "waiting_human" if getattr(self.agent, "_need_human", False) else
                        "needs_attention" if any(r.state == "needs_attention" for r in records) else "failed")
                    self.plans[name]["validation"] = result
                self.driver.release(lease)
                if not self._workflow_lock.locked():
                    self.workflow_state = "waiting_plan" if result.get("complete") else self.plans[records[0].plan_id]["state"]
            self._validating = False
            self.emit("scope_validated", complete=bool(result.get("complete")), retry=retry)

    def planning_context(self):
        """Describe actual stage requirements, role capabilities and current planning ownership."""
        with self._cv:
            current = self.agent.stage_manager.get_current_stage()
            root, steps = self.driver.resolve_scope(self.settings.delegation_scope)
            pending = self._pending_scope_submission()
            return {"pending_submission": ({"task_id": pending.key, "scope_root": pending.lease.root.name,
                        "inputs": pending.spec.inputs, "outputs": pending.spec.outputs,
                        "next_action": "Resolve the reported issue, then use SubAgentTool with one scope=auto task "
                                       "to submit the completed subtree's aggregate result. Original artifacts and "
                                       "spent budget are retained; no new stage or file work is allowed."} if pending else None),
                    "delegation": {
                        "default_scope": self.settings.delegation_scope,
                        "root": root.title_short() if root is not None else None,
                        "remaining_substages": [{"name": step.name, "title": step.title()} for step in steps],
                        "narrow_scope_requires_reason": bool(steps),
                        "scope_tools": {
                            "auto/subtree": "One worker handles the listed substages and follows the workflow's own checks. "
                                            "Finish file review before completing the last substage. Once scope_done=true, "
                                            "submit the result directly; any parent checks run separately.",
                            "stage": "One worker checks all batches of the current step, records required Skill evidence "
                                     "and a journal, then calls SubmitTaskResult.",
                            "task": "Independent file artifacts only; no Check, Skill or stage journal tools."}},
                    "handoff": self.handoff.context(self.planning["token"] if self.planning and self.planning.get("handoff") else None) if self.handoff else None,
                    "stage": self.agent.stage_manager.get_current_tips() if current is not None else None,
                    "stage_index": self.agent.stage_manager.stage_index,
                    "stage_name": getattr(current, "name", None),
                    "planning_token": self.planning["token"] if self.planning else None,
                    "max_subagents": self.settings.max_subagents,
                    "default_role": self.settings.default_role,
                    "stage_roles": dict(self.settings.stage_roles),
                    "roles": {name: {"description": role.description, "backend": role.backend,
                                     "allowed_tools": sorted(set(role.allowed_tools) & self.agent.multi_agent_business_names)}
                              for name, role in self.settings.roles.items()},
                    "write_dirs": self.agent.cfg.get_value("write_dirs", []),
                    "un_write_dirs": self.agent.cfg.get_value("un_write_dirs", []),
                    "requirement_checks": sorted(self.requirement_checks.checks),
                    "user_instruction": self._instruction,
                    "task_contracts": {name: contract.model_dump()
                                       for name, contract in self.settings.task_contracts.items()},
                    "split_policy": "Independent file tasks may declare outputs without a named contract. "
                                    "Configured output rules and final stage Checker remain mandatory. "
                                    "Tests and shared protocol state require exclusive scope. "
                                    "Continuous subtree steps use auto/subtree, not separate stage plans."}

    def validate_handoff(self, token):
        """Authorize only the active completed Super's explicit handoff turn."""
        turn = self.planning
        if turn and turn.get("handoff") and turn["submitted"]:
            if (self._closed or self.agent._need_break or self._workflow_stop.is_set()
                or (turn["deadline"] is not None and time.monotonic() >= turn["deadline"])):
                raise PermissionError("Supervisor handoff was cancelled or expired")
        else:
            self.validate_planning()
        if (self.handoff is None or not self.planning.get("handoff")
                or self.handoff.run is not self.handoff.chain.current
                or token != self.planning["token"]):
            raise PermissionError("Use the current Super handoff transition_token")
        if self.planning["paused"]:
            raise PermissionError("Handoff turn is paused")

    def list_workflows(self):
        """List trusted candidate metadata without loading tools into this Agent."""
        if self.handoff is None:
            raise RuntimeError("Workflow handoff runtime is not attached")
        return self.handoff.chain.candidates(self.handoff.run)

    def workflow_transition_status(self):
        """Provide detached chain status for this run's control endpoint."""
        if self.handoff is None:
            raise RuntimeError("Workflow handoff runtime is not attached")
        return self.handoff.chain.view()

    def request_next_workflow(self, **arguments):
        """Accept a structured peer request and yield without starting a candidate inline."""
        from ucagent.core.workflow.contracts import NextWorkflow
        request = NextWorkflow.model_validate(arguments)
        with self._cv:
            self.validate_handoff(request.transition_token)
            result = self.handoff.chain.accept(self.handoff.run, request)
            self.planning["submitted"] = result["transition_id"]
            return result

    def complete_workflow_chain(self, **arguments):
        """Record a final Super decision after real business acceptance."""
        from ucagent.core.workflow.contracts import EndChain
        request = EndChain.model_validate(arguments)
        with self._cv:
            self.validate_handoff(request.transition_token)
            result = self.handoff.chain.accept(self.handoff.run, request)
            self.planning["submitted"] = result["transition_id"]
            return result

    def validate_planning(self, token=None, *, submitting=False):
        """Fence stale callbacks, cancelled turns and extra submissions across both transports."""
        turn = self.planning
        if turn is None:
            raise PermissionError("No active supervisor planning turn")
        if self._pending_execution_issue is not None:
            raise ExecutionCircuitOpen(self._pending_execution_issue["category"])
        if self._closed or self.agent.is_break() or self._workflow_stop.is_set():
            raise PermissionError("Supervisor planning was cancelled")
        if turn["deadline"] is not None and time.monotonic() >= turn["deadline"]:
            limit = self.supervisor_limit("supervisor_timeout_seconds")
            raise self.interrupt_budget("supervisor_timeout_seconds", limit, limit)
        if self.agent.stage_manager.stage_index != turn["stage_index"]:
            raise PermissionError("Stage changed during planning")
        if submitting:
            if (token or PLANNING_OWNER.get()) != turn["token"]:
                raise PermissionError("Use the current CurrentTips planning_token")
            if turn["submitted"] or turn["paused"] or turn["final"]:
                raise PermissionError("Planning turn is no longer accepting a plan")

    def charge_planning_tool(self, action):
        """Bound managed tool calls, including reads, without charging external status polling."""
        with self._cv:
            if self.planning is None:
                return
            if self.planning.get("chat") and action not in {"read", "status", "tips", "roles", "list_workflows", "workflow_transition_status"}:
                raise PermissionError("Chat is read-only; use the workflow controls to change execution")
            owned = PLANNING_OWNER.get() == self.planning["token"]
            if action in {"status", "wait", "cancel", "workflow_transition_status"} and not owned:
                return
            if self.planning["submitted"] and self.planning.get("handoff") and action in {"request_next_workflow", "complete_workflow_chain"}:
                return
            self.validate_planning()
            if self.planning["submitted"] or self.planning["paused"]:
                raise PermissionError("Planning turn already submitted; wait for its result")
            if self.planning.get("handoff"):
                self.handoff.chain.charge(self.handoff.run, "tool_calls")
            self.planning["calls"] += 1
            self.save_state()
            limit = self.supervisor_limit("supervisor_tool_calls")
            if limit > 0 and self.planning["calls"] > limit:
                raise self.interrupt_budget("supervisor_tool_calls", self.planning["calls"], limit)

    def pause_workflow(self, reason, coordination, planning_token=None, kind="input",
                       next_action="Reply with the missing information or decision.", task_id=None,
                       conditions=None, evidence_ids=None, input_request=None):
        """Admit an external wait only after the same factual checks used for Sub reports."""
        from .recovery import IssueReport
        with self._cv:
            handoff = self.planning and self.planning.get("handoff")
            if handoff:
                self.validate_handoff(planning_token or PLANNING_OWNER.get())
            else:
                self.validate_planning(planning_token, submitting=True)
            record = self.records.get(task_id) if task_id else None
            if task_id and (record is None or record.lease.expected_index != self.agent.stage_manager.stage_index
                            or record.state not in TERMINAL):
                raise ValueError("Use a current stopped worker's task_id; recheck stale evidence before pausing.")
            if not conditions:
                raise ValueError("Supply nonempty conditions for a verified necessary external dependency. Continue internally for preferences or implementation difficulty.")
            if not coordination.strip():
                raise ValueError("Explain why authorized internal recovery cannot resolve this problem.")
            report = IssueReport(kind=kind, summary=reason, next_action=next_action,
                                 conditions=conditions or [], evidence_ids=evidence_ids or [], input_request=input_request)
            decision = self.assess_report(report, record)
            if decision["disposition"] != "external":
                raise ValueError(decision["next_action"] +
                                 (" Available roles: " + ", ".join(decision["available_roles"]) if decision.get("available_roles") else ""))
            if handoff:
                self.handoff.chain.state["status"] = "paused"
                self.handoff.chain.save()
            self.planning["paused"] = reason
            self._supervisor_question = decision["next_action"]
            self.set_issue(kind, reason, decision["next_action"], source="super_report", task_id=task_id,
                           conditions=[{key: row[key] for key in ("kind", "value")} for row in decision.get("hard_blockers", [])],
                           checks=decision["checks"], evidence=decision["evidence"],
                           diagnostic={"coordination": coordination, "input_request": report.input_request.model_dump() if report.input_request else None})
            self.emit("supervisor_paused", reason=reason)
            return {"paused": True, "reason": reason}

    def report_stage_issue(self, kind, summary, evidence, next_action, planning_token=None):
        """Publish a bounded advisory for the current stage without changing its execution state."""
        with self._cv:
            self.validate_planning(planning_token, submitting=True)
            stage = self.agent.stage_manager.get_current_stage()
            index = self.agent.stage_manager.stage_index
            key = (index, kind, evidence)
            if key in self._stage_issues:
                return {"reported": True, "duplicate": True, "issue_id": self._stage_issues[key]["id"]}
            issue = {"id": uuid4().hex, "stage_index": index, "stage_name": stage.name, "kind": kind,
                     "summary": summary, "evidence": evidence, "next_action": next_action}
            self._stage_issues[key] = issue
            self.emit("stage_issue", issue=copy.deepcopy(issue))
            return {"reported": True, "issue_id": issue["id"]}

    def stage_issues(self):
        """Expose stage advisories to the owning Global through the session view."""
        with self._cv:
            return copy.deepcopy(list(self._stage_issues.values()))

    def planning_interrupted(self):
        """Stop an overdue model or a command planner immediately after it submits."""
        turn = self.planning
        return bool(self._workflow_stop.is_set() or self._pending_execution_issue is not None or (turn and (self._closed
                    or (turn["deadline"] is not None and time.monotonic() >= turn["deadline"])
                    or (getattr(self.agent.backend, "requires_mcp", False)
                        and (turn["submitted"] or turn["paused"])))))

    def before_backend_turn(self):
        """Charge a supervisor execution turn independently of provider model calls."""
        with self._cv:
            self.validate_planning()
            turn = self.planning
            if turn.get("handoff"):
                self.handoff.chain.charge(self.handoff.run, "backend_turns")
            turn["backend_turns"] = turn.get("backend_turns", 0) + 1
            self.save_state()
            limit = self.supervisor_limit("supervisor_backend_turns")
            if limit > 0 and turn["backend_turns"] > limit:
                raise self.interrupt_budget("supervisor_backend_turns", turn["backend_turns"], limit)

    def before_model(self):
        """Enforce the precise model-call budget when the selected backend exposes it."""
        with self._cv:
            turn = self.planning
            if (turn is None or turn["submitted"] or turn["paused"]
                    or self._pending_execution_issue is not None):
                return {"jump_to": "end"}
            self.validate_planning()
            turn["rounds"] += 1
            self.save_state()
            limit = self.supervisor_limit("supervisor_model_rounds")
            if limit > 0 and turn["rounds"] > limit:
                raise self.interrupt_budget("supervisor_model_rounds", turn["rounds"], limit)
        return None

    def yielded(self):
        """A successful control tool, not provider text, decides whether Super must yield."""
        return bool(self.planning and (self.planning["submitted"] or self.planning["paused"]))

    def plan_turn(self, *, final=False, handoff=False, chat=None):
        """Run one real bounded Super model turn; only its tools may produce a plan."""
        from ucagent.core.backends.blank import BlankBackend
        if isinstance(self.agent.backend, BlankBackend):
            raise ValueError("Automatic multi-agent planning requires a non-blank Super backend; "
                             "an external MCP Super may submit plans through SubAgentTool instead")
        with self._cv:
            if self.planning is not None:
                raise RuntimeError("A supervisor planning turn is already active")
            current = self.agent.stage_manager.get_current_stage()
            key = self.stage_key(current)
            count = self._planning_turns.get(key, 0)
            revision_limit = self.supervisor_limit("planning_revisions")
            if chat is None and revision_limit > 0 and count >= revision_limit:
                raise self.interrupt_budget("planning_revisions", count, revision_limit)
            if chat is None:
                self._planning_turns[key] = count + 1
            timeout = self.supervisor_limit("supervisor_timeout_seconds")
            usage = self._supervisor_usage.get(key, {}) if chat is None else {}
            remaining = usage.get("remaining", timeout if timeout > 0 else None)
            turn = {"token": uuid4().hex, "stage_index": self.agent.stage_manager.stage_index,
                    "deadline": time.monotonic() + remaining if remaining is not None else None, "chat": chat is not None,
                    "backend_turns": usage.get("backend_turns", 0), "rounds": usage.get("rounds", 0),
                    "calls": usage.get("calls", 0), "submitted": None, "paused": None,
                    "final": final or handoff, "handoff": handoff}
            if handoff:
                deadline = self.handoff.run["decision"]["deadline"]
                remaining = self.handoff.chain.settings.decision_limits.timeout_seconds if deadline is None else max(0, deadline - time.time())
                handoff_deadline = time.monotonic() + remaining
                turn["deadline"] = min(turn["deadline"], handoff_deadline) if turn["deadline"] is not None else handoff_deadline
            self.planning = turn
        token = PLANNING_OWNER.set(turn["token"])
        failed = True
        try:
            self.emit("supervisor_started", stage_index=turn["stage_index"], final=final)
            context = {**self.planning_context(), "user_instruction": self._instruction,
                       "operator_guidance": [{"id": row["id"], "message": row["message"][:1000], "truncated": len(row["message"]) > 1000} for row in self.operator_instructions[-10:]],
                       "earlier_guidance": "Use TaskHistory(kind='instructions', entry_id=ID) to read truncated guidance in full before acting; use a history page for earlier guidance when relevant.",
                       "previous_result": self._feedback, "workflow_complete": final or handoff,
                       "phase": "handoff" if handoff else "business",
                       "phase_label": self.agent.cfg.get_value("multi.super.prompts.handoff_label", "Workflow handoff") if handoff else None}
            from .display import planning_message
            prompt = self.agent._default_system_prompt
            if chat is not None:
                prompt = "Answer the user about the current task. This is a read-only conversation: do not dispatch, pause, cancel or advance work. Explain verified facts and distinguish reports from evidence."
                context.update(user_instruction=chat, recovery=self.recovery_status(), phase="chat")
            if handoff:
                prompt += "\n\n" + self.agent.cfg.get_value("multi.super.prompts.handoff", "")
            messages = [self.agent.backend.get_system_message(prompt),
                        self.agent.backend.get_human_message(json.dumps(context, ensure_ascii=False, default=str),
                                                             display_text=planning_message(context))]
            config = self.agent.get_work_config()
            while True:
                self.agent.do_work({"messages": messages}, config)
                if self._pending_budget is not None:
                    raise self._pending_budget
                if self._pending_execution_issue is not None:
                    raise ExecutionCircuitOpen(self._pending_execution_issue["category"])
                if chat is not None or final or turn["submitted"] or turn["paused"] or self.agent.is_break():
                    break
                # A text-only turn does not surrender the planning lease or reset budgets.
                context["continuation"] = ("Choose RequestNextWorkflow, CompleteWorkflowChain or PauseWorkflow." if handoff else
                                           "Continue this planning turn: submit SubAgentTool or PauseWorkflow.")
                messages = [self.agent.backend.get_human_message(
                    json.dumps(context, ensure_ascii=False, default=str), display_text=context["continuation"])]
            if turn["deadline"] is not None and time.monotonic() >= turn["deadline"]:
                limit = self.supervisor_limit("supervisor_timeout_seconds")
                raise self.interrupt_budget("supervisor_timeout_seconds", limit, limit)
            if chat is None and not final and not turn["submitted"] and not turn["paused"] and not self.agent.is_break():
                raise RuntimeError("Super returned without SubAgentTool or PauseWorkflow; no task was dispatched")
            failed = False
            return turn["submitted"]
        finally:
            PLANNING_OWNER.reset(token)
            with self._cv:
                if (failed and turn["deadline"] is not None and time.monotonic() >= turn["deadline"]
                        and not self.agent._need_break):
                    limit = self.supervisor_limit("supervisor_timeout_seconds")
                    self.interrupt_budget("supervisor_timeout_seconds", limit, limit)
                if failed and turn["submitted"] and not handoff:
                    self.cancel(turn["submitted"], stop_workflow=False)
                if chat is None:
                    now = self._paused_at if self._paused_at is not None else time.monotonic()
                    self._supervisor_usage[key] = {"backend_turns": turn.get("backend_turns", 0),
                        "rounds": turn["rounds"], "calls": turn["calls"],
                        "remaining": max(0, turn["deadline"] - now) if turn["deadline"] is not None else None}
                self.planning = None
                self.emit("supervisor_finished", stage_index=turn["stage_index"],
                          backend_turns=turn.get("backend_turns", 0),
                          model_rounds=turn["rounds"] if self.agent.backend.capabilities.model_rounds else None,
                          tool_calls=turn["calls"], failed=failed)

    def start_workflow(self, instruction=None, *, _admitted=False):
        """Start one managed Super loop; MCP clients need not poll to advance it."""
        from ucagent.core.backends.blank import BlankBackend
        if self.issue:
            return self.status()
        if not _admitted:
            self.execution_gate()
        with self._cv:
            if self._closed:
                raise RuntimeError("Multi-agent service is closing")
            if self.issue:
                return self.status()
            if self._workflow_lock.locked() or (self.workflow_thread and self.workflow_thread.is_alive()):
                return self.status()
            if isinstance(self.agent.backend, BlankBackend):
                raise ValueError("StartWorkflow requires a non-blank Super backend; external MCP planners use SubAgentTool")
            if self.agent.is_work_busy():
                raise RuntimeError("A model operation is already active")
            self.agent.set_break(False)
            current = self.agent.stage_manager.get_current_stage()
            if current is not None and current.is_hmcheck_needed() and current.get_hmcheck_state()[0] is True:
                self.agent._need_human = False
            self.workflow_state = "running"
            self.workflow_thread = threading.Thread(target=self.run_workflow, args=(instruction,),
                                                    name="ucagent-supervisor", daemon=True)
            try:
                self.workflow_thread.start()
            except Exception:
                self.workflow_thread = None
                self.workflow_state = "failed"
                raise
            return self.status()

    def run_workflow(self, message=None):
        """Own the Super planning/result loop and retain ownership through model shutdown."""
        if self.issue:
            return self.status()
        self.execution_gate()
        if not self._workflow_lock.acquire(blocking=False):
            raise RuntimeError("A workflow supervisor is already active")
        if self.issue:
            self._workflow_lock.release()
            return self.status()
        try:
            self._workflow_stop.clear()
            if message is not None:
                if self._instruction is None:
                    self._instruction = message
                elif message != self._instruction and message.strip():
                    self.queue_instruction(message)
                if self.handoff is not None:
                    if not self.handoff.chain.state["goal"]:
                        self.handoff.chain.state["goal"] = message
                    elif message != self.handoff.chain.state["goal"]:
                        self.handoff.chain.state["instructions"].append(message)
                    self.handoff.chain.save()
                if self._supervisor_question is not None:
                    self.agent._need_human = False
                    self._supervisor_question = None
            return self._drive_workflow()
        except BudgetExhausted as exc:
            self.pause_for_budget(exc)
            return self.status()
        except Exception as exc:
            if self._pending_budget is not None:
                self.pause_for_budget(self._pending_budget)
                return self.status()
            if self._pending_execution_issue is not None:
                issue = self._pending_execution_issue
                self.set_issue(issue["kind"], issue["summary"], issue["next_action"],
                               source="runtime", category=issue["category"])
                return self.status()
            if not self._closed and (self.agent.is_break() or self._workflow_stop.is_set()):
                self.set_issue("operator", "Execution was interrupted.", "Continue when ready.")
                return self.status()
            self.workflow_state = "paused" if self.agent.is_break() or self._closed or (self.handoff and self.handoff.run["business_status"] == "completed") else "failed"
            if self.handoff:
                self.handoff.chain.state["status"] = "paused"
                self.handoff.chain.save()
            self.emit("workflow_failed", error=str(exc))
            return self.status()
        finally:
            self._workflow_lock.release()
            self.emit("workflow_stopped", state=self.workflow_state)

    def _pending_scope_submission(self):
        """Find a reported interruption after a subtree's last step but before acceptance."""
        latest = next(reversed(self.plans.values()), None)
        if latest is None or latest["state"] != "needs_attention" or len(latest["tasks"]) != 1:
            return None
        record = self.records[latest["tasks"][0]]
        current = self.agent.stage_manager.get_current_stage()
        if (record.split or not (record.result or {}).get("issue") or not record.lease.steps
                or current in record.lease.steps or current is record.lease.root):
            return None
        if all(step.is_completed() or step.is_skipped() for step in record.lease.steps):
            return record
        return None

    def _queue_missing_submission(self, target, *, include_parent=False, plan=None):
        """Finish an interrupted submission after its descendants reached a different scope."""
        current = self.agent.stage_manager.get_current_stage()
        original = target.lease
        if not original.steps or current in original.steps or (current is original.root and not include_parent):
            return None
        lease = StageLease(original.root, original.steps, self.agent.stage_manager.stage_index)
        plan_id = plan.plan_id if plan is not None else "resume-" + uuid4().hex[:12]
        stage_index = target.stage_index
        if stage_index is None:
            stage_index = self.stage_key(original.steps[0] if original.steps else original.root)
        key = self.allocate_worker_id(stage_index)
        spec = target.spec.model_copy(update={
            "instruction": "The delegated steps passed. Submit the actual aggregate result based on the completed work."
        })
        if plan is not None:
            spec = spec.model_copy(update={name: getattr(plan.tasks[0], name) for name in ("id", "instruction", "role")})
        self.driver.active_lease = lease
        record = TaskRecord(key, spec, plan_id, lease, target.split, self.settings.roles[spec.role],
                            stage_index=stage_index, budget=target.budget,
                            display_name=f"{stage_index + 1}-{self.agent.stage_manager.stages[stage_index].name}-{self._worker_sequences[stage_index]}")
        record.feedback = {step.name: step.meta_get_journal()[:1500] for step in original.steps
                           if step.meta_get_journal()}
        self.records[key] = record
        self.plans[plan_id] = {"fingerprint": "recovery", "state": "running", "lease": lease,
                               "validation": None, "tasks": [key], "task_refs": {spec.id: key}}
        try:
            self._ensure_scheduler()
        except Exception:
            self.records.pop(key)
            self.plans.pop(plan_id)
            self.driver.release(lease)
            raise
        self._cv.notify_all()
        return key

    def _handle_plan_interruption(self, plan_id, *, automatic=False):
        """Apply the same category policy before advancing or finalizing a scope."""
        self._feedback = self.status(plan_id)
        records = [self.records[key] for key in self.plans[plan_id]["tasks"]]
        exhausted = next((r.budget_error for r in records if r.budget_error), None)
        if exhausted:
            self.pause_for_budget(exhausted)
            return True
        report_record = next((r for r in records if (r.result or {}).get("issue")), None)
        circuit_record = next((r for r in records if r.execution_issue), None)
        if circuit_record:
            issue = circuit_record.execution_issue
            stage_index = self.agent.stage_manager.stage_index
            recovery_key = (stage_index, issue["category"])
            if not any(row.get("circuit") == issue["category"] and row["task_id"] == circuit_record.key
                       and row["attempt"] == circuit_record.attempt for row in circuit_record.budget.recovery_history):
                entry = self.record_recovery_attempt(circuit_record, issue,
                    {"disposition": "coordinate", "next_action": issue["next_action"]})
                entry["circuit"] = issue["category"]
            if (automatic and issue["category"] in {"tool_failure", "checker_repeat", "recovery_stalled"}
                    and report_record is None
                    and not (self._closed or self.agent.is_break() or self._workflow_stop.is_set()
                             or getattr(self.agent, "_need_human", False))
                    and recovery_key not in self._replanned_execution_failures):
                # The failed plan is terminal: its writer has stopped and its old lease was released.
                with self._cv:
                    self._replanned_execution_failures.add(recovery_key)
                    circuit_record.budget.failure_streaks[issue["category"]] = 0
                    resumed_key = self._queue_missing_submission(circuit_record, include_parent=True)
                    self._feedback["automatic_recovery"] = {"task_id": circuit_record.key,
                                                            "submission_only": bool(resumed_key)}
                    self.emit("execution_recovery_started", task_id=circuit_record.key,
                              stage_index=stage_index, category=issue["category"], submission_only=bool(resumed_key))
                return False
            self.set_issue(issue["kind"], issue["summary"], issue["next_action"],
                           source="runtime", task_id=circuit_record.key, category=issue["category"],
                           evidence=circuit_record.tool_evidence[-10:], diagnostic=issue.get("diagnostic"))
            return True
        if report_record is not None:
            report = report_record.result["issue"]
            decision = self.assess_report({key: report[key] for key in
                ("kind", "summary", "next_action", "conditions", "evidence_ids", "input_request") if key in report}, report_record, recheck=True)
            if report["kind"] == "review" and decision["disposition"] == "external":
                self.set_issue("review", report["summary"], decision["next_action"], source="runtime",
                               task_id=report_record.key)
                return True
            # A worker's difficulty is a coordination event, not authority to stop the workflow.
            self._feedback["coordination_required"] = {"task_id": report_record.key, **decision}
            self.emit("coordination_required", task_id=report_record.key, disposition=decision["disposition"])
            return False
        if self.plans[plan_id]["state"] == "waiting_human":
            if not self.issue:
                self.set_issue("review", "The current stage requires human review.", "Complete the stage review, then continue.")
            self.workflow_state = "waiting_human"
            return True
        return False

    def _drive_workflow(self):
        """Wake Super at stage/result boundaries and block on worker completion between turns."""
        self.workflow_state = "running"
        while not self._closed and not self.agent.is_break() and not self._workflow_stop.is_set():
            self._consume_operator_instructions()
            if self.agent.stage_manager.get_current_stage() is None:
                # Completing the last child can exhaust the stage list before its
                # worker submits. A failed scope must never become overall success.
                latest = next(reversed(self.plans.values()), None)
                if latest is not None and latest["state"] == "running":
                    with self._cv:
                        self._cv.wait(.1)
                    continue
                if latest is not None and latest["state"] != "completed":
                    if self._handle_plan_interruption(next(reversed(self.plans)), automatic=True):
                        return self.status()
                    if next(reversed(self.plans.values())) is not latest:
                        continue
                    if self._pending_scope_submission() is not None:
                        if self.plan_turn() is not None:
                            continue
                        self.workflow_state = "waiting_human" if self.agent._need_human else "paused"
                        return self.status()
                    self.workflow_state = "failed"
                    self.emit("workflow_completion_rejected", error="The last delegated scope was not accepted")
                    return self.status()
                if getattr(self.agent, "workflow_handoff_settings", None) is not None:
                    if self.handoff is None:
                        raise RuntimeError("Workflow handoff requires an application-owned executor")
                    if (not all(stage.is_completed() or stage.is_skipped() for stage in self.agent.stage_manager.stages) or self._running or self._validating
                            or self.driver.active_lease is not None or getattr(self.agent, "_need_human", False)):
                        raise RuntimeError("Workflow handoff is waiting for business acceptance and writer teardown")
                    self.agent.stage_manager.save_stage_info()
                    if latest is None and self.handoff.run["business_status"] != "completed":
                        self.handoff.record_artifacts()
                    self.handoff.run["business_status"] = "completed"
                    self.handoff.chain.save()
                    # An accepted decision survives model return/cancellation; only runtime may consume it.
                    if self.handoff.run["transition"] is None:
                        self.plan_turn(handoff=True)
                    self.workflow_state = "handoff" if self.handoff.run["transition"] else "waiting_human"
                    return self.status()
                self.plan_turn(final=True)
                if self.agent.is_break() or self._closed:
                    break
                with self.driver.ownership():
                    result = self.agent.stage_manager.exit()
                self.workflow_state = "completed" if result.get("exit") else "failed"
                return result
            if getattr(self.agent, "_need_human", False):
                if not self.issue:
                    self.set_issue("review", "The current stage requires human review.", "Complete the stage review, then continue.")
                self.workflow_state = "waiting_human"
                return self.status()
            with self._cv:
                active = next((key for key, p in self.plans.items() if p["state"] == "running"), None)
            if active is None:
                active = self.plan_turn()
                if active is None:
                    self.workflow_state = "waiting_human" if self.agent._need_human else "paused"
                    return self.status()
            while self.plans[active]["state"] == "running" and not self._closed:
                if self.agent.is_break() or self._workflow_stop.is_set():
                    self.cancel(active)
                # Completion/validation events notify this condition. Waiting
                # spends no Super model turns and never polls through LLM tools.
                with self._cv:
                    if self.plans[active]["state"] == "running":
                        self._cv.wait(0.2)
            if self._handle_plan_interruption(active, automatic=True):
                return self.status()
            # A failed or interrupted plan returns real task and Checker feedback to
            # Super. Per-stage planning and per-target work budgets remain spent.
        if not self._closed:
            self.set_issue("operator", "Execution was interrupted.", "Continue when ready.")
        else:
            self.workflow_state = "paused"
        return self.status()
