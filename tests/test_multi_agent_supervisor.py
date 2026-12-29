"""Acceptance of real Super planning, event-driven continuation and dynamic parallel work."""

import json
import threading
import time
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from multi_agent_fakes import install_planner, require_external_file
from test_multi_agent import make_agent, stage, tool, finish, submit_ready


def plan_message(context, name, tasks, scope="auto"):
    """Ask the production graph to submit a plan with its current ownership token."""
    return AIMessage(content="Analyze and delegate.", tool_calls=[{
        "name": "SubAgentTool", "id": name, "args": {"plan_id": name, "scope": scope,
        "planning_token": context["planning_token"], "tasks": tasks}}])


def test_model_splits_dynamic_tasks_then_receives_results_without_polling(tmp_path, monkeypatch):
    """Super chooses a DAG without predeclared contracts, waits, and plans the next stage."""
    value = make_agent(tmp_path, max_parallel_subs=2, stages=[
        stage("analysis", output_files=[f"out/{i}.txt" for i in range(3)]),
        stage("report", output_files=["out/report.txt"])])
    entered, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    running = peak = 0
    def decide(context, turn):
        """Inspect authoritative results before producing dependent follow-up work."""
        if context["workflow_complete"]:
            assert context["previous_result"]["plans"]["report"]["state"] == "completed"
            return AIMessage(content="Verified analysis and report.")
        if context["stage_name"] == "analysis":
            assert context["task_contracts"] == {}
            return plan_message(context, "analysis", [
                {"task_ref": str(i), "instruction": f"Analyze {i}", "profile": "default", "outputs": [f"out/{i}.txt"],
                 "depends_on": ["0", "1"] if i == 2 else [],
                 "inputs": ["out/0.txt", "out/1.txt"] if i == 2 else []} for i in range(3)], "task")
        assert context["previous_result"]["plans"]["analysis"]["state"] == "completed"
        assert len(context["previous_result"]["tasks"]) == 3
        assert context["user_instruction"] == "Analyze then report"
        return plan_message(context, "report", [{"task_ref": "report", "instruction": "Write report"}])
    planner = install_planner(value, monkeypatch, decide)
    def run(sub):
        """Hold the first pair to prove model silence and actual bounded concurrency."""
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
            if running == 2:
                entered.set()
        if sub.record.plan_id == "analysis":
            assert release.wait(5)
            if sub.record.spec.task_ref == "2":
                assert all(value.multi_agent.records[value.multi_agent.plans["analysis"]["task_refs"][str(i)]].state == "verified" for i in (0, 1))
            path = sub.record.spec.outputs[0]
        else:
            path = "out/report.txt"
        tool(sub, "EditTextFile", path=path, content="actual evidence")
        submit_ready(sub, summary=f"Created {path}")
        with lock:
            running -= 1
    value.multi_agent.runner_factory = run
    try:
        value.multi_agent.start_workflow("Analyze then report")
        assert entered.wait(4), json.dumps(value.multi_agent.status(), indent=2, default=str)
        assert len(planner.contexts) == 1
        assert value.get_tool_by_name("SubAgentTool").call_count == 1
        assert value.get_tool_by_name("WaitTasks").call_count == 0
        assert value.get_tool_by_name("StartWorkflow").invoke({})["workflow_state"] == "running"
        assert len(planner.contexts) == 1
        release.set()
        value.multi_agent.workflow_thread.join(5)
        assert value.multi_agent.workflow_state == "completed", json.dumps(value.multi_agent.status(), indent=2, default=str)
        assert len(planner.contexts) == 3
        assert value.get_tool_by_name("SubAgentTool").call_count == 2
        assert value.multi_agent.status()["metrics"]["sub_attempt_starts"] == 4
        assert peak == 2
        assert [row["display_name"] for row in value.multi_agent.status("analysis")["tasks"]] == ["1-analysis-1", "1-analysis-2", "1-analysis-3"]
        assert value.multi_agent.status("report")["tasks"][0]["display_name"] == "2-report-1"
    finally:
        release.set()
        value._startup_cleanup.close()


def test_failed_checker_feedback_returns_to_super_for_replanning(tmp_path, monkeypatch):
    """Sub success cannot skip the Checker; Super receives failure and repairs the same stage."""
    value = make_agent(tmp_path, limits={"task_max_attempts": 1})
    def decide(context, turn):
        """Revise the plan only after examining actual validation failure."""
        if context["workflow_complete"]:
            return AIMessage(content="Verified repair.")
        if turn == 2:
            previous = context["previous_result"]["plans"]["attempt-1"]
            assert previous["state"] == "failed" and not previous["validation"].get("complete")
            assert value.stage_manager.stage_index == 0
        return plan_message(context, f"attempt-{turn}", [{"task_ref": "t", "instruction": "repair"}])
    planner = install_planner(value, monkeypatch, decide)
    def run(sub):
        """The first result deliberately misses the required artifact; the second creates it."""
        if sub.record.plan_id != "attempt-1":
            tool(sub, "EditTextFile", path="out/result.md", content="verified evidence")
        submit_ready(sub, summary="Reported work; Checker must decide")
    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.multi_agent.issue["budget"]["dimension"] == "task_max_attempts"
        assert value.multi_agent.status()["metrics"]["sub_attempt_starts"] == 1
        value.multi_agent.recover({"issue_id": value.multi_agent.issue["id"], "action": "grant",
                                   "grant": {"task_max_attempts": 1}})
        value.multi_agent.workflow_thread.join(5)
        assert value.multi_agent.workflow_state == "completed", json.dumps(value.multi_agent.status(), indent=2, default=str)
        assert value.multi_agent.status()["metrics"]["sub_attempt_starts"] == 2
        assert len(planner.contexts) == 4
        service = value.multi_agent
        records = [service.status(f"attempt-{index}")["tasks"][0] for index in (1, 2, 3)]
        # Admission reserves an ID even when the shared budget prevents execution.
        assert [record["sub_id"] for record in records] == [
            "stage-001-one-sub-001", "stage-001-one-sub-002", "stage-001-one-sub-003"]
        assert [record["display_name"] for record in records] == ["1-one-1", "1-one-2", "1-one-3"]
        assert [record["sub_attempt"] for record in records] == [1, 0, 1]
        assert len(service.records) == 1
        assert next(iter(service.records.values())).budget.attempts == 2
    finally:
        value._startup_cleanup.close()


def test_wait_tool_returns_before_submitted_planner_releases_subs(tmp_path, monkeypatch):
    """An MCP wait cannot hold the planner response open while its subs are still queued."""
    value = make_agent(tmp_path)
    service = value.multi_agent
    submitted, release = threading.Event(), threading.Event()

    def decide(context, turn):
        """Keep the planner's response open after a valid plan submission."""
        if context["workflow_complete"]:
            return AIMessage(content="All stage checks passed.")
        message = plan_message(context, "queued", [{"task_ref": "t", "instruction": "Write evidence"}])
        service.submit(message.tool_calls[0]["args"])
        submitted.set()
        assert release.wait(5)
        return AIMessage(content="Plan submitted.")

    def run(sub):
        """Finish the actual stage after the planner has yielded."""
        tool(sub, "EditTextFile", path="out/result.md", content="evidence")
        submit_ready(sub, summary="Written")

    install_planner(value, monkeypatch, decide)
    service.runner_factory = run
    waited = threading.Event()
    result = {}

    def wait_for_plan():
        """Call the public tool from outside the planner's context."""
        result.update(value.get_tool_by_name("WaitTasks").invoke({"plan_id": "queued", "timeout": 4}))
        waited.set()

    waiter = threading.Thread(target=wait_for_plan, daemon=True)
    try:
        service.start_workflow()
        assert submitted.wait(4)
        waiter.start()
        assert waited.wait(1), "WaitTasks blocked until a queued sub could start"
        assert result["tasks"][0]["state"] == "queued"
        release.set()
        service.workflow_thread.join(5)
        assert service.workflow_state == "completed", service.status()
    finally:
        release.set()
        if waiter.ident is not None:
            waiter.join(5)
        value._startup_cleanup.close()


@pytest.mark.parametrize("failure_point", ["sub", "scope_validation"])
def test_batch_advance_replans_instead_of_retrying_stale_task(tmp_path, monkeypatch, failure_point):
    """A batch transition gives Super a fresh current-batch task instead of replaying stale scope."""
    value = make_agent(tmp_path, limits={"task_max_attempts": 2})
    current_batch = {"name": "FG-API"}
    value.stage_manager.stages[0].task = lambda: [current_batch["name"]]
    service = value.multi_agent
    real_check = service.driver.check
    real_finish = service.driver.finish
    finish_calls = 0

    def advance_batch(lease, timeout, stage_args, actor=None):
        """Advance once, then retain the real final-batch readiness gate."""
        if current_batch["name"] == "FG-ARITHMETIC":
            return real_check(lease, timeout, stage_args, actor=actor)
        current_batch["name"] = "FG-ARITHMETIC"
        return {"check_pass": False, "progress_summary": {
            "status": "batch_advanced", "stage_index": 0, "stage_name": "functional_specification_refine",
            "progress": {"current_batch": ["FG-ARITHMETIC"]},
            "next_action": "Work on the current batch."}}

    def finish_scope(lease, timeout, **kwargs):
        """Simulate changed batch requirements at the post-teardown validation boundary."""
        nonlocal finish_calls
        finish_calls += 1
        if failure_point == "scope_validation" and finish_calls == 1:
            return {"complete": False, "last_check_result": {"progress_summary": {
                "status": "batch_advanced", "stage_index": 0, "stage_name": "functional_specification_refine",
                "progress": {"current_batch": ["FG-ARITHMETIC"]}}}}
        return real_finish(lease, timeout, **kwargs)

    service.driver.check = advance_batch
    service.driver.finish = finish_scope

    def decide(context, turn):
        """Plan the API batch first, then use live stage tips after batch advancement."""
        if context["workflow_complete"]:
            return AIMessage(content="All current batches passed.")
        if turn == 1:
            return plan_message(context, "api-batch", [{"task_ref": "work", "instruction": "Process FG-API batch"}])
        previous_task = context["previous_result"]["tasks"][0]
        assert previous_task["batch_progress"]["progress"]["current_batch"] == ["FG-ARITHMETIC"]
        assert "FG-ARITHMETIC" in str(context["stage"])
        return plan_message(context, "arithmetic-batch", [
            {"task_ref": "work", "instruction": "Process FG-ARITHMETIC batch"}])

    planner = install_planner(value, monkeypatch, decide)

    def run(sub):
        """Advance the checker, then fail or submit so both retry boundaries are exercised."""
        if sub.record.plan_id == "api-batch":
            outcome = tool(sub, "Check")
            assert outcome["progress_summary"]["status"] == "batch_advanced"
            if failure_point == "sub":
                raise RuntimeError("simulated backend failure after batch advancement")
        else:
            assert "FG-ARITHMETIC" in sub.record.spec.instruction
        tool(sub, "EditTextFile", path="out/result.md", content="current batch evidence")
        submit_ready(sub, summary="Submitted current batch work")

    service.runner_factory = run
    try:
        value.one_loop("Refine the functional specification in batches")
        result = service.status()
        assert service.workflow_state == "completed", result
        assert result["metrics"]["sub_attempt_starts"] == 2
        assert len(planner.contexts) == 3
        assert service.status("api-batch")["plans"]["api-batch"]["state"] == "failed"
        assert service.plans["arithmetic-batch"]["state"] == "completed"
        assert service.status("api-batch")["tasks"][0]["sub_attempt"] == 1
        assert any(event["event"] == "task_retry_suppressed" for event in result["events"])
    finally:
        value._startup_cleanup.close()


@pytest.mark.parametrize("kind", ["plain_text", "read_loop", "tool_budget", "failed_plans"])
def test_supervisor_nonprogress_is_bounded(tmp_path, monkeypatch, kind):
    """No plan, repeated reads and repeatedly failed plans cannot create an endless loop."""
    value = make_agent(tmp_path, limits={"super_model_rounds": 2,
        "super_tool_calls": 1 if kind == "tool_budget" else 20,
        "planning_revisions": 2, "task_max_attempts": 1})
    def decide(context, turn):
        """Exercise each budget through genuine graph/model and tool dispatch."""
        if kind == "plain_text":
            return AIMessage(content="I will work on it.")
        if kind in {"read_loop", "tool_budget"}:
            return AIMessage(content="", tool_calls=[{"name": "CurrentTips", "args": {}, "id": f"read-{turn}"}])
        return plan_message(context, f"failure-{turn}", [{"task_ref": "t", "instruction": "fail"}])
    planner = install_planner(value, monkeypatch, decide)
    def run(sub):
        """Leave the required artifact absent so the final stage gate fails."""
        submit_ready(sub, summary="No artifact created")
    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.multi_agent.workflow_state == "waiting_human", value.multi_agent.status()
        assert value.multi_agent.issue["kind"] == "budget"
        assert len(planner.contexts) <= 2
        assert not value.stage_manager.stages[0].is_completed()
        errors = [e.get("error", "") or e.get("issue", {}).get("summary", "") for e in value.multi_agent.status()["events"]]
        assert any("without SubAgentTool" in e or "budget" in e or "revisions exhausted" in e for e in errors)
    finally:
        value._startup_cleanup.close()


def test_pause_request_waits_for_user_then_resumes_planning(tmp_path, monkeypatch):
    """Super can ask for a decision without dispatching work or bypassing a stage gate."""
    value = make_agent(tmp_path)
    conditions = require_external_file(value)
    def decide(context, turn):
        """Pause first, then consume the user's clarification in the next planning context."""
        if turn == 1:
            return AIMessage(content="", tool_calls=[{"name": "PauseWorkflow", "id": "pause", "args": {
                "conditions": conditions, "reason": "Authoritative input missing", "planning_token": context["planning_token"],
                "coordination": "Only the user can choose the required output format.",
                "input_request": {"question": "Which format?", "missing": "Format", "impact": "Consumer compatibility",
                                  "checked_sources": ["user_instruction"]}}}])
        if context["workflow_complete"]:
            return AIMessage(content="Verified output.")
        assert context["operator_guidance"][-1]["message"] == "Use Markdown"
        assert context["operator_guidance"][-1]["truncated"] is False
        return plan_message(context, "clarified", [{"task_ref": "t", "instruction": "Write Markdown"}])
    planner = install_planner(value, monkeypatch, decide)
    def run(sub):
        """Satisfy the original stage after user clarification."""
        tool(sub, "EditTextFile", path="out/result.md", content="Markdown evidence")
        submit_ready(sub, summary="Written")
    value.multi_agent.runner_factory = run
    try:
        value.one_loop("Produce a result in a format I will select.")
        assert value.multi_agent.workflow_state == "waiting_human"
        assert not value.multi_agent.records and len(planner.contexts) == 1
        value.multi_agent.start_workflow("Use Markdown")
        assert value.multi_agent.workflow_thread is None and value.multi_agent.issue
        (tmp_path / "authority.txt").write_text("Required specification")
        value.multi_agent.recover({"issue_id": value.multi_agent.issue["id"], "action": "reply", "message": "Use Markdown"})
        value.multi_agent.workflow_thread.join(4)
        assert value.multi_agent.workflow_state == "completed", json.dumps(value.multi_agent.status(), indent=2, default=str)
    finally:
        value._startup_cleanup.close()


@pytest.mark.parametrize("action", ["pause", "timeout"])
def test_inflight_planner_retains_ownership_and_cannot_submit_late(tmp_path, monkeypatch, action):
    """A non-interruptible model call keeps ownership; its late plan never starts a sub."""
    value = make_agent(tmp_path, limits={"super_timeout_seconds": 5})
    entered, release = threading.Event(), threading.Event()
    def decide(context, turn):
        """Represent a provider that returns only after cancellation or deadline expiry."""
        entered.set()
        assert release.wait(4)
        return plan_message(context, "late", [{"task_ref": "t", "instruction": "Must not run"}])
    install_planner(value, monkeypatch, decide)
    try:
        value.multi_agent.start_workflow()
        assert entered.wait(3)
        if action == "pause":
            value.set_break(True)
        else:
            # Advance only the supervisor clock once the provider is in flight.
            clock = Mock(wraps=time)
            clock.monotonic.return_value = time.monotonic() + 6
            monkeypatch.setattr("ucagent.core.multi_agent.super_agent.service.time", clock)
        assert value.multi_agent.has_active()
        release.set()
        value.multi_agent.workflow_thread.join(4)
        assert value.multi_agent.workflow_state == ("paused" if action == "pause" else "waiting_human")
        assert value.multi_agent.issue["kind"] == ("operator" if action == "pause" else "budget")
        assert not value.multi_agent.records
    finally:
        release.set()
        value._startup_cleanup.close()


def test_dynamic_split_cannot_drop_configured_output_rules(tmp_path):
    """Omitting a named contract cannot bypass workflow-authored content or role constraints."""
    value = make_agent(tmp_path, stages=[stage("rules", output_files=["out/result.md"])],
        task_contracts={"required": {"rules": [{"path": "out/result.md", "contains": ["required-evidence"]}]}},
        limits={"task_max_attempts": 1})
    def run(sub):
        """Write a real but semantically invalid artifact through the managed tools."""
        tool(sub, "EditTextFile", path="out/result.md", content="wrong")
        submit_ready(sub, summary="Written")
    value.multi_agent.runner_factory = run
    try:
        value.multi_agent.submit({"plan_id": "omit", "scope": "task", "tasks": [
            {"task_ref": "t", "instruction": "write", "outputs": ["out/result.md"]}]})
        result = finish(value.multi_agent, "omit")
        assert result["plans"]["omit"]["state"] == "failed"
        assert "missing required text" in result["tasks"][0]["error"]
        assert not value.stage_manager.stages[0].is_completed()
    finally:
        value._startup_cleanup.close()


def test_disabled_super_fails_explicitly_without_automatic_fallback(tmp_path):
    """A status-only server never pretends that fixed framework dispatch is model planning."""
    value = make_agent(tmp_path, config_overrides={"runtime_options.agent_model_enabled": False})
    try:
        with pytest.raises(ValueError, match="disabled"):
            value.get_tool_by_name("StartWorkflow").invoke({})
        with pytest.raises(ValueError, match="disabled"):
            value.one_loop()
        assert value.backend is None
        assert not value.multi_agent.plans
    finally:
        value._startup_cleanup.close()


def test_rejected_plan_can_be_corrected_in_same_bounded_model_turn(tmp_path, monkeypatch):
    """Admission returns actionable feedback without starting an invalid sub."""
    value = make_agent(tmp_path)
    def decide(context, turn):
        """Propose an unknown role, then correct it using the unchanged stage token."""
        if context["workflow_complete"]:
            return AIMessage(content="Verified corrected plan.")
        return plan_message(context, "corrected", [{"task_ref": "t", "instruction": "work",
                                                    "profile": "missing" if turn == 1 else "default"}])
    planner = install_planner(value, monkeypatch, decide)
    def run(sub):
        """Only the corrected authorized plan can reach this runner."""
        assert sub.record.spec.profile == "default"
        tool(sub, "EditTextFile", path="out/result.md", content="evidence")
        submit_ready(sub, summary="Corrected")
    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.multi_agent.workflow_state == "completed", value.multi_agent.status()
        assert len(planner.contexts) == 3
        assert len(value.multi_agent.records) == 1
        assert value.get_tool_by_name("SubAgentTool").call_count == 2
    finally:
        value._startup_cleanup.close()


def test_successive_child_stages_do_not_exhaust_failure_revisions(tmp_path, monkeypatch):
    """A Super may deliberately use separate stage scopes for more than three children."""
    value = make_agent(tmp_path, stages=[stage("group", stage=[
        stage(f"child{i}", output_files=[f"out/{i}.txt"]) for i in range(5)])])
    def decide(context, turn):
        """Choose stage scope explicitly so each genuine stage progress gets a new budget."""
        if context["workflow_complete"]:
            return AIMessage(content="Five stages passed.")
        message = plan_message(context, f"stage-{turn}", [{"task_ref": "t", "instruction": "work"}], "stage")
        message.tool_calls[0]["args"]["scope_reason"] = "Deliberate per-step review; each sub has stage gates."
        return message
    install_planner(value, monkeypatch, decide)
    def run(sub):
        """Write only the current child's output before handing back ownership."""
        path = f"out/{sub.stage_manager.stage_index}.txt"
        tool(sub, "EditTextFile", path=path, content="evidence")
        submit_ready(sub, summary=path)
    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.multi_agent.workflow_state == "completed", value.multi_agent.status()
        assert value.multi_agent.status()["metrics"]["plans"] == 5
        assert len(value.multi_agent.plans) == 1
    finally:
        value._startup_cleanup.close()


def test_cancelled_task_does_not_get_automatically_replanned(tmp_path, monkeypatch):
    """An operator cancellation pauses the orchestration loop instead of spending more model turns."""
    value = make_agent(tmp_path)
    entered, release = threading.Event(), threading.Event()
    planner = install_planner(value, monkeypatch)
    def run(sub):
        """Hold a sub until cancellation has arrived and keep its slot until it exits."""
        entered.set()
        assert release.wait(4)
    value.multi_agent.runner_factory = run
    try:
        value.multi_agent.start_workflow()
        assert entered.wait(3)
        value.multi_agent.cancel("plan-1")
        assert value.multi_agent.status()["running"] == 1
        release.set()
        value.multi_agent.workflow_thread.join(4)
        assert value.multi_agent.workflow_state == "paused"
        assert value.multi_agent.issue["kind"] == "operator"
        assert len(planner.contexts) == 1
        assert value.is_break()
    finally:
        release.set()
        value._startup_cleanup.close()


def test_new_multi_agent_modules_are_loaded_from_target_repo_only():
    """The implementation imports no code from the sibling SubAgent project."""
    import ast
    import inspect
    from pathlib import Path
    import ucagent.core.tools.delegation as delegation
    import ucagent.core.multi_agent.super_agent.service as service
    root = Path(__file__).resolve().parents[1]
    assert Path(inspect.getfile(delegation)).resolve() == root / "ucagent/core/tools/delegation.py"
    assert Path(inspect.getfile(service)).resolve() == root / "ucagent/core/multi_agent/super_agent/service.py"
    for source in [root / "ucagent/core/tools/delegation.py", *(root / "ucagent/core/multi_agent").glob("*.py")]:
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.Import):
                assert all("subagent" not in alias.name.lower() for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert "subagent" not in (node.module or "").lower()


def test_super_and_sub_both_use_real_independent_langchain_graphs(tmp_path, monkeypatch):
    """Exercise the full production loop with scripted providers and no substituted sub runner."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    import ucagent.core.backends.langchain.agent as backend_module
    class BoundModel(FakeMessagesListChatModel):
        """Select deterministic responses from each graph's actual capability set."""
        def bind_tools(self, tools, **kwargs):
            """Produce a plan on the Super graph and business tool calls only on the sub graph."""
            names = {item.name for item in tools}
            if "SubAgentTool" in names:
                self.responses = [AIMessage(content="", tool_calls=[{"name": "SubAgentTool", "id": "plan",
                    "args": {"plan_id": "real-graphs", "tasks": [{"task_ref": "work", "instruction": "Write evidence"}]}}]),
                    AIMessage(content="Verified complete.")]
            else:
                assert "EditTextFile" in names and "Check" in names and "Complete" not in names
                assert not {"GoToStage", "Exit", "SubAgentTool"} & names
                self.responses = [AIMessage(content="", tool_calls=[{"name": "EditTextFile", "id": "write",
                    "args": {"path": "out/result.md", "content": "real graph evidence"}}]),
                    AIMessage(content="", tool_calls=[{"name": "Check", "id": "check", "args": {}}]),
                    AIMessage(content="", tool_calls=[{"name": "SetCurrentStageJournal", "id": "journal",
                    "args": {"journal": "Written and checked evidence"}}]),
                    AIMessage(content="", tool_calls=[{"name": "SubmitTaskResult", "id": "submit",
                    "args": {"summary": "Written evidence"}}])]
            return self
        def get_num_tokens_from_messages(self, messages, tools=None):
            """Avoid network tokenizer downloads for the offline provider fixture."""
            return 20
    models = []
    def factory(*args, **kwargs):
        """Allocate genuinely different Super, sub and summary model instances."""
        model = BoundModel(responses=[AIMessage(content="unbound")])
        models.append(model)
        return model
    monkeypatch.setattr(backend_module, "get_chat_model", factory)
    monkeypatch.setattr(backend_module, "negotiate_openai_api_mode", lambda cfg, **kwargs: None)
    value = make_agent(tmp_path, config_overrides={"common.agent.backend.key_name": "langchain"})
    try:
        value.one_loop()
        assert value.multi_agent.workflow_state == "completed", value.multi_agent.status()
        assert (tmp_path / "out/result.md").read_text() == "real graph evidence"
        assert len(models) == 4 and len({id(model) for model in models}) == 4
        assert value.get_tool_by_name("SubAgentTool").call_count == 1
        assert value.multi_agent.records[value.multi_agent.plans["real-graphs"]["task_refs"]["work"]].rounds == 4
        assert value.backend._stat_msg_count_ai == 2
    finally:
        value._startup_cleanup.close()


def test_background_super_owns_model_slot_and_cancel_can_resume(tmp_path, monkeypatch):
    """Runtime rejects a second planner while waiting; explicit resume clears cancellation."""
    from ucagent.runtime.host import RuntimeHost
    from ucagent.runtime.control.controller import ControlError
    from ucagent.runtime.control.commands import CommandSession
    value = make_agent(tmp_path)
    entered, release = threading.Event(), threading.Event()
    planner = install_planner(value, monkeypatch)
    def run(sub):
        """Cancel the first scope and complete the freshly authorized second plan."""
        if sub.record.plan_id == "plan-1":
            entered.set()
            assert release.wait(5)
            return
        tool(sub, "EditTextFile", path="out/result.md", content="resumed evidence")
        submit_ready(sub, summary="Resumed")
    value.multi_agent.runner_factory = run
    host = RuntimeHost(value, mode="service")
    host.start()
    try:
        value.multi_agent.start_workflow()
        assert entered.wait(3)
        session = CommandSession(tmp_path)
        with pytest.raises(ControlError, match="managed Super"):
            host.registry.execute("continue", session)
        value.multi_agent.cancel("plan-1")
        release.set()
        value.multi_agent.workflow_thread.join(4)
        assert value.multi_agent.workflow_state == "paused"
        assert value.multi_agent.issue["kind"] == "operator"
        operation = host.registry.execute("continue", session).data
        outcome = host.operations.wait(operation["id"], 5)
        assert outcome["state"] == "succeeded", outcome
        assert value.multi_agent.workflow_state == "completed", value.multi_agent.status()
        assert len(planner.contexts) == 3
    finally:
        release.set()
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"


def test_final_child_without_task_submission_cannot_complete_workflow(tmp_path, monkeypatch):
    """Exhausting the stage list does not override a missing final sub submission."""
    value = make_agent(tmp_path, stages=[stage("group", stage=[stage("last", output_files=["out/last.txt"])])],
                       limits={"task_max_attempts": 1})
    planner = install_planner(value, monkeypatch)

    def run(sub):
        """Complete the final child, then hit the task deadline before submitting."""
        tips = sub.get_current_tips()
        tool(sub, "EditTextFile", path="out/last.txt", content="evidence")
        tool(sub, "SetCurrentStageJournal", journal="Produced the child output")
        result = tool(sub, "CompleteSubStage", step_token=tips["step_token"])
        assert result["validation"]["complete"] and result["scope_done"]
        sub.timeout()

    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.stage_manager.get_current_stage() is None
        assert value.stage_manager.time_end is None and not value.is_exit()
        assert value.multi_agent.workflow_state == "waiting_human"
        assert value.multi_agent.issue["kind"] == "execution"
        assert value.multi_agent.issue["category"] == "sub_timeout"
        assert len(planner.contexts) == 1
        assert not next(iter(value.multi_agent.plans.values()))["validation"]["complete"]
    finally:
        value._startup_cleanup.close()


@pytest.mark.parametrize("has_next_stage", [False, True])
def test_finished_subtree_report_returns_to_super_before_aggregate_submission(tmp_path, monkeypatch, has_next_stage):
    """A scoped report is coordinated and submitted before final exit or the next stage."""
    stages = [stage("group", stage=[stage("last", output_files=["out/last.txt"])])]
    if has_next_stage:
        stages.append(stage("next", output_files=["out/next.txt"]))
    value = make_agent(tmp_path, stages=stages, profiles={
        "default": {"system": "Produce evidence", "allowed_tools": ["EditTextFile", "ReadTextFile"]},
        "reviewer": {"system": "Aggregate evidence", "allowed_tools": ["SearchText", "EditTextFile"]}})
    starts = []

    def decide(context, turn):
        """Only the pending subtree may be reassigned when its aggregate is missing."""
        if context["workflow_complete"]:
            return AIMessage(content="All scopes accepted")
        if context["pending_submission"]:
            assert context["previous_result"]["coordination_required"]["disposition"] == "coordinate"
            for extra in ({"scope": "task", "outputs": ["out/new.txt"]}, {"outputs": ["out/new.txt"]}):
                arguments = dict(extra)
                scope = arguments.pop("scope", "auto")
                with pytest.raises(ValueError, match="aggregate submission|original task artifacts"):
                    value.multi_agent.submit({"plan_id": f"bad-{turn}", "scope": scope,
                        "planning_token": context["planning_token"], "tasks": [{"instruction": "New work", **arguments}]})
            return plan_message(context, f"plan-{turn}", [{"instruction": "Summarize the verified child output", "profile": "reviewer"}])
        task = {"instruction": "Complete the current stage"}
        if context["stage_name"] == "last":
            task.update(outputs=["out/last.txt"], resources=["aggregate"])
        return plan_message(context, f"plan-{turn}", [task])

    planner = install_planner(value, monkeypatch, decide)

    def run(sub):
        """Pass the child once, request help, and later submit without rerunning it."""
        starts.append(sub)
        tips = tool(sub, "CurrentTips")
        if len(starts) == 1:
            tool(sub, "EditTextFile", path="out/last.txt", content="Verified child")
            tool(sub, "SetCurrentStageJournal", journal="Produced child evidence")
            assert tool(sub, "CompleteSubStage", step_token=tips["step_token"])["scope_done"]
            tool(sub, "SubmitTaskResult", status="needs_attention", summary="Need aggregate guidance",
                 issue={"kind": "repairable", "summary": "Unclear summary structure", "next_action": "Delegate evidence review",
                        "conditions": [{"kind": "tool_available", "value": "SearchText"}]})
        elif len(starts) == 2:
            assert tips["scope_done"]
            assert sub.record.spec.instruction == "Summarize the verified child output"
            assert sub.record.budget is starts[0].record.budget
            assert sub.record.spec.outputs == ["out/last.txt"]
            assert sub.record.spec.resources == ["aggregate"]
            assert "Produced child evidence" in sub.record.feedback.values()
            with pytest.raises(PermissionError, match="Subtree finished"):
                tool(sub, "EditTextFile", path="out/last.txt", content="changed")
            assert tool(sub, "SubmitTaskResult", summary="Verified child evidence summarized")["submitted"]
        else:
            assert has_next_stage and not tips["scope_done"]
            tool(sub, "EditTextFile", path="out/next.txt", content="Next stage")
            submit_ready(sub, summary="Next stage finished")

    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.multi_agent.workflow_state == "completed", value.multi_agent.status()
        assert value.multi_agent.issue is None
        assert len(starts) == 2 + int(has_next_stage)
        assert len(planner.contexts) == 3 + int(has_next_stage)
        assert (tmp_path / "out/last.txt").read_text() == "Verified child"
    finally:
        value._startup_cleanup.close()


def test_final_subtree_question_is_reviewed_and_recoverable(tmp_path, monkeypatch):
    """Post-scope input reports retain the same Super pause admission and reply controls."""
    (tmp_path / "source.md").write_text("Delivery destination requires an operator decision.")
    value = make_agent(tmp_path, stages=[stage("group", stage=[stage("last", output_files=["out/last.txt"])])])
    conditions = require_external_file(value)
    planner = install_planner(value, monkeypatch, confirm_external=True)
    starts = []

    def run(sub):
        """Keep the verified child and finish its aggregate after the operator reply."""
        starts.append(sub)
        tips = tool(sub, "CurrentTips")
        if tips["scope_done"]:
            assert sub.record.budget is starts[0].record.budget
            tool(sub, "SubmitTaskResult", summary="Aggregate delivered as instructed")
            return
        tool(sub, "ReadTextFile", path="source.md")
        tool(sub, "EditTextFile", path="out/last.txt", content="Verified child")
        tool(sub, "SetCurrentStageJournal", journal="Produced child evidence")
        assert tool(sub, "CompleteSubStage", step_token=tips["step_token"])["scope_done"]
        tool(sub, "SubmitTaskResult", status="needs_attention", summary="Delivery destination missing",
             issue={"kind": "input", "summary": "Delivery destination missing", "next_action": "Provide destination", "conditions": conditions,
                    "input_request": {"question": "Which delivery destination?", "missing": "Destination",
                                      "impact": "Cannot state delivery destination", "checked_sources": ["source.md"]}})

    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.multi_agent.workflow_state == "waiting_human", value.multi_agent.status()
        assert value.multi_agent.issue["source"] == "super_report"
        assert len(planner.contexts) == 2
        assert planner.contexts[-1]["pending_submission"]
        (tmp_path / "authority.txt").write_text("Required delivery authorization")
        value.multi_agent.recover({"issue_id": value.multi_agent.issue["id"], "action": "reply",
                                   "message": "Keep the report in the workspace."}, start=False)
        value.one_loop()
        assert value.multi_agent.workflow_state == "completed", value.multi_agent.status()
        assert len(starts) == 2
    finally:
        value._startup_cleanup.close()


def test_final_soft_report_keeps_sub_active_for_aggregate(tmp_path, monkeypatch):
    """Ambiguous aggregate formatting cannot consume another dispatch or stop completed work."""
    value = make_agent(tmp_path, stages=[stage("group", stage=[stage("last", output_files=["out/last.txt"])])],
                       limits={"task_max_attempts": 2})
    install_planner(value, monkeypatch)
    starts = []

    def run(sub):
        """Request coordination twice, with no second execution of the accepted child."""
        starts.append(sub)
        tips = tool(sub, "CurrentTips")
        if not tips["scope_done"]:
            tool(sub, "EditTextFile", path="out/last.txt", content="Verified child")
            tool(sub, "SetCurrentStageJournal", journal="Produced child evidence")
            assert tool(sub, "CompleteSubStage", step_token=tips["step_token"])["scope_done"]
        result = tool(sub, "SubmitTaskResult", status="needs_attention", summary="Need aggregate guidance",
             issue={"kind": "repairable", "summary": "Need guidance", "next_action": "Coordinate"})
        assert not result["submitted"] and result["disposition"] == "continue"
        assert tool(sub, "SubmitTaskResult", summary="Verified aggregate") ["submitted"]

    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert len(starts) == 1
        assert value.multi_agent.issue is None
        assert value.multi_agent.workflow_state == "completed"
    finally:
        value._startup_cleanup.close()
