"""Session resources use the same admission, visibility and execution fences as terminal clients."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ucagent.interfaces.server.api_client import RequestError
from ucagent.interfaces.server.api_cmd.session_routes import register_session_routes
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.global_session.events import GlobalInbox, SubmissionConflict
from ucagent.runtime.views.tasks import TaskViews
from ucagent.core.workspace.files import WorkspaceFiles, WorkspaceAccessError


def test_admission_and_recovery_page(tmp_path):
    host = SimpleNamespace(events=EventBuffer(), _wake=Mock())
    inbox = GlobalInbox(host, tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda _: inbox.submit("run", submission_id="retry", session_id="operator")["id"], range(8)))
    assert len(set(ids)) == 1 and len(inbox.items) == 1
    with pytest.raises(SubmissionConflict):
        inbox.submit("different", submission_id="retry")
    with pytest.raises(ValueError):
        inbox.submit("run", submission_id="../unsafe")
    inbox.submit("two")
    inbox.submit("three")
    page = inbox.messages(limit=2)
    assert page["has_previous"] and [item["text"] for item in page["messages"]] == ["two", "three"]
    earlier = inbox.messages(page["first"])
    assert earlier["messages"][0]["id"] == ids[0] and "session_id" not in earlier["messages"][0]
    with pytest.raises(ValueError):
        inbox.messages("nonexistent")
    for _ in range(inbox.RETAINED_TURNS):
        inbox.submit("another")
    for item in inbox.items:
        item["state"] = "delivered"
    inbox._save()
    restored = GlobalInbox(host, tmp_path)
    assert restored.messages()["history_limited"]
    assert restored.submit("run", submission_id="retry")["id"] == ids[0]
    with pytest.raises(SubmissionConflict):
        restored.submit("changed", submission_id="retry")
    assert len(restored.items) == inbox.RETAINED_TURNS


@pytest.fixture
def endpoint():
    session = Mock()
    session.agent_status.return_value = dict(task_id="task", client_id="run", orchestrated=True,
                                             process_status="running", cmd_api={"status": "running"})
    session.task_views = TaskViews(session.client, session=session)
    app = FastAPI()
    register_session_routes(app, SimpleNamespace(host_control=SimpleNamespace(agent_sessions=session)))
    with TestClient(app) as client:
        yield session, client


def test_resource_fences(endpoint):
    session, client = endpoint
    params = {"task_id": "task", "client_id": "run"}
    session.client.cmd.return_value = {"data": []}
    for route in ("files", "file", "operation"):
        invalid = dict(params, client_id="stale", operation_id="op")
        assert client.get("/api/session/" + route, params=invalid).status_code == 409
    assert client.get("/api/session/operation", params=dict(params, operation_id="../cmd")).status_code == 400
    assert client.get("/api/session/files", params=dict(params, sub_id="sub")).status_code == 400
    session.client.cmd.assert_not_called()
    assert client.get("/api/session/files", params=dict(params, sub_id="sub", sub_attempt=2)).status_code == 200
    session.client.cmd.assert_called_once_with("task", "files", params={
        "expected_client_id": "run", "path": "", "actor": "sub", "attempt": 2})
    session.client.cmd.side_effect = RequestError(404, "unknown operation")
    assert client.get("/api/session/operation", params=dict(params, operation_id="op")).status_code == 404
    session.agent_status.side_effect = ValueError("outside scope")
    assert client.get("/api/session/files", params=params).status_code == 403


def test_checked_confirmation_and_readonly(endpoint):
    session, client = endpoint
    command = dict(task_id="task", client_id="run", action="command", command="pwd", session_id="page")
    session.client.cmd.return_value = {"status": "accepted"}
    assert client.post("/api/session/action", json=dict(command, confirmed="false")).status_code == 400
    assert client.post("/api/session/action", json=dict(command, confirmed=True)).status_code == 200
    forwarded = session.client.cmd.call_args.kwargs
    assert forwarded["params"] == {"expected_client_id": "run"} and forwarded["body"]["confirmed"] is True
    session.agent_status.return_value["orchestrated"] = False
    assert client.post("/api/session/action", json=command).status_code == 403
    assert session.client.cmd.call_count == 1


def test_live_attempt_before_first_heartbeat():
    client = Mock()
    views = TaskViews(client)
    task = dict(task_id="task", client_id="run", orchestrated=False, cmd_api={"status": "running"})
    parent = views.initial_snapshot("task", seed=task)
    child = dict(client_id="run", sub_id="sub", sub_attempt=2, status="running")
    client.sub_status.return_value = {**task, "children": [child]}
    for live in (False, True):
        row = views.sub_snapshot(parent, "sub", "run", live=live, attempt=2)
        assert row["stream_id"] == "task/run/sub/2" and row["live_events"] and row["readonly"]
    client.history.assert_not_called()
    client.history.return_value = {"sub": dict(child, sub_attempt=1, status="failed")}
    older = views.sub_snapshot(parent, "sub", "run", live=False, attempt=1)
    assert not older["live_events"] and older["historical"]


def test_file_preview_byte_limit(tmp_path):
    files = WorkspaceFiles(tmp_path)
    (tmp_path / "test.txt").write_bytes(b"1234")
    assert files.read_text("test.txt", max_bytes=4)["content"] == "1234"
    with pytest.raises(WorkspaceAccessError):
        files.read_text("test.txt", max_bytes=3)


def test_workbench_authorized_reads_and_rejections(endpoint):
    session, client = endpoint
    params = {"task_id": "task", "client_id": "run"}
    session.client.cmd.return_value = {"data": {"output_files": {"file": ["file"]}}}
    assert client.get("/api/session/stage", params=dict(params, index=0)).json()["output_files"] == {"file": ["file"]}
    session.client.cmd.assert_called_once_with("task", "stages/output", params={"index": 0, "expected_client_id": "run"})
    assert client.get("/api/session/stage", params=dict(params, index=-1)).status_code == 422
    assert client.get("/api/session/stage", params=dict(params, index=0, client_id="old")).status_code == 409
    artifact = dict(params, path="docs/report.md")
    session.agent_status.return_value.update(artifacts={"docs/report.md": {}})
    assert client.get("/api/session/artifact", params=artifact).status_code == 404
    session.agent_status.return_value.update(evidence_status="accepted")
    assert client.get("/api/session/artifact", params=dict(artifact, path="../notes")).status_code == 404
    session.read_agent_artifact.assert_not_called()
    session.read_agent_artifact.return_value = {"content": "accepted"}
    assert client.get("/api/session/artifact", params=artifact).json()["content"] == "accepted"
    session.read_agent_artifact.assert_called_once_with("task", "run", "docs/report.md", 1048576)
    session.agent_status.side_effect = ValueError("outside scope")
    for resource in ["history", "actor", "artifact", "stage"]:
        assert client.get("/api/session/" + resource, params=dict(artifact, index=0)).status_code == 403
    session.client.history.assert_not_called()


def test_history_rechecks_archive_scope_and_supports_single(endpoint):
    session, client = endpoint
    saved = dict(task_id="task", client_id="saved", agent_role="single", process_status="stopped")
    session.client.history.return_value = {"task": saved}
    params = dict(task_id="task", client_id="saved", live=False)
    row = client.get("/api/session/actor", params=params).json()
    assert row["readonly"] and row["historical"] and not row["connected"] and row["stream_id"] == "task/saved"
    session.client.history.return_value = {"history": [saved]}
    session.visible_task.return_value = False
    assert client.get("/api/session/history", params={"task_id": "task"}).status_code == 403
    session.client.history.return_value = {"task": dict(saved, client_id="other")}
    assert client.get("/api/session/history", params=params).status_code == 403
    assert client.get("/api/session/actor", params=params).status_code == 403
    assert client.get("/api/session/history", params=dict(params, before="a", after="b")).status_code == 400


def test_issue_list_crosses_invisible_pages_and_rechecks_status():
    from ucagent.runtime.views.global_session import GlobalViews
    session = Mock()
    views = GlobalViews(session)
    session.visible_task.side_effect = lambda t: t["task_id"] != "hidden"
    session._session_status.side_effect = lambda t: t
    rows = {key: dict(task_id=key, status="waiting_human") for key in ("hidden", "gone", "first", "last")}
    session.client.task_page.side_effect = [
        dict(tasks=[rows["hidden"]], cursor="hidden", has_more=True),
        dict(tasks=[rows["gone"], rows["first"], rows["last"]], cursor="last", has_more=False),
        dict(tasks=[rows["last"]], cursor="last", has_more=False),
    ]
    session.client.status_batch.side_effect = lambda keys: {
        k: rows[k] if k != "gone" else dict(rows[k], status="running") for k in keys}
    page = views.issues(limit=1)
    assert page == {"agents": [rows["first"]], "cursor": "first", "has_more": True}
    assert views.issues(after=page["cursor"], limit=1) == {"agents": [rows["last"]], "cursor": "", "has_more": False}
    assert [c.kwargs["after"] for c in session.client.task_page.call_args_list] == ["", "hidden", "first"]
    assert session.client.status_batch.call_args_list[0].args == (["gone", "first", "last"],)


def test_workflow_receipts_survive_session_restart(tmp_path):
    from test_global_agent import Client, Entry, GlobalSettings, GlobalSession
    (tmp_path / "dut.v").write_text("module dut; endmodule")
    settings = GlobalSettings(launch={"profiles": {"standard": {}}}, management={},
                              policy={"allowed_workflows": ["p:produce"]})
    catalog = SimpleNamespace(plugins={}, entries={"p:produce": Entry()})
    master = Client()
    request = dict(workflow="p:produce", dut_name="dut", source_workspace=str(tmp_path),
                   instruction="Verify", independent=True)
    for _ in range(2):
        session = GlobalSession(tmp_path, settings=settings, catalog=catalog, client=master)
        try:
            with pytest.raises(ValueError, match="Unknown launch profile"):
                session.submit_workflow(dict(request, launch_profile="missing"), "form")
            with ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(lambda _: session.submit_workflow(request, "launch"), range(4)))
            assert all(r == results[0] for r in results) and len(master.rows) == 1
            with pytest.raises(SubmissionConflict):
                session.submit_workflow(dict(request, instruction="changed"), "launch")
        finally:
            session.close()
