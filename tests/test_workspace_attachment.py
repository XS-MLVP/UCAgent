"""Project attachment across real CLI, HTTP and terminal view boundaries."""
from pathlib import Path
import subprocess
import time

import pytest

from test_runtime_cli import ROOT, cli_command
from test_workspace_discovery import web_master
from ucagent.interfaces.server.workspace_client import WorkspaceClient
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.executions import workspace_key, workspace_task_id, execution_owner, run_directory
from ucagent.runtime.transcript import Transcript, saved_events
from ucagent.util.output import AGENT_ACTOR
from ucagent.util.persistence import atomic_json
from ucagent.util.workspace_identity import allocate_task_id, write_workspace_identity, task_directory


def single_task(parent, name):
    """Create one declared Single using the current workspace task identity."""
    task_id = allocate_task_id(parent)
    root = task_directory(parent, task_id, "DUT", "toffee-ut:ut", name)
    write_workspace_identity(root, "single", "DUT", task_id=task_id, workflow="toffee-ut:ut", task_name=name, prepared=True)
    return root


def test_project_transcript_rotation_and_attempt_isolation(tmp_path):
    """Retain both channels without persisting credentials, HTTP or process echoes."""
    events = EventBuffer()
    events.transcript = Transcript(tmp_path, events.generation, segment_bytes=180)
    events.append("GET /hidden", view="system", source="http")
    events.append("duplicate", view="raw")
    events.append("cmd_api_start --passwd do-not-display", source="command", kind="result")
    for index in range(10):
        events.append(f"parent {index}")
    for attempt in [1, 2]:
        token = AGENT_ACTOR.set({"sub_id": "child", "sub_attempt": attempt, "agent_role": "sub"})
        try:
            events.append(f"child {attempt}")
        finally:
            AGENT_ACTOR.reset(token)
    assert not any(text in file.read_text() for file in tmp_path.iterdir()
                   for text in ["GET /hidden", "duplicate", "do-not-display"])
    page = saved_events(tmp_path, "message", after=0, sub_id="child", sub_attempt=2)
    assert page["gap"] and [row["text"] for row in page["data"]] == ["child 2"]
    assert saved_events(tmp_path, "message", sub_id="")["data"] == []
    assert saved_events(tmp_path, "console")["data"][0]["text"] == "[redacted]\n"
    assert not saved_events(tmp_path / "missing", "message")["available"]


def test_cli_project_concurrent_clients_and_history(tmp_path, monkeypatch, web_master):
    """Attach to a headless review, share receipts, reject stale actions and reopen history."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, browser = web_master
    assert server.start()[0]
    root = Path(server.workspace) / "task-1@DUT@ucagent@yaml"
    command = cli_command(Path(server.workspace), human=True) + ["--cmd-api", "--cmd-listen", "127.0.0.1:0", "--exit-on-completion", "--loop"]
    log = tmp_path / "execution.log"
    with log.open("w") as output:
        process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 95
            while not execution_owner(root):
                assert process.poll() is None and time.monotonic() < deadline, log.read_text()
                time.sleep(.1)
            client = WorkspaceClient(root)
            view = SuperAgentView(client, client.task_id)
            while view.snapshot()["execution"] != "waiting_human":
                assert process.poll() is None and time.monotonic() < deadline, log.read_text()
                time.sleep(.1)
            while True:
                server._refresh_task_states()
                task = server._get_task(client.task_id)
                if server._task_public(task)["cmd_api"]["status"] == "running":
                    break
                assert time.monotonic() < deadline and process.poll() is None
                time.sleep(.1)
            assert task["agent_role"] == "single" and not task.get("observed")
            assert server._active_task_count() == 1
            assert browser.get(f"/task/{client.task_id}/cmd/api/session").json()["client_id"] == client.client_id
            row = browser.get(f"/api/task/{client.task_id}").json()["task"]
            assert row["client_id"] == client.client_id and "password" not in row["cmd_api"]
            mount = f"/task/{client.task_id}/execution/{client.client_id}/cmd/"
            assert 'id="console-tab-message"' in browser.get(mount).text
            assert browser.get(mount.replace(client.client_id, "old") + "api/files").status_code == 409
            assert browser.post(mount + "api/cmd", json={"cmd": "pwd"}).is_success
            assert any("ucagent> pwd" in row["text"] for row in view.events_since(0, view="console")["data"])
            observation = view.snapshot()
            issue = observation["recovery"]["issue"]
            assert observation["recovery"]["actions"] == ["review"]
            review = {"action": "review", "issue_id": issue["id"], "message": "Approved"}
            with pytest.raises(ValueError, match="Execution changed"):
                view.recover({**observation, "stream_id": "previous-execution"}, review)
            with pytest.raises(ValueError, match="409"):
                view.recover(observation, {**review, "issue_id": "outdated"})
            assert process.poll() is None
            view.recover(observation, review)
            assert process.wait(timeout=15) == 0, log.read_text()
            ended = browser.post(mount + "api/cmd", json={"cmd": "pwd"})
            assert ended.status_code == 503 and "ended" in ended.json()["detail"]
            server._refresh_task_states()
            assert server._get_task(client.task_id)["process_status"] == "stopped"
            offline = WorkspaceClient(root)
            archived = SuperAgentView(offline, offline.task_id)
            assert archived.snapshot()["readonly"]
            with pytest.raises(ValueError, match="read-only"):
                archived.submit_input("pwd", command=True)
            assert any("ucagent> pwd" in row["text"] for row in archived.events_since(0, view="console")["data"])
            assert "password" not in execution_owner(root)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def test_history_viewer_uses_only_copies(web_master, tmp_path, monkeypatch):
    """No renderer launch is needed to verify authentication and the independent cwd."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, browser = web_master
    root = single_task(Path(server.workspace), "single")
    key = workspace_task_id(root)
    client = "a" * 32
    saved = run_directory(root, client)
    server.store.archive({"task_id": key, "client_id": client, "workspace_dir": str(root),
                          "agent_role": "single", "process_status": "stopped"})
    atomic_json(saved / "display.json", {"task_id": workspace_task_id(root), "client_id": client,
                "workspace_dir": str(root), "agent_role": "single", "saved_files": ["out.txt"]})
    (saved / "artifacts").mkdir()
    source = saved / "artifacts/out.txt"
    source.write_text("verified copy")
    (root / "out.txt").write_text("different current data")
    response = browser.post("/api/history/viewer", params={"task": key, "client": client})
    url = response.json()["url"]
    assert browser.get(url, auth=("", "wrong")).status_code == 401
    assert browser.get(url).status_code == 200
    assert browser.get(url + "sessions").json()["sessions"] == []
    viewer = server.history_viewers.viewers[url.split("/")[2]]
    copy = viewer._xpra.workspace / "out.txt"
    assert copy.read_text() == "verified copy"
    copy.write_text("viewer edits")
    assert source.read_text() == "verified copy"
    assert (root / "out.txt").read_text() == "different current data"


def test_display_subscribers_and_private_activity_are_independent(tmp_path, caplog):
    """Removing one terminal or losing the transcript must not change execution receipts."""
    events = EventBuffer()
    events.transcript = Transcript(tmp_path, events.generation)
    left, right, activity = [], [], []
    events.subscribe_commands(left.append)
    events.subscribe_commands(right.append)
    events.on_activity = activity.append
    events.command("pwd", "pwd", "/project")
    events.unsubscribe_commands(left.append)
    events.command("connect_master_to", "connect_master_to localhost --key sample-private-value", {})
    assert len(left) == 1 and len(right) == 2
    assert "sample-private-value" not in repr(right) + (tmp_path / "console.jsonl").read_text()
    assert right[0]["receipt"] == {"line": "pwd", "result": "/project"}
    events.append("Original body", content="token=fixture", message_role="assistant")
    assert activity[-1]["content"] == "token=fixture"
    assert "fixture" not in repr(events.read("message")) + (tmp_path / "message.jsonl").read_text()
    (tmp_path / "console.jsonl").unlink()
    events.command("pwd", "pwd", "/other")
    assert right[-1]["receipt"]["result"] == "/other"
    assert "Transcript storage failed" in caplog.text


@pytest.mark.asyncio
async def test_offline_global_tree_opens_saved_actors_without_a_master(tmp_path, monkeypatch):
    """Keep the authorized tree and output browsable after the entire project exits."""
    import hashlib
    from ucagent.interfaces.terminal.tui.global_app import GlobalApp
    from ucagent.runtime.executions import workspace_key
    from ucagent.runtime.views.contracts import Stream

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "multi"
    write_workspace_identity(root, "global")
    execution, task, client = "b" * 32, "task-1", "c" * 32
    saved = run_directory(root, execution)
    atomic_json(saved.parent / "owner.json", {"workspace": str(root), "client_id": execution, "role": "global"})
    summary = {"task_id": task, "client_id": client, "workflow": "test:verify", "status": "succeeded",
               "process_status": "stopped"}
    child = {"client_id": client, "sub_id": "stage-001-result-sub-001", "sub_attempt": 2, "status": "verified"}
    atomic_json(saved / "display.json", {"task_id": workspace_key(root), "client_id": execution, "agent_role": "global",
        "workspace_dir": str(root), "agents": [summary], "readonly": True, "inbox": {"queued": 0, "latest": None, "active_operation": None}})
    atomic_json(saved / "agents" / (hashlib.sha256(task.encode()).hexdigest() + ".json"), {
        **summary, "children": [child], "agent_role": "super", "readonly": True, "stream_id": Stream(task, client).id,
        "connected": False, "live_events": False, "historical": True})
    Transcript(saved, execution)
    Transcript(root / ".ucagent/master_db/task_history" / task / client, client)
    project = WorkspaceClient(root)
    assert project.transport is None
    with pytest.raises(ValueError, match="read-only"):
        project.submit_input("new request")
    with pytest.raises(ValueError, match="No saved task"):
        project.initial_snapshot("other")
    app = GlobalApp(remote=project)
    async with app.run_test(size=(130, 40)) as pilot:
        deadline = time.monotonic() + 3
        while not app.agent_rows and time.monotonic() < deadline:
            await pilot.pause(.02)
        assert app.readonly and list(app.agent_rows) == [task]
        branch = app.agents_tree.root.children[0]
        assert branch.children[0].data == (task, client, child["sub_id"])
        app.open_agent(task)
        deadline = time.monotonic() + 3
        while not getattr(app.screen, "snapshot_data", None) and time.monotonic() < deadline:
            await pilot.pause(.02)
        assert app.screen.snapshot_data["readonly"]
        assert app.screen.snapshot_data["stream_id"] == Stream(task, client).id


def test_web_history_survives_workspace_removal(web_master, tmp_path, monkeypatch):
    """A discovered task retains its frozen copies when the workspace is removed."""
    from ucagent.util.workspace_cleanup import clean_workspace

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, browser = web_master
    root = single_task(Path(server.workspace), "single")
    key = workspace_task_id(root)
    write_workspace_identity(root, "single", "DUT", task_id=key, task_name="single", workflow="toffee-ut:ut",
                             launch={"applications": ["toffee-ut:ut"]})
    events = EventBuffer()
    client = events.generation
    directory = run_directory(root, client)
    events.transcript = Transcript(directory, client)
    events.append("Verification message")
    owner = {"workspace": str(root), "client_id": client, "role": "single"}
    atomic_json(directory.parent / "owner.json", owner)
    atomic_json(directory / "display.json", {"task_id": workspace_task_id(root), "client_id": client,
                "workspace_dir": str(root), "agent_role": "single", "captured_at": time.time(), "readonly": True, "saved_files": ["out.txt"]})
    (directory / "artifacts").mkdir()
    (directory / "artifacts/out.txt").write_text("archived output")
    server._discover_singles()
    with pytest.raises(ValueError, match="ucagent delete"):
        clean_workspace(root)
    # An out-of-band disk loss must not erase the independent frozen history.
    root.rename(tmp_path / "detached-task")
    assert browser.get(f"/api/task/{key}/history").json()["history"][0]["client_id"] == client
    archive = f"/api/task/{key}/execution/{client}"
    assert browser.get(archive).json()["task"]["runtime_snapshot"]["readonly"]
    page = browser.get(f"/api/task/{key}/events", params={"client_id": client, "view": "message"}).json()
    assert any("Verification message" in event["text"] for event in page["data"])
    assert browser.get(archive + "/file", params={"path": "out.txt"}).text == "archived output"
    assert browser.get(archive + "/file", params={"path": "unlisted"}).status_code == 404
    assert browser.post("/api/history/viewer", params={"task": key, "client": client}).status_code == 200
    assert browser.get(f"/task/{key}/execution/{client}/cmd/").status_code == 503
    assert not root.exists()


def test_global_attach_routes_single_actions_to_the_selected_client():
    """A Global transport must relay actor commands even when the actor is a Single."""
    client = WorkspaceClient.__new__(WorkspaceClient)
    client.task_id, client.client_id, client.session_id, client.role = "global", "owner", "session", "global"
    calls = []
    client.request = lambda path, **kwargs: calls.append((path, kwargs["body"]))
    row = {"agent_role": "single", "task_id": "task-1", "client_id": "execution", "control_revision": 2}
    client.send(row, "sleep 1", command=True, session_id="page", foreground=False)
    assert calls[-1][1]["foreground"] is False
    client.pause(row)
    client.cancel_foreground(row, "page")
    assert calls[-1][1]["session_id"] == "page"
    client.recover(row, {"action": "review"})
    assert [body["action"] for _, body in calls] == ["command", "pause", "cancel_foreground", "recover"]
    assert all(path == "session/action" and (body["task_id"], body["client_id"]) == ("task-1", "execution")
               for path, body in calls)


def test_archived_single_retains_display_identity(tmp_path):
    """Keep role and human-readable names in the saved Global list."""
    from types import SimpleNamespace
    from ucagent.runtime.executions import archive_agents
    row = {"task_id": "task-1", "client_id": "run", "agent_role": "single",
           "task_name": "demo", "display_name": "task-1@DUT@formal@formal@demo"}
    session = SimpleNamespace(events=SimpleNamespace(transcript=SimpleNamespace(root=tmp_path)),
        views=SimpleNamespace(tasks=lambda after: {"agents": [row], "has_more": False}),
        task_views=SimpleNamespace(initial_snapshot=lambda task_id: dict(row)))
    assert archive_agents(session) == [row]
