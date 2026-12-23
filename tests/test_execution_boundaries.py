"""Public boundaries between management, task startup and model work."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock, patch

import pytest

from ucagent.interfaces.cli.arguments import get_args
from ucagent.core.agent.execution import VerifyAgent
from ucagent.core.agent.session import AgentSession, BackendStartup
from ucagent.core.orchestration.policy import select_task, reuse_action, turn_authorization
from ucagent.runtime.agent_view import task_summary
from ucagent.runtime.control.commands import validate_model_startup
from ucagent.util.config import Config


def test_management_parser_rejects_task_flags_before_startup(tmp_path):
    """A mistaken workflow flag must fail before any management or task IO."""
    root = tmp_path / "new"
    with pytest.raises(SystemExit):
        get_args([str(root), "--as-master", "--loop"])
    assert not root.exists()


def test_waiting_agent_has_no_backend_side_effects(tmp_path):
    """A task with no model work can report status, cancel and close with no backend."""
    with patch("ucagent.core.backends.get_backend_class") as lookup:
        from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
        lookup.return_value = UCAgentCmdLineBackend
        with patch.object(UCAgentCmdLineBackend, "init", side_effect=AssertionError("unexpected init")), \
             patch.object(UCAgentCmdLineBackend, "run_startup", side_effect=AssertionError("unexpected setup")):
            agent = VerifyAgent(str(tmp_path), "DUT", "output", no_embed_tools=True, applications=[],
                                cfg_override={"stage": [], "common.agent.backend.key_name": "opencode"})
            try:
                assert agent.backend is None
                agent.set_break(True)
                assert not (tmp_path / ".ucagent/sessions").exists()
            finally:
                agent._startup_cleanup.close()


def test_global_selection_and_authority_do_not_need_a_running_master():
    spec = SimpleNamespace(independent=False, task_id=None, workspace_id=None, task_name=None)
    row = dict(agent_role="single", owner_session_id="s", business_key="b", task_id="t1")
    other = dict(row, task_id="t2")
    tasks = [row, other, dict(row, owner_session_id="foreign")]
    selected, question = select_task(spec, tasks, "single", "s", "b")
    assert selected is None and question["candidates"] == [row, other]
    spec.task_id = "t2"
    assert select_task(spec, tasks, "single", "s", "b") == (other, None)
    assert turn_authorization("continue", None)["error_code"] == "NO_ACTIVE_USER_TURN"
    assert turn_authorization("continue", {"event_id": "e"})["error_code"] == "USER_INSTRUCTION_REQUIRED"
    assert reuse_action(row, False) == "require_user"
    assert reuse_action(dict(row, task_outcome="succeeded", evidence_status="accepted"), False) == "reuse"


def test_concurrent_first_turn_and_shared_backend_startup(tmp_path):
    startup = BackendStartup()
    cfg = Config({"agent": {"backend": {"key_name": "probe"}}})
    def owner():
        return SimpleNamespace(is_break=lambda: False, cfg=cfg, backend=None, backend_startup=startup,
                               workspace=tmp_path)
    first, second = (AgentSession(owner(), directory=tmp_path) for _ in range(2))
    with patch("ucagent.core.agent.session.run_backend_startup") as setup, \
         patch("ucagent.core.agent.session.get_backend", side_effect=lambda *_: Mock()) as factory:
        with ThreadPoolExecutor(max_workers=8) as pool:
            handles = list(pool.map(lambda _: first.acquire(), range(16)))
        assert all(item is handles[0] for item in handles)
        handles[0].init.assert_called_once()
        assert second.acquire() is not handles[0]
        assert factory.call_count == 2
        setup.assert_called_once_with(tmp_path, cfg)
        first.close()
        first.close()
        second.close()
        handles[0].close.assert_called_once()
        second.backend.close.assert_called_once()


@pytest.mark.parametrize("cancel", [True, False])
def test_failed_or_cancelled_initialization_releases_partial_backend(tmp_path, cancel):
    stop = Event()
    owner = SimpleNamespace(is_break=stop.is_set, cfg=None, backend=None)
    session = AgentSession(owner, directory=tmp_path)
    first, second = Mock(), Mock()
    first.init.side_effect = stop.set if cancel else ValueError("initialization failed")
    with patch("ucagent.core.agent.session.get_backend", side_effect=[first, second]) as factory:
        with pytest.raises(InterruptedError if cancel else ValueError):
            session.acquire()
        first.close.assert_called_once()
        assert session.state == "failed" and owner.backend is None and factory.call_count == 1
        stop.clear()
        assert session.acquire() is second
        session.close()
        second.close.assert_called_once()


def test_model_disabled_keeps_non_model_actions_and_refuses_direct_or_automatic_calls(tmp_path):
    cfg = Config({"runtime_options": {"agent_model_enabled": False}})
    assert not validate_model_startup(cfg, ["tool_invoke CurrentTips"], automatic=False)
    for commands in (["nr"], ["chat hello"], ["messages_summary"], []):
        with pytest.raises(ValueError, match="agent_model_enabled"):
            validate_model_startup(cfg, commands, automatic=not commands)
    with patch("ucagent.core.agent.session.get_backend") as factory:
        agent = VerifyAgent(str(tmp_path), "DUT", "out", no_embed_tools=True, applications=[],
                            cfg_override={"stage": [], "runtime_options.agent_model_enabled": False})
        try:
            assert agent.execution_session.state == "disabled"
            with pytest.raises(ValueError, match="agent_model_enabled"):
                agent.custom_chat("hello")
            factory.assert_not_called()
        finally:
            agent._startup_cleanup.close()


@pytest.mark.parametrize(("fields", "state", "done"), [
    ({"process_status": "stopped", "task_outcome": "succeeded", "evidence_status": "pending"}, "verifying", False),
    ({"process_status": "stopped", "task_outcome": "succeeded", "evidence_status": "accepted"}, "accepted", True),
    ({"process_status": "failed", "task_outcome": "failed", "evidence_status": "rejected"}, "verification_failed", True),
    ({"process_status": "stopped", "task_outcome": "cancelled", "preparation_failure": {"phase": "queued"}}, "cancelled", True),
    ({"process_status": "failed", "preparation_failure": {"phase": "input"}}, "preparation_failed", True),
    ({"process_status": "running"}, "running", False),
])
def test_execution_progress_is_bound_to_its_evidence_and_identity(fields, state, done):
    task = task_summary({"task_id": "t", "client_id": "new", **fields, "runtime_snapshot": {
        "client_id": "previous", "stage_index": 42, "execution": "paused"}})
    assert "stage_index" not in task
    assert task["progress"]["state"] == state and task["progress"]["terminal"] is done
