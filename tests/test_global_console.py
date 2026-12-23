"""Global conversation admission must preserve terminal lifetime commands."""
import io
import pytest
from test_global_tui import global_session, runtime
from ucagent.interfaces.terminal.console import Console
from ucagent.interfaces.terminal.tui.global_app import GlobalApp
from ucagent.interfaces.terminal.presentation import format_result
from ucagent.runtime.control.commands import CommandResult

@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["q", "quit", "exit", "shutdown", "/q", "/quit"])
async def test_global_console_detach_and_explicit_shutdown(global_session, command):
    """Only an explicit shutdown closes the Global instance."""
    frontend, runtime, seen = global_session
    app = GlobalApp(frontend)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause(.2)
        await pilot.press("ctrl+q")
    assert frontend.host.snapshot()["instance"] == "ready"
    terminal = Console(frontend.host, session=frontend, output_stream=io.StringIO())
    terminal.display_result(terminal.execute_line(command))
    if command != "shutdown":
        assert terminal.detached and frontend.host.snapshot()["instance"] == "ready"
        terminal.execute_line("shutdown")
    assert frontend.host.wait(3)["instance"] == "closed"
    assert not runtime.inbox.items and seen == []


def test_global_console_formats_message_receipts_and_reserves_force(global_session):
    frontend, runtime, _ = global_session
    terminal = Console(frontend.host, session=frontend, output_stream=io.StringIO())
    result = terminal.execute_line("Please verify the DUT")
    terminal.display_result(result)
    assert "Message: queued" in terminal.output.getvalue()
    assert runtime.inbox.items[-1]["text"] == "Please verify the DUT"
    assert terminal.execute_line("   ") is None
    calls = []
    frontend.host.force_exit = calls.append
    terminal.display_result(terminal.execute_line("shutdown force"))
    assert calls == [130] and len(runtime.inbox.items) == 1


def test_global_console_interrupt_is_owned_and_loop_is_never_a_prompt(global_session):
    """A view cannot cancel another Global terminal's turn or send task controls as messages."""
    from ucagent.runtime.control.controller import ControlError
    from unittest.mock import patch

    frontend, runtime, _ = global_session
    terminal = Console(frontend.host, session=frontend, output_stream=io.StringIO())
    with pytest.raises(ControlError, match="Single or Super"):
        terminal.execute_line("loop")
    assert not runtime.inbox.items
    with patch.object(runtime.views, "inbox_state", return_value={"active_operation": "turn-1"}), \
            patch.object(runtime, "cancel_turn", return_value=True) as cancel:
        assert frontend.cancel_foreground()
        cancel.assert_called_once_with("turn-1", session_id=frontend.session.id)


def test_non_operation_dictionary_is_not_formatted_as_operation():
    assert '"state": "ready"' in format_result(CommandResult("custom", {"id": "task", "state": "ready"}))


def test_stop_tasks_is_dispatched_as_a_console_command(global_session, monkeypatch):
    frontend, runtime, _ = global_session
    terminal = Console(frontend.host, session=frontend, output_stream=io.StringIO())
    calls = []

    class Master:
        is_ready = True

        def stop_verification_tasks(self, task_id=None):
            calls.append(task_id)
            return {"requested": 1, "tasks": [{"task_id": task_id or "task-2", "state": "stop_requested"}]}

    master = Master()
    monkeypatch.setattr(frontend.host.services, "get", lambda name: master if name == "master" else None)

    result = terminal.execute_line("stop_tasks task-2")

    assert result.command == "stop_tasks"
    operation = frontend.host.operations.wait(result.data["id"], 2)
    assert operation["state"] == "succeeded"
    assert calls == ["task-2"]
    assert not runtime.inbox.items
