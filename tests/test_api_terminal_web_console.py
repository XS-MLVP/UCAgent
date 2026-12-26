import io
import os
import shlex
import sys
import tempfile

import pytest
from rich.text import Text

current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(current_dir, "..")))

from ucagent.interfaces.server import api_terminal
from ucagent.interfaces.server.api_terminal import WebTerminalServer, _get_web_console_exit_code


@pytest.mark.parametrize("application", [None, "toffee-ut"])
def test_web_console_child_preserves_application_and_end_of_options(application, tmp_path, monkeypatch):
    from ucagent.interfaces.cli.arguments import get_args

    class Server:
        def __init__(self, command, **kwargs):
            argv = shlex.split(command(kwargs["host"], kwargs["port"]))
            entrypoint = argv.index(sys.executable) + 1
            args = get_args(argv[entrypoint + 1:])
            assert args.applications == ([application] if application else None)
            assert args.web_console_session_host == "localhost"
            assert args.web_console_session_port == 8443
            assert args.workspace == "workspace with spaces"
            assert args.dut == "DUT"
            self._process_exit_code = 0
            self._capture_tail = api_terminal._OutputTail(256 * 1024)

        def start_blocking(self):
            pass

    monkeypatch.setattr(api_terminal, "WebTerminalServer", Server)
    api_terminal._serve_web_console(
        ["run", "--ui", "web", "--root", "workspace with spaces", *(["--app", application] if application else []), "--", "DUT"],
        application=application, spec="localhost:8443", capture_path=str(tmp_path / "console.log"),
    )


@pytest.mark.parametrize("colors", ["0", "1"])
def test_web_console_process_capture_records_traceback_from_pty(monkeypatch, colors):
    """Capture the complete traceback regardless of the child's terminal color setting."""
    monkeypatch.setenv("PYTHON_COLORS", colors)
    capture = tempfile.NamedTemporaryFile(delete=False)
    capture.close()
    try:
        command = shlex.join([
            sys.executable,
            "-c",
            (
                "import sys; "
                "print('stdout before'); "
                "print('stderr before', file=sys.stderr); "
                "raise RuntimeError('web console boom')"
            ),
        ])
        server = WebTerminalServer(
            command,
            host="127.0.0.1",
            port=0,
            title="test",
            process_output_capture_path=capture.name,
        )

        server.start_blocking()

        assert _get_web_console_exit_code(server) not in (None, 0)
        with open(capture.name, encoding="utf-8", errors="replace") as stream:
            output = Text.from_ansi(stream.read()).plain
        assert "stdout before" in output
        assert "stderr before" in output
        assert "Traceback (most recent call last)" in output
        assert "RuntimeError: web console boom" in output
    finally:
        os.unlink(capture.name)


def test_web_console_prints_traceback_even_when_exit_code_is_zero(monkeypatch):
    lines = [f"noise {i}\n".encode() for i in range(120)]
    lines += [
        b"UCAgent encountered an error: boom\n",
        b"Traceback (most recent call last):\n",
        b"  File \"demo.py\", line 1, in <module>\n",
        b"RuntimeError: boom\n",
        b"UCAgent is exited.\n",
    ]
    stderr = io.StringIO()
    monkeypatch.setattr(api_terminal.sys, "stderr", stderr)

    api_terminal._replay_output(0, b"".join(lines).decode())

    replayed = stderr.getvalue()
    assert "Command exited abnormally with code 0" in replayed
    assert "Traceback (most recent call last)" in replayed
    assert "RuntimeError: boom" in replayed
    assert "noise 0" not in replayed
    assert "noise 119" in replayed


def test_cli_writes_exception_to_web_console_capture_arg():
    capture = tempfile.NamedTemporaryFile(delete=False)
    capture.close()
    try:
        command = shlex.join([
            sys.executable,
            os.path.abspath(os.path.join(current_dir, "..", "ucagent", "__main__.py")),
            "run", "/tmp/no-workspace", "--dut", "NoDut",
            "--no-skills",
            "--skill-path",
            "/tmp",
            "--web-console-capture-path",
            capture.name,
        ])
        server = WebTerminalServer(
            command,
            host="127.0.0.1",
            port=0,
            title="test",
            process_output_capture_path=capture.name,
        )

        server.start_blocking()

        output = open(capture.name, "rb").read().decode("utf-8", "replace")
        assert "UCAgent encountered an error" in output
        assert "--skill-path requires --skills" in output
    finally:
        os.unlink(capture.name)


def test_web_console_temporary_capture_is_bounded(tmp_path):
    """A noisy PTY retains the latest diagnostic bytes and still drains to process exit."""
    path = tmp_path / "capture.log"
    server = WebTerminalServer(
        shlex.join([sys.executable, "-c", "print('x' * 200000); print('FINAL DIAGNOSTIC')"]),
        host="127.0.0.1", port=0, process_output_capture_path=str(path),
        process_output_capture_limit=4096,
    )
    server.start_blocking()
    assert _get_web_console_exit_code(server) == 0
    assert path.stat().st_size <= 4096
    assert path.read_bytes().endswith(b"FINAL DIAGNOSTIC\r\n")


def test_web_console_default_capture_never_creates_a_file(monkeypatch):
    """An empty Super capture path keeps bounded diagnostics without a temporary log."""
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected temporary log")

    class Server:
        _process_exit_code = 0

        def __init__(self, command, **kwargs):
            assert kwargs["process_output_capture_path"] is None
            assert kwargs["process_output_capture_limit"] == 1024 * 1024
            self._capture_tail = api_terminal._OutputTail(kwargs["process_output_capture_limit"])

        def start_blocking(self):
            self._capture_tail.append(b"normal completion")

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", forbidden)
    monkeypatch.setattr(api_terminal, "WebTerminalServer", Server)
    api_terminal._serve_web_console(["run", "DUT", "--ui", "web", "--web-listen", "localhost:8443"], application=None,
                                    spec="localhost:8443", capture_path="")


def test_automatic_web_console_command_uses_bound_port(tmp_path):
    """A deferred process sees the listener's actual nonzero port, never a probed candidate."""
    capture = tmp_path / "bound-port.log"

    def command(host, port):
        """Ask the child to record the actual listener address supplied by the server."""
        return shlex.join([sys.executable, "-c", f"print({(host, port)!r})"])

    host, port, password = api_terminal._resolve_web_console_bind("127.0.0.1:0 test-password")
    assert port == 0 and password == "test-password"
    server = WebTerminalServer(command, host=host, port=port, password=password,
                               process_output_capture_path=str(capture))
    server.start_blocking()
    assert _get_web_console_exit_code(server) == 0
    assert server.port > 0
    assert repr((host, server.port)) in capture.read_text()


@pytest.mark.parametrize("console", [False, True])
def test_private_startup_failure_reaches_parent_without_replay(tmp_path, console):
    """A real Web Console PTY and direct process must report the exact same sanitized cause."""
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    command = [sys.executable, "-m", "ucagent", "run", ".", "--dut", "Sample"]
    if console:
        command.extend(["--ui", "web"])
    with tempfile.TemporaryFile() as launch, tempfile.TemporaryFile() as diagnostic:
        launch.write(b'{"invalid": "private-value"}')
        launch.seek(0)
        env = {**os.environ, "HOME": str(tmp_path), "PYTHONPATH": str(root),
               "UCAGENT_LAUNCH_CONFIG_FD": str(launch.fileno()),
               "UCAGENT_FAILURE_FD": str(diagnostic.fileno())}
        child = subprocess.run(command, env=env, cwd=tmp_path, timeout=40, capture_output=True,
                               pass_fds=(launch.fileno(), diagnostic.fileno()))
        assert child.returncode != 0
        diagnostic.seek(0)
        assert diagnostic.read() == b"Invalid private launch configuration; resubmit this task through Master"
        assert b"private-value" not in child.stdout + child.stderr


@pytest.mark.parametrize("capacity", [1, 7, 1024, 4097])
def test_diagnostic_tail_wrap_and_reset(capacity):
    """Compare arbitrary chunk boundaries with a contiguous byte stream."""
    import random
    rng = random.Random(42)
    ring = api_terminal._OutputTail(capacity)
    expected = b""
    for n in [0, capacity, 1, capacity + 3, *[rng.randrange(200) for _ in range(100)]]:
        chunk = rng.randbytes(n)
        ring.append(chunk)
        expected = (expected + chunk)[-capacity:]
        assert ring.snapshot() == expected
        assert ring.snapshot(5) == expected[-5:]
    ring.clear()
    assert not ring.snapshot()


def test_diagnostic_tail_small_chunks_no_file_writes(monkeypatch):
    """Once full, each additional KiB should cost just one KiB of copying."""
    server = WebTerminalServer("true", process_output_capture_limit=1024**2)
    server._capture_output(None, b"x" * 1024**2)
    def forbidden(*args, **kwargs):
        pytest.fail("No file access or full snapshots during PTY output")
    with monkeypatch.context() as mp:
        mp.setattr("builtins.open", forbidden)
        mp.setattr(server._capture_tail, "snapshot", forbidden)
        for i in range(1024):
            server._capture_output(None, bytes([i % 256]) * 1024)
    assert server._capture_tail.snapshot() == b"".join(bytes([i % 256]) * 1024 for i in range(1024))
    assert WebTerminalServer("true")._capture_tail is None
    with pytest.raises(ValueError):
        WebTerminalServer("true", process_output_capture_limit=0)


@pytest.mark.parametrize("code,marker", [(7, "bad exit"), (0, "AssertionError")])
def test_memory_capture_replays_drained_pty(monkeypatch, capsys, code, marker):
    """Include the last PTY bytes even if the process has already exited."""
    command = shlex.join([sys.executable, "-c",
        f"print('x' * 1100000); print('最后 {marker}'); raise SystemExit({code})"])
    monkeypatch.setattr(api_terminal, "_build_web_console_command", lambda args: command)
    with pytest.raises(SystemExit) as caught:
        api_terminal._serve_web_console(["run"], application=None, spec="127.0.0.1:0", capture_path=None)
    assert caught.value.code == (code or 1)
    assert f"最后 {marker}" in capsys.readouterr().err


def test_explicit_capture_preserves_existing_output(tmp_path, monkeypatch):
    path = tmp_path / "persistent.log"
    path.write_bytes(b"original\n")
    command = shlex.join([sys.executable, "-c", "print('y' * 1100000); print('finished')"])
    monkeypatch.setattr(api_terminal, "_build_web_console_command", lambda args: command)
    api_terminal._serve_web_console(["run"], application=None, spec="127.0.0.1:0", capture_path=str(path))
    assert path.read_bytes() == b"original\n" + b"y" * 1100000 + b"\r\nfinished\r\n"


def test_capped_file_publishes_one_tail_after_drain(tmp_path, monkeypatch):
    """The optional capped-file API seeds once and never rewrites history per chunk."""
    from unittest.mock import Mock
    limit = 1024 * 1024
    path = tmp_path / "bounded.log"
    path.write_bytes(b"a" * limit)
    server = WebTerminalServer(shlex.join([sys.executable, "-c", "print('b' * 40960, end='')"]),
                               host="127.0.0.1", port=0, process_output_capture_path=str(path),
                               process_output_capture_limit=limit)
    snapshot = Mock(wraps=server._capture_tail.snapshot)
    monkeypatch.setattr(server._capture_tail, "snapshot", snapshot)
    server.start_blocking()
    assert _get_web_console_exit_code(server) == 0
    snapshot.assert_called_once_with()
    assert path.read_bytes() == b"a" * (limit - 40960) + b"b" * 40960


@pytest.mark.parametrize("script", ["pass", "print('success')", "print('AssertionError: current')"])
def test_explicit_capture_only_replays_current_process(tmp_path, monkeypatch, capsys, script):
    path = tmp_path / "shared.log"
    path.write_text("AssertionError: earlier\n")
    command = shlex.join([sys.executable, "-c", script])
    monkeypatch.setattr(api_terminal, "_build_web_console_command", lambda args: command)

    def serve():
        api_terminal._serve_web_console(["run"], application=None, spec="127.0.0.1:0", capture_path=str(path))

    if "current" in script:
        with pytest.raises(SystemExit) as caught:
            serve()
        assert caught.value.code == 1
    else:
        serve()
    err = capsys.readouterr().err
    assert "earlier" not in err
    assert ("AssertionError: current" in err) == ("current" in script)
    assert path.read_text().startswith("AssertionError: earlier\n")
