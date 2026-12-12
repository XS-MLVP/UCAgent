"""Real tool/Checker regressions for actionable pauses and operator recovery."""

import time
import pytest
from langchain_core.messages import AIMessage
from multi_agent_fakes import install_planner, require_external_file
from test_multi_agent import make_agent, stage, tool, finish, submit_ready
from ucagent.core.tools.uctool import to_mcp_tool


def format_question():
    """A concrete external decision referenced to the actual original user instruction."""
    return {"question": "Which output format is required?", "missing": "Output format",
            "impact": "The consumer requires a user-selected format.", "checked_sources": ["user_instruction"]}


def issue(kind="capability", **extra):
    """Construct the current structured issue contract for actual tool invocation."""
    return {"kind": kind, "summary": "Preferred editor unavailable", "next_action": "Check available editors",
            **({"conditions": [{"kind": "capability_available", "value": "edit_file"}, {"kind": "file_writable", "value": "out/result.md"}]} if kind == "capability" else {}), **extra}


def test_missing_preferred_editor_does_not_freeze_worker(tmp_path):
    """An available task capability prevents an unsupported missing-tool pause."""
    agent = make_agent(tmp_path)
    def run(worker):
        """Exercise the delegated attempt through real scoped tools and acceptance gates."""
        args = {"status": "needs_attention", "summary": "No apply_patch", "issue": issue()}
        assert to_mcp_tool(next(t for t in worker.test_tools if t.name == "SubmitTaskResult")).parameters
        rejected = tool(worker, "SubmitTaskResult", **args)
        assert rejected["error_code"] == "REQUIREMENTS_SATISFIED"
        assert "EditTextFile" in rejected["available_capabilities"]["edit_file"]
        assert worker.record.result is None
        tool(worker, "EditTextFile", path="out/result.md", content="Evidence")
        evidence = worker.get_current_tips()["recent_tool_evidence"]
        assert evidence[-1]["tool"] == "EditTextFile"
        assert "content" not in evidence[-1]
        submit_ready(worker, summary="Done")
    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "p", "tasks": [{"id": "t", "instruction": "Write"}]})
        assert finish(agent.multi_agent, "p")["plans"]["p"]["state"] == "completed"
    finally:
        agent._startup_cleanup.close()


def test_forged_evidence_rejected(tmp_path):
    """Only invocation receipts produced by the current worker may support a report."""
    agent = make_agent(tmp_path)
    def run(worker):
        """Exercise the delegated attempt through real scoped tools and acceptance gates."""
        result = tool(worker, "SubmitTaskResult", status="needs_attention", summary="Claim",
                      issue=issue(evidence_ids=["invented"]))
        assert result["error_code"] == "UNKNOWN_EVIDENCE"
        tool(worker, "EditTextFile", path="out/result.md", content="Evidence")
        submit_ready(worker, summary="Done")
    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "p", "tasks": [{"id": "t", "instruction": "Write"}]})
        assert finish(agent.multi_agent, "p")["plans"]["p"]["state"] == "completed"
    finally:
        agent._startup_cleanup.close()


def test_chat_preserves_interruption_and_planning_budget(tmp_path, monkeypatch):
    """Repeated discussion remains possible after stage planning is exhausted."""
    agent = make_agent(tmp_path, limits={"planning_revisions": 1})
    planner = install_planner(agent, monkeypatch, lambda context, turn: AIMessage(content="Waiting for your decision."))
    service = agent.multi_agent
    service._planning_turns[agent.multi_agent.stage_key(agent.stage_manager.get_current_stage())] = 1
    service.set_issue("input", "Select a format", "Reply with the format")
    original = service.issue.copy()
    try:
        for _ in range(5):
            agent.custom_chat("What is happening?")
        assert len(planner.contexts) == 5
        assert service.planning_used() == 1
        assert service.issue == original and agent._need_human
        assert not service.records
    finally:
        agent._startup_cleanup.close()


def test_budget_pause_can_grant_and_resume_exactly_once(tmp_path, monkeypatch):
    """Explicit additions preserve usage and duplicate recovery cannot launch twice."""
    agent = make_agent(tmp_path, limits={"worker_tool_calls": 1})
    install_planner(agent, monkeypatch)
    service = agent.multi_agent
    starts = []
    def run(worker):
        """Exercise the delegated attempt through real scoped tools and acceptance gates."""
        starts.append(worker)
        if len(starts) == 1:
            tool(worker, "CurrentTips")
        tool(worker, "EditTextFile", path="out/result.md", content="Evidence")
        submit_ready(worker, summary="Done")
    service.runner_factory = run
    try:
        agent.one_loop()
        assert service.issue["kind"] == "budget"
        assert service.issue["budget"]["dimension"] == "worker_tool_calls"
        old_calls = starts[0].record.calls
        request = {"issue_id": service.issue["id"], "action": "grant", "grant": {"worker_tool_calls": 10}}
        service.recover(request)
        service.recover(request)
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
        assert len(starts) == 2
        assert starts[0].record.budget is starts[1].record.budget
        assert starts[1].record.calls > old_calls
        assert len(service.recovery_history) == 1
    finally:
        agent._startup_cleanup.close()


def test_chat_cannot_dispatch_and_review_cannot_be_bypassed(tmp_path, monkeypatch):
    """Read-only conversation and normal replies cannot bypass execution gates."""
    from test_multi_agent_supervisor import plan_message
    agent = make_agent(tmp_path, stages=[stage("review", need_human_check=True)])
    install_planner(agent, monkeypatch, lambda context, turn: plan_message(context, "forbidden", [{"id": "t", "instruction": "Write"}]))
    try:
        with pytest.raises(PermissionError, match="read-only"):
            agent.custom_chat("Explain")
        assert not agent.multi_agent.plans
        agent.multi_agent.set_issue("review", "Review required", "Review first")
        with pytest.raises(ValueError, match="human review"):
            agent.multi_agent.recover({"issue_id": agent.multi_agent.issue["id"], "message": "looks fine"})
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("kind", ["capability", "environment"])
def test_general_prerequisite_pause_rechecks_before_resume(tmp_path, monkeypatch, kind):
    """The same admission and recovery code handles any registered prerequisite."""
    agent = make_agent(tmp_path)
    service = agent.multi_agent
    install_planner(agent, monkeypatch, confirm_external=True)
    available = False
    service.requirement_checks.register("fixture_ready", lambda service, record, value: {
        "satisfied": available, "required_by": "Fixture contract", "external": True, "next_action": "Prepare the fixture."})
    starts = []
    def run(worker):
        """Exercise the delegated attempt through real scoped tools and acceptance gates."""
        starts.append(worker)
        if len(starts) == 1:
            tool(worker, "SubmitTaskResult", status="needs_attention", summary="A prerequisite is missing",
                 issue={"kind": kind, "summary": "Fixture prerequisite is missing", "next_action": "Prepare it and recheck",
                        "conditions": [{"kind": "fixture_ready", "value": "fixture"}]})
        else:
            tool(worker, "EditTextFile", path="out/result.md", content="evidence")
            submit_ready(worker, summary="Done")
    service.runner_factory = run
    try:
        agent.one_loop()
        assert service.issue["kind"] == kind
        assert service.issue["source"] == "super_report"
        assert service.issue["checks"][0]["satisfied"] is False
        request = {"issue_id": service.issue["id"]}
        with pytest.raises(ValueError, match="Prerequisites"):
            service.recover(request)
        assert len(starts) == 1
        available = True
        service.recover(request)
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
    finally:
        agent._startup_cleanup.close()


def test_repairable_report_returns_to_super_without_human_pause(tmp_path, monkeypatch):
    """A recoverable task report requests bounded replanning rather than user input."""
    agent = make_agent(tmp_path)
    planner = install_planner(agent, monkeypatch)
    attempts = []
    def run(worker):
        """Exercise the delegated attempt through real scoped tools and acceptance gates."""
        attempts.append(worker)
        if len(attempts) == 1:
            tool(worker, "Check")
            tool(worker, "SubmitTaskResult", status="needs_attention", summary="Revise the task",
                 issue={"kind": "repairable", "summary": "Need a revised implementation", "next_action": "Replan with the feedback",
                        "evidence_ids": [worker.record.tool_evidence[-1]["id"]]})
        else:
            tool(worker, "EditTextFile", path="out/result.md", content="evidence")
            submit_ready(worker, summary="Done")
    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert agent.multi_agent.workflow_state == "completed"
        assert not agent.multi_agent.issue and len(attempts) == 2
        assert planner.contexts[1]["previous_result"]["coordination_required"]["disposition"] == "coordinate"
    finally:
        agent._startup_cleanup.close()


def test_subtree_pause_preserves_accepted_child_and_resumes_remaining_work(tmp_path, monkeypatch):
    """Resume from the uncompleted child while retaining accepted files and stage state."""
    agent = make_agent(tmp_path, stages=[stage("spec", stage=[
        stage("first", output_files=["out/first.txt"]), stage("second", output_files=["out/second.txt"])])])
    install_planner(agent, monkeypatch, confirm_external=True)
    conditions = require_external_file(agent)
    calls = []
    def run(worker):
        """Exercise the delegated attempt through real scoped tools and acceptance gates."""
        tips = worker.get_current_tips()
        calls.append(tips["stage_index"])
        if tips["stage_index"] == 0:
            tool(worker, "EditTextFile", path="out/first.txt", content="accepted evidence")
            tool(worker, "SetCurrentStageJournal", journal="First done")
            tool(worker, "CompleteSubStage", step_token=tips["step_token"])
            tool(worker, "SubmitTaskResult", status="needs_attention", summary="First accepted; second needs input",
                 issue={"kind": "input", "summary": "Choose the format", "next_action": "Specify the format", "input_request": format_question(), "conditions": conditions})
        else:
            assert (tmp_path / "out/first.txt").read_text() == "accepted evidence"
            tool(worker, "EditTextFile", path="out/second.txt", content="evidence")
            tool(worker, "SetCurrentStageJournal", journal="Second done")
            tool(worker, "CompleteSubStage", step_token=tips["step_token"])
            submit_ready(worker, summary="Both accepted")
    service = agent.multi_agent
    service.runner_factory = run
    try:
        agent.one_loop()
        assert agent.stage_manager.stages[0].is_completed()
        request = {"issue_id": service.issue["id"], "action": "reply", "message": "Text"}
        (tmp_path / "authority.txt").write_text("Required interface specification")
        service.recover(request)
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
        assert calls == [0, 1]
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("interruptions", [1, 2])
def test_final_submission_is_recovered_without_reexecuting_completed_children(tmp_path, monkeypatch, interruptions, restart):
    """A missing final submission is recovered under a fresh lease before acceptance."""
    agent = make_agent(tmp_path, stages=[stage("spec", stage=[stage("last", output_files=["out/result.md"])])])
    install_planner(agent, monkeypatch)
    starts = []
    def run(worker):
        """Exercise the delegated attempt through real scoped tools and acceptance gates."""
        starts.append(worker)
        tips = worker.get_current_tips()
        if len(starts) == 1:
            tool(worker, "EditTextFile", path="out/result.md", content="evidence")
            tool(worker, "SetCurrentStageJournal", journal="Completed the child")
            tool(worker, "CompleteSubStage", step_token=tips["step_token"])
        if len(starts) <= interruptions:
            worker.timeout()
        else:
            assert tips["scope_done"]
            submit_ready(worker, summary="Completed child evidence verified")
    service = agent.multi_agent
    service.runner_factory = run
    try:
        agent.one_loop()
        seen = set()
        for _ in range(interruptions):
            assert service.issue["kind"] == "execution", service.status()
            assert service.issue["category"] == "worker_timeout"
            assert service.issue["id"] not in seen
            seen.add(service.issue["id"])
            request = {"issue_id": service.issue["id"], "action": "resume"}
            if restart:
                agent._startup_cleanup.close()
                agent = make_agent(tmp_path, no_history=False,
                    stages=[stage("spec", stage=[stage("last", output_files=["out/result.md"])])])
                install_planner(agent, monkeypatch)
                service = agent.multi_agent
                service.runner_factory = run
                assert service._scheduler is None
            if len(starts) >= service.settings.limits.task_max_attempts:
                request.update(action="grant", grant={"task_max_attempts": 1})
            service.recover(request)
            service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
        assert len(starts) == interruptions + 1
        assert [worker.record.key for worker in starts] == [
            f"stage-001-last-sub-{number:03d}" for number in range(1, interruptions + 2)]
        assert [worker.record.display_name for worker in starts] == [
            f"1-last-{number}" for number in range(1, interruptions + 2)]
    finally:
        agent._startup_cleanup.close()


def test_tool_circuit_recovers_final_subtree_submission(tmp_path, monkeypatch):
    """An exhausted stage list still waits for a real submission after a tool circuit."""
    agent = make_agent(tmp_path, stages=[stage("spec", stage=[stage("last", output_files=["out/result.md"])])],
                       limits={"tool_error_streak": 1})
    install_planner(agent, monkeypatch)
    service = agent.multi_agent
    starts = []

    def run(worker):
        """Complete the child once, then submit its result under the recovered lease."""
        starts.append(worker)
        tips = worker.get_current_tips()
        if not tips["scope_done"]:
            tool(worker, "EditTextFile", path="out/result.md", content="evidence")
            tool(worker, "SetCurrentStageJournal", journal="Completed the child")
            assert tool(worker, "CompleteSubStage", step_token=tips["step_token"])["scope_done"]
            assert service.observe_worker_failure(worker.record, "tool_failure", subject="Tool")
            return
        assert "Completed the child" in worker.record.feedback.values()
        assert worker.record.budget is starts[0].record.budget
        assert tool(worker, "SubmitTaskResult", summary="Completed child evidence verified")["submitted"]

    service.runner_factory = run
    try:
        agent.one_loop()
        assert service.workflow_state == "completed", service.status()
        assert len(starts) == 2 and service.issue is None
        assert agent.stage_manager.stages[0].is_completed()
    finally:
        agent._startup_cleanup.close()


def test_modified_accepted_artifacts_require_revalidation(tmp_path, monkeypatch):
    """Changing accepted evidence cannot preserve a stale completion or review."""
    agent = make_agent(tmp_path, stages=[stage("spec", stage=[
        stage("first", output_files=["out/first.txt"]), stage("second", output_files=["out/second.txt"])])])
    install_planner(agent, monkeypatch, confirm_external=True)
    conditions = require_external_file(agent)
    def run(worker):
        """Accept the first child and request input for the second."""
        tips = worker.get_current_tips()
        tool(worker, "EditTextFile", path="out/first.txt", content="accepted")
        tool(worker, "SetCurrentStageJournal", journal="First accepted")
        tool(worker, "CompleteSubStage", step_token=tips["step_token"])
        tool(worker, "SubmitTaskResult", status="needs_attention", summary="Need a decision",
             issue={"kind": "input", "summary": "Choose format", "next_action": "Reply", "input_request": format_question(), "conditions": conditions})
    service = agent.multi_agent
    service.runner_factory = run
    try:
        agent.one_loop()
        assert agent.stage_manager.stages[0].is_completed()
        (tmp_path / "out/first.txt").write_text("changed outside the worker")
        (tmp_path / "authority.txt").write_text("Required specification")
        service.recover({"issue_id": service.issue["id"], "action": "reply", "message": "Use text"}, start=False)
        assert agent.stage_manager.stage_index == 0
        assert not agent.stage_manager.stages[0].is_completed()
        assert agent.stage_manager.stages[0].meta_get_journal() is None
    finally:
        agent._startup_cleanup.close()


def test_failed_chat_does_not_close_paused_runtime(tmp_path, monkeypatch):
    """A rejected discussion tool cannot turn a live paused workflow into terminal failure."""
    from ucagent.runtime.host import RuntimeHost
    from ucagent.runtime.control.commands import CommandSession
    from test_multi_agent_supervisor import plan_message
    agent = make_agent(tmp_path)
    install_planner(agent, monkeypatch, lambda context, turn: plan_message(context, "forbidden", [{"id": "t", "instruction": "Write"}]))
    host = RuntimeHost(agent, mode="once")
    host.attach_control("test")
    service = agent.multi_agent
    service.set_issue("input", "Choose format", "Reply with a format")
    host.start()
    try:
        session = CommandSession(tmp_path)
        operation = host.registry.execute('chat "Explain the pause"', session).data
        outcome = host.operations.wait(operation["id"], 5)
        assert outcome["state"] == "failed"
        deadline = time.monotonic() + 2
        while host.snapshot()["execution"] != "waiting_human" and time.monotonic() < deadline:
            time.sleep(.01)
        assert host.snapshot()["instance"] == "ready"
        assert service.issue["kind"] == "input"
        assert not service.records
    finally:
        host.request_shutdown()
        host.wait(5)



def test_recovery_start_failure_retains_grant_and_actionable_pause(tmp_path, monkeypatch):
    """A failed thread launch cannot lose recovery or duplicate an approved grant."""
    import threading
    agent = make_agent(tmp_path)
    install_planner(agent, monkeypatch)
    service = agent.multi_agent
    service.set_issue("budget", "Planning exhausted", "Add planning budget",
                      budget={"dimension": "planning_revisions", "used": 3, "limit": 3})
    def run(worker):
        """Produce real evidence after the execution service becomes available."""
        tool(worker, "EditTextFile", path="out/result.md", content="evidence")
        submit_ready(worker, summary="Done")
    service.runner_factory = run
    request = {"issue_id": service.issue["id"], "action": "grant", "grant": {"planning_revisions": 2}}
    original_start = threading.Thread.start
    def fail_supervisor_start(thread):
        """Inject a runtime resource failure only at the supervisor launch boundary."""
        if thread.name == "ucagent-supervisor":
            raise RuntimeError("Execution service unavailable")
        return original_start(thread)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", fail_supervisor_start)
            with pytest.raises(RuntimeError, match="unavailable"):
                service.recover(request)
        assert service.issue["kind"] == "environment"
        assert service.workflow_thread is None
        assert service.supervisor_limit("planning_revisions") == 2
        assert service.recover(request)["duplicate"]
        service.recover({"issue_id": service.issue["id"]})
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
    finally:
        agent._startup_cleanup.close()


def test_restart_preserves_worker_budget_and_rechecks_pending_file(tmp_path, monkeypatch):
    """Restart never erases a worker's usage or bypasses a saved prerequisite check."""
    agent = make_agent(tmp_path, stages=[stage("one", reference_files=["ready.txt"], output_files=["out/result.md"])])
    install_planner(agent, monkeypatch, confirm_external=True)
    service = agent.multi_agent
    def waiting(worker):
        """Pause through the public worker result contract."""
        tool(worker, "SubmitTaskResult", status="needs_attention", summary="Missing input",
             issue={"kind": "environment", "summary": "Required input missing", "next_action": "Provide input",
                    "conditions": [{"kind": "file_exists", "value": "ready.txt"}]})
    service.runner_factory = waiting
    agent.one_loop()
    original_issue = service.issue["id"]
    used = next(iter(service._task_budgets.values())).attempts
    assert used == 1
    agent._startup_cleanup.close()
    restored = make_agent(tmp_path, no_history=False, stages=[stage("one", reference_files=["ready.txt"], output_files=["out/result.md"])])
    try:
        service = restored.multi_agent
        assert service.issue["id"] == original_issue
        assert next(iter(service._task_budgets.values())).attempts == used
        with pytest.raises(ValueError, match="Prerequisites"):
            service.recover({"issue_id": original_issue, "action": "resume"}, start=False)
        (tmp_path / "ready.txt").write_text("ready")
        service.recover({"issue_id": original_issue, "action": "resume"}, start=False)
        assert service.issue is None
        assert next(iter(service._task_budgets.values())).attempts == used
        assert service.recovery_history[-1]["issue_id"] == original_issue
        assert service.allocate_worker_id(0) == "stage-001-one-sub-002"
    finally:
        restored._startup_cleanup.close()


def test_restart_preserves_supervisor_usage_and_freezes_human_wait(tmp_path, monkeypatch):
    """Restart restores measured Super use and excludes human waiting from Sub time."""
    from ucagent.core.multi_agent.super_agent.service import TaskBudget
    agent = make_agent(tmp_path)
    service = agent.multi_agent
    stage_key = service.stage_key(agent.stage_manager.get_current_stage())
    service._supervisor_usage[stage_key] = {"backend_turns": 3, "rounds": 4, "calls": 5, "remaining": 12}
    service._task_budgets[(stage_key, ("stage", stage_key))] = TaskBudget(attempts=1, deadline=time.monotonic() + 30)
    service.set_issue("input", "Choose a format", "Reply with a format")
    json = __import__("json")
    before = json.loads((tmp_path / ".ucagent/ucagent_info.json").read_text())["multi_agent"]["budgets"][0]["budget"]["deadline"]
    # Saving much later while still waiting must not charge that interval.
    with monkeypatch.context() as patch:
        patch.setattr("ucagent.core.multi_agent.super_agent.service.time.monotonic", lambda: service._paused_at + 500)
        service.save_state()
    agent._startup_cleanup.close()
    restored = make_agent(tmp_path, no_history=False)
    try:
        service = restored.multi_agent
        assert service._supervisor_usage[stage_key] == {"backend_turns": 3, "rounds": 4, "calls": 5, "remaining": 12}
        remaining = next(iter(service._task_budgets.values())).deadline - time.monotonic()
        assert before - 2 < remaining <= before
        service.recover({"issue_id": service.issue["id"], "action": "reply", "message": "Markdown"}, start=False)
        assert service._supervisor_usage[stage_key]["calls"] == 5
    finally:
        restored._startup_cleanup.close()


def complete_recovery_stage(agent):
    """Complete real stage gates after reading each declared input through the bound tool."""
    with agent.multi_agent.driver.ownership():
        current = agent.stage_manager.get_current_stage()
        current.refresh_reference_files()
        for name in current.reference_files:
            agent.tool_read_text.invoke({"path": name})
        current.meta_set_journal("Checked the current files")
        result = agent.stage_manager.complete(2)
        assert result.get("complete"), result


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("nested", [False, True])
def test_resume_generated_references_preserves_stage(tmp_path, restart, nested):
    """Generated references have the same membership before and after process reconstruction."""
    stages = [stage("produce", output_files=["out/source.txt"]),
              stage("consume", reference_files=["out/source.txt"], output_files=["out/result.txt"]),
              stage("pending")]
    if nested:
        stages = [stage("consume", reference_files=["out/source.txt"], stage=[stages[0]]), stages[2]]
    agent = make_agent(tmp_path, stages=stages)
    try:
        assert [item.name for item in agent.stage_manager.stages] == ["produce", "consume", "pending"]
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out/source.txt").write_text("Generated during execution")
        complete_recovery_stage(agent)
        (tmp_path / "out/result.txt").write_text("Validated output")
        with agent.multi_agent.driver.ownership():
            assert not agent.stage_manager.check(2)["check_pass"]
        complete_recovery_stage(agent)
        agent.multi_agent.set_issue("operator", "Paused", "Continue")
        assert "out/source.txt" in agent.multi_agent._accepted_at_pause[1]
        if restart:
            agent._startup_cleanup.close()
            agent = make_agent(tmp_path, stages=stages, no_history=False)
        service = agent.multi_agent
        service.recover({"issue_id": service.issue["id"]}, start=False)
        assert agent.stage_manager.stage_index == 2
        assert all(item.is_completed() for item in agent.stage_manager.stages[:2])
        assert "revalidation" not in service.recovery_history[-1]
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("change", ["added", "deleted", "modified"])
def test_resume_detects_declared_input_changes(tmp_path, restart, change):
    """Live and restarted continuations invalidate the same earliest affected stage."""
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs/a.txt").write_text("Original input")
    stages = [stage("accepted", reference_files=["inputs/*.txt"]), stage("pending")]
    agent = make_agent(tmp_path, stages=stages)
    try:
        complete_recovery_stage(agent)
        agent.multi_agent.set_issue("operator", "Paused", "Continue")
        path = "inputs/b.txt" if change == "added" else "inputs/a.txt"
        if change == "deleted":
            (tmp_path / path).unlink()
        else:
            (tmp_path / path).write_text("Changed input")
        if restart:
            agent._startup_cleanup.close()
            agent = make_agent(tmp_path, stages=stages, no_history=False)
        service = agent.multi_agent
        notices = []
        service.event_sink = lambda text, **kwargs: notices.append(text)
        service.recover({"issue_id": service.issue["id"]}, start=False)
        assert agent.stage_manager.stage_index == 0
        assert not agent.stage_manager.stages[0].is_completed()
        assert not any(agent.stage_manager.stages[0].reference_files.values())
        reason = service.recovery_status()["history"][-1]["revalidation"]
        assert reason["from_stage_index"] == 1 and reason["stage_index"] == 0
        assert reason["files"] == [{"path": path, "change": change}]
        assert notices == [reason["message"]]
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("restart", [False, True])
def test_resume_current_stage_revokes_old_read_and_review(tmp_path, restart):
    """Changed current evidence requires reading and human approval again without rewinding."""
    (tmp_path / "input.txt").write_text("Original input")
    stages = [stage("accepted"), stage("pending", reference_files=["input.txt"],
              output_files=["out/result.txt"], need_human_check=True), stage("next")]
    agent = make_agent(tmp_path, stages=stages)
    try:
        complete_recovery_stage(agent)
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out/result.txt").write_text("Reviewed output")
        current = agent.stage_manager.get_current_stage()
        with agent.multi_agent.driver.ownership():
            agent.tool_read_text.invoke({"path": "input.txt"})
            current.meta_set_journal("Reviewed original result")
            assert agent.stage_manager.check(2)["check_pass"]
            current.do_hmcheck_pass("Approved original files")
            agent.stage_manager.save_stage_info()
        agent.multi_agent.set_issue("operator", "Paused before submission", "Continue")
        (tmp_path / "input.txt").write_text("Changed input")
        (tmp_path / "out/result.txt").write_text("Changed output")
        if restart:
            agent._startup_cleanup.close()
            agent = make_agent(tmp_path, stages=stages, no_history=False)
        service = agent.multi_agent
        service.recover({"issue_id": service.issue["id"]}, start=False)
        assert agent.stage_manager.stage_index == 1
        assert agent.stage_manager.stages[0].is_completed()
        current = agent.stage_manager.get_current_stage()
        assert current.reference_files == {"input.txt": False}
        assert current.get_hmcheck_state()[0] is None
        with service.driver.ownership():
            current.meta_set_journal("Rechecking edited files")
            assert not agent.stage_manager.check(2)["check_pass"]
            agent.tool_read_text.invoke({"path": "input.txt"})
            assert agent.stage_manager.check(2)["check_pass"]
            assert not agent.stage_manager.complete(2).get("complete")
            current.do_hmcheck_pass("Approved edited files")
            assert agent.stage_manager.complete(2)["complete"]
        assert (tmp_path / "out/result.txt").read_text() == "Changed output"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("restart", [False, True])
def test_resume_does_not_repeat_stage_entry_actions(tmp_path, restart):
    """Restoring a reached stage runs neither its entry command nor its entry hook again."""
    from types import SimpleNamespace
    stages = [stage("accepted", output_files=["out/result.txt"]),
              stage("pending", pre_cmds=["printf 'entry\\n' >> out/result.txt"])]
    agent = make_agent(tmp_path, stages=stages)
    try:
        entries = []
        agent.stage_manager.runtime_hooks.append(SimpleNamespace(on_stage_start=lambda workspace: entries.append(workspace)))
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out/result.txt").write_text("Accepted\n")
        complete_recovery_stage(agent)
        assert len(entries) == 1
        agent.multi_agent.set_issue("operator", "Paused", "Continue")
        if restart:
            agent._startup_cleanup.close()
            agent = make_agent(tmp_path, stages=stages, no_history=False)
            agent.stage_manager.runtime_hooks.append(SimpleNamespace(on_stage_start=lambda workspace: entries.append(workspace)))
        assert (tmp_path / "out/result.txt").read_text() == "Accepted\nentry\n"
        service = agent.multi_agent
        service.recover({"issue_id": service.issue["id"]}, start=False)
        assert agent.stage_manager.stage_index == 1
        assert len(entries) == 1
        assert (tmp_path / "out/result.txt").read_text() == "Accepted\nentry\n"
    finally:
        agent._startup_cleanup.close()


def test_resume_compares_before_checker_initialization_and_keeps_batches(tmp_path, monkeypatch):
    """A restored checker may write, but only after recovery compares the operator's files."""
    from test_multi_agent_submission import SubmissionBatchChecker, batch_stage
    from pathlib import Path
    stages = [stage("accepted", output_files=["out/result.txt"]), batch_stage()]
    agent = make_agent(tmp_path, stages=stages)
    original_init = SubmissionBatchChecker.on_init

    def writing_init(checker):
        """Model a supported checker initialization side effect in the temporary workspace."""
        target = Path(checker.workspace) / "out/result.txt"
        target.write_text(target.read_text() + "initialized\n")
        original_init(checker)

    monkeypatch.setattr(SubmissionBatchChecker, "on_init", writing_init)
    try:
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out/result.txt").write_text("Accepted\n")
        complete_recovery_stage(agent)
        (tmp_path / "out/first.txt").write_text("Batch one")
        with agent.multi_agent.driver.ownership():
            assert not agent.stage_manager.check(2)["check_pass"]
        batch = agent.stage_manager.get_current_stage().checker[0].batch
        assert batch.tbd_task_list == ["out/second.txt"]
        agent.multi_agent.set_issue("operator", "Paused", "Continue")
        agent._startup_cleanup.close()
        agent = make_agent(tmp_path, stages=stages, no_history=False)
        assert (tmp_path / "out/result.txt").read_text() == "Accepted\ninitialized\n"
        service = agent.multi_agent
        service.recover({"issue_id": service.issue["id"]}, start=False)
        assert agent.stage_manager.stage_index == 1
        assert "revalidation" not in service.recovery_history[-1]
        assert (tmp_path / "out/result.txt").read_text() == "Accepted\ninitialized\ninitialized\n"
        batch = agent.stage_manager.get_current_stage().checker[0].batch
        assert batch.tbd_task_list == ["out/second.txt"]
        (tmp_path / "out/second.txt").write_text("Batch two")
        complete_recovery_stage(agent)
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("unreadable_at_pause", [False, True])
def test_resume_unreadable_evidence_stays_paused_until_repaired(tmp_path, monkeypatch, unreadable_at_pause):
    """Failure to read evidence is not equality; a repaired unknown baseline is revalidated."""
    from pathlib import Path
    stages = [stage("accepted", output_files=["out/result.txt"]), stage("pending")]
    agent = make_agent(tmp_path, stages=stages)
    original_open = Path.open

    def denied(path, *args, **kwargs):
        """Fail only the declared artifact, leaving runtime checkpoint writes functional."""
        if path == tmp_path / "out/result.txt":
            raise PermissionError("Test artifact is unreadable")
        return original_open(path, *args, **kwargs)

    try:
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out/result.txt").write_text("Accepted")
        complete_recovery_stage(agent)
        if not unreadable_at_pause:
            agent.multi_agent.set_issue("operator", "Paused", "Continue")
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", denied)
            if unreadable_at_pause:
                agent.multi_agent.set_issue("operator", "Paused", "Continue")
            issue_id = agent.multi_agent.issue["id"]
            with pytest.raises(ValueError, match="out/result.txt"):
                agent.multi_agent.recover({"issue_id": issue_id}, start=False)
            assert agent.multi_agent.issue["id"] == issue_id
            assert agent.multi_agent.workflow_state == "paused"
            assert agent.stage_manager.stage_index == 1
            assert not agent.multi_agent.recovery_history
        agent.multi_agent.recover({"issue_id": issue_id}, start=False)
        assert agent.stage_manager.stage_index == (0 if unreadable_at_pause else 1)
    finally:
        agent._startup_cleanup.close()


def test_resume_rejects_incomplete_checkpoint_contract_without_overwriting(tmp_path):
    """Old pause evidence cannot establish the current stage's saved file versions."""
    import json
    agent = make_agent(tmp_path)
    agent.multi_agent.set_issue("operator", "Paused", "Continue")
    agent._startup_cleanup.close()
    checkpoint = tmp_path / ".ucagent/multi_checkpoint.json"
    progress = tmp_path / ".ucagent/ucagent_info.json"
    previous_progress = progress.read_bytes()
    checkpoint.write_text(json.dumps({"version": 1}))
    previous_checkpoint = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="unified workflow progress"):
        make_agent(tmp_path, no_history=False)
    assert checkpoint.read_bytes() == previous_checkpoint
    assert progress.read_bytes() == previous_progress


@pytest.mark.parametrize("multi", [False, True])
@pytest.mark.parametrize("progress_file", [None, "workflow_progress.json"])
def test_unified_progress_restores_stage_batch_and_super(tmp_path, multi, progress_file):
    """One configured progress file preserves pending batch work and Super decisions."""
    import json
    from test_multi_agent_submission import batch_stage
    from contextlib import nullcontext
    cfg = {"vmanager.progress_file": progress_file}
    agent = make_agent(tmp_path, stages=[batch_stage()], multi=multi, config_overrides=cfg)
    try:
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out/first.txt").write_text("completed batch")
        with agent.multi_agent.driver.ownership() if multi else nullcontext():
            agent.stage_manager.check(2)
        if multi:
            agent.multi_agent.queue_instruction("Keep the existing result")
            agent.multi_agent.set_issue("operator", "Paused", "Continue")
        agent._startup_cleanup.close()
        path = tmp_path / ".ucagent" / (progress_file or "ucagent_info.json")
        saved = json.loads(path.read_text())
        batch = saved["stages_info"]["0"]["meta_data"]["batches"]["0:outputs"]
        assert batch["gen_task_list"] == ["out/first.txt"]
        assert batch["tbd_task_list"] == ["out/second.txt"]
        assert not (tmp_path / ".ucagent/multi_checkpoint.json").exists()
        assert not list((tmp_path / ".ucagent").glob("batch_checkpoint_*.json"))
        if progress_file:
            assert not (tmp_path / ".ucagent/ucagent_info.json").exists()
        if multi:
            assert not {"workflow", "stages", "recovered"} & saved["multi_agent"].keys()
            assert saved["multi_agent"]["version"] == 2
        agent = make_agent(tmp_path, stages=[batch_stage()], multi=multi, no_history=False, config_overrides=cfg)
        restored = agent.stage_manager.get_current_stage().checker[0].batch
        assert restored.gen_task_list == batch["gen_task_list"]
        assert restored.tbd_task_list == batch["tbd_task_list"]
        if multi:
            service = agent.multi_agent
            assert service.issue["id"] == saved["multi_agent"]["issue"]["id"]
            assert service.operator_instructions[0]["message"] == "Keep the existing result"
            request = {"issue_id": service.issue["id"]}
            service.recover(request, start=False)
            service.save_state()
            agent._startup_cleanup.close()
            agent = make_agent(tmp_path, stages=[batch_stage()], no_history=False, config_overrides=cfg)
            assert agent.multi_agent.recover(request, start=False)["duplicate"]
    finally:
        agent._startup_cleanup.close()


def test_recovery_publishes_revalidation_and_grant_together(tmp_path, monkeypatch):
    """No saved snapshot pairs a reopened stage with a stale recovery decision."""
    import copy
    import ucagent.util.functions as fc
    from ucagent.core.multi_agent.super_agent.service import TaskBudget
    agent = make_agent(tmp_path, stages=[stage("first", output_files=["out/first.txt"]), stage("second")])
    try:
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out/first.txt").write_text("initial")
        complete_recovery_stage(agent)
        service = agent.multi_agent
        service._task_budgets[(0, ("stage", 0))] = TaskBudget(attempts=2)
        service.set_issue("operator", "Paused", "Continue")
        issue_id = service.issue["id"]
        (tmp_path / "out/first.txt").write_text("changed by operator")
        snapshots = []
        original = fc.save_ucagent_info

        def capture(workspace, data, **kwargs):
            """Observe every actual disk commit while preserving the production writer."""
            snapshots.append(copy.deepcopy(data))
            original(workspace, data, **kwargs)

        monkeypatch.setattr(fc, "save_ucagent_info", capture)
        service.recover({"issue_id": issue_id, "action": "grant", "grant": {"planning_revisions": 2}}, start=False)
        assert len(snapshots) == 1
        saved = snapshots[0]
        assert saved["stage_index"] == 0
        assert not saved["stages_info"]["0"]["is_completed"]
        assert saved["multi_agent"]["issue"] is None
        assert saved["multi_agent"]["stage_grants"][0]["planning_revisions"] == 2
        assert saved["multi_agent"]["recovery_history"][-1]["issue_id"] == issue_id
        assert saved["multi_agent"]["budgets"][0]["budget"]["attempts"] == 2
    finally:
        agent._startup_cleanup.close()


def test_overlapping_progress_updates_keep_both_states(tmp_path):
    """A concurrent Super save cannot overwrite or publish half of a stage update."""
    import json
    import threading
    from concurrent.futures import ThreadPoolExecutor
    agent = make_agent(tmp_path)
    manager = agent.stage_manager
    path = tmp_path / ".ucagent/ucagent_info.json"
    previous = path.read_bytes()
    entered, release = threading.Event(), threading.Event()

    def update_stage():
        """Hold a logical update open without holding locks needed by Super."""
        with manager.progress_update():
            manager.set_data("verified_items", ["a"])
            manager.save_stage_info()
            entered.set()
            assert release.wait(5)
            manager.set_data("verified_items", ["a", "b"])
            manager.save_stage_info()

    try:
        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(update_stage)
            try:
                assert entered.wait(5)
                pool.submit(agent.multi_agent.queue_instruction, "Retain both results").result(5)
                assert path.read_bytes() == previous
            finally:
                release.set()
            future.result(5)
        saved = json.loads(path.read_text())
        assert saved["stage_data"]["verified_items"] == ["a", "b"]
        assert saved["multi_agent"]["instructions"][0]["message"] == "Retain both results"
    finally:
        agent._startup_cleanup.close()


def test_unified_progress_replace_failure_retains_previous_snapshot(tmp_path, monkeypatch):
    """A failed atomic publication leaves the last complete stage/Super state readable."""
    import json
    import ucagent.util.functions as fc
    agent = make_agent(tmp_path)
    path = tmp_path / ".ucagent/ucagent_info.json"
    previous = path.read_bytes()

    def fail_replace(source, target):
        """Inject a publication failure without changing the existing file."""
        raise OSError("injected unified progress failure")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(fc.os, "replace", fail_replace)
            with pytest.raises(RuntimeError, match="injected unified progress failure"):
                with agent.stage_manager.progress_update():
                    agent.stage_manager.set_data("checked", True)
                    agent.multi_agent.queue_instruction("Pending durable instruction")
        assert path.read_bytes() == previous
        assert not list(path.parent.glob(f".{path.name}.*.tmp"))
        agent.multi_agent.save_state()
        saved = json.loads(path.read_text())
        assert saved["stage_data"]["checked"] is True
        assert saved["multi_agent"]["instructions"][0]["message"] == "Pending durable instruction"
    finally:
        agent._startup_cleanup.close()


def test_restart_identity_uses_stage_name_not_rendered_batch_description(tmp_path):
    """Descriptions may change when checker state is rebuilt; identity must remain stable."""
    from test_multi_agent_submission import batch_stage
    stages = [batch_stage()]
    stages[0]["desc"] = "Remaining work: {TOTAL_ITEMS}"
    agent = make_agent(tmp_path, stages=stages)
    try:
        agent.multi_agent.set_issue("operator", "Paused", "Continue")
        agent._startup_cleanup.close()
        # Change only explanatory text, retaining the declared workflow stage.
        stages[0]["desc"] = "Review and finish the current batch"
        agent = make_agent(tmp_path, stages=stages, no_history=False)
        assert agent.multi_agent.issue["kind"] == "operator"
        assert agent.stage_manager.get_current_stage().name == "batches"
    finally:
        agent._startup_cleanup.close()


def test_same_checker_class_keeps_distinct_batch_states(tmp_path):
    """Two checker instances in one stage must not overwrite each other's batch lists."""
    import copy
    from test_multi_agent_submission import batch_stage
    declaration = batch_stage()
    declaration["checker"].append(copy.deepcopy(declaration["checker"][0]))
    declaration["checker"][1]["name"] = "second"
    agent = make_agent(tmp_path, stages=[declaration])
    try:
        current = agent.stage_manager.get_current_stage()
        first, second = [checker.batch for checker in current.checker]
        first.gen_task_list = ["out/first.txt"]
        first.tbd_task_list = ["out/second.txt"]
        first.save_state()
        second.save_state()
        agent.multi_agent.set_issue("operator", "Paused", "Continue")
        agent._startup_cleanup.close()
        agent = make_agent(tmp_path, stages=[declaration], no_history=False)
        first, second = [checker.batch for checker in agent.stage_manager.get_current_stage().checker]
        assert first.gen_task_list == ["out/first.txt"]
        assert first.tbd_task_list == ["out/second.txt"]
        assert second.gen_task_list == []
        assert second.tbd_task_list == ["out/first.txt"]
    finally:
        agent._startup_cleanup.close()
