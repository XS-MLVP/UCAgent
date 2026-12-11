"""Common CMD snapshot/events/control replace the former private Multi transport."""
import json
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from ucagent.interfaces.server.api_cmd.server import ControlApiServer
from ucagent.runtime.agent_view import runtime_agent_snapshot
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.agent_events import GlobalInbox
from ucagent.util.output import AGENT_ACTOR, output_context
from test_runtime_host import make_host


@pytest.fixture
def view(tmp_path):
    """Expose an existing runtime through the standard authenticated command API."""
    host, _ = make_host(tmp_path / "workspace", mode="console")
    host.agent.cfg.set_value("cmd_api", {"xpra": {}})
    host.agent.cfg.set_value("agent.backend", {"key_name": "blank"})
    host.agent.cfg.set_value("agent_run", {"task_id": "task-000001", "client_id": "client-1"})
    host.events.identity = {"task_id": "task-000001", "client_id": "client-1"}
    host.start()
    host.startup.release()
    server = ControlApiServer(host.controller, host_control=host, operations=host.operations,
                              registry=host.registry, services=host.services, password="test-password")
    with TestClient(server._app) as client:
        client.auth = ("", "test-password")
        yield host, client
    host.request_shutdown()
    assert host.wait(5)["instance"] == "closed"


def test_two_clients_share_existing_runtime_state(view):
    """Reads expose the original controller and stage owner without constructing another Agent."""
    host, client = view
    one = client.get("/api/runtime/status").json()["data"]
    two = client.get("/api/runtime/status").json()["data"]
    assert one["task_id"] == two["task_id"] == "task-000001"
    assert one["statistics"] == host.controller.status()
    assert one["mission"]["mission_name"] == "Stage control tests"
    assert len(one["mission"]["stages"]) == 3
    assert "test-password" not in json.dumps(one)


def test_authentication_uses_cmd_contract(view):
    """The standard endpoint enforces its existing authentication boundary."""
    _, client = view
    assert client.get("/api/runtime/status", auth=("", "wrong")).status_code == 401


def test_worker_metadata_and_cursor_preserved(view):
    """Sub messages retain scoped identity within standard EventBuffer events."""
    host, client = view
    token = AGENT_ACTOR.set({"worker_id": "plan/task", "role": "sub", "worker_attempt": 2})
    try:
        host.message_echo("worker content")
    finally:
        AGENT_ACTOR.reset(token)
    page = client.get("/api/events", params={"view": "activity", "after": 0}).json()
    row = next(row for row in page["data"] if "worker content" in row["text"])
    assert row["worker_id"] == "plan/task" and row["worker_attempt"] == 2
    assert row["task_id"] == "task-000001" and row["client_id"] == "client-1"
    assert not client.get("/api/events", params={"after": page["cursor"], "generation": page["generation"]}).json()["data"]




def test_inbox_restore_does_not_replay_uncertain_model_turns(tmp_path):
    """An interrupted model operation is visible for reconciliation, never blindly resubmitted."""
    host = SimpleNamespace(events=EventBuffer(), _wake=SimpleNamespace(set=lambda: None))
    inbox = GlobalInbox(host, tmp_path)
    first = inbox.submit("Verify")
    inbox.items[0].update(state="running", operation_id="old-process-operation")
    from ucagent.util.persistence import atomic_json
    atomic_json(inbox.path, inbox.items)
    restored = GlobalInbox(host, tmp_path)
    assert restored.items[0]["state"] == "interrupted"
    second = restored.submit("Continue after inspecting task state")
    assert first["request_id"] == "request-000001" and second["request_id"] == "request-000002"
    notification = restored.submit("Accepted result", event_id="task:client:accepted")
    assert restored.submit("Accepted result", event_id="task:client:accepted")["id"] == notification["id"]


def test_guidance_uses_existing_planning_boundary(tmp_path):
    """Queueing a message neither resumes a pause nor consumes the same instruction twice."""
    from test_multi_agent import make_agent
    agent = make_agent(tmp_path)
    try:
        service = agent.multi_agent
        service._instruction = "original"
        service.workflow_state = "waiting_human"
        item = service.queue_instruction("new constraint")
        assert item["state"] == "queued" and service._instruction == "original"
        service._consume_operator_instructions()
        service._consume_operator_instructions()
        assert service._instruction == "original"
        assert service.workflow_state == "waiting_human" and service.workflow_thread is None
        assert service.operator_instructions == [{**item, "state": "delivered"}]
        assert service.history("instructions", entry_id=item["id"])["entry"] == {
            **item, "state": "delivered"}
        deliveries = [event for event in service.status()["events"]
                      if event["event"] == "instruction_delivered"]
        assert len(deliveries) == 1 and deliveries[0]["instruction_id"] == item["id"]
    finally:
        agent.multi_agent.close(3)
        agent._startup_cleanup.close()


def test_sub_names_use_delegated_leaf_and_sequential_numbers():
    """Labels use the delegated leaf and persistent stage/Sub numbers across pages."""
    from ucagent.runtime.agent_view import project_task_status
    children = []
    for index, name, sequence in ((4, "check_interfaces", 1),
                                  (3, "parse_specification", 2),
                                  (3, "parse_specification", 1)):
        children.append({"worker_id": f"stage-{index + 1:03d}-{name.replace('_', '-')}-sub-{sequence:03d}",
            "stage_index": index,
            "mission": {"stages": [{"index": 2, "name": "parent", "title": "3-parent"},
                                   {"index": index, "name": name, "title": f"3.{index - 2}-{name}"}]}})
    task = {"task_id": "task", "client_id": "client", "process_status": "running", "children": children}
    rows = project_task_status(task)["children"]
    assert [row["display_name"] for row in rows] == [
        "4-parse_specification-1", "4-parse_specification-2", "5-check_interfaces-1"]
    assert [row["worker_id"] for row in rows] == [
        children[2]["worker_id"], children[1]["worker_id"], children[0]["worker_id"]]
    page = project_task_status({**task, "children": [children[1]]})["children"]
    assert page[0]["display_name"] == "4-parse_specification-2"
    assert all("display_name" not in child for child in children)


def test_sub_names_preserve_unknown_worker_identity():
    """Workers without a persistent stage/Sub identity must not get invented numbers."""
    from ucagent.runtime.agent_view import project_task_status
    task = {"task_id": "task", "client_id": "client", "process_status": "running",
            "children": [{"worker_id": "opaque-3", "stage_index": 3},
                         {"worker_id": "opaque-4", "display_name": "Named worker"}]}
    rows = project_task_status(task)["children"]
    assert [row["display_name"] for row in rows] == ["opaque-3", "Named worker"]


def test_event_api_filters_before_recent_page_selection(view):
    """The live API returns a sparse worker directly while preserving the default all-actor API."""
    host, client = view
    host.events.append("parent message")
    for worker, attempt in (("target", 1), ("target", 2), ("sibling", 1)):
        token = AGENT_ACTOR.set({"worker_id": worker, "worker_attempt": attempt})
        try:
            for index in range(205):
                host.events.append(f"{worker}/{attempt}/{index}")
        finally:
            AGENT_ACTOR.reset(token)
    params = {"view": "activity", "recent": True, "worker_id": "target", "worker_attempt": 2, "limit": 2}
    page = client.get("/api/events", params=params).json()
    assert [row["text"] for row in page["data"]] == ["target/2/203", "target/2/204"]
    assert not page["has_more"] and page["client_id"] == "client-1"
    parent = client.get("/api/events", params={"view": "activity", "recent": True, "worker_id": ""}).json()
    assert "parent message" in [row["text"] for row in parent["data"]]
    assert not any(row.get("worker_id") for row in parent["data"])
    unfiltered = client.get("/api/events", params={"view": "activity", "after": 0, "limit": 1000}).json()
    assert {row.get("worker_id") for row in unfiltered["data"]} >= {None, "target", "sibling"}


def test_pause_fences_execution_at_receiving_runtime(view):
    """A proxy redirected to a replacement execution must not pause the new Agent."""
    host, client = view
    response = client.post('/api/runtime/pause', json={'expected_client_id': 'old-client'})
    assert response.status_code == 409
    assert not host.agent.is_break()
    response = client.post('/api/runtime/pause', json={'expected_client_id': 'client-1'})
    assert response.status_code == 200
    assert response.json()['data']['execution'] == 'paused'
    assert host.agent.is_break() and host.snapshot()['instance'] == 'ready'
    assert client.get('/api/runtime/status').json()['data']['status'] == 'paused'


def test_pause_transport_carries_exact_execution_identity(monkeypatch):
    """The shared Master client uses the existing pause endpoint with an execution fence."""
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    client = MasterTaskClient('http://unused.invalid')
    calls = []
    def request(method, path, *, body=None, params=None):
        """Record the boundary payload without connecting to a real endpoint."""
        calls.append((method, path, body))
        return {'status': 'ok', 'data': {'execution': 'pausing'}}
    monkeypatch.setattr(client, 'request', request)
    assert client.pause_task('task', expected_client_id='run') == {'execution': 'pausing'}
    assert calls == [('POST', '/task/task/cmd/api/runtime/pause', {'expected_client_id': 'run'})]
