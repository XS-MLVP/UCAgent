"""Accepted Sub notes retain identity, file boundaries and provenance across recovery."""

import hashlib
import json
import copy

import pytest
from pydantic import ValidationError

from test_multi_agent import make_agent, stage, tool, finish, submit_ready
from ucagent.core.multi_agent.super_agent.contracts import TaskHandoff, TaskSpec
from ucagent.core.multi_agent.super_agent.worker import SubmitArgs
from ucagent.core.tools.uctool import to_mcp_tool


def produce(service, plan_id="source"):
    """Accept one real stage and return its framework-assigned worker identity."""
    def run(worker):
        """Write the artifact and submit notes through the public worker gate."""
        tool(worker, "EditTextFile", path="out/source.txt", content="answer=7")
        assert submit_ready(worker, summary="Measured seven", handoff={
            "key_points": ["The result is seven"], "evidence_refs": ["out/source.txt"],
            "open_items": ["Use the accepted input"], "next_step": "Read the source file"})["submitted"]
        assert service.accepted_task_handoffs() == []
    service.runner_factory = run
    service.submit({"plan_id": plan_id, "scope": "stage", "tasks": [{
        "id": "producer", "instruction": "Produce evidence", "outputs": ["out/source.txt"]}]})
    result = finish(service, plan_id)
    assert result["plans"][plan_id]["state"] == "completed", result
    return result["plans"][plan_id]["task_refs"]["producer"]


def stages():
    """Use independent production gates for source and consumer artifacts."""
    return [stage("source", output_files=["out/source.txt"]),
            stage("consumer", output_files=["out/consumer.txt"])]


@pytest.mark.parametrize("mutation", ["unchanged", "changed", "missing", "large"])
def test_accepted_notes_follow_real_identity_and_current_artifacts(tmp_path, mutation):
    """Live artifact drift remains visible without altering the accepted report."""
    agent = make_agent(tmp_path, stages=stages())
    service = agent.multi_agent
    try:
        source_id = produce(service)
        assert source_id.startswith("stage-001-source-sub-")
        path = tmp_path / "out/source.txt"
        if mutation == "changed":
            path.write_text("answer=8")
        elif mutation == "missing":
            path.unlink()
        elif mutation == "large":
            path.write_bytes(b"x" * (128 * 1024 + 1))
        selected, = service.accepted_task_handoffs([source_id, source_id])
        artifact, = selected["artifacts"]
        assert selected["source_stage_index"] == 0 and selected["source_stage_name"] == "source"
        assert selected["key_points"] == ["The result is seven"]
        assert artifact["snapshot_sha256"] == hashlib.sha256(b"answer=7").hexdigest()
        assert artifact["current_status"] == {"unchanged": "compared", "changed": "compared",
                                              "missing": "missing", "large": "too_large_to_hash"}[mutation]
        assert artifact["current_matches_snapshot"] is {"unchanged": True, "changed": False,
                                                         "missing": False, "large": None}[mutation]
        selected["key_points"].append("External mutation")
        assert service.accepted_task_handoffs()[0]["key_points"] == ["The result is seven"]
        assert service.status()["tasks"][0]["handoff_accepted"]
    finally:
        agent._startup_cleanup.close()


def test_selected_notes_do_not_grant_split_task_write_access(tmp_path):
    """A handoff reference carries notes without widening task output ownership."""
    agent = make_agent(tmp_path, stages=stages())
    service = agent.multi_agent
    try:
        source_id = produce(service)
        for source in ("source/producer", "unknown"):
            with pytest.raises(ValueError, match="Task handoff source is not accepted"):
                service.submit({"plan_id": "bad", "tasks": [{"instruction": "Consume",
                                                            "handoff_from": [source]}]})
        assert "bad" not in service.plans
        def run(worker):
            """Read the selected notes and reject a write outside declared task outputs."""
            tips = tool(worker, "CurrentTips")
            assert tips["accepted_task_handoffs"][0]["source_task_id"] == source_id
            assert "out/source.txt" not in worker.record.spec.inputs
            with pytest.raises(PermissionError):
                tool(worker, "EditTextFile", path="out/source.txt", content="unauthorized replacement")
            tool(worker, "EditTextFile", path="out/consumer.txt", content="Reported seven; file not authorized")
            submit_ready(worker, summary="Used selected notes")
        service.runner_factory = run
        service.submit({"plan_id": "consumer", "scope": "task", "tasks": [{
            "instruction": "Consume notes", "outputs": ["out/consumer.txt"], "handoff_from": [source_id]}]})
        result = finish(service, "consumer")
        assert result["plans"]["consumer"]["state"] == "completed", result
    finally:
        agent._startup_cleanup.close()


def test_failed_scope_does_not_publish_sub_report(tmp_path):
    """A locally submitted split task cannot publish notes before its stage passes."""
    agent = make_agent(tmp_path, stages=[stage("source", output_files=["out/required.txt"])],
                       limits={"task_max_attempts": 1})
    service = agent.multi_agent
    def run(worker):
        """Satisfy the task artifact contract while deliberately failing the parent gate."""
        tool(worker, "EditTextFile", path="out/other.txt", content="insufficient evidence")
        submit_ready(worker, summary="Claimed work", handoff={"key_points": ["Unaccepted claim"]})
    service.runner_factory = run
    try:
        service.submit({"plan_id": "failed", "scope": "task", "tasks": [{
            "instruction": "Produce", "outputs": ["out/other.txt"]}]})
        result = finish(service, "failed")
        assert result["plans"]["failed"]["state"] != "completed"
        assert result["tasks"][0]["state"] == "verified"
        assert not result["tasks"][0]["handoff_accepted"]
        assert service.accepted_task_handoffs() == []
        saved = json.loads((tmp_path / ".ucagent/multi_checkpoint.json").read_text())
        assert saved["accepted_task_handoffs"] == []
    finally:
        agent._startup_cleanup.close()


def test_accepted_notes_survive_consumer_pause_and_restart(tmp_path):
    """Restarted consumers retain selected evidence while pending notes remain unpublished."""
    agent = make_agent(tmp_path, stages=stages())
    service = agent.multi_agent
    source_id = produce(service)
    def pause(worker):
        """Report a genuine external decision after reading the accepted source."""
        assert worker.get_current_tips()["accepted_task_handoffs"][0]["source_task_id"] == source_id
        tool(worker, "SubmitTaskResult", status="needs_attention", summary="Need format",
             issue={"kind": "input", "summary": "Choose format", "next_action": "Specify format"},
             handoff={"key_points": ["Pending work must not be accepted"]})
    service.runner_factory = pause
    try:
        service.submit({"plan_id": "paused", "scope": "stage", "tasks": [{
            "id": "consumer", "instruction": "Consume evidence", "inputs": ["out/source.txt"],
            "outputs": ["out/consumer.txt"], "handoff_from": [source_id]}]})
        finish(service, "paused")
        service._handle_plan_interruption("paused")
        assert service.issue["kind"] == "input"
        assert len(service.accepted_task_handoffs()) == 1
    finally:
        agent._startup_cleanup.close()
    restored = make_agent(tmp_path, stages=stages(), no_history=False)
    service = restored.multi_agent
    try:
        assert not service.records
        selected, = service.accepted_task_handoffs([source_id])
        assert selected["artifacts"][0]["current_matches_snapshot"] is True
        service.recover({"issue_id": service.issue["id"], "action": "reply", "message": "Text"}, start=False)
        def consume(worker):
            """Use the persisted selection through a newly admitted real Sub."""
            assert worker.get_current_tips()["accepted_task_handoffs"][0]["source_task_id"] == source_id
            tool(worker, "EditTextFile", path="out/consumer.txt", content="Used seven")
            submit_ready(worker, summary="Consumer complete")
        service.runner_factory = consume
        service.submit({"plan_id": "resumed", "tasks": [{"instruction": "Consume evidence",
            "inputs": ["out/source.txt"], "outputs": ["out/consumer.txt"], "handoff_from": [source_id]}]})
        result = finish(service, "resumed")
        assert result["plans"]["resumed"]["state"] == "completed", result
        # The old paused record remains in the checkpoint, but must not pin its source
        # after a replacement plan has accepted the consumer stage.
        entry = copy.deepcopy(service._accepted_handoffs[source_id])
        assert any(source_id in saved["spec"].get("handoff_from", [])
                   for saved in service._restored_workers.values())
        for index in range(128):
            key = f"later-source-{index}"
            service._accepted_handoffs[key] = {**entry, "source_task_id": key}
        service._prune_task_handoffs()
        assert source_id not in service._accepted_handoffs
    finally:
        restored._startup_cleanup.close()


def test_invalidated_stage_revokes_accepted_handoff(tmp_path):
    """Historical acceptance cannot survive explicit invalidation of its source stage."""
    agent = make_agent(tmp_path, stages=stages())
    try:
        source_id = produce(agent.multi_agent)
        with agent.multi_agent.driver.ownership():
            agent.stage_manager.invalidate_from(0)
        assert agent.multi_agent.accepted_task_handoffs() == []
        with pytest.raises(ValueError, match="Task handoff source is not accepted"):
            agent.multi_agent.accepted_task_handoffs([source_id])
    finally:
        agent._startup_cleanup.close()


def test_handoff_limits_and_mcp_schema(tmp_path):
    """Bound notes and selections before they enter either local or MCP execution."""
    with pytest.raises(ValidationError):
        TaskHandoff(key_points=["x"] * 7)
    with pytest.raises(ValidationError):
        TaskHandoff(evidence_refs=["x" * 601])
    with pytest.raises(ValidationError):
        TaskSpec(instruction="work", handoff_from=["source"] * 9)
    with pytest.raises(ValidationError):
        SubmitArgs(summary="work", handoff={"claims_passed": True})
    agent = make_agent(tmp_path)
    def run(worker):
        """Check actual published tools, then complete the stage with optional notes omitted."""
        schema = to_mcp_tool(next(t for t in worker.test_tools if t.name == "SubmitTaskResult")).parameters
        assert "handoff" in schema["properties"]
        tool(worker, "EditTextFile", path="out/result.md", content="evidence")
        submit_ready(worker, summary="done")
    try:
        schema = to_mcp_tool(agent.get_tool_by_name("SubAgentTool")).parameters
        assert "handoff_from" in json.dumps(schema)
        agent.multi_agent.runner_factory = run
        agent.multi_agent.submit({"plan_id": "schema", "tasks": [{"instruction": "work"}]})
        result = finish(agent.multi_agent, "schema")
        assert result["plans"]["schema"]["state"] == "completed", result
        assert agent.multi_agent.accepted_task_handoffs() == []
    finally:
        agent._startup_cleanup.close()


def test_super_selects_only_requested_notes_for_real_worker_model(tmp_path, monkeypatch):
    """Production planning and worker model messages carry exactly the selected report."""
    from langchain_core.messages import AIMessage, HumanMessage
    from multi_agent_fakes import install_planner
    from test_multi_agent_worker_context import ContextModel, call
    import ucagent.core.backends.langchain.agent as backend_module

    agent = make_agent(tmp_path, stages=[
        stage("source", output_files=["out/source.txt", "out/other.txt"]),
        stage("consumer", output_files=["out/consumer.txt"])])
    selected_ids = []
    def decide(context, turn):
        """Resolve runtime identities rather than reconstructing an ID from plan names."""
        if context["workflow_complete"]:
            return AIMessage(content="Both stages accepted")
        if context["stage_name"] == "source":
            return call("SubAgentTool", plan_id="source", planning_token=context["planning_token"], scope="task",
                        tasks=[{"id": name, "instruction": "Produce evidence", "outputs": [f"out/{name}.txt"]}
                               for name in ("source", "other")])
        notes = context["accepted_task_handoffs"]
        assert len(notes) == 2
        source = next(note for note in notes if note["evidence_refs"] == ["out/source.txt"])
        selected_ids.append(source["source_task_id"])
        return call("SubAgentTool", plan_id="consumer", planning_token=context["planning_token"],
                    tasks=[{"instruction": "Use selected evidence", "inputs": ["out/source.txt"],
                            "handoff_from": [source["source_task_id"]]}])
    planner = install_planner(agent, monkeypatch, decide)
    def consume(model, messages):
        """Read the initial serialized context, then finish using actual bound tools."""
        turn = len(model.seen) - 1
        actions = ["EditTextFile", "Check", "SetCurrentStageJournal", "SubmitTaskResult"]
        arguments = [{}, {}, {"journal": "Used selected source"}, {"summary": "Consumer done"}]
        if turn == 0:
            prompt = next(message.content for message in messages if isinstance(message, HumanMessage))
            instruction, payload = prompt.split("\n", 1)
            assert instruction == "Use selected evidence"
            selected, = json.loads(payload)["accepted_task_handoffs"]
            assert selected["source_task_id"] == selected_ids[0]
            assert selected["artifacts"][0]["current_matches_snapshot"] is True
            arguments[0] = {"path": "out/consumer.txt", "content": selected["key_points"][0]}
        return call(actions[turn], **arguments[turn])
    def factory(cfg, handlers, **kwargs):
        """Keep Super and Sub model instances separate without external API calls."""
        return planner if not agent.backend.agent else ContextModel(choose=consume, callbacks=handlers)
    monkeypatch.setattr(backend_module, "get_chat_model", factory)
    def run(worker):
        """Supply two distinguishable reports before launching the real consumer graph."""
        if worker.record.plan_id == "consumer":
            worker.run_backend()
            return
        path, = worker.record.spec.outputs
        tool(worker, "EditTextFile", path=path, content="fixture evidence")
        submit_ready(worker, summary="Source done", handoff={
            "key_points": ["seven" if path == "out/source.txt" else "two"], "evidence_refs": [path]})
    agent.multi_agent.runner_factory = run
    try:
        agent.one_loop()
        assert agent.multi_agent.workflow_state == "completed", agent.multi_agent.status()
        assert (tmp_path / "out/consumer.txt").read_text() == "seven"
    finally:
        agent._startup_cleanup.close()


def test_recent_note_limit_keeps_restored_worker_references(tmp_path):
    """Display bounds do not evict a source still needed by an interrupted consumer."""
    agent = make_agent(tmp_path, stages=stages())
    service = agent.multi_agent
    try:
        source_id = produce(service)
        entry = copy.deepcopy(service._accepted_handoffs[source_id])
        service._restored_workers["pending"] = {"spec": {"handoff_from": [source_id]}, "root": 1, "steps": []}
        for index in range(130):
            key = f"retained-{index}"
            service._accepted_handoffs[key] = {**entry, "source_task_id": key}
        service._prune_task_handoffs()
        assert len(service._accepted_handoffs) == 129
        assert len(service.accepted_task_handoffs()) == 8
        assert service.accepted_task_handoffs([source_id])[0]["source_task_id"] == source_id
        service._restored_workers.pop("pending")
        service._prune_task_handoffs()
        with pytest.raises(ValueError, match="Task handoff source is not accepted"):
            service.accepted_task_handoffs([source_id])
    finally:
        service._restored_workers.pop("pending", None)
        agent._startup_cleanup.close()
