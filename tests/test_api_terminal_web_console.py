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
    capture = tempfile.NamedTemporaryFile(delete=False)
    try:
        lines = [f"noise {i}\n".encode() for i in range(120)]
        lines += [
            b"UCAgent encountered an error: boom\n",
            b"Traceback (most recent call last):\n",
            b"  File \"demo.py\", line 1, in <module>\n",
            b"RuntimeError: boom\n",
            b"UCAgent is exited.\n",
        ]
        capture.write(b"".join(lines))
        capture.close()
        stderr = io.StringIO()
        monkeypatch.setattr(api_terminal.sys, "stderr", stderr)

        api_terminal._print_web_console_abnormal_exit_output(0, capture.name)

        replayed = stderr.getvalue()
        assert "Command exited abnormally with code 0" in replayed
        assert "Traceback (most recent call last)" in replayed
        assert "RuntimeError: boom" in replayed
        assert "noise 0" not in replayed
        assert "noise 119" in replayed
    finally:
        try:
            os.unlink(capture.name)
        except OSError:
            pass


def test_cli_writes_exception_to_web_console_capture_arg():
    capture = tempfile.NamedTemporaryFile(delete=False)
    capture.close()
    try:
        command = shlex.join([
            sys.executable,
            os.path.abspath(os.path.join(current_dir, "..", "ucagent", "__main__.py")),
            "run", "--standalone", "/tmp/no-workspace", "--dut", "NoDut",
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


def test_web_console_default_capture_is_removed_after_exit(monkeypatch):
    """Managed multi's empty capture path selects a bounded temporary file, then unlinks it."""
    paths = []
    class Server:
        """Observe capture ownership without launching a second console."""
        _process_exit_code = 0
        def __init__(self, command, **kwargs):
            """Require the default bounded capture and preserve its path for cleanup assertions."""
            assert kwargs["process_output_capture_limit"] == 1024 * 1024
            paths.append(kwargs["process_output_capture_path"])
        def start_blocking(self):
            """Simulate normal completion with a diagnostic suffix."""
            with open(paths[-1], "wb") as stream:
                stream.write(b"normal completion")
    monkeypatch.setattr(api_terminal, "WebTerminalServer", Server)
    api_terminal._serve_web_console(["run", "DUT", "--ui", "web", "--web-listen", "localhost:8443"], application=None,
                                    spec="localhost:8443", capture_path="")
    assert paths and all(not os.path.exists(path) for path in paths)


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
    command = [sys.executable, "-m", "ucagent", "run", "--standalone", ".", "--dut", "Sample"]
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
