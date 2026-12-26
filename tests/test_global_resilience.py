"""Recover Global reconciliation without losing progress or repeating commands."""
import copy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_global_agent import runtime, start
from test_global_continuation import paused
from test_global_tui import global_session
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.interfaces.terminal.remote import GlobalConnection
from ucagent.interfaces.terminal.tui.global_app import GlobalApp
from ucagent.runtime.task_contracts import TaskUnavailable


def test_reconnect_from_last_cursor_after_repeated_timeouts(runtime, monkeypatch):
    key = start(runtime)["task_id"]
    runtime.tick()
    cursor = runtime.progress["change_cursor"]
    host = runtime.host = Mock()
    runtime.client.rows[key].update(process_status="stopped", evidence_status="accepted", task_outcome="succeeded")
    waits, observed = [], []

    def wait(seconds):
        waits.append(seconds)
        observed.append(runtime.connection_state)
        return len(waits) > 6

    changes = runtime.client.changes
    def unavailable(after):
        assert after == cursor
        if len(waits) < 6:
            raise TaskUnavailable("test timeout")
        # An unchanged page still needs active reconciliation after recovery.
        return {**changes(after), "changes": []}

    monkeypatch.setattr(runtime.stop, "wait", wait)
    monkeypatch.setattr(runtime.client, "changes", unavailable)
    runtime._loop()
    assert observed == ["connected", "degraded", "degraded", "disconnected", "disconnected",
                        "disconnected", "connected"]
    assert all(0 < seconds <= 30 for seconds in waits)
    assert waits[1:6] == sorted(waits[1:6]) and waits[-1] == 1
    assert runtime.references[key]["settled"] and runtime.progress["change_cursor"] == cursor + 1
    assert runtime.last_synced and not runtime.retry_at
    host.request_shutdown.assert_not_called()


def test_large_idle_session_uses_only_incremental_and_notice_pages(runtime, monkeypatch):
    key = start(runtime)["task_id"]
    for number in range(2, 206):
        identity = f"other-{number}"
        runtime.client.rows[identity] = {**runtime.client.rows[key], "task_id": identity}
        runtime.references[identity] = copy.deepcopy(runtime.references[key])
    runtime.save()
    runtime.inbox = SimpleNamespace(tick=lambda: None)
    runtime.host = SimpleNamespace(exit_on_completion=False)
    client = runtime.client
    monkeypatch.setattr(client, "changes", Mock(side_effect=lambda after: {
        "changes": [], "cursor": after + 1, "has_more": False}))
    monkeypatch.setattr(client, "notices", Mock(wraps=client.notices))
    monkeypatch.setattr(client, "task", Mock(side_effect=AssertionError("per-task HTTP call")))
    batch = Mock(wraps=client.status_batch)
    monkeypatch.setattr(client, "status_batch", batch)
    for _ in range(6):
        runtime.tick()
    assert [len(call.args[0]) for call in batch.call_args_list] == [100, 100, 5]
    assert client.changes.call_count == client.notices.call_count == 6
    runtime._calibrate_at = 0
    runtime.tick()
    assert batch.call_count == 4
    saved = dict(runtime.progress)
    batch.side_effect = TaskUnavailable("batch timeout")
    with pytest.raises(TaskUnavailable):
        runtime.tick()
    assert dict(runtime.progress) == saved
    assert not any(row.get("deleted") for row in runtime.references.values())


def test_ambiguous_control_timeout_is_never_replayed(runtime, monkeypatch):
    key, _ = paused(runtime)
    recover = Mock(side_effect=TaskUnavailable("response lost"))
    monkeypatch.setattr(runtime.client, "recover", recover)
    result = runtime.continue_workflow(key, "resume once")
    assert result["continuation"]["status"] == "blocked"
    for _ in range(3):
        runtime.tick()
    recover.assert_called_once()


def test_child_operation_outage_keeps_original_operation(runtime, monkeypatch):
    key, row = paused(runtime)
    recover = Mock(return_value={"operation_id": "op-1"})
    monkeypatch.setattr(runtime.client, "recover", recover)
    operation = Mock(side_effect=[TaskUnavailable("child offline"), {"state": "succeeded"}])
    monkeypatch.setattr(runtime.client, "operation", operation)
    runtime.continue_workflow(key)
    runtime.tick()
    assert runtime.agent_status(key)["continuation"]["status"] == "pending"
    row.update(execution="running", recovery={})
    runtime.tick()
    assert runtime.agent_status(key)["continuation"]["status"] == "succeeded"
    assert operation.call_count == 2
    recover.assert_called_once()


def test_missing_batch_response_is_not_a_deletion(monkeypatch):
    client = MasterTaskClient("http://unused")
    monkeypatch.setattr(client, "request", Mock(return_value={"tasks": [], "missing": []}))
    with pytest.raises(ValueError, match="incomplete"):
        client.status_batch(["task-1"])


@pytest.mark.asyncio
async def test_global_tui_retains_tree_while_disconnected(global_session, monkeypatch):
    frontend, runtime, _ = global_session
    key = start(runtime)["task_id"]
    app = GlobalApp(frontend)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause(.3)
        app.global_timer.stop()
        await app.refresh_global()
        assert key in app.agent_rows
        with monkeypatch.context() as mp:
            mp.setattr(app.views, "changes", Mock(side_effect=TaskUnavailable("offline")))
            await app.refresh_global()
            assert key in app.agent_rows and "offline" in str(app.attention_panel.content)
            runtime.connection_state = "disconnected"
            await app._poll_global()
            assert "disconnected" in str(app.attention_panel.content)
            assert app.views.changes.call_count == 1
        runtime.connection_state = "connected"
        await app._poll_global()
        assert key in app.agent_rows and "disconnected" not in str(app.attention_panel.content)
        assert frontend.host.snapshot()["instance"] == "ready"


def test_attached_console_preserves_conversation_on_timeout(tmp_path):
    client = SimpleNamespace(workspace=tmp_path, session_id="global", state={"instance": "ready"},
                             snapshot=Mock(side_effect=[TaskUnavailable("offline"), {"instance": "ready"}]),
                             views=SimpleNamespace(conversation=Mock(return_value={
                                 "cursor": 12, "generation": "a", "data": [{"text": "new"}]})))
    console = GlobalConnection(client)
    assert "Retrying" in console.drain_output()
    assert console.snapshot()["instance"] == "ready"
    console.next_poll = 0
    assert console.drain_output() == "new" and console.cursor == 12
    client.views.conversation.assert_called_once_with(0, None)


def test_console_agents_recovers_after_read_error(global_session, monkeypatch):
    from ucagent.interfaces.terminal.console import Console
    from ucagent.runtime.control.controller import ControlError

    frontend, runtime, _ = global_session
    console = Console(frontend.host, session=frontend)
    with monkeypatch.context() as mp:
        mp.setattr(runtime.views, "tasks", Mock(side_effect=TaskUnavailable("offline")))
        with pytest.raises(ControlError, match="offline"):
            console.execute_line("/agents")
    assert console.execute_line("/agents")
    assert frontend.host.snapshot()["instance"] == "ready"


def test_protocol_error_is_not_retried_as_a_transport_timeout(runtime, monkeypatch):
    runtime.host = Mock()
    monkeypatch.setattr(runtime.stop, "wait", Mock(side_effect=[False, True]))
    monkeypatch.setattr(runtime.client, "changes", Mock(side_effect=ValueError("identity mismatch")))
    runtime._loop()
    runtime.host.request_shutdown.assert_called_once_with("global_reconciliation_failed", exit_code=1)
