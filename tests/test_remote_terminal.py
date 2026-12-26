"""Two remote terminals and a Web command session sharing one real worker process."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from ucagent.interfaces.server.api_client import ApiClient, RequestError
from ucagent.interfaces.terminal.remote import RemoteTerminal
from ucagent.runtime.control.controller import ControlError


def _serve(directory):
    from test_runtime_host import make_host
    from ucagent.interfaces.server.api_cmd import ControlApiServer
    from ucagent.util.persistence import atomic_json
    host, runtime = make_host(directory)
    runtime.agent.cfg.set_value("services.cmd", {"xpra": {}, "waveform_viewers": {}})
    host.events.identity.update(client_id="run-1", task_id="task-1", agent_role="single")
    server = ControlApiServer(host.controller, registry=host.registry, operations=host.operations,
                              services=host.services, host_control=host, sock="", password="test-only", port=0)
    host.start()
    try:
        assert server.start()[0]
        host.events.append("initial output", view="system")
        host.events.append("initial conversation", view="activity", source="model")
        atomic_json(directory / "ready.json", {"port": server.port})
        while not (directory / "end").exists():
            time.sleep(.05)
    finally:
        server.stop()
        host.request_shutdown()
        host.wait(5)


def until(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(.05)
    pytest.fail("Timed out waiting for the remote terminal")


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    ready = tmp_path / "ready.json"
    with subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(tmp_path)], env=env) as process:
        try:
            until(lambda: ready.exists() or process.poll() is not None, timeout=15)
            assert process.poll() is None
            port = json.loads(ready.read_text())["port"]
            yield ApiClient(f"http://127.0.0.1:{port}", "test-only", timeout=4)
        finally:
            (tmp_path / "end").touch()
            try:
                assert process.wait(10) == 0
            except subprocess.TimeoutExpired:
                process.terminate()
                raise


def test_command_page_interrupt_is_session_local(worker):
    """Only a foreground operation in this page and execution may be cancelled."""
    def cancel(session, client="run-1"):
        """Send the exact request emitted by a task detail screen."""
        return worker.request("POST", "/api/operations/foreground/cancel-session",
                              params={"session_id": session, "expected_client_id": client})

    background = worker.request("POST", "/api/cmd", body={"cmd": "sleep 2", "session_id": "mine",
                                                           "foreground": False})
    assert background["data"]["foreground"] is False
    assert not cancel("mine")["cancelled"]
    command = worker.request("POST", "/api/cmd", body={"cmd": "sleep 30", "session_id": "mine"})
    operation = "/api/operations/" + command["operation_id"]
    assert not cancel("another")["cancelled"]
    with pytest.raises(RequestError, match="409"):
        cancel("mine", "another-run")
    assert cancel("mine")["cancelled"]
    until(lambda: worker.request("GET", operation)["data"]["state"] == "cancelled")
    assert not cancel("mine")["cancelled"]
    until(lambda: worker.request("GET", "/api/operations/" + background["operation_id"])["data"]["state"] == "succeeded")
    paused = worker.request("POST", "/api/cmd", body={"cmd": "pause", "session_id": "mine"})
    assert paused["data"]["state"] == "succeeded"
    assert worker.request("GET", "/api/runtime/status")["data"]["execution"] == "paused"


def test_two_terminals_during_browser_commands(worker, tmp_path):
    (tmp_path / "other").mkdir()
    (tmp_path / "other/test.txt").write_text("keep")
    with closing(RemoteTerminal(worker.request, "run-1")) as left, closing(RemoteTerminal(worker.request, "run-1")) as right:
        assert left.session.id != right.session.id
        assert "initial output" in until(left.drain_output)
        assert "initial conversation" in until(left.drain_messages)
        assert "initial conversation" in until(right.drain_messages)
        for field in ("backend", "tools", "use_skills"):
            assert left.panel()[field] == right.panel()[field]
        for field in ("control_revision", "current_index"):
            assert left.panel()["mission"][field] == right.panel()["mission"][field]
        assert [row["title"] for row in left.panel()["mission"]["stages"]] == [
            row["title"] for row in right.panel()["mission"]["stages"]]
        assert left.execute_line("help").command == "help"
        assert "help" in left.complete("hel", left.session)
        left.execute_line("cd other")
        assert left.session.cwd == tmp_path / "other" and right.session.cwd == tmp_path
        assert right.history == [] and left.history[-1] == "cd other"
        web = worker.request("POST", "/api/cmd", body={"cmd": "pwd", "session_id": "web"})
        assert web["data"]["state"] == "succeeded"
        assert str(tmp_path / "other") not in str(web["data"]["result"])
        with pytest.raises(ControlError) as error:
            left.execute_line("shell rm test.txt")
        assert error.value.code == "confirmation_required" and (tmp_path / "other/test.txt").exists()
        accepted = left.execute_line("shell rm test.txt", confirmed=True)
        until(lambda: not (tmp_path / "other/test.txt").exists())
        assert accepted.data["id"] in until(left.completed_output)
        assert not right.completed_output()
        foreground = left.execute_line("sleep 10").data
        until(lambda: "sleep 10" in left.get_running_commands())
        assert not right.cancel_foreground()
        assert worker.request("GET", "/api/operations/" + foreground["id"])["data"]["state"] == "running"
        left._activity = {**left._activity, "operations": []}  # Locally stale until the next poll.
        assert left.cancel_foreground()
        assert "cancelled" in until(left.completed_output)
        right.execute_line("sleep 0.5", foreground=False)
        until(right.get_background_commands)
        assert not right.cancel_foreground()
        assert right.session.cwd == tmp_path
    with pytest.raises(RequestError, match="409"):
        RemoteTerminal(worker.request, "old-run")
    assert worker.request("GET", "/api/runtime/status")["data"]["instance"] == "ready"


@pytest.mark.asyncio
async def test_remote_ordinary_tui_detach_preserves_worker(worker):
    from ucagent.interfaces.terminal.tui.app import VerifyApp
    with closing(RemoteTerminal(worker.request, "run-1")) as remote:
        app = VerifyApp(remote)
        async with app.run_test() as pilot:
            app.key_handler.process_command("pwd")
            await pilot.pause()
            assert remote.history[-1] == "pwd"
            app.key_handler.process_command("q")
        assert remote.snapshot()["instance"] == "ready"
    assert worker.request("GET", "/api/runtime/status")["data"]["instance"] == "ready"


if __name__ == "__main__":
    _serve(Path(sys.argv[1]))
