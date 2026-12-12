"""Prevent model-reported difficulty from acquiring authority to pause a workflow."""

import pytest
from langchain_core.messages import AIMessage

from multi_agent_fakes import install_planner, require_external_file
from test_multi_agent import make_agent, stage, tool, submit_ready
from ucagent.core.checkers.base import Checker
from pathlib import Path
from test_multi_agent_supervisor import plan_message


class RequiredCapabilityChecker(Checker):
    """Declare a necessary capability while the fixture output remains absent."""

    def __init__(self, condition, **kwargs):
        """Store the trusted fixture contract without inspecting live workspace state."""
        super().__init__()
        self.condition = condition

    def do_check(self, is_complete=False, **kwargs):
        """Compute necessity from actual missing work, never model-supplied stage arguments."""
        if (Path(self.workspace) / "out/result.md").is_file():
            return True, "Required result exists"
        return False, {"error_code": "REQUIRED_CAPABILITY", "error": "Required action unavailable",
                       "next_action": "Authorize the required action", "prerequisites": [self.condition]}


@pytest.mark.parametrize("kind,conditions", [
    ("capability", []), ("environment", []), ("input", []), ("review", []),
    ("environment", [{"kind": "file_exists", "value": "out/result.md"}]),
    ("capability", [{"kind": "tool_available", "value": "preferred_unconfigured_editor"}]),
    ("capability", [{"kind": "capability_available", "value": "invented_ability"}]),
])
def test_unsupported_report_continues_same_session_and_finishes(tmp_path, monkeypatch, kind, conditions):
    """Empty claims, false review and unfinished outputs leave the current worker active."""
    agent = make_agent(tmp_path)
    planner = install_planner(agent, monkeypatch)
    workers = []

    def run(worker):
        workers.append(worker)
        if len(workers) == 1:
            result = tool(worker, "SubmitTaskResult", status="needs_attention", summary="Need help",
                          issue={"kind": kind, "summary": "I cannot continue", "next_action": "Help",
                                 "conditions": conditions})
            assert not result["submitted"] and result["disposition"] == "continue"
        tool(worker, "EditTextFile", path="out/result.md", content="Verified work")
        submit_ready(worker, summary="Completed")

    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert agent.multi_agent.workflow_state == "completed", agent.multi_agent.status()
        assert agent.multi_agent.issue is None and not agent._need_human
        assert len(workers) == 1
        assert workers[0].record.budget.attempts == 1
        assert workers[0].record.budget.recovery_history[0]["disposition"] == "continue"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("unknown", [False, True])
def test_bad_checks_and_unrelated_error_cannot_end_attempt(tmp_path, unknown):
    """A genuine failed read cannot justify claiming an available editing capability is absent."""
    from test_multi_agent import finish
    agent = make_agent(tmp_path)

    def run(worker):
        tool(worker, "ReadTextFile", path="nonexistent.md")
        receipt = worker.record.tool_evidence[-1]
        assert receipt["outcome"] == "error"
        report = {"kind": "capability", "summary": "Cannot edit", "next_action": "Install editor",
                  "conditions": [{"kind": "invented" if unknown else "capability_available", "value": "edit_file"}],
                  "evidence_ids": [receipt["id"]]}
        result = tool(worker, "SubmitTaskResult", status="needs_attention", summary="Blocked", issue=report)
        assert result["error_code"] == ("UNKNOWN_REQUIREMENT" if unknown else "REQUIREMENTS_SATISFIED")
        assert result["submitted"] is False and worker.record.result is None
        tool(worker, "EditTextFile", path="out/result.md", content="Actual result")
        submit_ready(worker, summary="Done")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "p", "tasks": [{"instruction": "Write"}]})
        assert finish(agent.multi_agent, "p")["plans"]["p"]["state"] == "completed"
    finally:
        agent._startup_cleanup.close()


def test_authorized_alternative_role_is_selected(tmp_path, monkeypatch):
    """A missing worker tool is resolved through an already authorized role in the same workflow."""
    agent = make_agent(tmp_path, roles={
        "worker": {"system": "Read inputs", "allowed_tools": ["ReadTextFile"]},
        "writer": {"system": "Write output", "allowed_tools": ["EditTextFile"]},
    })

    def decide(context, turn):
        if context["workflow_complete"]:
            return AIMessage(content="Verified")
        feedback = (context.get("previous_result") or {}).get("coordination_required")
        role = "worker"
        if feedback:
            assert feedback["disposition"] == "coordinate"
            assert feedback["available_roles"] == ["writer"]
            role = "writer"
        return plan_message(context, f"p{turn}", [{"instruction": "Produce output", "role": role}])

    install_planner(agent, monkeypatch, decide)

    def run(worker):
        if worker.record.spec.role == "worker":
            tool(worker, "SubmitTaskResult", status="needs_attention", summary="Need writer",
                 issue={"kind": "capability", "summary": "Cannot edit", "next_action": "Choose writer",
                        "conditions": [{"kind": "capability_available", "value": "edit_file"}]})
        else:
            tool(worker, "EditTextFile", path="out/result.md", content="Written")
            submit_ready(worker, summary="Done")

    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert agent.multi_agent.workflow_state == "completed", agent.multi_agent.status()
        assert agent.multi_agent.issue is None
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("claim", ["no_checks", "invented_source", "file_probe"])
def test_super_unjustified_pause_keeps_planning_active(tmp_path, monkeypatch, claim):
    """Rejected PauseWorkflow calls are recoverable tool results, not fatal backend exceptions."""
    agent = make_agent(tmp_path)
    (tmp_path / "source.md").write_text("Source content")

    def decide(context, turn):
        if claim == "file_probe" and turn == 1:
            return AIMessage(content="", tool_calls=[{"name": "ReadTextFile", "id": "probe",
                                                      "args": {"path": "source.md", "count": 0}}])
        if turn == (2 if claim == "file_probe" else 1):
            args = {"reason": "Cannot proceed", "coordination": "Please ask the user",
                    "planning_token": context["planning_token"]}
            if claim == "no_checks":
                args["kind"] = "environment"
            else:
                args["input_request"] = {"question": "Supply input?", "missing": "Input", "impact": "Need it",
                                         "checked_sources": ["source.md" if claim == "file_probe" else "invented.md"]}
            return AIMessage(content="", tool_calls=[{"name": "PauseWorkflow", "id": "pause", "args": args}])
        if context["workflow_complete"]:
            return AIMessage(content="Done")
        assert agent.multi_agent.issue is None and not agent.multi_agent.planning["paused"]
        return plan_message(context, "work", [{"instruction": "Finish output"}])

    install_planner(agent, monkeypatch, decide)

    def run(worker):
        tool(worker, "EditTextFile", path="out/result.md", content="Finished")
        submit_ready(worker, summary="Done")

    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert agent.multi_agent.workflow_state == "completed", agent.multi_agent.status()
    finally:
        agent._startup_cleanup.close()


def test_read_source_does_not_authorize_preference_pause(tmp_path, monkeypatch):
    """A read source plus a detailed question cannot prove a necessary external dependency."""
    agent = make_agent(tmp_path)
    (tmp_path / "source.md").write_text("Choose a suitable output format.")

    def decide(context, turn):
        """Read, attempt an unsupported pause, then complete with the existing task contract."""
        if turn == 1:
            name, args = "ReadTextFile", {"path": "source.md", "structured_output": True}
        elif turn == 2:
            name, args = "PauseWorkflow", {"reason": "Format missing", "coordination": "Only the user can choose",
                "planning_token": context["planning_token"],
                "conditions": [{"kind": "file_exists", "value": "optional-format.txt"}], "input_request": {
                    "question": "Which format?", "missing": "Format", "impact": "Consumer compatibility",
                    "checked_sources": ["source.md"]}}
        elif context["workflow_complete"]:
            return AIMessage(content="Done")
        else:
            assert agent.multi_agent.issue is None
            return plan_message(context, "work", [{"instruction": "Use the declared output contract"}])
        return AIMessage(content="", tool_calls=[{"name": name, "id": f"c{turn}", "args": args}])

    install_planner(agent, monkeypatch, decide)
    def run(worker):
        """Make the reasonable format choice within the existing task contract."""
        tool(worker, "EditTextFile", path="out/result.md", content="Result")
        submit_ready(worker, summary="Done")
    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert agent.multi_agent.workflow_state == "completed", agent.multi_agent.status()
    finally:
        agent._startup_cleanup.close()


def test_repeated_unsupported_reports_open_execution_circuit(tmp_path, monkeypatch):
    """Refusals remain bounded even when unrelated reads succeed and volume fuses are disabled."""
    agent = make_agent(tmp_path, limits={"tool_error_streak": 3, "task_max_attempts": 4})
    install_planner(agent, monkeypatch)
    (tmp_path / "source.md").write_text("Instructions")
    attempts = []

    def run(worker):
        """Repeated refusal cannot reset its streak by reading a file."""
        attempts.append(worker)
        for _ in range(4):
            tool(worker, "ReadTextFile", path="source.md")
            tool(worker, "SubmitTaskResult", status="needs_attention", summary="Too difficult",
                 issue={"kind": "capability", "summary": "Cannot", "next_action": "Ask user"})

    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert len(attempts) == 2
        assert agent.multi_agent.issue["kind"] == "execution"
        assert agent.multi_agent.issue["category"] == "recovery_stalled"
        assert attempts[0].record.budget is attempts[1].record.budget
        assert len(attempts[1].record.budget.recovery_history) >= 6
    finally:
        agent._startup_cleanup.close()


def test_invalid_prerequisite_path_is_not_external_dependency(tmp_path):
    """Malformed paths fail admission instead of masquerading as missing external files."""
    from test_multi_agent import finish
    agent = make_agent(tmp_path)

    def run(worker):
        result = tool(worker, "SubmitTaskResult", status="needs_attention", summary="Missing input",
            issue={"kind": "environment", "summary": "Missing", "next_action": "Provide",
                   "conditions": [{"kind": "file_exists", "value": "../outside"}]})
        assert result["error_code"] == "INVALID_REQUIREMENT_PATH"
        assert not result["submitted"]
        tool(worker, "EditTextFile", path="out/result.md", content="Done")
        submit_ready(worker, summary="Done")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "p", "tasks": [{"instruction": "Work"}]})
        assert finish(agent.multi_agent, "p")["plans"]["p"]["state"] == "completed"
    finally:
        agent._startup_cleanup.close()


def test_pause_schema_exposes_required_coordination_and_input_request(tmp_path):
    """The same admission contract is discoverable by external MCP planners."""
    from ucagent.core.tools.uctool import to_mcp_tool
    agent = make_agent(tmp_path)
    try:
        pause = next(item for item in agent.test_tools if item.name == "PauseWorkflow")
        schema = to_mcp_tool(pause).parameters
        assert "coordination" in schema["required"]
        assert {"input_request", "conditions", "evidence_ids", "task_id"} <= schema["properties"].keys()
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("condition", [
    {"kind": "tool_available", "value": "EditTextFile"},
    {"kind": "capability_available", "value": "edit_file"},
])
def test_no_authorized_role_with_declared_capability_allows_verified_pause(tmp_path, monkeypatch, condition):
    """A real catalog capability absent from every authorized role remains actionable externally."""
    agent = make_agent(tmp_path, roles={"worker": {"system": "Read inputs", "allowed_tools": ["ReadTextFile"]}},
        stages=[stage("one", checker=[{"name": "required_action",
            "clss": "test_multi_agent_blocking_admission.RequiredCapabilityChecker", "args": {"condition": condition}}])])
    install_planner(agent, monkeypatch, confirm_external=True)

    def run(worker):
        tool(worker, "Check")
        tool(worker, "SubmitTaskResult", status="needs_attention", summary="Need authorized editing",
             issue={"kind": "capability", "summary": "No role may edit", "next_action": "Authorize an editing role",
                    "conditions": [condition]})

    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert agent.multi_agent.workflow_state == "waiting_human"
        assert agent.multi_agent.issue["kind"] == "capability"
        assert agent.multi_agent.issue["source"] == "super_report"
        assert agent.multi_agent.issue["checks"][0]["satisfied"] is False
    finally:
        agent._startup_cleanup.close()


def test_task_contract_label_does_not_authorize_input_pause(tmp_path):
    """Naming a real task source is explanation, not runtime evidence of an external dependency."""
    agent = make_agent(tmp_path)
    try:
        decision = agent.multi_agent.assess_report({"kind": "input", "summary": "Format unclear",
            "next_action": "Ask", "input_request": {"question": "Which format?", "missing": "Format",
            "impact": "Consumer compatibility", "checked_sources": ["task_contract"]}})
        assert decision["disposition"] == "continue"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("writable", [False, True])
def test_required_external_source_is_not_fabricatable(tmp_path, writable):
    """Authority comes from a real source contract, independently of directory writability."""
    from test_multi_agent import stage
    agent = make_agent(tmp_path, stages=[stage("one", reference_files=["inputs/spec.md"])],
                       config_overrides={"write_dirs": ["out", "inputs"] if writable else ["out"]})
    try:
        decision = agent.multi_agent.assess_report({"kind": "input", "summary": "Required private spec missing",
            "next_action": "Provide source", "conditions": [{"kind": "file_exists", "value": "inputs/spec.md"}]})
        assert decision["disposition"] == "external"
        assert decision["hard_blockers"][0]["required_by"]
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("reference,output", [([], []), (["inputs/*.md"], []),
                                               (["inputs/spec.md"], ["inputs/spec.md"])])
def test_arbitrary_glob_or_internal_output_is_not_hard_dependency(tmp_path, reference, output):
    """Missing files do not become necessary external sources through names, globs or model prose."""
    from test_multi_agent import stage
    agent = make_agent(tmp_path, stages=[stage("one", reference_files=reference, output_files=output)])
    try:
        decision = agent.multi_agent.assess_report({"kind": "environment", "summary": "I need this",
            "next_action": "Ask user", "conditions": [{"kind": "file_exists", "value": "inputs/spec.md"}]})
        assert decision["disposition"] == "continue"
        assert not decision["hard_blockers"]
    finally:
        agent._startup_cleanup.close()


def test_only_hard_conditions_gate_resume_with_mixed_unknown_and_internal_work(tmp_path, monkeypatch):
    """Internal outputs and unknown probes neither mask a real dependency nor pollute recovery checks."""
    agent = make_agent(tmp_path)
    hard = require_external_file(agent)
    install_planner(agent, monkeypatch, confirm_external=True)
    conditions = [{"kind": "file_exists", "value": "out/result.md"},
                  {"kind": "unregistered_probe", "value": "unknown"}, *hard]
    def run(worker):
        """Publish one factual report for the planner's independent admission."""
        assert tool(worker, "SubmitTaskResult", status="needs_attention", summary="Input missing",
            issue={"kind": "input", "summary": "Required data absent", "next_action": "Supply it",
                   "conditions": conditions})["submitted"]
    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        service = agent.multi_agent
        assert service.issue["conditions"] == hard
        with pytest.raises(ValueError, match="Prerequisites"):
            service.recover({"issue_id": service.issue["id"], "action": "reply", "message": "Use defaults"}, start=False)
        (tmp_path / "authority.txt").write_text("Actual required source")
        service.recover({"issue_id": service.issue["id"], "action": "reply", "message": "Source provided"}, start=False)
        assert service.issue is None
        assert not (tmp_path / "out/result.md").exists()
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("fault", ["oserror", "unknown", "malformed"])
def test_probe_uncertainty_cannot_authorize_pause_or_resume(tmp_path, fault):
    """Unverifiable dependencies stay unverified; runtime probe bugs fail explicitly."""
    agent = make_agent(tmp_path)
    available = False
    def probe(service, record, value):
        """Expose an initially real dependency followed by a failed or indeterminate observation."""
        if available:
            if fault == "oserror":
                raise OSError("Unavailable fixture probe")
            if fault == "malformed":
                return False
            return {"satisfied": None, "required_by": "Fixture", "external": True}
        return {"satisfied": False, "required_by": "Fixture", "external": True}
    service = agent.multi_agent
    service.requirement_checks.register("fixture", probe)
    conditions = [{"kind": "fixture", "value": "required"}]
    try:
        report = {"kind": "environment", "summary": "Missing fixture", "next_action": "Restore", "conditions": conditions}
        assert service.assess_report(report)["disposition"] == "external"
        service.set_issue("environment", "Missing fixture", "Restore", conditions=conditions)
        available = True
        if fault == "malformed":
            with pytest.raises(ValueError):
                service.assess_report(report)
        else:
            assert service.assess_report(report)["disposition"] == "continue"
        with pytest.raises(ValueError):
            service.recover({"issue_id": service.issue["id"]}, start=False)
        assert service.issue is not None
    finally:
        agent._startup_cleanup.close()


def test_model_cannot_supply_probe_authority():
    """Necessity, external ownership and observed absence are never writable in model arguments."""
    from pydantic import ValidationError
    from ucagent.core.multi_agent.super_agent.recovery import IssueReport
    with pytest.raises(ValidationError):
        IssueReport.model_validate({"kind": "environment", "summary": "Claim", "next_action": "Ask",
            "conditions": [{"kind": "file_exists", "value": "optional.txt",
                            "required_by": "I say so", "satisfied": False, "external": True}]})


def test_unchanged_recovery_plan_rejected_atomically_and_history_survives_restart(tmp_path):
    """A new plan ID cannot erase failed effort or obtain an unchanged redispatch."""
    from test_multi_agent import finish
    from ucagent.core.multi_agent.super_agent.recovery import RecoveryPlanRequired
    agent = make_agent(tmp_path)
    def run(worker):
        """Request a strategy change using a real failed check and its receipt."""
        tool(worker, "Check")
        result = tool(worker, "SubmitTaskResult", status="needs_attention", summary="Need different strategy",
            issue={"kind": "repairable", "summary": "Validation failed", "next_action": "Revise implementation",
                   "evidence_ids": [worker.record.tool_evidence[-1]["id"]]})
        assert result["submitted"]
    service = agent.multi_agent
    service.runner_factory = run
    try:
        service.submit({"plan_id": "p1", "tasks": [{"instruction": "Produce output"}]})
        finish(service, "p1")
        record = next(iter(service.records.values()))
        history = record.budget.recovery_history
        assert history[-1]["validation"]["failed"]
        assert history[-1]["actions"][-1]["tool"] == "Check"
        totals = dict(service._totals)
        for instruction in ["Produce output", "  Produce   output \n"]:
            with pytest.raises(RecoveryPlanRequired):
                service.submit({"plan_id": "p2", "tasks": [{"instruction": instruction}]})
            assert "p2" not in service.plans
            assert service.driver.active_lease is None
            assert service._totals == totals
        service.save_state()
    finally:
        agent._startup_cleanup.close()
    restored = make_agent(tmp_path, no_history=False)
    try:
        restored_service = restored.multi_agent
        saved = next(iter(restored_service._task_budgets.values()))
        assert saved.recovery_history == history
        assert saved.attempts == 1
        totals = dict(restored_service._totals)
        with pytest.raises(RuntimeError, match="recovery"):
            restored_service.submit({"plan_id": "new-id", "tasks": [{"instruction": "Produce output"}]})
        assert restored_service._totals == totals and not restored_service.plans
        # Restart preserves the unchanged-plan policy as well as the new shutdown gate.
        with pytest.raises(RecoveryPlanRequired):
            restored_service.validate_recovery_plan(record.spec, saved.recovery_history)
        restored_service.recover({"issue_id": restored_service.issue["id"]}, start=False)
        assert saved.attempts == 1 and saved.recovery_history == history
        def finish_work(worker):
            """The revised task inherits verified recovery context and the original budget."""
            assert worker.get_current_tips()["recovery_history"] == history
            tool(worker, "EditTextFile", path="out/result.md", content="Evidence")
            submit_ready(worker, summary="Done")
        restored_service.runner_factory = finish_work
        restored_service.submit({"plan_id": "revised", "tasks": [{"instruction": "Implement the missing result.md, then Check"}]})
        assert finish(restored_service, "revised")["plans"]["revised"]["state"] == "completed"
        assert saved.attempts == 2
    finally:
        restored._startup_cleanup.close()


def test_fresh_validation_required_and_success_clears_refusal_streak(tmp_path):
    """Old evidence cannot justify repeated coordination, and genuine validation clears refusal streaks."""
    from test_multi_agent import finish
    agent = make_agent(tmp_path)
    def run(worker):
        """Exercise both denied and evidence-backed assistance through the real worker controls."""
        result = tool(worker, "SubmitTaskResult", status="needs_attention", summary="Difficult",
                      issue={"kind": "repairable", "summary": "Cannot", "next_action": "Help"})
        assert not result["submitted"]
        assert worker.record.budget.failure_streaks["recovery_stalled"] == 1
        tool(worker, "Check")
        evidence = worker.record.tool_evidence[-1]["id"]
        report = {"kind": "repairable", "summary": "Failed", "next_action": "Change method", "evidence_ids": [evidence]}
        assert worker.service.assess_report(report, worker.record)["disposition"] == "coordinate"
        worker.record.last_assistance_call = worker.record.calls
        assert worker.service.assess_report(report, worker.record)["disposition"] == "continue"
        tool(worker, "EditTextFile", path="out/result.md", content="Evidence")
        tool(worker, "Check")
        assert worker.record.budget.failure_streaks["recovery_stalled"] == 0
        assert not worker.record.validation["failed"]
        assert worker.service.assess_report(report, worker.record)["disposition"] == "continue"
        submit_ready(worker, summary="Done")
    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "p", "tasks": [{"instruction": "Work"}]})
        assert finish(agent.multi_agent, "p")["plans"]["p"]["state"] == "completed"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("scenario", ["unchanged_plan", "unsupported_pause"])
def test_repeated_super_recovery_requests_are_bounded_despite_reads(tmp_path, monkeypatch, scenario):
    """A read between rejected plans/pauses cannot bypass the recovery execution circuit."""
    agent = make_agent(tmp_path, limits={"tool_error_streak": 3})
    def decide(context, turn):
        """Repeat an invalid recovery after successful read-only calls, using real dispatch."""
        if scenario == "unchanged_plan" and not context.get("previous_result"):
            return plan_message(context, "first", [{"instruction": "Write output"}])
        if turn % 2:
            return AIMessage(content="", tool_calls=[{"name": "TaskStatus", "id": f"read-{turn}", "args": {}}])
        if scenario == "unchanged_plan":
            return plan_message(context, f"p{turn}", [{"instruction": "Write output"}])
        return AIMessage(content="", tool_calls=[{"name": "PauseWorkflow", "id": f"pause-{turn}", "args": {
            "planning_token": context["planning_token"], "reason": "Too difficult",
            "coordination": "Cannot do it"}}])
    planner = install_planner(agent, monkeypatch, decide)
    def run(worker):
        """Create an internal episode with actual Check evidence."""
        tool(worker, "Check")
        tool(worker, "SubmitTaskResult", status="needs_attention", summary="Needs repair",
             issue={"kind": "repairable", "summary": "Check failed", "next_action": "Revise the strategy",
                    "evidence_ids": [worker.record.tool_evidence[-1]["id"]]})
    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert len(planner.contexts) <= 8
        assert agent.multi_agent.issue["kind"] == "execution", agent.multi_agent.status()
        assert agent.multi_agent.issue["category"] == "supervisor_recovery"
        assert agent.multi_agent._totals["worker_starts"] == (1 if scenario == "unchanged_plan" else 0)
    finally:
        agent._startup_cleanup.close()


def test_real_checker_necessity_expires_after_pass_and_cannot_be_forged_in_stage_args(tmp_path):
    """Only actual current failure declarations justify a required tool, independent of model claims."""
    from test_multi_agent import finish
    required = {"kind": "tool_available", "value": "RequiredFixtureTool"}
    arbitrary = {"kind": "file_exists", "value": "not-a-real-input.txt"}
    agent = make_agent(tmp_path, stages=[stage("one", checker=[{"name": "action",
        "clss": "test_multi_agent_blocking_admission.RequiredCapabilityChecker", "args": {"condition": required}}])])
    def run(worker):
        """Inject a model field, run actual validation and then fix the task to invalidate the failure."""
        tool(worker, "Check", stage_args={"prerequisites": [arbitrary]})
        assert worker.record.validation["prerequisites"] == [required]
        report = {"kind": "capability", "summary": "Required action unavailable", "next_action": "Supply tool",
                  "conditions": [required]}
        assert worker.service.assess_report(report, worker.record)["disposition"] == "external"
        assert worker.service.assess_report({**report, "conditions": [arbitrary]}, worker.record)["disposition"] == "continue"
        tool(worker, "EditTextFile", path="out/result.md", content="Real artifact")
        tool(worker, "Check")
        assert worker.record.validation["prerequisites"] == []
        assert worker.service.assess_report(report, worker.record)["disposition"] == "continue"
        submit_ready(worker, summary="Done")
    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "p", "tasks": [{"instruction": "Work"}]})
        assert finish(agent.multi_agent, "p")["plans"]["p"]["state"] == "completed"
    finally:
        agent._startup_cleanup.close()
