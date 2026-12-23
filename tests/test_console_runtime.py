"""Console sessions use shared operations and never change process working directory."""

from ucagent.interfaces.terminal.presentation import format_result, format_operation
import io
import os
import threading

import pytest

from test_runtime_host import make_host
from test_runtime_services import wait_until
from ucagent.interfaces.terminal.console import Console
from ucagent.runtime.session import RuntimeSession
from ucagent.runtime.output import OutputBuffer


@pytest.fixture
def console(tmp_path):
    """Create a real console and host while keeping test output and state isolated."""
    host, runtime = make_host(tmp_path)
    runtime.agent.cfg.set_value("agent.backend", {"key_name": "test"})
    runtime.agent.status_info = lambda: {"LLM": "test-model", "Run Time": "0s"}
    runtime.agent.test_tools = []
    runtime.agent.message_echo_handler = None
    runtime.agent.set_message_echo_handler = lambda handler: setattr(runtime.agent, "message_echo_handler", handler)
    runtime.agent.unset_message_echo_handler = lambda: setattr(runtime.agent, "message_echo_handler", None)
    frontend = RuntimeSession(host, result_formatter=format_result, operation_formatter=format_operation)
    host.attach_control("test-console")
    host.start()
    yield frontend
    host.request_shutdown()
    assert host.wait(3)["instance"] == "closed"


def test_aliases_and_foreground_cancellation_are_session_local(console):
    """Cancelling a console operation leaves another session's operation running."""
    other = RuntimeSession(console.host, result_formatter=format_result, operation_formatter=format_operation)
    first = console.execute_line("sleep 10").data
    second = other.execute_line("sleep 10").data
    operations = console.host.operations
    wait_until(
        lambda: all(operations.get(op["id"])["state"] == "running" for op in (first, second)),
        description="Both sessions' foreground operations running",
        diagnostics=lambda: [operations.get(op["id"])["state"] for op in (first, second)],
    )
    assert console.cancel_foreground()
    assert operations.wait(first["id"], 2)["state"] == "cancelled"
    assert operations.get(second["id"])["state"] == "running"
    assert other.cancel_foreground()
    assert operations.wait(second["id"], 2)["state"] == "cancelled"
    for name in ("nr", "next_round"):
        operation = console.execute_line(name).data
        assert operations.wait(operation["id"], 2)["state"] == "succeeded"
    assert console.agent.invoke_round == 2


def test_directories_history_and_explicit_shell_are_independent(console, tmp_path):
    """Directory changes are per session; history survives frontend reconstruction."""
    original = os.getcwd()
    (tmp_path / "child").mkdir()
    console.execute_line("cd child")
    assert os.getcwd() == original
    other = RuntimeSession(console.host, result_formatter=format_result, operation_formatter=format_operation)
    assert other.session.cwd == tmp_path
    console.save_cmd_history()
    restored = RuntimeSession(console.host, result_formatter=format_result, operation_formatter=format_operation)
    assert restored.history == ["cd child"]
    operation = console.execute_line("shell pwd").data
    assert console.host.operations.wait(operation["id"], 2)["stdout"].strip() == str(tmp_path / "child")


def test_output_bridge_has_one_wrapper_and_restores_streams(monkeypatch):
    """Two resource owners share capture plumbing and releasing one preserves the other."""
    import sys
    from ucagent.util.log import info
    original = io.StringIO()
    monkeypatch.setattr(sys, "stdout", original)
    one, two = OutputBuffer(), OutputBuffer()
    one.install()
    bridge = sys.stdout
    two.install()
    try:
        assert sys.stdout is bridge
        info("one-line")
        assert len([line for line in one.get_lines() if "one-line" in line]) == 1
        one.close()
        assert sys.stdout is bridge
        print("remaining")
        assert two.get_lines()[-1] == "remaining"
    finally:
        two.close()
    assert sys.stdout is original


def test_real_pty_tui_detach_and_foreground_interrupt(tmp_path, wait_for_pty_exit):
    """Animate each active command after detach and preserve input on cancellation."""
    import pty
    import select
    import signal
    import subprocess
    import sys
    import time
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source = '''
import sys
from pathlib import Path
sys.path.insert(0, "tests")
from test_runtime_host import make_host
from ucagent.interfaces.terminal.console import Console
from ucagent.interfaces.terminal.tui import enter_tui
host, runtime = make_host(Path(sys.argv[1]))
runtime.agent.cfg.set_value("agent.backend", {"key_name": "test"})
runtime.agent.test_tools = []

def open_tui(session):
    session.execute_line("shell sleep 30")
    session.execute_line("shell sleep 31")
    return enter_tui(session)

console = Console(host, tui_factory=open_tui)
host.start()
with host.signals():
    console.run()
host.request_shutdown()
assert host.wait(5)["instance"] == "closed"
'''
    master, slave = pty.openpty()
    process = subprocess.Popen([sys.executable, "-c", source, str(tmp_path)], cwd=root,
                               stdin=slave, stdout=slave, stderr=slave,
                               env={**os.environ, "TERM": "xterm-256color", "PYTHONIOENCODING": "utf-8"})
    os.close(slave)
    transcript = bytearray()

    def read_until(marker, *, start=0):
        """Drain the real PTY until observable output arrives within a bounded deadline."""
        deadline = time.monotonic() + 10
        while transcript.find(marker, start) < 0:
            assert process.poll() is None, transcript.decode(errors="replace")
            assert time.monotonic() < deadline, transcript.decode(errors="replace")
            if select.select([master], [], [], 0.1)[0]:
                transcript.extend(os.read(master, 65536))

    try:
        read_until(b"(UnityChip) ")
        os.write(master, b"tui\n")
        read_until(b"0.00 tok/s")
        os.write(master, b"\x11")
        read_until(b'"attached": false')
        detached_at = transcript.index(b'"attached": false')
        read_until("⠋ shell sleep 30\r\n⠋ shell sleep 31\r\n(UnityChip) ".encode(), start=detached_at)
        read_until("⠙ shell sleep 30\r\n⠙ shell sleep 31\r\n".encode(), start=detached_at)
        os.write(master, b"shell printf 'STREAMED_%s\\n' OUTPUT\n")
        read_until(b"STREAMED_OUTPUT\r\n", start=detached_at)
        output_at = transcript.index(b"STREAMED_OUTPUT\r\n", detached_at)
        read_until(b"shell sleep 31\r\n\r\x1b[K(UnityChip) ", start=output_at)
        os.write(master, b"pxd\x1b[D")
        read_until(b"(UnityChip) pxd\x1b[1D", start=detached_at)
        process.send_signal(signal.SIGINT)
        read_until(b"shell sleep 31: cancelled", start=detached_at)
        first_cancelled_at = transcript.index(b"shell sleep 31: cancelled", detached_at)
        read_until(b"shell sleep 30\r\n\r\x1b[K(UnityChip) pxd\x1b[1D", start=first_cancelled_at)
        process.send_signal(signal.SIGINT)
        read_until(b"shell sleep 30: cancelled", start=detached_at)
        cancelled_at = transcript.index(b"shell sleep 30: cancelled", detached_at)
        read_until(b"\r\x1b[K(UnityChip) pxd\x1b[1D", start=cancelled_at)
        os.write(master, b"\x7fw\n")
        read_until(b"cwd:", start=detached_at)
        os.write(master, b"quit\n")
        wait_for_pty_exit(process, master, transcript)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        os.close(master)


def test_console_completed_notice_and_confirmation_are_session_scoped(console):
    """Terminal polling emits one terminal result and approval does not persist."""
    result = console.execute_line("shell exit 7")
    record = console.host.operations.wait(result.data["id"], 3)
    assert record["state"] == "failed"
    text = console.completed_output()
    assert "process_failed:" in text and '"returncode": 7' in text
    assert console.completed_output() == ""
    assert not console.session.confirmed


def test_console_created_after_host_start_does_not_recapture_its_display(console):
    """A late console writes to the underlying terminal without queuing its own redraw."""
    from ucagent.runtime.output import StreamBridge

    other = Console(console.host)
    assert not isinstance(other.output, StreamBridge)
    other.output = io.StringIO()
    other.display_result(other.execute_line("status"))
    assert "LLM: test-model" in other.output.getvalue()
    assert other.frontend.drain_output() == ""


def test_real_pty_console_edits_cursor_history_and_quoted_completion(tmp_path, wait_for_pty_exit):
    """The interactive reader supports editing without interrupting streamed operation output."""
    import pty
    import select
    import subprocess
    import sys
    import time
    from pathlib import Path

    (tmp_path / "two words.txt").write_text("COMPLETED_FILE")
    root = Path(__file__).resolve().parents[1]
    source = '''
import sys
from pathlib import Path
sys.path.insert(0, "tests")
from test_runtime_host import make_host
from ucagent.interfaces.terminal.console import Console
host, runtime = make_host(Path(sys.argv[1]))
frontend = Console(host)
host.start()
with host.signals():
    frontend.run()
host.request_shutdown()
assert host.wait(5)["instance"] == "closed"
'''
    master, slave = pty.openpty()
    process = subprocess.Popen([sys.executable, "-c", source, str(tmp_path)], cwd=root,
                               stdin=slave, stdout=slave, stderr=slave,
                               env={**os.environ, "TERM": "xterm-256color"})
    os.close(slave)
    received = bytearray()

    def read_until(marker):
        """Drain a terminal until a deterministic output appears or its deadline expires."""
        deadline = time.monotonic() + 10
        while marker not in received:
            assert process.poll() is None and time.monotonic() < deadline, received.decode(errors="replace")[-6000:]
            if select.select([master], [], [], 0.1)[0]:
                received.extend(os.read(master, 65536))

    try:
        read_until(b"(UnityChip) ")
        # Insert the missing letter inside the word, then move back to its end.
        os.write(master, b"shell printf 'EDIT_OK'\x01\x1b[C\x1b[C\x1b[C\x04l\x05\n")
        read_until(b"shell: ")
        # A quoted partial filename is completed as one executable shell argument.
        os.write(master, b'shell cat "two w\t\n')
        read_until(b"COMPLETED_FILE")
        # Restore the last command, return to the draft and replace it with pwd.
        os.write(master, b"draft\x1b[A\x1b[B\x15pwd\n")
        read_until(b"cwd:")
        os.write(master, b"quit\n")
        wait_for_pty_exit(process, master, received)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        os.close(master)


def test_temporary_capture_restores_streams_and_keeps_runtime_owners_separate(monkeypatch):
    """A UI capture neither echoes its output nor redirects another host's worker logs."""
    import sys
    from ucagent.runtime.output import OUTPUT_OWNER

    stdout, stderr = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    one, two = OutputBuffer(), OutputBuffer()
    with pytest.raises(RuntimeError, match="view failed"):
        with one.capture():
            print("view-output")
            token = OUTPUT_OWNER.set(two)
            try:
                print("other-runtime")
            finally:
                OUTPUT_OWNER.reset(token)
            raise RuntimeError("view failed")
    assert sys.stdout is stdout and sys.stderr is stderr
    assert stdout.getvalue() == ""
    assert one.get_lines() == ["view-output"]
    assert two.get_lines() == ["other-runtime"]


@pytest.mark.parametrize(("columns", "visible_prompt"), [(80, "READY> "), (5, "REA")])
def test_console_prompt_follows_terminal_input_readiness(console, monkeypatch, columns, visible_prompt):
    """Control keys cannot arrive while the visible prompt still has canonical input mode."""
    from unittest.mock import Mock
    events = []
    stream = Mock()
    stream.fileno.return_value = 37
    stream.isatty.return_value = True
    output = Mock()
    output.write.side_effect = lambda text: events.append(("output", text))
    frontend = Console(console.host, session=console, input_stream=stream, output_stream=output)
    import termios
    attrs = [0] * 6 + [[b"\x03"] * termios.NCCS]
    monkeypatch.setattr("termios.tcgetattr", lambda fd: [*attrs[:6], attrs[6].copy()])
    monkeypatch.setattr("os.fpathconf", lambda fd, name: 0)
    monkeypatch.setattr("termios.tcsetattr", lambda *args: events.append(("restore", args[2])))
    monkeypatch.setattr("tty.setcbreak", lambda *args: events.append(("ready", args[0])))
    monkeypatch.setattr("select.select", lambda *args: ([37], [], []))
    monkeypatch.setattr("os.get_terminal_size", lambda fd: os.terminal_size((columns, 24)))
    cancel = Mock(return_value=False)
    monkeypatch.setattr(console, "cancel_foreground", cancel)
    keys = iter([b"x", b"\x03", b"p", b"w", b"d", b"\n"])
    monkeypatch.setattr("os.read", lambda *args: next(keys))
    monkeypatch.setattr(frontend, "flush_output", lambda **kwargs: False)
    assert frontend._readline("READY> ") == "pwd\n"
    cancel.assert_called_once_with()
    assert events[0] == ("ready", 37)
    assert events[1][1][6][termios.VINTR] == 0
    assert events[2] == ("output", visible_prompt)
    if columns == 5:
        assert ("output", "REApwd") in events
    assert events[-1] == ("restore", attrs)


def test_console_redirected_input_uses_plain_prompt(console, monkeypatch):
    """Reading redirected commands writes only the ordinary prompt, even during active work."""
    monkeypatch.setattr(console, "get_running_commands", lambda: ["loop"])
    output = io.StringIO()
    frontend = Console(console.host, session=console, input_stream=io.StringIO("pwd\n"), output_stream=output)
    assert frontend._readline(console.prompt) == "pwd\n"
    assert output.getvalue() == "(UnityChip) "
