"""Multi-agent mode, real stage gates, scoped tools, queues and bounded execution."""

from master_workspace_fixture import yaml_worker_args
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from pathlib import Path

import pytest

from multi_agent_fakes import install_planner
from ucagent import VerifyAgent
from ucagent.core.multi_agent.super_agent.contracts import Settings, load_settings
from ucagent.core.backends.langchain.middleware.execution import ExecutionBudget
from ucagent.core.multi_agent.super_agent.service import MultiAgentService
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.interfaces.server.api_mcp import _collect_mcp_tools
from ucagent.util.config import Config


def stage(name, **extra):
    """Build a real stage with a deterministic gate and no external dependencies."""
    return dict(name=name, desc="Produce evidence", task=["Write the assigned output and submit"], **extra)


def make_agent(tmp_path, *, stages=None, multi=True, config_overrides=None, no_history=True, force_stage_index=None, **settings):
    """Use production construction with framework-only resources in a temporary workspace."""
    cfg = {
        "applications": [], "common.agent.backend.key_name": "langchain", "common.agent.langfuse.enable": False,
        "skill.enabled": False, "runtime_options.agent_mode": "multi" if multi else "single",
        "agent_run.agent_role": "super" if multi else None, "multi.super.delegation.max_parallel_subs": 1,
        "output": "out", "write_dirs": ["out"], "un_write_dirs": [], "template": None,
        "stage": stages or [stage("one", output_files=["out/result.md"])],
        "vmanager.llm_suggestion.check_fail_refinement.enable": False,
        "vmanager.llm_suggestion.check_pass_refinement.enable": False,
    }
    cfg.update({("multi.sub.profiles" if key == "profiles" else "multi.super.delegation." + key): value
                for key, value in settings.items()})
    cfg.update(config_overrides or {})
    config_file = tmp_path / "test-launch.yaml"
    config_file.write_text("applications: []\n")
    agent = VerifyAgent(str(tmp_path), "DUT", None, config_file=str(config_file), cfg_override=cfg,
                        no_embed_tools=True, no_history=no_history, force_stage_index=force_stage_index)
    return agent


@pytest.fixture
def agent(tmp_path):
    """Close all sub ownership before restoring prepared resources."""
    value = make_agent(tmp_path)
    yield value
    assert value.multi_agent.close(5)["closed"]
    value._startup_cleanup.close()


def tool(sub, name, **kwargs):
    """Invoke an actual bound tool, retaining its schema and capability checks."""
    return next(item for item in sub.test_tools if item.name == name).invoke(kwargs)


def finish(service, plan_id, timeout=20):
    """Require terminal plan state within a bounded test deadline."""
    result = service.wait(plan_id, timeout)
    assert result["plans"][plan_id]["state"] != "running", result
    return result


def submit_ready(sub, **arguments):
    """Prepare ordinary scripted stage results through the same public sub gates."""
    if not sub.record.split and not sub.record.lease.steps:
        tool(sub, "Check")
        tool(sub, "SetCurrentStageJournal", journal=arguments["summary"])
    return tool(sub, "SubmitTaskResult", **arguments)


def test_super_startup_cleanup_preserves_stage_loading_error(tmp_path, monkeypatch):
    """A failed first load must not be reported as an operator pause during cleanup."""
    from ucagent.core.stage.vmanager import StageManager

    def fail_load(manager):
        """Fail before the stage index and recovery state exist."""
        raise ValueError("invalid workflow declaration")

    monkeypatch.setattr(StageManager, "load_stages", fail_load)
    with pytest.raises(ValueError, match="invalid workflow declaration"):
        make_agent(tmp_path, config_overrides={"multi.super.execution.loop_msg": "Verify this design"})


def test_single_mode_and_configuration_validation(tmp_path):
    """Default/single construction never reads unused role files or creates subs."""
    cfg = Config({'runtime_options': {'agent_mode': 'single'}, 'multi': {'sub': {'profiles': {'bad': {'system_file': 'missing'}}}}})
    assert load_settings(cfg, tmp_path) is None
    cfg.set_value("runtime_options.agent_mode", "invalid")
    with pytest.raises(ValueError, match="single or multi"):
        load_settings(cfg, tmp_path)
    single = make_agent(tmp_path, multi=False)
    try:
        assert not hasattr(single, "multi_agent")
        assert "Complete" in {t.name for t in single.test_tools}
    finally:
        single._startup_cleanup.close()
    with pytest.raises(ValueError):
        Settings.model_validate({"max_parallel_subs": 0, "profiles": {"default": {"system": "Work"}}})


def test_cli_override_and_max_limit(tmp_path):
    """Mode has one resolved source and explicit concurrency cannot be ignored in single mode."""
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.launcher.plan import LaunchRequest
    config = tmp_path / "launch.yaml"
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: langchain\nruntime_options:\n  agent_mode: multi\nmulti:\n  sub:\n    profiles:\n      default:\n        agent:\n          backend:\n            key_name: langchain\n')
    args = get_args([*yaml_worker_args(tmp_path), "--config", str(config), "--single"])
    prepared, _, _ = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    assert prepared.cfg.get_value("runtime_options.agent_mode") == "single"
    # Each mode declares a distinct project identity.
    args = get_args([*yaml_worker_args(tmp_path / "multi", mode="super"), "--config", str(config), "--max-subs", "2"])
    prepared, _, _ = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    assert prepared.cfg.get_value("multi.super.delegation.max_parallel_subs") == 2
    args = get_args(["run", "DUT", "--root", str(tmp_path), "--dut", "DUT", "--single", "--max-subs", "2"])
    with pytest.raises(ValueError, match="multi-agent execution"):
        parse_launch_options(args)


def test_delegate_submission_freezes_tools_and_preserves_gate(agent):
    """A real sub writes, reports once, and cannot mutate after relinquishing its lease."""
    subs = []
    def run(sub):
        """Produce the required artifact through the sub's managed write tool."""
        subs.append(sub)
        names = {t.name for t in sub.test_tools}
        assert not names & {"GoToStage", "Exit", "SubAgentTool"}
        assert "Complete" not in names
        assert next(t for t in sub.test_tools if t.name == "Check").sub is sub
        tool(sub, "EditTextFile", path="out/result.md", content="real evidence")
        submit_ready(sub, summary="Created result.md")
        with pytest.raises(PermissionError, match="stopped"):
            tool(sub, "EditTextFile", path="out/result.md", content="late write")
    service = agent.multi_agent
    service.runner_factory = run
    service.submit({"plan_id": "one", "tasks": [{"task_ref": "work", "instruction": "write evidence"}]})
    result = finish(service, "one")
    assert result["plans"]["one"]["state"] == "completed", result
    assert (Path(agent.workspace) / "out/result.md").read_text() == "real evidence"
    assert result["tasks"][0]["summary"] == "Created result.md"
    assert subs[0].closed
    assert service.status()["workflow_state"] == "waiting_plan"
    assert "EditTextFile" not in {t.name for t in agent.test_tools}
    assert {t.name for t in _collect_mcp_tools(agent, False)} == {t.name for t in agent.test_tools}
    for entry in agent.test_tools:
        assert to_mcp_tool(entry).parameters is not None
    with pytest.raises(PermissionError):
        agent.stage_manager.complete(1)


@pytest.mark.parametrize("group", [False, True])
def test_subtree_continuous_scope_and_automatic_workflow(tmp_path, group, monkeypatch):
    """One session completes descendants, rejects stale tokens and never enters the next root."""
    children = [stage(f"child{i}", output_files=[f"out/{i}.txt"]) for i in range(3)]
    root = stage("parent", stage=children, **({} if group else {"output_files": ["out/0.txt"]}))
    value = make_agent(tmp_path, stages=[root, stage("next", output_files=["out/next.txt"])])
    install_planner(value, monkeypatch)
    sessions, visited = [], []
    def run(sub):
        """Exercise real Complete gates, including a failing descendant before repair."""
        sessions.append(sub.thread_id)
        if sub.record.lease.steps:
            for i in range(3):
                current = tool(sub, "CurrentTips")
                visited.append(sub.stage_manager.stage_index)
                if i == 1:
                    failed = tool(sub, "CompleteSubStage", step_token=current["step_token"])
                    assert not failed["validation"].get("complete")
                    assert sub.stage_manager.stage_index == 1
                    current = tool(sub, "CurrentTips")
                tool(sub, "EditTextFile", path=f"out/{i}.txt", content=f"evidence{i}")
                tool(sub, "SetCurrentStageJournal", journal=f"Created {i}.txt")
                outcome = tool(sub, "CompleteSubStage", step_token=current["step_token"])
                assert outcome["validation"]["complete"], outcome
                stale = tool(sub, "CompleteSubStage", step_token=current["step_token"])
                assert stale["error_code"] == "STALE_STEP_TOKEN"
                assert not stale["validation"]["complete"]
            assert outcome["scope_done"] and outcome["next_action"] == "SubmitTaskResult"
            assert "SubmitTaskResult" in outcome["validation"]["message"]
            assert "CurrentTips" not in outcome["validation"]["message"]
            assert stale["scope_done"] and "SubmitTaskResult" in stale["error"]
            assert tool(sub, "CurrentTips")["available_tools"] == ["CurrentTips", "SubmitTaskResult"]
            for _ in range(10):
                read = tool(sub, "ReadTextFile", path="out/0.txt")
                assert read["error_code"] == "SUBTREE_FINISHED"
                assert read["success"] is False and read["next_action"] == "SubmitTaskResult"
                assert "content" not in read
            assert sub.record.budget.failure_streaks.get("tool_failure", 0) == 0
            assert sub.record.execution_issue is None
            with pytest.raises(PermissionError):
                tool(sub, "CompleteSubStage", step_token=sub.record.lease.token)
            with pytest.raises(PermissionError):
                tool(sub, "EditTextFile", path="out/next.txt", content="too early")
        else:
            tool(sub, "EditTextFile", path="out/next.txt", content="next")
        submit_ready(sub, summary="Authorized scope done")
    value.multi_agent.runner_factory = run
    try:
        value.one_loop()
        assert value.multi_agent.workflow_state == "completed", json.dumps(value.multi_agent.status(), indent=2, default=str)
        assert visited == [0, 1, 2]
        assert len(sessions) == 2 and len(set(sessions)) == 2
        assert all(s.is_completed() for s in value.stage_manager.stages)
    finally:
        value._startup_cleanup.close()


def parallel_plan(count=5, plan_id="parallel", offset=0):
    """Build disjoint tasks with a real dependency and trusted contract references."""
    return {"plan_id": plan_id, "scope": "task", "tasks": [
        {"task_ref": f"t{i}", "instruction": f"write {i}", "profile": "author" if i % 2 == 0 else "reviewer",
         "contract": f"c{i}", "outputs": [f"out/{i}.txt"],
         "depends_on": [f"t{offset}"] if i == offset + count - 1 and count > 1 else [],
         "inputs": [f"out/{offset}.txt"] if i == offset + count - 1 and count > 1 else []}
        for i in range(offset, offset + count)]}


def parallel_agent(tmp_path, count=5, **settings):
    """Provide role-specific prompts and independent file contracts."""
    profiles = {name: {"system": prompt, "allowed_tools": ["ReadTextFile", "EditTextFile"]}
             for name, prompt in [("author", "author prompt"), ("reviewer", "review prompt")]}
    profiles.update(settings.pop("profiles", {}))
    contracts = {f"c{i}": {"rules": [{"path": f"out/{i}.txt", "contains": ["evidence"]}]}
                 for i in range(count)}
    return make_agent(tmp_path, stages=[stage("parallel", output_files=[f"out/{i}.txt" for i in range(count)])],
                      max_parallel_subs=2, default_profile="author", profiles=profiles, task_contracts=contracts, **settings)


def test_bounded_queue_roles_dependencies_idempotency_and_tools(tmp_path):
    """Five logical tasks run without truncation and dependencies unlock only on validation."""
    value = parallel_agent(tmp_path)
    running = peak = 0
    lock = threading.Lock()
    release = threading.Event()
    sessions, prompts = [], set()
    def run(sub):
        """Keep the first pair live long enough to observe the shared concurrency cap."""
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
            sessions.append(sub)
            prompts.add(sub.record.profile.system)
        assert release.wait(4)
        assert not {"Check", "CompleteSubStage"} & {t.name for t in sub.test_tools}
        if sub.record.spec.depends_on:
            assert value.multi_agent.records[value.multi_agent.plans["parallel"]["task_refs"]["t0"]].state == "verified"
        with pytest.raises(PermissionError):
            tool(sub, "EditTextFile", path="out/other.txt", content="illegal")
        tool(sub, "EditTextFile", path=sub.record.spec.outputs[0], content="evidence")
        submit_ready(sub, summary="Produced evidence")
        with lock:
            running -= 1
    value.multi_agent.runner_factory = run
    plan = parallel_plan()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(value.multi_agent.submit, [plan, plan]))
        assert len(value.multi_agent.records) == 5
        release.set()
        result = finish(value.multi_agent, "parallel")
        assert result["plans"]["parallel"]["state"] == "completed", result
        assert peak == 2 and len(sessions) == 5
        assert prompts == {"author prompt", "review prompt"}
        assert len({id(s.test_tools[0]) for s in sessions}) == 5
        assert len({s.thread_id for s in sessions}) == 5
    finally:
        release.set()
        value._startup_cleanup.close()


@pytest.mark.parametrize("fault", ["profile", "cycle", "output", "dependency", "path"])
def test_plan_validation_rejects_unsafe_work_before_start(tmp_path, fault):
    """Malformed plans never acquire a lease or leave partially admitted tasks."""
    value = parallel_agent(tmp_path)
    plan = parallel_plan()
    if fault == "profile":
        plan["tasks"][0]["profile"] = "unknown"
    elif fault == "cycle":
        plan["tasks"][0]["depends_on"] = ["t4"]
    elif fault == "output":
        plan["tasks"][1]["outputs"] = ["out/0.txt"]
    elif fault == "dependency":
        plan["tasks"][1]["inputs"] = ["out/0.txt"]
    else:
        plan["tasks"][0]["inputs"] = ["../escape"]
    try:
        with pytest.raises((ValueError, PermissionError)):
            value.multi_agent.submit(plan)
        assert not value.multi_agent.records
        assert value.multi_agent.driver.active_lease is None
    finally:
        value._startup_cleanup.close()


def test_cancel_retains_slot_and_late_result_is_rejected(agent):
    """Cancellation is acknowledged only after the actual runner has returned."""
    entered, release = threading.Event(), threading.Event()
    def run(sub):
        """Represent a network call that cannot be interrupted instantly."""
        entered.set()
        assert release.wait(4)
        with pytest.raises(PermissionError):
            tool(sub, "SubmitTaskResult", summary="late")
    service = agent.multi_agent
    service.runner_factory = run
    service.submit({"plan_id": "cancel", "tasks": [{"task_ref": "t", "instruction": "wait"}]})
    assert entered.wait(3)
    service.cancel("cancel")
    assert service.status()["running"] == 1
    assert not service.close(0)["closed"]
    release.set()
    result = finish(service, "cancel")
    assert result["tasks"][0]["state"] == "cancelled"
    assert not agent.stage_manager.stages[0].is_completed()


def test_budget_and_constructor_failure_release_capacity(agent, monkeypatch):
    """Logical budgets do not reset on retries; early errors cannot leak sub slots."""
    service = agent.multi_agent
    service.settings.limits.sub_tool_calls = 1
    service.settings.limits.task_max_attempts = 3
    def loop(sub):
        """Exhaust the tool budget on harmless reads."""
        tool(sub, "CurrentTips")
        tool(sub, "CurrentTips")
    service.runner_factory = loop
    service.submit({"plan_id": "budget", "tasks": [{"task_ref": "t", "instruction": "loop"}]})
    result = finish(service, "budget")
    assert result["tasks"][0]["sub_attempt"] == 1
    assert result["tasks"][0]["state"] == "needs_attention"
    assert service.status()["running"] == 0
    def broken(*args):
        """Fail before any runner cleanup object exists."""
        raise RuntimeError("construction failed")
    monkeypatch.setattr("ucagent.core.multi_agent.super_agent.sub.SubSession", broken)
    service.submit({"plan_id": "broken", "tasks": [{"task_ref": "t", "instruction": "run"}]})
    result = finish(service, "broken")
    assert result["tasks"][0]["sub_attempt"] == 1
    assert service.status()["metrics"]["sub_attempt_starts"] == 2
    assert "construction failed" in result["tasks"][0]["error"]
    assert service.status()["running"] == 0


def test_default_work_volume_fuses_are_disabled_and_long_sub_finishes(tmp_path):
    """Healthy tool use beyond the former count/deadline defaults reaches the Checker."""
    from ucagent.core.multi_agent.super_agent.contracts import Limits
    defaults = Limits()
    assert defaults.sub_tool_calls == 0
    assert defaults.sub_model_rounds == 0
    assert defaults.sub_backend_turns == 0
    assert defaults.sub_timeout_seconds == 0
    assert defaults.super_timeout_seconds == 0
    assert defaults.planning_revisions == 0

    value = make_agent(tmp_path)
    service = value.multi_agent
    def run(sub):
        """Use more than the former 200-call allowance, then submit valid work."""
        for _ in range(205):
            tool(sub, "CurrentTips")
        tool(sub, "EditTextFile", path="out/result.md", content="Healthy long-running work")
        submit_ready(sub, summary="Completed after 205 successful tool calls")
    service.runner_factory = run
    try:
        service.submit({"plan_id": "long-healthy", "tasks": [{"task_ref": "work", "instruction": "complete the output"}]})
        result = finish(service, "long-healthy")
        assert result["plans"]["long-healthy"]["state"] == "completed", result
        record = next(iter(service.records.values()))
        assert record.calls > 200
        assert record.deadline is None
        assert record.budget_status(service.settings.limits)["tool_calls_limit"] is None
    finally:
        value._startup_cleanup.close()


def test_consecutive_tool_errors_open_recoverable_circuit_after_success_resets_streak(tmp_path):
    """A healthy call resets the error streak; only repeated failures stop the Sub."""
    from ucagent.core.multi_agent.super_agent.recovery import ExecutionCircuitOpen
    from ucagent.core.multi_agent.super_agent.sub import BoundTool
    from ucagent.core.tools.uctool import EmptyArgs

    value = make_agent(tmp_path, limits={"tool_error_streak": 2})
    service = value.multi_agent
    class Delegate:
        name = "FlakyTool"
        failing = True
        def invoke(self, arguments):
            if self.failing:
                raise RuntimeError("temporary tool failure")
            return {"ok": True}
    delegate = Delegate()
    def run(sub):
        """Drive real BoundTool accounting and leave the circuit to stop the attempt."""
        bound = BoundTool(name="FlakyTool", description="Test tool", args_schema=EmptyArgs,
                          sub=sub, delegate=delegate, action="tool")
        with pytest.raises(RuntimeError, match="temporary tool failure"):
            bound._run()
        delegate.failing = False
        assert bound._run() == {"ok": True}
        assert sub.record.budget.failure_streaks["tool_failure"] == 0
        delegate.failing = True
        with pytest.raises(RuntimeError, match="temporary tool failure"):
            bound._run()
        with pytest.raises(ExecutionCircuitOpen):
            bound._run()
    service.runner_factory = run
    try:
        service.submit({"plan_id": "circuit", "tasks": [{"task_ref": "t", "instruction": "exercise circuit"}]})
        result = finish(service, "circuit")
        record = next(iter(service.records.values()))
        assert result["tasks"][0]["state"] == "needs_attention"
        assert record.budget.failure_counts["tool_failure"] == 3
        assert record.execution_issue["category"] == "tool_failure"
        assert service._handle_plan_interruption("circuit")
        assert service.issue["kind"] == "execution"
        assert service.issue["category"] == "tool_failure"
    finally:
        value._startup_cleanup.close()


@pytest.mark.parametrize("repair_succeeds", [True, False])
def test_sub_circuit_gives_super_one_repair_turn(tmp_path, monkeypatch, repair_succeeds):
    """The Super sees the concrete failure before any external pause, with a bounded retry."""
    from langchain_core.messages import AIMessage

    value = make_agent(tmp_path, config_overrides={"vmanager.checker_repeat_failures": 1})
    service = value.multi_agent
    instructions = []

    def decide(context, turn):
        """Use prior evidence to change the work assigned to the next sub."""
        if context["workflow_complete"]:
            return AIMessage(content="Evidence accepted.")
        instruction = "Produce evidence"
        if turn == 2:
            feedback = context["previous_result"]
            task = feedback["tasks"][0]
            assert feedback["automatic_recovery"]["sub_id"] == task["sub_id"]
            assert task["instruction"] == instruction
            assert task["execution_issue"]["diagnostic"]["observed"] == {"missing": "out/result.md"}
            instruction = "Write the missing out/result.md and check it"
        instructions.append(instruction)
        return AIMessage(content="", tool_calls=[{"name": "SubAgentTool", "id": f"dispatch-{turn}", "args": {
            "plan_id": f"plan-{turn}", "planning_token": context["planning_token"],
            "tasks": [{"task_ref": "sub", "instruction": instruction}]}}])

    install_planner(value, monkeypatch, decide)

    def run(sub):
        """Stop at a repeated check unless the second plan can fix the evidence."""
        if len(instructions) == 2 and repair_succeeds:
            tool(sub, "EditTextFile", path="out/result.md", content="Real evidence")
            submit_ready(sub, summary="Wrote and verified the missing evidence")
        else:
            failure = {"failure_summary": {"repeat_failure_count": 1, "error_code": "EVIDENCE_MISSING",
                                           "observed": {"missing": "out/result.md"}}}
            assert service.observe_checker_result(sub.record, failure)

    service.runner_factory = run
    try:
        value.one_loop()
        assert len(instructions) == 2
        if repair_succeeds:
            assert service.workflow_state == "completed" and service.issue is None
        else:
            assert service.workflow_state == "waiting_human"
            assert service.issue["category"] == "checker_repeat"
            assert service.issue["diagnostic"]["observed"] == {"missing": "out/result.md"}
    finally:
        value._startup_cleanup.close()


def test_super_reports_stage_issue_and_delegates_in_the_same_turn(tmp_path, monkeypatch):
    """Reporting uses the current stage and leaves the planning turn open for work."""
    from langchain_core.messages import AIMessage

    value = make_agent(tmp_path)
    service = value.multi_agent

    from ucagent.core.task.notices import WorkflowOutbox
    service.notice_outbox = WorkflowOutbox(tmp_path / "reports", "selected")

    def decide(context, turn):
        """Report an advisory, repeat it once, then delegate normally."""
        if turn == 3:
            assert service.issue is None
            assert len(service.stage_issues()) == 1
            return AIMessage(content="", tool_calls=[{"name": "SubAgentTool", "id": "dispatch", "args": {
                "plan_id": "work", "planning_token": context["planning_token"],
                "tasks": [{"task_ref": "sub", "instruction": "Produce evidence"}]}}])
        if context["workflow_complete"]:
            return AIMessage(content="Evidence accepted.")
        return AIMessage(content="", tool_calls=[{"name": "ReportStageIssue", "id": f"report-{turn}", "args": {
            "kind": "checker", "summary": "The checker rejected a valid example",
            "evidence": "Check identified out/result.md", "next_action": "Ask the maintainer to review the format",
            "planning_token": context["planning_token"]}}])

    install_planner(value, monkeypatch, decide)

    def run(sub):
        """Produce evidence for the original Checker after the advisory."""
        tool(sub, "EditTextFile", path="out/result.md", content="Real evidence")
        submit_ready(sub, summary="Wrote and verified the evidence")

    service.runner_factory = run
    try:
        value.one_loop()
        assert service.workflow_state == "completed"
        report, = service.stage_issues()
        notice, = service.notice_outbox.pending().values()
        assert (notice["event"], notice["source_id"], notice["client_id"]) == ("stage_issue", report["id"], "selected")
        assert (report["stage_index"], report["stage_name"], report["kind"]) == (0, "one", "checker")
        assert sum(event["event"] == "stage_issue" for event in service.status()["events"]) == 1
    finally:
        value._startup_cleanup.close()


def test_model_budget_and_submission_stop(agent):
    """Production middleware ends submitted graphs before another model call."""
    from ucagent.core.multi_agent.super_agent.sub import SubSession
    from ucagent.core.multi_agent.super_agent.service import TaskRecord
    from ucagent.core.multi_agent.super_agent.contracts import TaskSpec
    service = agent.multi_agent
    lease = service.driver.acquire("stage")
    record = TaskRecord("p/t", TaskSpec(task_ref="t", instruction="work"), "p", lease, False,
                        service.settings.profiles["default"])
    sub = SubSession(service, record)
    middleware = ExecutionBudget(session=sub)
    service.settings.limits.sub_model_rounds = 1
    assert middleware.before_model({}, None) is None
    with pytest.raises(RuntimeError, match="sub_model_rounds"):
        middleware.before_model({}, None)
    record.result = {"summary": "done"}
    assert middleware.before_model({}, None) == {"jump_to": "end"}
    service.driver.release(lease)


def test_real_langchain_graph_uses_independent_sub_sessions(agent, monkeypatch):
    """Run the actual LangChain graph with scripted model responses and real tools."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    import ucagent.core.backends.langchain.agent as backend_module
    class ScriptedModel(FakeMessagesListChatModel):
        """Bind tools without a network service; responses exercise the production graph."""
        def bind_tools(self, tools, **kwargs):
            """Keep the fake response sequence and accept the graph's tool contract."""
            return self
        def get_num_tokens_from_messages(self, messages, tools=None):
            """Avoid optional tokenizer downloads for the deterministic model fixture."""
            return 20
    responses = [
        AIMessage(content="", tool_calls=[{"name": "EditTextFile", "args": {"path": "out/result.md", "content": "graph evidence"}, "id": "write"}]),
        AIMessage(content="", tool_calls=[{"name": "Check", "args": {}, "id": "check"}]),
        AIMessage(content="", tool_calls=[{"name": "SetCurrentStageJournal", "args": {"journal": "Graph evidence checked"}, "id": "journal"}]),
        AIMessage(content="", tool_calls=[{"name": "SubmitTaskResult", "args": {"summary": "graph completed"}, "id": "submit"}]),
        AIMessage(content="SHOULD NOT EXECUTE"),
    ]
    models = []
    def model_factory(*args, **kwargs):
        """Allocate each sub/summary model separately like the provider factory."""
        model = ScriptedModel(responses=responses)
        models.append(model)
        return model
    monkeypatch.setattr(backend_module, "get_chat_model", model_factory)
    monkeypatch.setattr(backend_module, "negotiate_openai_api_mode", lambda cfg, **kwargs: None)
    agent.multi_agent.submit({"plan_id": "graph", "tasks": [{"task_ref": "work", "instruction": "write evidence"}]})
    result = finish(agent.multi_agent, "graph")
    assert result["plans"]["graph"]["state"] == "completed", result
    assert agent.multi_agent.records[agent.multi_agent.plans["graph"]["task_refs"]["work"]].rounds == 4
    assert len(models) == 2 and models[0] is not models[1]


def test_human_review_and_resume_with_runtime_coordinator(tmp_path, monkeypatch):
    """A real host accepts review only after writers stop, then resumes the same stage gate."""
    from ucagent.runtime.host import RuntimeHost
    from ucagent.runtime.control.commands import CommandSession
    value = make_agent(tmp_path, stages=[stage("human", need_human_check=True, output_files=["out/result.md"])])
    install_planner(value, monkeypatch)
    def run(sub):
        """Produce evidence but leave human approval to the existing control surface."""
        tool(sub, "EditTextFile", path="out/result.md", content="human evidence")
        submit_ready(sub, summary="Ready for review")
    value.multi_agent.runner_factory = run
    host = RuntimeHost(value, mode="service")
    host.attach_control("test")
    host.start()
    try:
        session = CommandSession(tmp_path)
        operation = host.registry.execute("continue", session).data
        result = host.operations.wait(operation["id"], 5)
        assert result["state"] == "succeeded", result
        assert value.multi_agent.workflow_state == "waiting_human", value.multi_agent.status()
        assert not value.stage_manager.stages[0].is_completed()
        snapshot = host.controller.stage_state()
        host.controller.review_stage(0, snapshot["control_revision"], True, "Evidence accepted")
        operation = host.registry.execute("continue", session).data
        result = host.operations.wait(operation["id"], 5)
        assert result["state"] == "succeeded", result
        assert value.multi_agent.workflow_state == "completed", value.multi_agent.status()
    finally:
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"


def test_two_plans_share_capacity_and_output_ownership(tmp_path):
    """Separate simultaneous submissions join one lease and never get separate slot limits."""
    value = parallel_agent(tmp_path, count=4)
    entered, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    running = peak = 0
    def run(sub):
        """Hold two running writers while a second plan is admitted."""
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
            if running == 2:
                entered.set()
        assert release.wait(4)
        tool(sub, "EditTextFile", path=sub.record.spec.outputs[0], content="evidence")
        submit_ready(sub, summary="done")
        with lock:
            running -= 1
    value.multi_agent.runner_factory = run
    first = parallel_plan(count=2, plan_id="first")
    second = parallel_plan(count=2, plan_id="second", offset=2)
    for plan in [first, second]:
        for task in plan["tasks"]:
            task["depends_on"], task["inputs"] = [], []
    try:
        value.multi_agent.submit(first)
        assert entered.wait(3)
        value.multi_agent.submit(second)
        assert value.multi_agent.status()["running"] == 2
        conflict = parallel_plan(count=1, plan_id="conflict")
        with pytest.raises(ValueError, match="conflict"):
            value.multi_agent.submit(conflict)
        release.set()
        for name in ["first", "second"]:
            assert finish(value.multi_agent, name)["plans"][name]["state"] == "completed"
        assert peak == 2 and len(value.multi_agent.records) == 4
    finally:
        release.set()
        value._startup_cleanup.close()


def test_batch_gate_remains_in_same_stage(tmp_path):
    """Delegation retains the original Checker batch owner until every batch passes."""
    from test_runtime_stage_control import build_runtime
    runtime = build_runtime(tmp_path, batch=True)
    agent = runtime.agent
    agent.cfg.set_value("write_dirs", ["out"])
    agent.cfg.set_value("tools", {})
    agent.cfg.set_value("common.agent.conversation_summary", {})
    agent.cfg.set_value("common.agent.backend", {"key_name": "langchain", "langchain": {"clss": "ucagent.core.backends.langchain.UCAgentLangChainBackend", "args": {}}})
    agent.dut_name = "DUT"
    from uuid import uuid4
    agent.session_id = uuid4()
    agent.plugins = []
    agent.message_echo = lambda *args, **kwargs: None
    runtime.manager.stages[0].do_set_hmcheck_needed(False)
    settings = Settings.model_validate({"max_parallel_subs": 1,
        "profiles": {"default": {"system": "work", "agent": {"backend": {"key_name": "langchain"}}, "allowed_tools": []}}})
    service = MultiAgentService(agent, settings)
    agent.multi_agent = service
    observed = []
    def run(sub):
        """Consume the real batch feedback and repair the next required batch."""
        observed.append(runtime.manager.stage_index)
        runtime.gate.generated = ["a"]
        checked = tool(sub, "Check")
        assert not checked["check_pass"] and checked["progress_summary"]["status"] == "batch_advanced"
        assert sub.record.result is None and not sub.is_break()
        runtime.gate.generated = ["a", "b"]
        tool(sub, "SetCurrentStageJournal", journal="Processed batch evidence")
        assert submit_ready(sub, summary="batch ready")["submitted"]
    service.runner_factory = run
    try:
        service.submit({"plan_id": "batch", "scope": "stage", "tasks": [{"task_ref": "t", "instruction": "batch"}]})
        result = finish(service, "batch")
        assert result["plans"]["batch"]["state"] == "completed", json.dumps(result, indent=2, default=str)
        assert observed == [0] and result["metrics"]["sub_attempt_starts"] == 1
        assert result["tasks"][0]["sub_attempt"] == 1
        assert runtime.manager.stage_index == 1
    finally:
        assert service.close(3)["closed"]
        assert runtime.owner.close(3)["closed"]


@pytest.mark.parametrize("operation,full_output", [
    ("Check", False), ("CompleteSubStage", False), ("CompleteSubStage", True),
])
def test_batch_progress_resets_only_invoking_sub(tmp_path, operation, full_output):
    """Advancing a batch on the shared stage renews only the caller's tool quota."""
    from contextlib import ExitStack
    from ucagent.core.multi_agent.super_agent.contracts import TaskSpec
    from ucagent.core.multi_agent.super_agent.service import TaskRecord
    from ucagent.core.multi_agent.super_agent.sub import SubSession

    (tmp_path / "spec.md").write_text("evidence")
    root = stage("parent", stage=[stage("child", output_files=["out/result.md"])])
    rules = {"inspect": {"max_effective": 1}}
    agent = make_agent(tmp_path, stages=[root], config_overrides={
        "tool_budget.enable": True, "tool_budget.turn": rules, "tool_budget.stage": rules,
    })
    with ExitStack() as cleanup:
        cleanup.callback(agent._startup_cleanup.close)
        service = agent.multi_agent
        lease = service.driver.acquire("subtree")
        cleanup.callback(service.driver.release, lease)
        subs = []
        for key in ("caller", "sibling"):
            record = TaskRecord(key, TaskSpec(instruction="Read evidence"), "plan", lease,
                                split=False, profile=service.settings.profiles["default"])
            sub = SubSession(service, record)
            cleanup.callback(sub.close)
            sub.build_tools()
            assert sub.stage_manager is agent.stage_manager
            assert sub.backend is None
            assert sub.execution_session.tool_ledger is sub.tool_ledger
            assert sub.execution_session.tool_governor is sub.tool_governor
            subs.append(sub)
        caller, sibling = subs
        for owner in (agent, caller, sibling):
            assert "evidence" in tool(owner, "ReadTextFile", path="spec.md")
            blocked = tool(owner, "ReadTextFile", path="spec.md")
            assert blocked["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
        # Keep another Sub's reservation open across the shared manager's batch update.
        _, _, pending = sibling.tool_governor.acquire_admission("EditTextFile")
        cleanup.callback(sibling.tool_governor.release_lease, pending)
        others = [agent.tool_governor, sibling.tool_governor]
        before = [governor.summary() for governor in others]
        assert before[1]["stage_usage"]["mutate"]["in_flight"] == 1
        current = agent.stage_manager.get_current_stage()
        current.do_check = lambda **kwargs: (False, {"batch": 1})
        current.is_batch_success = True
        args = {"stage_args": {"full_output": full_output}}
        if operation == "CompleteSubStage":
            tool(caller, "SetCurrentStageJournal", journal="Processed first batch")
            args["step_token"] = lease.token
        result = tool(caller, operation, **args)
        validation = result.get("validation", result)
        assert validation["progress_summary"]["status"] == "batch_advanced"
        governor = caller.tool_governor
        snapshot = governor.summary()
        assert snapshot["turn_usage"] == snapshot["stage_usage"] == {}
        assert snapshot["stage_resets"] == 1
        assert governor.status_line() == "enabled, turn=0, stage=0, soft=1, hard=0"
        assert governor.summary() == snapshot
        assert "evidence" in tool(caller, "ReadTextFile", path="spec.md")
        assert [other.summary() for other in others] == before


def test_new_plan_id_cannot_refresh_exhausted_logical_budget(agent):
    """Renaming a failed delegation leaves the same target's model/tool/time budget spent."""
    service = agent.multi_agent
    service.settings.limits.sub_tool_calls = 1
    def run(sub):
        """Consume the target budget without a successful result."""
        tool(sub, "CurrentTips")
        tool(sub, "CurrentTips")
    service.runner_factory = run
    first = None
    for name in ["first", "renamed"]:
        service.submit({"plan_id": name, "tasks": [{"task_ref": name, "instruction": "same target"}]})
        result = finish(service, name)
        assert result["tasks"][0]["state"] == "needs_attention"
        if first is None:
            first = next(iter(service.records.values()))
    second = next(iter(service.records.values()))
    assert first.key not in service.records
    assert service.status("first")["tasks"][0]["sub_id"] == first.key
    assert first.budget is second.budget
    assert first.deadline == second.deadline
    assert first.calls == 3


def test_role_files_and_agent_settings_are_resolved_without_widening_policy(tmp_path):
    """Relative role prompts resolve in the workspace and model overrides cannot edit policy."""
    from ucagent.core.multi_agent.super_agent.contracts import SubProfile
    (tmp_path / "role.md").write_text("custom role prompt")
    cfg = Config({'common': {'agent': {'backend': {'key_name': 'langchain', 'langchain': {'clss': 'ucagent.core.backends.langchain.UCAgentLangChainBackend', 'args': {}}}}}, 'runtime_options': {'agent_mode': 'multi'}, 'agent_run': {"agent_role": 'super'}, 'multi': {'super': {'delegation': {'max_parallel_subs': 1}}, 'sub': {'profiles': {'default': {'system_file': 'role.md'}}}}})
    assert load_settings(cfg, tmp_path).profiles["default"].system == "custom role prompt"
    with pytest.raises(ValueError, match="write_dirs"):
        SubProfile(system='role', agent={'write_dirs': ['.']})


def test_background_driver_survives_mcp_client_turn_and_host_shutdown(tmp_path, monkeypatch):
    """A managed driver keeps host ownership until the actual background writer exits."""
    from ucagent.runtime.host import RuntimeHost
    value = make_agent(tmp_path)
    install_planner(value, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    def run(sub):
        """Retain a non-interruptible task until the test acknowledges cancellation."""
        entered.set()
        assert release.wait(5)
    value.multi_agent.runner_factory = run
    host = RuntimeHost(value, mode="service", shutdown_timeout=0.01)
    host.start()
    try:
        value.get_tool_by_name("StartWorkflow").invoke({})
        assert entered.wait(3)
        assert host.snapshot()["instance"] == "ready"
        host.request_shutdown()
        assert host.wait(0.05)["instance"] == "closing"
        assert value.multi_agent.status()["running"] == 1
        release.set()
        assert host.wait(5)["instance"] == "closed"
    finally:
        release.set()
        host.request_shutdown()
        host.wait(5)


@pytest.mark.parametrize("use_skill", [False, True])
def test_sub_skill_evidence_uses_original_stage_gate(tmp_path, use_skill):
    """Skill-disabled tasks need no files; enabled tasks retain real list/read/check evidence."""
    if use_skill:
        skill = tmp_path / ".ucagent/skills/probe/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: probe\ndescription: Verify evidence.\n---\nRead the assigned input.\n")
    value = make_agent(tmp_path, stages=[stage("skill", skill_list=["probe"], output_files=["out/result.md"])],
                       config_overrides={"skill.enabled": use_skill})
    seen = []
    def run(sub):
        """Exercise forced skill rejection first, then record only actual tool evidence."""
        tool(sub, "EditTextFile", path="out/result.md", content="skill evidence")
        names = {t.name for t in sub.test_tools}
        if use_skill:
            assert "ListSkill" in names
            if sub.record.sub_attempt > 1:
                tool(sub, "ListSkill")
                tool(sub, "ReadTextFile", path=".ucagent/skills/probe/SKILL.md")
                tool(sub, "Check")
                tool(sub, "SetSkillUsage", skill_usage={"probe": {
                    "list": True, "read": True, "use": False, "reason": "No applicable object in this stage"}})
            seen.append(dict(sub.stage_manager.get_current_stage().skill_list))
        else:
            assert not names & {"ListSkill", "SetSkillUsage", "RunSkillScript"}
        submit_ready(sub, summary="evidence ready")
    value.multi_agent.runner_factory = run
    try:
        value.multi_agent.submit({"plan_id": "skill", "tasks": [{"task_ref": "t", "instruction": "work"}]})
        result = finish(value.multi_agent, "skill")
        assert result["plans"]["skill"]["state"] == "completed", result
        if use_skill:
            assert len(seen) == 2
            assert seen[0]["probe"] == [False, False, False]
            assert seen[1]["probe"][:2] == [True, True]
    finally:
        value._startup_cleanup.close()


def test_managed_supervisor_stops_graph_after_plan_submission(tmp_path, monkeypatch):
    """The real supervisor graph delegates once and never calls a follow-up model while waiting."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    import ucagent.core.backends.langchain.agent as backend_module
    class PlannerModel(FakeMessagesListChatModel):
        """Return a structured plan through the production tool dispatch."""
        def bind_tools(self, tools, **kwargs):
            """Verify that the model cannot obtain business or navigation tools."""
            assert not {"EditTextFile", "Complete", "Exit", "RunToffee"} & {t.name for t in tools}
            return self
        def get_num_tokens_from_messages(self, messages, tools=None):
            """Keep the test independent of downloaded tokenizers."""
            return 20
    value = make_agent(tmp_path, config_overrides={"common.agent.backend.key_name": "langchain"})
    planner = PlannerModel(responses=[AIMessage(content="", tool_calls=[{
        "name": "SubAgentTool", "args": {"plan_id": "planned", "tasks": [{"task_ref": "t", "instruction": "write"}]},
        "id": "plan"}]), AIMessage(content="All stage checks passed.")])
    monkeypatch.setattr(backend_module, "get_chat_model", lambda *args, **kwargs: planner)
    monkeypatch.setattr(backend_module, "negotiate_openai_api_mode", lambda cfg, **kwargs: None)
    def run(sub):
        """Satisfy the declared output through the delegated sub tools."""
        tool(sub, "EditTextFile", path="out/result.md", content="delegated evidence")
        submit_ready(sub, summary="delegated")
    value.multi_agent.runner_factory = run
    try:
        value.one_loop("Delegate the current stage")
        assert planner.i == 0  # One planning turn, then one final result summary.
        assert value.multi_agent.workflow_state == "completed"
        assert finish(value.multi_agent, "planned")["plans"]["planned"]["state"] == "completed"
    finally:
        value._startup_cleanup.close()


def test_background_failure_is_nonzero_once_host_result(tmp_path):
    """Once mode observes background task failure after the delegating main turn returned."""
    from ucagent.runtime.host import RuntimeHost
    value = make_agent(tmp_path, limits={"task_max_attempts": 1})
    release = threading.Event()
    def run(sub):
        """Fail a pending background sub after its admission operation has ended."""
        assert release.wait(5)
        raise RuntimeError("business failure")
    value.multi_agent.runner_factory = run
    host = RuntimeHost(value, mode="once")
    host.start()
    try:
        operation = host.operations.submit("test-plan", lambda ctx: value.multi_agent.submit({
            "plan_id": "failed", "tasks": [{"task_ref": "t", "instruction": "fail"}]}), model=True)
        host.operations.wait(operation["id"], 3)
        assert host.snapshot()["instance"] == "ready"
        release.set()
        result = host.wait(5)
        assert result["instance"] == "closed", result
        assert result["exit_code"] == 1 and result["task_outcome"] == "failed"
    finally:
        release.set()
        host.request_shutdown()
        host.wait(5)
