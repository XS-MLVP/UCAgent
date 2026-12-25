"""Restart boundaries preserve guidance, acceptance and paused stage clocks."""

import json
import threading
import time

import pytest

from multi_agent_fakes import install_planner
from test_multi_agent import make_agent, stage, tool, submit_ready, finish
from test_multi_agent_recovery import complete_recovery_stage


def test_restored_super_final_turn_notifies_current_agent_once(tmp_path, monkeypatch):
    """An existing end timestamp does not replace the current Super's exit notification."""
    agent = make_agent(tmp_path)
    install_planner(agent, monkeypatch)

    def run(sub):
        tool(sub, "EditTextFile", path="out/result.md", content="checked evidence")
        submit_ready(sub, summary="Accepted")

    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        ended = agent.stage_manager.time_end
        assert ended is not None and agent.is_exit()
    finally:
        agent._startup_cleanup.close()

    restored = make_agent(tmp_path, no_history=False)
    planner = install_planner(restored, monkeypatch)
    try:
        assert not restored.is_exit()
        restored.one_loop()
        assert planner.contexts[-1]["workflow_complete"]
        assert restored.is_exit() and restored.stage_manager.time_end == ended
    finally:
        restored._startup_cleanup.close()


@pytest.mark.parametrize("crash", [False, True])
@pytest.mark.parametrize("interrupt_recovery", [False, True])
def test_restart_after_last_child_requires_real_aggregate_submission(tmp_path, monkeypatch, crash, interrupt_recovery):
    """Cancelled or abruptly interrupted children cannot turn into final acceptance."""
    stages = [stage("group", stage=[stage("last", output_files=["out/result.md"])])]
    agent = make_agent(tmp_path, stages=stages)
    install_planner(agent, monkeypatch)
    service = agent.multi_agent
    completed, release = threading.Event(), threading.Event()

    def interrupted(sub):
        """Stop between successful child completion and aggregate submission."""
        tool(sub, "EditTextFile", path="out/result.md", content="checked evidence")
        tool(sub, "SetCurrentStageJournal", journal="Child passed")
        assert tool(sub, "CompleteSubStage", step_token=sub.get_current_tips()["step_token"])["scope_done"]
        completed.set()
        assert release.wait(5)

    service.runner_factory = interrupted
    try:
        service.start_workflow("Verify the original specification")
        assert completed.wait(5)
        checkpoint = tmp_path / ".ucagent/ucagent_info.json"
        saved = checkpoint.read_bytes()
        assert json.loads(saved)["multi_agent"]["pending_submission"] == "stage-001-last-sub-001"
        service.close(0)
        release.set()
        assert service.close(5)["closed"]
        agent._startup_cleanup.close()
        if crash:
            # Recreate exactly the last durable bytes available before shutdown.
            checkpoint.write_bytes(saved)
        agent = make_agent(tmp_path, stages=stages, no_history=False)
        service = agent.multi_agent
        planner = install_planner(agent, monkeypatch)
        calls = []

        def submit(sub):
            """Submit completed evidence without repeating a completed child."""
            calls.append(sub.record.key)
            assert sub.get_current_tips()["scope_done"]
            assert (tmp_path / "out/result.md").read_text() == "checked evidence"
            assert submit_ready(sub, summary="Completed evidence accepted")["submitted"]

        service.runner_factory = submit
        assert service.issue["kind"] == "operator"
        assert service.issue["sub_id"] == "stage-001-last-sub-001"
        assert service._feedback["tasks"][0]["summary"] is None
        assert service.workflow_state != "completed"
        if interrupt_recovery:
            recovery_snapshots = []
            queue = service.queue_instruction

            def capture_recovery(message):
                """Capture the durable instruction before the replacement Sub is enqueued."""
                result = queue(message)
                recovery_snapshots.append(checkpoint.read_bytes())
                return result

            with monkeypatch.context() as patch:
                patch.setattr(service, "queue_instruction", capture_recovery)
                service.recover({"issue_id": service.issue["id"], "message": "Continue"})
                service.workflow_thread.join(5)
            assert service.workflow_state == "completed"
            agent._startup_cleanup.close()
            checkpoint.write_bytes(recovery_snapshots[0])
            agent = make_agent(tmp_path, stages=stages, no_history=False)
            service = agent.multi_agent
            planner = install_planner(agent, monkeypatch)
            service.runner_factory = submit
            calls.clear()
            assert service.issue["sub_id"] == "stage-001-last-sub-001"
        service.recover({"issue_id": service.issue["id"], "message": "Continue and retain the checked evidence"})
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
        assert calls == ["stage-001-last-sub-002"]
        assert planner.contexts[0]["user_instruction"] == "Verify the original specification"
        assert planner.contexts[0]["operator_guidance"][-1]["message"] == "Continue and retain the checked evidence"
        assert service.status()["tasks"][0]["summary"] == "Completed evidence accepted"
    finally:
        release.set()
        agent._startup_cleanup.close()


@pytest.mark.parametrize("change", ["modified", "deleted", "unchanged"])
def test_closed_execution_rechecks_accepted_files_before_initialization(tmp_path, monkeypatch, change):
    """Shutdown has the same evidence gate as an explicit recovery pause."""
    from test_multi_agent_submission import SubmissionBatchChecker, batch_stage
    stages = [stage("accepted", output_files=["out/result.txt"]), batch_stage()]
    agent = make_agent(tmp_path, stages=stages)
    target = tmp_path / "out/result.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text("checked evidence")
    complete_recovery_stage(agent)
    agent._startup_cleanup.close()
    if change == "modified":
        target.write_text("invalid replacement")
    elif change == "deleted":
        target.unlink()
    initializations = []
    original = SubmissionBatchChecker.on_init

    def initialized(checker):
        """Observe checker entry without mutating accepted evidence."""
        initializations.append(True)
        original(checker)

    monkeypatch.setattr(SubmissionBatchChecker, "on_init", initialized)
    agent = make_agent(tmp_path, stages=stages, no_history=False)
    try:
        assert not initializations
        service = agent.multi_agent
        service.recover({"issue_id": service.issue["id"]}, start=False)
        if change == "unchanged":
            assert agent.stage_manager.stage_index == 1
            assert len(initializations) == 1
        else:
            assert not initializations
            assert agent.stage_manager.stage_index == 0
            assert not agent.stage_manager.stages[0].is_completed()
            assert service._feedback["files"] == [{"path": "out/result.txt", "change": change}]
    finally:
        agent._startup_cleanup.close()


def test_first_restarted_plan_retains_goal_feedback_and_new_guidance(tmp_path, monkeypatch):
    """Fresh planning receives the completed stage and the new request before dispatch."""
    stages = [stage("first", output_files=["out/first.txt"]), stage("next", output_files=["out/next.txt"])]
    agent = make_agent(tmp_path, stages=stages)
    service = agent.multi_agent
    service._instruction = "Verify both outputs against the specification"

    def first(sub):
        """Accept only the first scope before the process ends."""
        tool(sub, "EditTextFile", path="out/first.txt", content="first evidence")
        submit_ready(sub, summary="First output verified")

    service.runner_factory = first
    service.submit({"plan_id": "first", "scope": "stage", "tasks": [{"task_ref": "first", "instruction": "Verify first"}]})
    assert finish(service, "first")["plans"]["first"]["state"] == "completed"
    agent._startup_cleanup.close()
    agent = make_agent(tmp_path, stages=stages, no_history=False)
    try:
        service = agent.multi_agent
        planner = install_planner(agent, monkeypatch)

        def next_stage(sub):
            """Run only the uncompleted scope after context has reached the model."""
            assert planner.contexts[0]["operator_guidance"][-1]["message"] == "Also verify reset"
            tool(sub, "EditTextFile", path="out/next.txt", content="next evidence")
            submit_ready(sub, summary="Next output verified")

        service.runner_factory = next_stage
        service.recover({"issue_id": service.issue["id"], "message": "Also verify reset"})
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
        context = planner.contexts[0]
        assert context["user_instruction"] == "Verify both outputs against the specification"
        assert context["previous_result"]["tasks"][0]["summary"] == "First output verified"
        assert len(service.records) == 1
    finally:
        agent._startup_cleanup.close()


def test_recovery_wait_freezes_stage_and_sub_display_keeps_own_duration(tmp_path, monkeypatch):
    """Stage totals exclude human wait and remain distinct from a Sub's own runtime."""
    from ucagent.core.multi_agent.super_agent.view import scope_mission
    from ucagent.interfaces.terminal.presentation import format_mission
    agent = make_agent(tmp_path)
    try:
        service = agent.multi_agent
        current = agent.stage_manager.get_current_stage()
        current.time_prev_cost = 120
        wall = time.time()
        with monkeypatch.context() as patch:
            patch.setattr("ucagent.core.stage.vstage.time.time", lambda: wall)
            service.set_issue("operator", "Paused", "Continue")
            elapsed = current.get_time_cost()
            patch.setattr("ucagent.core.stage.vstage.time.time", lambda: wall + 600)
            assert current.get_time_cost() == elapsed
            mission = scope_mission(agent.stage_manager, [current])
            assert not mission["stages"][0]["time_running"]
            rendered = "".join(format_mission(mission))
            assert mission["stages"][0]["time_cost"] in rendered
            assert "Stage total:" not in rendered and "Run time:" not in rendered
            service.recover({"issue_id": service.issue["id"]}, start=False)
            assert current.get_time_cost() == pytest.approx(elapsed)
            patch.setattr("ucagent.core.stage.vstage.time.time", lambda: wall + 607)
            assert current.get_time_cost() == pytest.approx(elapsed + 7)
    finally:
        agent._startup_cleanup.close()


def test_verified_sub_runtime_is_separate_from_cumulative_stage_time(tmp_path):
    """A restarted stage may include prior work, while the new Sub owns only its lifetime."""
    from ucagent.interfaces.terminal.presentation import format_mission
    agent = make_agent(tmp_path)
    service = agent.multi_agent
    agent.stage_manager.get_current_stage().time_prev_cost = 120

    def run(sub):
        """Produce and submit evidence through the sub-owned display lifecycle."""
        tool(sub, "EditTextFile", path="out/result.md", content="evidence")
        submit_ready(sub, summary="Verified")

    service.runner_factory = run
    try:
        service.submit({"plan_id": "p", "tasks": [{"task_ref": "work", "instruction": "Verify"}]})
        assert finish(service, "p")["plans"]["p"]["state"] == "completed"
        view = next(iter(service.sub_snapshots().values()))
        own_seconds = float(view["statistics"]["Run Time"].removesuffix("s"))
        sub_seconds = view["mission"]["stages"][0]["time_cost_seconds"]
        stage_seconds = agent.stage_manager.stages[0].get_time_cost()
        assert sub_seconds == pytest.approx(own_seconds, abs=0.1)
        assert own_seconds < 120 <= stage_seconds
        rendered = "".join(format_mission(view["mission"]))
        assert view["mission"]["stages"][0]["time_cost"] in rendered
        assert "Stage total:" not in rendered and "Run time:" not in rendered
        assert not view["mission"]["stages"][0]["time_running"]
    finally:
        agent._startup_cleanup.close()


def test_revalidation_preserves_elapsed_time_without_charging_inactive_stages(tmp_path, monkeypatch):
    """Reopening an earlier stage does not charge later work to its prior attempt."""
    agent = make_agent(tmp_path, stages=[stage("first"), stage("second")])
    try:
        first = agent.stage_manager.get_current_stage()
        first.time_prev_cost = 120
        complete_recovery_stage(agent)
        before = first.get_time_cost()
        service = agent.multi_agent
        service.set_issue("operator", "Paused", "Continue")
        clock = time.time() + 600
        with monkeypatch.context() as patch:
            patch.setattr("ucagent.core.stage.vstage.time.time", lambda: clock)
            with service.driver.ownership():
                agent.stage_manager.invalidate_from(0)
            assert first.get_time_cost() == pytest.approx(before)
            second = agent.stage_manager.stages[1]
            later = second.get_time_cost()
            patch.setattr("ucagent.core.stage.vstage.time.time", lambda: clock + 5)
            assert first.get_time_cost() == pytest.approx(before + 5)
            assert second.get_time_cost() == later
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("restart", [False, True])
def test_pause_after_last_child_retains_pending_submission(tmp_path, monkeypatch, restart):
    """Operator pause keeps the same acceptance fence as shutdown and sub timeout."""
    stages = [stage("group", stage=[stage("last", output_files=["out/result.md"])])]
    agent = make_agent(tmp_path, stages=stages)
    install_planner(agent, monkeypatch)
    service = agent.multi_agent
    calls = []

    def run(sub):
        """Pause only the first attempt, after its child has really passed."""
        calls.append(sub.record.key)
        if len(calls) == 1:
            tool(sub, "EditTextFile", path="out/result.md", content="evidence")
            tool(sub, "SetCurrentStageJournal", journal="Child complete")
            assert tool(sub, "CompleteSubStage", step_token=sub.get_current_tips()["step_token"])["scope_done"]
            sub.parent.set_break(True)
        else:
            assert sub.get_current_tips()["scope_done"]
            submit_ready(sub, summary="Scope accepted")

    service.runner_factory = run
    try:
        agent.one_loop()
        assert service.issue["kind"] == "operator"
        assert service.issue["sub_id"] == calls[0]
        if restart:
            agent._startup_cleanup.close()
            agent = make_agent(tmp_path, stages=stages, no_history=False)
            install_planner(agent, monkeypatch)
            service = agent.multi_agent
            service.runner_factory = run
        service.recover({"issue_id": service.issue["id"]})
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
        assert calls == ["stage-001-last-sub-001", "stage-001-last-sub-002"]
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("restart", [False, True])
def test_continuation_before_first_plan_preserves_launch_goal(tmp_path, monkeypatch, restart):
    """Cancelling startup or deferring its loop must not lose the task's initial instruction."""
    overrides = {"multi.super.execution.loop_msg": "Verify reset against the original specification"}
    agent = make_agent(tmp_path, config_overrides=overrides)
    if restart:
        agent._startup_cleanup.close()
        agent = make_agent(tmp_path, config_overrides=overrides, no_history=False)
    try:
        service = agent.multi_agent
        planner = install_planner(agent, monkeypatch)

        def run(sub):
            """Complete a real stage after the first planning turn sees both instructions."""
            tool(sub, "EditTextFile", path="out/result.md", content="evidence")
            submit_ready(sub, summary="Done")

        service.runner_factory = run
        if restart:
            service.recover({"issue_id": service.issue["id"], "message": "Continue"})
        else:
            service.start_workflow("Continue")
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
        context = planner.contexts[0]
        assert context["user_instruction"] == overrides["multi.super.execution.loop_msg"]
        assert context["operator_guidance"][-1]["message"] == "Continue"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("thread_name", ["ucagent-task-queue", "ucagent-supervisor"])
def test_restarted_submission_launch_failure_keeps_recovery_gate(tmp_path, monkeypatch, thread_name):
    """Queue or supervisor startup failure cannot lose the pending aggregate or spend a grant twice."""
    stages = [stage("group", stage=[stage("last", output_files=["out/result.md"])])]
    agent = make_agent(tmp_path, stages=stages)
    install_planner(agent, monkeypatch)

    def interrupted(sub):
        """Finish the child and force a recovery boundary before its final submission."""
        tool(sub, "EditTextFile", path="out/result.md", content="evidence")
        tool(sub, "SetCurrentStageJournal", journal="Child passed")
        tool(sub, "CompleteSubStage", step_token=sub.get_current_tips()["step_token"])
        sub.timeout()

    agent.multi_agent.runner_factory = interrupted
    agent.one_loop()
    agent._startup_cleanup.close()
    agent = make_agent(tmp_path, stages=stages, no_history=False)
    install_planner(agent, monkeypatch)
    service = agent.multi_agent
    original_start = threading.Thread.start

    def failed_start(thread):
        """Inject an operating-system thread-start failure at the selected recovery owner."""
        if thread.name == thread_name:
            raise RuntimeError("Execution service unavailable")
        return original_start(thread)

    def submit(sub):
        """Accept the existing evidence once execution resources become available."""
        assert sub.get_current_tips()["scope_done"]
        submit_ready(sub, summary="Accepted")

    service.runner_factory = submit
    try:
        request = {"issue_id": service.issue["id"], "action": "grant", "grant": {"task_max_attempts": 1}}
        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", failed_start)
            with pytest.raises(RuntimeError, match="unavailable"):
                service.recover(request)
        assert service.issue["kind"] == "environment"
        assert service.issue["sub_id"] == "stage-001-last-sub-001"
        assert service.driver.active_lease is None
        assert not service.plans and not service.records
        assert service.recover(request)["duplicate"]
        assert next(iter(service._task_budgets.values())).grants["task_max_attempts"] == 1
        service.recover({"issue_id": service.issue["id"]})
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("missing", ["previous_result", "pending_submission", "resume_required"])
def test_incomplete_restart_evidence_fails_without_rewriting_checkpoint(tmp_path, missing):
    """Absent acceptance state must not be guessed from completed stages or silently defaulted."""
    agent = make_agent(tmp_path)
    agent.multi_agent.set_issue("operator", "Paused", "Continue")
    agent._startup_cleanup.close()
    checkpoint = tmp_path / ".ucagent/ucagent_info.json"
    state = json.loads(checkpoint.read_text())
    state["multi_agent"].pop(missing)
    checkpoint.write_text(json.dumps(state))
    before = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="lacks restart acceptance evidence"):
        make_agent(tmp_path, no_history=False)
    assert checkpoint.read_bytes() == before


@pytest.mark.parametrize("start", [0, 1])
def test_explicit_super_rewind_preserves_history_and_charges(tmp_path, start):
    stages = [stage("first", output_files=["out/first.txt"]), stage("next", output_files=["out/next.txt"])]
    agent = make_agent(tmp_path, stages=stages)
    try:
        service = agent.multi_agent

        def first(sub):
            tool(sub, "EditTextFile", path="out/first.txt", content="first evidence")
            submit_ready(sub, summary="First output verified")

        service.runner_factory = first
        service.submit({"plan_id": "first", "scope": "stage", "tasks": [{"task_ref": "first", "instruction": "Verify first"}]})
        assert finish(service, "first")["plans"]["first"]["state"] == "completed"
        assert agent.stage_manager.stage_index == 1
        charged = dict(service._totals)
        sequence = dict(service._sub_sequences)
        history = service.history_id
        assert charged["sub_attempt_starts"] > 0
    finally:
        agent._startup_cleanup.close()
    restored = make_agent(tmp_path, stages=stages, no_history=False, force_stage_index=start)
    try:
        service = restored.multi_agent
        assert restored.stage_manager.stage_index == start
        assert restored.stage_manager.stages[0].is_completed() == (start == 1)
        assert service.history_id == history
        assert service._totals == charged and service._sub_sequences == sequence
        assert service._pending_submission is None and service._feedback is None
        assert not service._restored_subs
    finally:
        restored._startup_cleanup.close()


def test_explicit_rewind_keeps_sub_grant_target_without_replaying_lease(tmp_path, monkeypatch):
    agent = make_agent(tmp_path, limits={"sub_tool_calls": 1})
    try:
        install_planner(agent, monkeypatch)
        service = agent.multi_agent

        def exceed(sub):
            tool(sub, "CurrentTips")
            tool(sub, "EditTextFile", path="out/result.md", content="Evidence")

        service.runner_factory = exceed
        agent.one_loop()
        assert service.issue["kind"] == "budget"
        issue = service.issue["id"]
        spent = next(iter(service._task_budgets.values())).calls
    finally:
        agent._startup_cleanup.close()
    agent = make_agent(tmp_path, no_history=False, force_stage_index=0, limits={"sub_tool_calls": 1})
    try:
        service = agent.multi_agent
        assert service.issue["id"] == issue
        with pytest.raises(ValueError, match="Add sub_tool_calls"):
            service.recover({"issue_id": issue}, start=False)
        service.recover({"issue_id": issue, "action": "grant", "grant": {"sub_tool_calls": 3}}, start=False)
        budget = next(iter(service._task_budgets.values()))
        assert budget.calls == spent and budget.grants["sub_tool_calls"] == 3
        assert not service.records and service._pending_submission is None
    finally:
        agent._startup_cleanup.close()
