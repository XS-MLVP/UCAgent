"""Continuation semantics across live recovery, process startup and operator decisions."""
import copy
from types import SimpleNamespace

import pytest

from test_global_agent import runtime, start
from ucagent.runtime.global_session.sessions import GlobalSession


def paused(runtime, *, stopped=False):
    """Publish the same saved interruption with or without a live Super process."""
    task_id = start(runtime)["task_id"]
    row = runtime.client.rows[task_id]
    row.update(process_status="stopped" if stopped else "running", execution="waiting_human",
               cmd_api={} if stopped else {"status": "running"},
               recovery={"issue": {"id": "original-pause", "kind": "environment", "stage_index": 4}})
    return task_id, row


def test_live_continue_recovers_once_without_relaunch(runtime):
    """User repairs and replies go to the displayed pause, with no process replacement."""
    task_id, row = paused(runtime)
    result = runtime.continue_workflow(task_id, "The environment is repaired", request_id="user-continue", control_id="resume-1")
    assert result["continuation"]["status"] == "succeeded" and result["execution"] == "running"
    assert result["client_id"] == "client-1"
    assert runtime.client.calls[-1][1:] == ("recover", {
        "issue_id": "original-pause", "action": "reply", "message": "The environment is repaired"})
    runtime.continue_workflow(task_id, "The environment is repaired", request_id="user-continue", control_id="resume-1")
    runtime.tick()
    assert len([c for c in runtime.client.calls if c[1] == "recover"]) == 1
    assert not any(c[1] == "/api/relaunch" for c in runtime.client.calls)


def test_exited_resume_follows_relaunch_through_restored_pause(runtime):
    """One user request covers process startup and the original saved interruption."""
    task_id, row = paused(runtime, stopped=True)
    result = runtime.resume_workflow(task_id, "Fixed the missing file", request_id="user-continue", control_id="resume-1")
    assert result["action"] == "starting" and result["continuation"]["status"] == "pending"
    launch = runtime.client.calls[-1][2]
    assert not {"execution_config", "profile", "config"} & launch.keys()
    assert launch["owner_session_id"] == str(runtime.root)
    assert result["workspace_dir"] == row["workspace_dir"]
    runtime.continue_workflow(task_id, request_id="duplicate-click")
    runtime.tick()
    assert len([c for c in runtime.client.calls if c[1] == "/api/relaunch"]) == 1
    assert not any(c[1] == "recover" for c in runtime.client.calls)
    row.update(process_status="running", cmd_api={"status": "running"}, instance="starting")
    runtime.tick()
    assert not any(c[1] == "recover" for c in runtime.client.calls)
    row["instance"] = "ready"
    notices = []
    runtime.host = SimpleNamespace(log_settings={}, exit_on_completion=False)
    runtime.inbox = SimpleNamespace(tick=lambda: None, submit=lambda text, **kwargs: notices.append(text))
    runtime.tick()
    assert row["execution"] == "running" and row["client_id"] == "client-2"
    assert runtime.client.calls[-1][1:] == ("recover", {
        "issue_id": "original-pause", "action": "reply", "message": "Fixed the missing file"})
    assert len(notices) == 1 and '"status": "succeeded"' in notices[0]
    row.update(execution="waiting_human", recovery={"issue": {"id": "new-problem", "kind": "input"}})
    runtime.tick()
    runtime.resume_workflow(task_id, "Fixed the missing file", request_id="user-continue", control_id="resume-1")
    assert len([c for c in runtime.client.calls if c[1] == "recover"]) == 1
    assert len(notices) == 2 and "new-problem" in notices[-1]


def test_running_continue_keeps_process_and_delivers_new_guidance(runtime):
    """Continue sends guidance to the active task without stopping it."""
    task_id, row = paused(runtime)
    row.update(execution="running", recovery={})
    result = runtime.continue_workflow(task_id, "Also check reset", request_id="restart")
    assert result["action"] == "already_running" and result["client_id"] == "client-1"
    assert runtime.client.calls[-1][1] == "guide"
    assert not any(c[1].endswith(("relaunch", "/stop")) for c in runtime.client.calls)


@pytest.mark.parametrize("execution", ["idle", "paused", "failed"])
def test_live_task_without_issue_uses_existing_loop(runtime, execution):
    """A stopped model loop needs execution admission, not a new process."""
    task_id, row = paused(runtime)
    row.update(execution=execution, recovery={})
    result = runtime.continue_workflow(task_id, "Continue verification")
    assert result["continuation"]["status"] == "succeeded" and row["execution"] == "running"
    assert runtime.client.calls[-1][1] == "resume"


@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled"])
def test_async_recovery_observes_original_operation(runtime, monkeypatch, state):
    """An accepted command is queried to completion, never resubmitted as a second recovery."""
    task_id, row = paused(runtime)
    calls = []
    operation = {"state": "running", "error": "Review required", "result": {"accepted": True}}
    def recover(task_id, request, *, expected_client_id):
        """Leave command execution pending after transport acceptance."""
        calls.append(copy.deepcopy(request))
        return {"status": "accepted", "operation_id": "op-1"}
    monkeypatch.setattr(runtime.client, "recover", recover)
    monkeypatch.setattr(runtime.client, "operation", lambda task, op: dict(operation), raising=False)
    assert runtime.continue_workflow(task_id)["continuation"]["status"] == "pending"
    runtime.tick()
    assert runtime.agent_status(task_id)["continuation"]["status"] == "pending"
    operation["state"] = state
    if state == "succeeded":
        row.update(execution="running", recovery={})
    runtime.tick()
    assert runtime.agent_status(task_id)["continuation"]["status"] == ("succeeded" if state == "succeeded" else "blocked")
    runtime.tick()
    assert len(calls) == 1


def test_cancel_withdraws_pending_continuation(runtime):
    """Cancellation cannot be undone by the next reconciliation tick."""
    task_id, row = paused(runtime, stopped=True)
    runtime.resume_workflow(task_id)
    runtime.cancel_workflow(task_id)
    row["process_status"] = "stopped"
    runtime.tick()
    assert runtime.agent_status(task_id)["continuation"]["status"] == "cancelled"
    assert len([c for c in runtime.client.calls if c[1] == "/api/relaunch"]) == 1
    assert not any(c[1] == "recover" for c in runtime.client.calls)


def test_reopening_global_requires_fresh_instruction_for_pending_continuation(runtime):
    """Saved pending work cannot silently recover a pause after Global has restarted."""
    task_id, row = paused(runtime, stopped=True)
    runtime.resume_workflow(task_id, request_id="before-restart")
    restored = GlobalSession(runtime.workspace, settings=runtime.settings, catalog=runtime.catalog, client=runtime.client)
    row.update(process_status="running", cmd_api={"status": "running"})
    restored.tick()
    assert not any(c[1] == "recover" for c in runtime.client.calls)
    assert restored.agent_status(task_id)["continuation"]["status"] == "blocked"
    assert restored.continue_workflow(task_id, request_id="after-restart")["continuation"]["status"] == "succeeded"
    restored.close()


def test_preparation_retry_is_selected_from_master_state(runtime):
    """Resume selects preparation retry from the task state reported by Master."""
    task_id, row = paused(runtime, stopped=True)
    row.update(workflow_preparation={"status": "failed"}, recovery={})
    result = runtime.resume_workflow(task_id)
    assert result["continuation"]["status"] == "pending"
    assert runtime.client.calls[-1][2]["retry_preparation"] is True
    row.update(process_status="failed", preparation_failure={"phase": "compile"})
    runtime.tick()
    assert runtime.agent_status(task_id)["continuation"]["status"] == "blocked"
    runtime.tick()
    assert len([c for c in runtime.client.calls if c[1] == "/api/relaunch"]) == 1


@pytest.mark.parametrize("kind,expected", [("input", "Reply"), ("review", "human review"), ("budget", "budget")])
def test_continue_preserves_actual_super_recovery_gates(runtime, tmp_path, monkeypatch, kind, expected):
    """Use the real recovery owner so Global cannot invent input, approval or budget authority."""
    from test_multi_agent import make_agent, stage
    (tmp_path / "super").mkdir()
    agent = make_agent(tmp_path / "super", stages=[stage("review", need_human_check=(kind == "review"))])
    task_id, row = paused(runtime)
    service = agent.multi_agent
    try:
        service.set_issue(kind, "Operator decision needed", "Resolve the pending decision",
                          budget={"dimension": "sub_tool_calls", "used": 1, "limit": 1} if kind == "budget" else None)
        row["recovery"] = service.recovery_status()
        monkeypatch.setattr(runtime.client, "recover", lambda task, request, *, expected_client_id: service.recover(request, start=False))
        result = runtime.continue_workflow(task_id)
        assert result["accepted"] is False and result["continuation"]["status"] == "blocked"
        assert expected in result["next_action"]
        assert service.issue and service.issue["kind"] == kind
        assert not service.recovery_history
    finally:
        agent._startup_cleanup.close()


def test_cli_startup_default_text_is_not_an_answer_to_restored_question(runtime, monkeypatch):
    """A generic startup instruction must not supply an invented answer to a saved question."""
    task_id, row = paused(runtime)
    messages = []
    def reject_empty_reply(task_id, request, *, expected_client_id):
        """Expose the exact startup recovery message without starting a model."""
        messages.append(request["message"])
        raise ValueError("Reply to the pending question before continuing")
    monkeypatch.setattr(runtime.client, "recover", reject_empty_reply)
    result = runtime.start_initial_task(workflow="p:produce", dut_name="dut")
    assert result["accepted"] is False and messages == [""]


def test_pending_request_does_not_silently_discard_a_different_message(runtime):
    """Repeated continuation is idempotent, but supplemental guidance must be acknowledged."""
    task_id, _ = paused(runtime, stopped=True)
    runtime.resume_workflow(task_id, "First reply", request_id="first")
    result = runtime.continue_workflow(task_id, "New guidance", request_id="second")
    assert result["accepted"] is False and "MessageWorkflowTask" in result["next_action"]
    assert len([c for c in runtime.client.calls if c[1] == "/api/relaunch"]) == 1


def test_async_loop_is_continued_when_running_not_when_only_queued(runtime, monkeypatch):
    """Long workflow loops need startup confirmation, without waiting for full completion."""
    task_id, row = paused(runtime)
    row.update(execution="paused", recovery={})
    operation = {"state": "queued"}
    monkeypatch.setattr(runtime.client, "resume", lambda task, message, *, expected_client_id: {"status": "accepted", "operation_id": "loop-1"})
    monkeypatch.setattr(runtime.client, "operation", lambda task, op: operation, raising=False)
    assert runtime.continue_workflow(task_id)["continuation"]["status"] == "pending"
    runtime.tick()
    assert runtime.agent_status(task_id)["continuation"]["status"] == "pending"
    operation["state"] = "running"
    row["execution"] = "running"
    runtime.tick()
    assert runtime.agent_status(task_id)["continuation"]["status"] == "succeeded"


def test_master_client_preserves_resume_message_and_operation_identity(monkeypatch):
    """Resume and later operation queries use existing CMD contracts with exact argument quoting."""
    import shlex
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    client = MasterTaskClient("http://unused")
    calls = []
    def cmd(task_id, path, **kwargs):
        """Return asynchronous acceptance followed by the saved operation result."""
        calls.append((task_id, path, kwargs))
        if path == "cmd":
            return {"status": "accepted", "operation_id": "op-1"}
        return {"data": {"state": "running"}}
    monkeypatch.setattr(client, "cmd", cmd)
    message = "Keep 'quoted' text\nand verify reset"
    assert client.resume("task-1", message, expected_client_id="execution")["operation_id"] == "op-1"
    assert calls[0][2]["params"] == {"expected_client_id": "execution"}
    assert shlex.split(calls[0][2]["body"]["cmd"]) == ["loop", message]
    assert client.operation("task-1", "op-1") == {"state": "running"}
    assert calls[-1][1] == "operations/op-1"
    assert client.command("task-1", "workflow_recovery")["operation_id"] == "op-1"
    assert [row[1] for row in calls] == ["cmd", "operations/op-1", "cmd"]


def test_closing_global_interrupts_pending_continue(runtime):
    """Closing Global interrupts the pending control and prevents further commands."""
    task_id, row = paused(runtime)
    row["process_status"] = "stopping"
    assert runtime.continue_workflow(task_id)["continuation"]["status"] == "pending"
    runtime.close()
    row["process_status"] = "stopped"
    runtime.tick()
    assert not any(c[1] == "/api/relaunch" for c in runtime.client.calls)
    with pytest.raises(RuntimeError, match="closing"):
        runtime.continue_workflow(task_id)


def test_explicit_resume_never_stops_a_live_super_or_continues_an_exited_one(runtime):
    task_id, row = paused(runtime)
    result = runtime.resume_workflow(task_id, max_subs=3)
    assert not result["accepted"] and result["error_code"] == "RESUME_FAILED"
    row.update(process_status="stopped", cmd_api={})
    with pytest.raises(ValueError, match="ResumeWorkflowTask"):
        runtime.continue_workflow(task_id)
    assert not any(c[1] in {"/api/relaunch", "recover", "/stop"} for c in runtime.client.calls)
    row.update(task_outcome="succeeded", evidence_status="accepted", recovery={})
    result = runtime.resume_workflow(task_id, force_stage_index=0, max_subs=3, loop=False)
    assert result["action"] == "starting"
    launch = runtime.client.calls[-1][2]
    assert launch["force_stage_index"] == 0 and launch["max_subs"] == 3 and launch["loop"] is False
    assert not {"profile", "execution_config", "config"} & launch.keys()


def test_resume_without_loop_waits_for_operator_and_does_not_recover(runtime):
    task_id, row = paused(runtime, stopped=True)
    assert runtime.resume_workflow(task_id, loop=False, control_id="once")["action"] == "starting"
    row.update(process_status="running", cmd_api={"status": "running"}, instance="ready")
    runtime.tick()
    assert runtime.agent_status(task_id)["continuation"]["action"] == "started"
    assert not any(c[1] in {"recover", "resume"} for c in runtime.client.calls)
    assert runtime.resume_workflow(task_id, loop=True, control_id="once")["error_code"] == "CONTROL_CONFLICT"


def test_invalid_resume_receipt_keeps_the_admitted_execution(runtime, monkeypatch):
    task_id, row = paused(runtime, stopped=True)
    relaunch = runtime.client.relaunch

    def missing_loop(payload):
        task = dict(relaunch(payload))
        task.pop("resume_loop")
        return task

    monkeypatch.setattr(runtime.client, "relaunch", missing_loop)
    result = runtime.resume_workflow(task_id, control_id="once")
    assert result["client_id"] == row["client_id"] == "client-2"
    assert result["error_code"] == "CONTINUATION_BLOCKED"
    assert "loop" in result["next_action"]
    row.update(process_status="running", cmd_api={"status": "running"}, instance="ready")
    runtime.tick()
    assert runtime.resume_workflow(task_id, control_id="once")["duplicate"]
    assert len([c for c in runtime.client.calls if c[1] == "/api/relaunch"]) == 1
    assert not any(c[1] in {"recover", "resume"} for c in runtime.client.calls)


def test_attached_resume_validates_options_before_submitting(runtime):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from ucagent.interfaces.server.api_cmd.session_routes import register_session_routes

    task_id, row = paused(runtime, stopped=True)
    app = FastAPI()
    register_session_routes(app, SimpleNamespace(host_control=SimpleNamespace(agent_sessions=runtime)))
    body = {"action": "resume", "task_id": task_id, "client_id": row["client_id"], "session_id": "page"}
    with TestClient(app) as client:
        for extra in ({"unknown": 1}, {"options": None}, {"options": {"loop": 1}},
                      {"options": {"unknown": None}}, {"options": {"force_stage_index": None}},
                      {"options": {"config": "a.yaml", "reload_config": True}}):
            result = client.post("/api/session/action", json={**body, **extra})
            assert result.status_code == 400 and "重启失败" in result.text
            assert row["client_id"] == "client-1"
        changes = {"max_subs": 3, "loop": False, "instruction": "Check output"}
        response = client.post("/api/session/action", json={**body, "options": changes})
        assert response.status_code == 200 and response.json()["client_id"] == "client-2"
        launches = [call[2] for call in runtime.client.calls if call[1] == "/api/relaunch"]
        assert len(launches) == 1 and changes.items() <= launches[0].items()
