"""Structured interruptions and operator recovery, independent of presentation and transport."""

import copy
import hashlib
import time
from uuid import uuid4
from typing import Literal

from pydantic import Field, model_validator
from .contracts import StrictModel
from .requirements import Requirement, RequirementChecks


# Class-wide policy; concrete tool names and provider error strings never select recovery.
ISSUE_POLICIES = {
    "repairable": {"handling": "replan", "actions": []},
    "capability": {"handling": "check_prerequisites", "actions": ["resume"]},
    "environment": {"handling": "check_prerequisites", "actions": ["resume"]},
    "input": {"handling": "ask_user", "actions": ["reply"]},
    "review": {"handling": "human_review", "actions": ["review"]},
    "budget": {"handling": "extend_budget", "actions": ["grant"]},
    "operator": {"handling": "wait_for_operator", "actions": ["resume"]},
    "execution": {"handling": "execution_circuit", "actions": ["resume"]},
}


class InputRequest(StrictModel):
    """Describe missing authoritative input; this model-authored explanation is not admission evidence."""

    question: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    missing: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    impact: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    checked_sources: list[str] = Field(min_length=1, max_length=20, description=
        "Sources consulted to explain the missing authoritative input: workspace paths, task_contract or user_instruction. "
        "These model-authored references do not establish prerequisite necessity or absence.")


class IssueReport(StrictModel):
    """Describe unfinished work; a report is not proof of a tool or environment failure."""

    kind: Literal["repairable", "capability", "environment", "input", "review"]
    summary: str = Field(min_length=1, max_length=2000)
    next_action: str = Field(min_length=1, max_length=2000)
    conditions: list[Requirement] = Field(default_factory=list, max_length=20)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    input_request: InputRequest | None = None


class BudgetGrant(StrictModel):
    """Explicit positive additions, never resets, scoped to this interruption."""

    planning_revisions: int = Field(default=0, ge=0, le=20, strict=True)
    super_backend_turns: int = Field(default=0, ge=0, le=100, strict=True)
    super_model_rounds: int = Field(default=0, ge=0, le=100, strict=True)
    super_tool_calls: int = Field(default=0, ge=0, le=1000, strict=True)
    super_timeout_seconds: int = Field(default=0, ge=0, le=86400, strict=True)
    sub_backend_turns: int = Field(default=0, ge=0, le=1000, strict=True)
    sub_model_rounds: int = Field(default=0, ge=0, le=1000, strict=True)
    sub_tool_calls: int = Field(default=0, ge=0, le=10000, strict=True)
    sub_timeout_seconds: int = Field(default=0, ge=0, le=86400, strict=True)
    task_max_attempts: int = Field(default=0, ge=0, le=10, strict=True)


class RecoveryRequest(StrictModel):
    """Bind an operator action to the displayed interruption and reject stale actions."""

    issue_id: str = Field(min_length=1)
    action: Literal["resume", "reply", "grant"] = "resume"
    message: str = Field(default="", max_length=32000)
    grant: BudgetGrant = Field(default_factory=BudgetGrant)

    @model_validator(mode="after")
    def explicit_grant(self):
        """Additional execution authority must be an explicit grant action."""
        additions = any(self.grant.model_dump().values())
        if (self.action == "grant") != additions:
            raise ValueError("Use action=grant with positive budget additions; other actions cannot add budget")
        if self.action == "reply" and not self.message.strip():
            raise ValueError("A reply requires a nonempty message")
        return self


class BudgetExhausted(RuntimeError):
    """A typed execution limit whose identity is not inferred from exception text."""

    def __init__(self, dimension, used, limit, sub_id=None):
        """Retain the measured limit separately from its readable diagnostic."""
        self.dimension, self.used, self.limit, self.sub_id = dimension, used, limit, sub_id
        super().__init__(f"{dimension} budget exhausted ({used}/{limit})")


class RecoveryPlanRequired(ValueError):
    """An unchanged dispatch cannot count as a new internal recovery strategy."""


class ExecutionCircuitOpen(RuntimeError):
    """Stop a sub after repeated execution failures, not healthy work volume."""

    def __init__(self, category, sub_id=None):
        self.category, self.sub_id = category, sub_id
        super().__init__(f"Repeated {category.replace('_', ' ')} failures opened the execution circuit")


class RecoveryControl:
    """Share interruption state and idempotent recovery across all frontends."""

    def init_recovery(self):
        """Create live-session recovery state without starting any execution."""
        self.issue = None
        self.requirement_checks = RequirementChecks()
        self.recovery_history = []
        self._recovered = set()
        self._stage_grants = {}
        self._pending_budget = None
        self._pending_execution_issue = None
        self._paused_at = None
        self._accepted_at_pause = {}

    def assess_report(self, report, record=None, *, recheck=False):
        """Admit only verified necessary external dependencies; route all other work internally."""
        report = IssueReport.model_validate(report)
        evidence = [row for row in record.tool_evidence if row["sub_attempt"] == record.sub_attempt] if record else []
        known = {row["id"] for row in evidence}
        decision = {"disposition": "continue", "checks": [], "evidence": [],
                    "next_action": "Continue the current task. Use available tools and Check to identify the exact unfinished work; "
                                   "difficulty, missing preferences and unimplemented outputs do not justify stopping."}
        if set(report.evidence_ids) - known:
            return {**decision, "error_code": "UNKNOWN_EVIDENCE",
                    "next_action": "Use actual current tool evidence IDs from CurrentTips; do not invent evidence."}
        unknown = {row.kind for row in report.conditions} - self.requirement_checks.checks.keys()
        if unknown:
            decision.update(error_code="UNKNOWN_REQUIREMENT", requirement_checks=sorted(self.requirement_checks.checks),
                            next_action="Use a listed prerequisite check. An unknown check does not establish an external dependency.")
        for condition in report.conditions:
            if condition.kind in {"file_exists", "file_writable"}:
                try:
                    self.path(condition.value)
                except ValueError:
                    return {**decision, "error_code": "INVALID_REQUIREMENT_PATH",
                            "next_action": "Use a canonical workspace-relative prerequisite path."}
        checks = self.requirement_checks.evaluate(self, record, [row.model_dump() for row in report.conditions])
        decision.update(checks=checks, evidence=[row for row in evidence if row["id"] in report.evidence_ids])
        current = self.agent.stage_manager.get_current_stage()
        if report.kind == "review" and current is not None and current.is_hmcheck_needed() and current.get_hmcheck_state()[0] is not True:
            return {**decision, "disposition": "external", "next_action": "Complete the required human review."}
        if checks and all(row["satisfied"] is True for row in checks):
            return {**decision, "error_code": "REQUIREMENTS_SATISFIED",
                    "available_capabilities": record.capabilities if record else {},
                    "next_action": "The prerequisites are available. Continue with authorized tools."}
        catalog = {tool.name for tool in self.agent.multi_agent_business_tools}
        hard, internal, alternatives = [], [], set()
        for row in checks:
            if row["satisfied"] is not False:
                continue
            profiles = sorted(name for name, profile in self.settings.profiles.items()
                           if set(profile.allowed_tools) & catalog & set(row["recovery_tools"]))
            if profiles:
                internal.append({"condition": {key: row[key] for key in ("kind", "value")},
                                 "profiles": profiles, "tools": row["recovery_tools"], "next_action": row["next_action"]})
                available_here = record is not None and bool(set(record.available_tools) & set(row["recovery_tools"]))
                if not available_here:
                    alternatives.update(profiles)
            elif row["required_by"] and row["external"]:
                hard.append(row)
            else:
                internal.append({"condition": {key: row[key] for key in ("kind", "value")},
                                 "next_action": row["next_action"] or decision["next_action"]})
        decision.update(hard_blockers=hard, internal_actions=internal)
        # An independent missing external prerequisite is not masked by a repairable item.
        if hard:
            return {**decision, "disposition": "external", "next_action": " ".join(row["next_action"] for row in hard)[:2000]}
        if alternatives:
            return {**decision, "disposition": "coordinate", "available_profiles": sorted(alternatives),
                    "next_action": "Delegate the missing action to a listed authorized Sub profile, preserving the completed work."}
        if record is not None:
            validation = record.validation
            attempted = [row for row in decision["evidence"] if recheck or row.get("sequence", 0) > record.last_assistance_call]
            if (validation and validation["stage_index"] == self.agent.stage_manager.stage_index
                    and validation.get("failed") and attempted):
                return {**decision, "disposition": "coordinate",
                        "next_action": "Review the actual failed check and attempted actions. Correct the delegation or choose a different repair strategy."}
            if record.lease.steps and current not in record.lease.steps:
                decision["next_action"] = "The delegated steps passed. SubmitTaskResult with status=ready and the actual aggregate result."
            elif internal:
                decision["next_action"] = internal[0]["next_action"]
        return decision

    def record_recovery_attempt(self, record, report, decision):
        """Retain bounded, runtime-observed recovery history in the logical task's durable budget."""
        entry = {"id": uuid4().hex, "sub_id": record.key, "sub_attempt": record.sub_attempt,
                 "stage_index": self.agent.stage_manager.stage_index, "profile": record.spec.profile,
                 "instruction": record.spec.instruction[:2000],
                 "instruction_hash": hashlib.sha256(" ".join(record.spec.instruction.split()).encode()).hexdigest(),
                 "operator_recovery": self.recovery_history[-1]["issue_id"] if self.recovery_history else None,
                 "guidance_id": self.operator_instructions[-1]["id"] if self.operator_instructions else None,
                 "kind": report["kind"], "summary": report["summary"][:2000],
                 "disposition": decision["disposition"], "next_action": decision["next_action"],
                 "checks": copy.deepcopy(decision.get("checks", [])),
                 "validation": copy.deepcopy(record.validation),
                 "actions": copy.deepcopy([row for row in record.tool_evidence
                     if row["sub_attempt"] == record.sub_attempt and row.get("sequence", 0) > record.last_assistance_call][-20:])}
        record.budget.recovery_history.append(entry)
        record.budget.recovery_history[:] = record.budget.recovery_history[-20:]
        record.last_assistance_call = record.calls
        self.emit("recovery_attempt_recorded", sub_id=record.key, recovery_id=entry["id"], disposition=entry["disposition"])
        return entry

    def validate_recovery_plan(self, task, history):
        """Reject unchanged internal redispatch before leases, counters or sub records mutate."""
        if not history:
            return
        previous = history[-1]
        if (previous.get("resolved") or previous["disposition"] == "external"
                or previous["stage_index"] != self.agent.stage_manager.stage_index
                or previous["operator_recovery"] != (self.recovery_history[-1]["issue_id"] if self.recovery_history else None)
                or previous["guidance_id"] != (self.operator_instructions[-1]["id"] if self.operator_instructions else None)):
            return
        digest = hashlib.sha256(" ".join(task.instruction.split()).encode()).hexdigest()
        if previous["profile"] == task.profile and previous["instruction_hash"] == digest:
            raise RecoveryPlanRequired("Unchanged recovery plan: inspect recovery_history and actual validation, "
                                       "then change the repair instructions or select an authorized Sub profile with the missing capability.")

    def accepted_files(self):
        """Capture completed/current stage files and report unreadable evidence explicitly."""
        snapshots, errors = {}, []
        manager = self.agent.stage_manager
        for index, stage in enumerate(manager.stages):
            if not stage.is_completed() and index != manager.stage_index:
                continue
            matches = stage.file_matches([*stage.reference_file_patterns, *stage.output_files])
            paths = {name for files in matches.values() for name in files}
            # Previously observed paths must still be probed: failed directory traversal
            # must not silently turn unreadable evidence into a deleted-file comparison.
            paths.update(self._accepted_at_pause.get(index, {}))
            snapshot = {}
            for name in sorted(paths):
                try:
                    with self.path(name).open("rb") as stream:
                        snapshot[name] = hashlib.file_digest(stream, "sha256").hexdigest()
                except FileNotFoundError:
                    continue
                except (ValueError, OSError) as error:
                    snapshot[name] = None  # Unknown evidence; never equal to a verified digest.
                    errors.append({"kind": "file_readable", "value": name, "satisfied": False,
                                   "source": "runtime", "stage_index": index,
                                   "error": f"Cannot verify {name}: {type(error).__name__}.",
                                   "next_action": f"Restore read access to {name}, then continue."})
            snapshots[index] = snapshot
        return snapshots, errors

    def supervisor_limit(self, dimension):
        """Apply explicit additions for the currently owned stage."""
        stage = self.agent.stage_manager.get_current_stage()
        return getattr(self.settings.limits, dimension) + self._stage_grants.get(self.stage_key(stage), {}).get(dimension, 0)

    def sub_limit(self, record, dimension):
        """Retain task additions across attempts and plan identifiers."""
        return getattr(self.settings.limits, dimension) + record.budget.grants.get(dimension, 0)

    def planning_used(self):
        """Report consumed stage planning without double-counting admitted plans."""
        key = self.stage_key(self.agent.stage_manager.get_current_stage())
        return max(self._planning_turns.get(key, 0), self._scope_revisions.get(key, 0))

    def interrupt_budget(self, dimension, used, limit, sub_id=None):
        """Carry typed exhaustion through backends that may wrap tool exceptions."""
        error = BudgetExhausted(dimension, used, limit, sub_id)
        if sub_id is None:
            self._pending_budget = error
        elif sub_id in self.records:
            self.records[sub_id].budget_error = error
        return error

    def set_issue(self, kind, summary, next_action, *, source="runtime", sub_id=None,
                  evidence=None, budget=None, conditions=None, checks=None, category=None, diagnostic=None,
                  capture_files=True):
        """Publish one actionable interruption after writers have drained."""
        with self._cv:
            if kind == "operator" and sub_id is None:
                sub_id = self._pending_submission
            self.issue = {"id": uuid4().hex, "kind": kind, "summary": summary,
                          "next_action": next_action, "source": source, "sub_id": sub_id,
                          "stage_index": self.agent.stage_manager.stage_index, "handling": ISSUE_POLICIES[kind]["handling"],
                          "evidence": copy.deepcopy(evidence or []), "budget": budget,
                          "conditions": copy.deepcopy(conditions or []), "checks": copy.deepcopy(checks or []),
                          "created_at": time.time()}
            if category:
                self.issue["category"] = category
            if diagnostic:
                self.issue["diagnostic"] = copy.deepcopy(diagnostic)
            self._paused_at = time.monotonic()
            if capture_files:
                self._accepted_at_pause = {}
                self._accepted_at_pause, file_errors = self.accepted_files()
                self.issue["checks"].extend(file_errors[:20])
            for stage in self.agent.stage_manager.stages:
                stage.pause_timing()
            self.workflow_state = "paused" if kind == "operator" else "waiting_human"
            self.agent._need_human = True
            self.emit("workflow_attention", issue=copy.deepcopy(self.issue))

    def pause_for_budget(self, error):
        """Route measured exhaustion into the shared recoverable pause policy."""
        self.set_issue("budget", str(error), "Add execution budget to continue the unfinished work.",
                       sub_id=error.sub_id,
                       budget={"dimension": error.dimension, "used": error.used, "limit": error.limit})
        self._pending_budget = None

    def recovery_status(self):
        """Project current reasons and allowed controls without exposing credentials."""
        issue = copy.deepcopy(self.issue)
        actions = []
        suggestion = {}
        if issue:
            kind = issue["kind"]
            actions = list(ISSUE_POLICIES[kind]["actions"])
            if kind == "review":
                current = self.agent.stage_manager.get_current_stage()
                if current is None or not current.is_hmcheck_needed() or current.get_hmcheck_state()[0] is True:
                    actions = ["resume"]
            if kind == "budget":
                dimension = issue["budget"]["dimension"]
                suggestion[dimension] = getattr(self.settings.limits, dimension)
                limit = self.supervisor_limit("planning_revisions")
                if limit > 0 and self.planning_used() >= limit:
                    suggestion["planning_revisions"] = self.settings.limits.planning_revisions
        planning_limit = self.supervisor_limit("planning_revisions")
        if issue and planning_limit > 0 and self.planning_used() >= planning_limit:
            suggestion["planning_revisions"] = self.settings.limits.planning_revisions
            if "grant" not in actions:
                actions.append("grant")
        return {"issue": issue, "actions": actions, "suggested_grant": suggestion,
                "planning": {"used": self.planning_used(), "limit": planning_limit or None},
                "history": copy.deepcopy(self.recovery_history[-20:])}

    def chat(self, message):
        """Answer without dispatch authority or consuming stage planning revisions."""
        with self._cv:
            if self.has_active() or self.planning is not None:
                raise RuntimeError("Execution is active; send guidance or pause before starting a chat")
            stopped, interrupted = self.agent._need_break, self._workflow_stop.is_set()
            self.agent._need_break = False
            self._workflow_stop.clear()
        try:
            return self.plan_turn(chat=message)
        finally:
            self.agent._need_break = stopped
            if interrupted:
                self._workflow_stop.set()
            self._pending_budget = None

    def recover(self, request, *, start=True, _admitted=False):
        """Resume this live task once, preserving consumed budgets and accepted stages."""
        request = RecoveryRequest.model_validate(request)
        self.execution_admitting = True
        try:
            if not _admitted:
                self.execution_gate()
            return self._recover_admitted(request, start=start)
        finally:
            self.execution_admitting = False

    def _recover_admitted(self, request, *, start):
        """Validate and consume one recovery action after external capacity admission."""
        with self._cv:
            with self.agent.stage_manager.progress_update():
                if (request.issue_id in self._recovered or request.issue_id in self.past_recovery):
                    return {"accepted": True, "duplicate": True, "state": self.workflow_state}
                if self._closed or not self.issue or self.issue["id"] != request.issue_id:
                    raise ValueError("Interruption changed; refresh task status before continuing")
                if (self.has_active() or self.planning is not None or self.agent.is_work_busy()
                        or (self.workflow_thread and self.workflow_thread.is_alive())):
                    raise RuntimeError("Execution is still stopping; wait for all writers to finish")
                issue = self.issue
                if issue["kind"] == "review":
                    current = self.agent.stage_manager.get_current_stage()
                    if current is not None and current.is_hmcheck_needed() and current.get_hmcheck_state()[0] is not True:
                        raise ValueError("Complete the pending human review before continuing")
                if issue["kind"] == "input" and not request.message.strip():
                    raise ValueError("Reply to the pending question before continuing")
                additions = {k: v for k, v in request.grant.model_dump().items() if v}
                dimension = (issue.get("budget") or {}).get("dimension")
                if dimension and dimension not in additions:
                    raise ValueError(f"Add {dimension} budget before continuing")
                current = self.agent.stage_manager.get_current_stage()
                planning_limit = self.supervisor_limit("planning_revisions")
                if planning_limit > 0 and self.planning_used() >= planning_limit and not additions.get("planning_revisions"):
                    raise ValueError("Add planning_revisions budget before continuing")
                target = self.records.get(issue.get("sub_id"))
                restored_index = self._restored_sub_budgets.get(issue.get("sub_id"))
                restored = self._task_budgets[(restored_index[0], tuple(restored_index[1]))] if restored_index is not None else None
                if target is None and issue.get("sub_id") in self._restored_subs:
                    from .service import TaskRecord
                    from .contracts import TaskSpec
                    from .supervisor import StageLease
                    saved = self._restored_subs[issue["sub_id"]]
                    spec = TaskSpec.model_validate(saved["spec"])
                    profile = self.settings.profiles[spec.profile]
                    stages = {}
                    for stage in self.agent.stage_manager.stages:
                        while stage is not None:
                            stages[self.stage_key(stage)] = stage
                            stage = getattr(stage, "parent", None)
                    lease = StageLease(stages[saved["root"]], tuple(stages[key] for key in saved["steps"]),
                                       self.agent.stage_manager.stage_index)
                    target = TaskRecord(issue["sub_id"], spec, "restored", lease, saved["split"], profile,
                                        state="needs_attention", budget=restored, stage_index=saved.get("stage_index"),
                                        validation=saved.get("validation"))
                    # Recheck current configured capabilities; saved availability is not new authority.
                    tools = [tool for tool in self.agent.multi_agent_business_tools if tool.name in profile.allowed_tools]
                    target.available_tools = [tool.name for tool in tools]
                    target.capabilities = {}
                    for tool in tools:
                        for capability in getattr(tool, "capabilities", ()):
                            target.capabilities.setdefault(capability, []).append(tool.name)
                if target and issue.get("kind") == "execution":
                    category = issue.get("category")
                    if category:
                        target.budget.failure_streaks[category] = 0
                    target.execution_issue = None
                if issue.get("kind") == "execution" and issue.get("category", "").startswith("supervisor_"):
                    self._supervisor_failure_streaks[issue["category"]] = 0
                checks_target = target
                if issue.get("conditions"):
                    checks = self.requirement_checks.evaluate(self, checks_target, issue["conditions"])
                    issue["checks"] = checks
                    if any(row["satisfied"] is not True for row in checks):
                        self.emit("recovery_check_failed", issue=copy.deepcopy(issue))
                        raise ValueError("Prerequisites are still unmet; inspect the interruption checks before continuing")
                sub_additions = {k: v for k, v in additions.items() if k.startswith("sub_") or k == "task_max_attempts"}
                if sub_additions and target is None and restored is None:
                    raise ValueError("This interruption has no sub budget to extend")
                snapshots, file_errors = self.accepted_files()
                issue["checks"] = [row for row in issue["checks"] if row["kind"] != "file_readable"]
                if file_errors:
                    issue["checks"].extend(file_errors[:20])
                    self.emit("recovery_check_failed", issue=copy.deepcopy(issue))
                    raise ValueError(file_errors[0]["error"] + " " + file_errors[0]["next_action"])
                changed = {}
                for index, before in self._accepted_at_pause.items():
                    after = snapshots.get(index, {})
                    files = []
                    for name in sorted(before.keys() | after.keys()):
                        if name not in before:
                            change = "added"
                        elif name not in after:
                            change = "deleted"
                        elif before[name] is None:
                            change = "unverified"
                        elif before[name] != after[name]:
                            change = "modified"
                        else:
                            continue
                        files.append({"path": name, "change": change})
                    if files:
                        changed[index] = files
                revalidation = None
                if changed:
                    manager = self.agent.stage_manager
                    index = min(changed)
                    revalidation = {"from_stage_index": manager.stage_index, "stage_index": index,
                                    "stage": manager.stages[index].name,
                                    "files": changed[index][:20], "file_count": len(changed[index])}
                    revalidation["message"] = (
                        f"Revalidate stage {index} ({revalidation['stage']}) and subsequent work: "
                        + "; ".join(f"{row['path']} ({row['change']})" for row in revalidation["files"])
                        + ". Existing files and batch progress are retained; run the stage checks again.")
                    with self.driver.ownership():
                        manager.invalidate_from(index)
                    current = manager.get_current_stage()
                    self._feedback = revalidation
                    self.emit("accepted_evidence_changed", **revalidation)
                elif current is not None and current.time_start is None:
                    with self.driver.ownership():
                        self.agent.stage_manager.init_current_stage()
                stage_grants = self._stage_grants.setdefault(self.stage_key(current), {})
                for key, value in additions.items():
                    grants = (target.budget if target else restored).grants if key in sub_additions else stage_grants
                    grants[key] = grants.get(key, 0) + value
                if additions.get("super_timeout_seconds"):
                    usage = self._supervisor_usage.get(self.stage_key(current))
                    if usage is not None and usage["remaining"] is not None:
                        usage["remaining"] += additions["super_timeout_seconds"]
                # Exclude only actual human wait; automatic repair and execution still consume time.
                waited = max(0, time.monotonic() - self._paused_at) if self._paused_at is not None else 0
                self._budget_clock_paused += waited
                for budget in self._task_budgets.values():
                    if budget.deadline is not None:
                        budget.deadline += waited
                if additions.get("sub_timeout_seconds"):
                    budget = target.budget if target else restored
                    budget.deadline = max(budget.deadline or time.monotonic(), time.monotonic()) + additions["sub_timeout_seconds"]
                self.recovery_history.append({"issue_id": issue["id"], "action": request.action,
                                              "grant": additions, "message": request.message, "time": time.time(),
                                              **({"revalidation": revalidation} if revalidation else {})})
                self._recovered.add(issue["id"])
                self.issue = None
                if changed:
                    self._pending_submission = None
                self._paused_at = None
                for stage in self.agent.stage_manager.stages:
                    stage.resume_timing()
                self._pending_budget = None
                self._pending_execution_issue = None
                self.agent._need_human = False
                self._supervisor_question = None
                resumed_key = None
                try:
                    if request.message.strip():
                        self.queue_instruction(request.message)
                    resumed_key = self._queue_missing_submission(target) if target and not changed else None
                    self.emit("workflow_resumed", issue_id=issue["id"], action=request.action, grant=additions)
                    if start:
                        return self.start_workflow(_admitted=True)
                except Exception:
                    # No sub can start while this lock is held. Roll back only the queued lease.
                    if resumed_key is not None:
                        record = self.records.pop(resumed_key)
                        self.plans.pop(record.plan_id)
                        self.driver.release(record.lease)
                    # Keep the grant and a new actionable issue; retry cannot spend it twice.
                    self.set_issue("environment", "Execution could not be restarted.",
                                   "Retry resume when the execution service is available.", sub_id=issue.get("sub_id"))
                    raise
            self.agent.set_break(False)
            self.workflow_state = "idle"
            return self.status()
