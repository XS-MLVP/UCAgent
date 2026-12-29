from master_workspace_fixture import reserve_workspace
"""Shared Master persistence, workflow admission and immutable evidence regressions."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.core.task.contracts import WorkflowRunResult, StageReceipt, ArtifactReceipt
from ucagent.core.task.result import sha256_file
from ucagent.util.config import Config
from ucagent.util.persistence import atomic_json
from test_multi_launch import process_fixture


@pytest.fixture
def managed(process_fixture):
    """Use a real declared plugin and preparation with no model or simulator requests."""
    workspace, plugin, config = process_fixture
    cfg = Config({'management': {'max_task_count': 4, 'workspace_roots': [], 'resources': {'sim': 1}, 'file_browser_roots': []}, 'services': {'cmd': {'port': 8765}}, 'deployment': {'launch_mode': ['process']}}).freeze()
    server = MasterApiServer(workspace=str(workspace), cfg=cfg, password="operator-test", access_key="report-test")
    request = {'workflow': 'multi-evidence:verify', 'applications': ['multi-evidence:verify'], 'application_sources': [str(plugin)], 'config': str(config), 'source_workspace': str(workspace), 'dut_name': 'DUT', 'instruction': 'Verify evidence', "agent_role": 'super', 'profile': {'super': {'agent': {'backend': {'key_name': 'fixture_multi'}}}, 'max_attempts': 3}, 'owner_session_id': 'default', 'request_id': 'request-000001', 'submission_key': 'submit-1', 'execution_policy': {'max_parallel_supers': 1, 'max_runs_per_request': 3, 'resources': {'sim': 1}}, 'resources': ['sim'], 'use_zip_workspace': False}
    yield server, request
    server.stop()


def prepare(server, request):
    """Exercise the same queue preparation used before the real process executor."""
    task = server._run_task_launch(request)
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[task["task_id"]]
    job.thread.join(5)
    assert job.done.is_set() and job.error is None
    server._refresh_workflow_tasks()
    assert task["process_status"] == "waiting"
    return task


def complete(server, task, *, before_exit=None):
    """Report runtime evidence, then expose actual process exit and its final heartbeat."""
    target = Path(server._get_workspace(task["workspace_id"])["workspace_dir"]) / "out/result.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text("evidence")
    result = WorkflowRunResult(task_id=task["task_id"], workspace_id=task["workspace_id"],
        client_id=task["client_id"], workflow=task["workflow"], status="succeeded",
        stages=[StageReceipt(index=0, name="evidence", completed=True)],
        artifacts=[ArtifactReceipt(path="out/result.txt", size=target.stat().st_size, sha256=sha256_file(target))])
    server._agents[task["client_id"]] = {"id": task["client_id"], "client_exit": True,
        "total_stage_count": 1, "is_mission_complete": True,
        "task_list": {"task_list": {"stage_list": [{"index": 0, "name": "evidence", "is_completed": True, "is_skipped": False}]}}}
    if before_exit:
        before_exit(target, server._agents[task["client_id"]])
    server._store_workflow_result(task["client_id"], result.model_dump())
    task.update(process_status="stopped", exit_code=0, finished_at=1)
    server._refresh_workflow_tasks()
    return target, result


@pytest.mark.parametrize("method, attempts", [("GET", 3), ("POST", 1)])
def test_proxy_handles_worker_disconnect_during_shutdown(managed, monkeypatch, method, attempts):
    """A draining CMD endpoint is unavailable. Never replay a submitted command."""
    import aiohttp

    server, request = managed
    task = prepare(server, request)
    task.update(process_status="running", cmd_api={"status": "running"})
    monkeypatch.setattr(server, "_task_cmd_target", lambda *_: ("http://127.0.0.1:1/api/events", ""))
    calls = []

    def disconnected(session, verb, url, **kwargs):
        calls.append(verb)
        raise aiohttp.ClientConnectionError("Cannot write to closing transport")

    monkeypatch.setattr(aiohttp.ClientSession, "request", disconnected)
    with TestClient(server._app) as client:
        route = "events" if method == "GET" else "cmd"
        response = client.request(method, f"/task/{task['task_id']}/cmd/api/{route}",
                                  params={"expected_client_id": task["client_id"]}, auth=("", "operator-test"))
        assert response.status_code == 502
        assert calls == [method] * attempts


def test_single_writer_sequence_and_restart(managed):
    """Every frontend shares the durable allocator and exclusive management writer."""
    server, _ = managed
    first = reserve_workspace(server)
    with pytest.raises(RuntimeError, match="active controller"):
        MasterApiServer(workspace=server.workspace, cfg=server.cfg)
    server.stop()
    assert server.saved_task_status(first["workspace_dir"]) == (None, None)
    restored = MasterApiServer(workspace=server.workspace, cfg=server.cfg)
    try:
        second = reserve_workspace(restored)
        assert first["workspace_id"] == "task-1"
        assert second["workspace_id"] == "task-2"
        assert first["workspace_id"] in restored._workspaces
    finally:
        restored.stop()


def test_numbered_super_allocation_and_pagination_across_999(managed):
    """The allocator and both pagination directions agree when the width grows."""
    server, request = managed
    atomic_json(Path(server.workspace) / ".ucagent/task_sequence.json", {"last": 997})
    tasks = [server._run_task_launch({**request, "submission_key": f"submit-{i}"}) for i in range(4)]
    expected = ["task-998", "task-999", "task-1000", "task-1001"]
    assert [task["task_id"] for task in tasks] == expected
    assert all(task["task_name"] is None for task in tasks)
    with TestClient(server._app) as client:
        client.auth = ("", "operator-test")
        first = client.get("/api/tasks", params={"limit": 2}).json()
        second = client.get("/api/tasks", params={"limit": 2, "after": first["cursor"]}).json()
        previous = client.get("/api/tasks", params={"limit": 2, "before": second["first"]}).json()
        assert [row["task_id"] for row in first["tasks"]] == expected[:2]
        assert [row["task_id"] for row in second["tasks"]] == expected[2:]
        assert previous["tasks"] == first["tasks"]
        assert first["has_more"] and second["has_previous"] and not second["has_more"]
        assert [row["display_name"] for row in second["tasks"]] == [
            f"{task_id}@DUT@multi-evidence@verify" for task_id in expected[2:]]


def test_corrupt_database_releases_writer_without_overwrite(managed):
    """A failed load leaves the original document intact and releases its OS lease."""
    server, _ = managed
    server.stop()
    import sqlite3
    server.store.db.close()
    path = Path(server._db_dir) / "management.sqlite3"
    original = path.read_bytes()
    path.write_bytes(b"broken")
    with pytest.raises(sqlite3.DatabaseError):
        MasterApiServer(workspace=server.workspace, cfg=server.cfg)
    assert path.read_bytes() == b"broken"
    path.write_bytes(original)
    from ucagent.runtime.management import MasterManagement
    recovered = MasterManagement(server.workspace, server.cfg)
    try:
        with pytest.raises(RuntimeError, match="active controller"):
            MasterApiServer(workspace=server.workspace, cfg=server.cfg)
    finally:
        assert recovered.close()
    restored = MasterApiServer(workspace=server.workspace, cfg=server.cfg)
    assert restored.stop()[0]


def test_prepare_once_and_keep_queue_record_visible(managed, monkeypatch):
    """Idempotent submission and queue dispatch never expose a missing task."""
    server, request = managed
    task = prepare(server, request)
    assert server._run_task_launch(request)["task_id"] == task["task_id"]
    assert len(server._workspaces) == 1
    def launch(req, ws, prepared):
        """Observe the task from a concurrent-reader boundary before replacement."""
        assert server._get_task(task["task_id"])["process_status"] == "waiting"
        new = server._create_task_record({"task_id": task["task_id"], "client_id": req["client_id"],
            "workspace_id": ws["workspace_id"], "cli_args_structured": req})
        new["process_status"] = "starting"
        return new
    monkeypatch.setattr(server, "_launch_validated_task", launch)
    server._dispatch_waiting_tasks()
    assert server._get_task(task["task_id"])["process_status"] == "starting"
    budget = dict(server.store.budgets)
    assert next(iter(budget.values()))["submissions"] == ["submit-1"]


def test_accepted_history_survives_workspace_changes_and_relaunch(managed, monkeypatch):
    """Acceptance pins task/client artifacts; relaunch preserves workspace and earlier logs."""
    server, request = managed
    task = prepare(server, request)
    target, result = complete(server, task)
    assert task["evidence_status"] == "accepted"
    target.write_text("later edits")
    accepted, _ = server._accepted_artifact(task["task_id"], task["client_id"], "out/result.txt")
    assert accepted.read_text() == "evidence"
    old_client, old_workspace = task["client_id"], task["workspace_id"]
    def launch(req, ws, prepared):
        """Replace only execution identity using the existing Master record path."""
        new = server._create_task_record({"task_id": ws["task_id"], "client_id": req["client_id"],
            "workspace_id": ws["workspace_id"], "cli_args_structured": req})
        new["process_status"] = "starting"
        return new
    monkeypatch.setattr(server, "_launch_validated_task", launch)
    new = server._run_relaunch({"force_stage_index": 0, "task_id": task["task_id"], "expected_client_id": old_client,
                                "submission_key": "continue-1", "request_id": "request-000002"})
    assert new["task_id"] == task["task_id"] and new["workspace_id"] == old_workspace
    assert new["client_id"] != old_client
    assert target.read_text() == "later edits"
    assert server._run_relaunch({"task_id": task["task_id"], "submission_key": "continue-1"}) is new
    with pytest.raises(ValueError, match="current task"):
        server._store_workflow_result(old_client, result.model_dump())
    assert server.store.execution(task["task_id"], old_client) is not None
    assert accepted.read_text() == "evidence"


@pytest.mark.parametrize("rewind", [None, 0])
def test_relaunch_stage_selection_is_explicit(managed, monkeypatch, rewind):
    """Old defaults and prior stage selections cannot silently reset resumed progress."""
    server, request = managed
    server.cfg = Config({**server.cfg.as_dict(), 'deployment': {'launch_mode': ['process']}}).freeze()
    task = prepare(server, dict(request, force_stage_index=0))
    complete(server, task)
    assert task["cli_args_structured"]["force_stage_index"] == 0

    def launch(req, ws, prepared):
        """Check the request after both relaunch and queue normalization."""
        assert "retry_preparation" not in req
        assert req["force_stage_index"] == rewind
        return server._create_task_record({"task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
            "client_id": req["client_id"], "cli_args_structured": req})

    monkeypatch.setattr(server, "_launch_validated_task", launch)
    body = {"task_id": task["task_id"], "submission_key": "resume-stage", "retry_preparation": False}
    for invalid in (True, "false", 0):
        with pytest.raises(ValueError, match="retry_preparation"):
            server._run_relaunch({**body, "retry_preparation": invalid})
    assert server._get_task(task["task_id"])["client_id"] == task["client_id"]
    if rewind is not None:
        body.update(force_stage_index=rewind, instruction="Revalidate the accepted stage")
    else:
        task.update(evidence_status="missing", task_outcome="cancelled", stages=[])
    new = server._run_relaunch(body)
    assert new["workspace_id"] == task["workspace_id"]
    assert new["client_id"] != task["client_id"]


def test_receipt_requires_real_exit_and_complete_stages(managed):
    """A reported result is not accepted while a writer runs or its exit is unknown."""
    server, request = managed
    task = prepare(server, request)
    _, result = complete(server, task)
    task.update(evidence_status="reported", process_status="running")
    server._refresh_workflow_tasks()
    assert task["evidence_status"] == "reported"
    task.update(process_status="stopped", exit_code=None)
    server._refresh_workflow_tasks()
    assert task["evidence_status"] == "rejected" and task["task_outcome"] == "failed"
    with pytest.raises(ValueError, match="Conflicting"):
        server._store_workflow_result(task["client_id"], {**result.model_dump(), "stages": []})


def test_interrupted_preparation_preserves_partial_assets(managed):
    """Restart exposes uncertain preparation and requires an explicit, nondestructive retry."""
    server, request = managed
    task = server._run_task_launch(request)
    ws = server._get_workspace(task["workspace_id"])
    task["process_status"] = "preparing"
    ws["workflow_preparation"]["status"] = "preparing"
    partial = Path(ws["workspace_dir"])
    from ucagent.util.workspace_identity import write_workspace_identity
    write_workspace_identity(partial, "super", task["dut_name"], task_id=task["task_id"],
                    task_name=task["task_name"], workflow=task["workflow"])
    (partial / "partial.txt").write_text("preserve me")
    server._save_db()
    server.stop()
    restored = MasterApiServer(workspace=server.workspace, cfg=server.cfg)
    try:
        row = restored._get_task(task["task_id"])
        assert row["process_status"] == "failed" and "preserved" in row["error"]
        with pytest.raises(ValueError, match="retry_preparation"):
            restored._run_relaunch({"task_id": task["task_id"], "submission_key": "retry-1"})
        for invalid in ({"retry_preparation": "false"}, {"retry_preparation": True, "launch_mdoe": "process"}):
            with pytest.raises(ValueError, match="retry_preparation|launch_mdoe"):
                restored._run_relaunch({"task_id": task["task_id"], "submission_key": "retry-1", **invalid})
            assert (partial / "partial.txt").read_text() == "preserve me"
        retry = restored._run_relaunch({"task_id": task["task_id"], "submission_key": "retry-1", "retry_preparation": True})
        assert retry["workspace_id"] == task["workspace_id"] and retry["client_id"] != task["client_id"]
        backup = Path(server._db_dir) / "task_history" / task["task_id"] / task["client_id"] / "preparation/partial.txt"
        assert backup.read_text() == "preserve me"
    finally:
        restored.stop()


@pytest.mark.parametrize("execution", ["paused", "waiting_human"])
def test_scoped_credentials_and_late_heartbeat_cannot_release_new_capacity(managed, execution):
    """Reporting keys cannot control another task or undo a newly reserved execution."""
    server, request = managed
    task = prepare(server, request)
    task.update(process_status="starting", child_access_key="child-test", execution=execution, subs_drained=True)
    with TestClient(server._app) as client:
        headers = {"X-Access-Key": "child-test"}
        assert client.post("/api/register", headers=headers, json={"id": "someone-else"}).status_code == 403
        assert client.get("/api/workspace-sync/status", headers=headers, params={"agent_id": "someone-else"}).status_code == 403
        reserve = client.post("/api/execution/reserve", headers=headers, json={
            "task_id": task["task_id"], "agent_id": task["client_id"], "reservation": "new-reservation"})
        assert reserve.status_code == 200, reserve.text
        server._merge_task_agent_runtime_info(task, {"extra": {"runtime": {
            "execution": execution, "subs_drained": True, "reservation": "old-reservation"}}})
        assert task["execution_reserved"] and task["execution"] == "running"
        server._merge_task_agent_runtime_info(task, {"extra": {"runtime": {
            "execution": execution, "subs_drained": True, "reservation": "new-reservation"}}})
        assert task["execution_reserved"] is False
        task["resolved_command"] = ["ucagent", "run", "DUT", "--connect-master", "127.0.0.1:1", "--override", "secret=child-test"]
        response = client.get(f"/api/task/{task['task_id']}/command", auth=("", "operator-test"))
        assert "child-test" not in response.text and "secret=value" not in response.text


def test_single_cannot_be_relaunched_as_super(managed):
    """A Single retains its own workflow and progress when a Super launch targets it."""
    server, request = managed
    from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity
    task_id, original = allocate_task_workspace(server.workspace, "DUT", request["workflow"])
    write_workspace_identity(original, "single", "DUT", task_id=task_id, workflow=request["workflow"], prepared=True)
    progress = {"dut_name": "DUT", "workflow_ref": request["workflow"], "config_file": request["config"],
                "stage_index": 1, "all_completed": False}
    (original / ".ucagent/ucagent_info.json").write_text(json.dumps(progress))
    (original / "partial-ut.py").write_text("# existing tests")
    ws = server._resolve_relaunch_target(sub_workspace=original.name)["workspace"]
    with pytest.raises(ValueError, match="Single task"):
        server._run_relaunch({**request, "task_id": ws["task_id"], "workspace_id": ws["workspace_id"]})
    assert json.loads((original / ".ucagent/ucagent_info.json").read_text())["stage_index"] == 1
    assert (original / "partial-ut.py").read_text() == "# existing tests"


def test_request_budget_and_old_submission_keys_survive_relaunch(managed, monkeypatch):
    """Repeated old requests cannot relaunch again or reset the failure budget after restart."""
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    old_client = task["client_id"]
    def launch(req, ws, prepared):
        """Keep the real allocator/history/budget path without starting another process."""
        return server._create_task_record({"task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
            "client_id": req["client_id"], "cli_args_structured": req})
    monkeypatch.setattr(server, "_launch_validated_task", launch)
    replacement = server._run_relaunch({"force_stage_index": 0, "task_id": task["task_id"], "expected_client_id": old_client,
                                       "submission_key": "continue-1"})
    assert server._run_task_launch(request) is replacement
    assert server._run_relaunch({"task_id": task["task_id"], "expected_client_id": old_client,
                                "submission_key": request["submission_key"]}) is replacement
    assert len(server._tasks) == len(server._workspaces) == 1
    saved = dict(server.store.budgets)
    assert next(iter(saved.values()))["submissions"] == ["submit-1", "continue-1"]


@pytest.mark.parametrize("execution", ["paused", "waiting_human"])
def test_paused_execution_releases_only_drained_capacity_across_sessions(managed, execution):
    """Named resources stay occupied until draining and cannot be reacquired while another task uses them."""
    server, request = managed
    task = prepare(server, request)
    task.update(process_status="running", execution=execution, subs_drained=False)
    other = {**request, "owner_session_id": "other-session", "submission_key": "other"}
    assert not server.management.capacity(other)
    task["subs_drained"] = True
    assert server.management.capacity(other)
    rival = server._run_task_launch(other)
    rival.update(process_status="running", execution="running")
    with TestClient(server._app) as client:
        response = client.post("/api/execution/reserve", headers={"X-Access-Key": "report-test"}, json={
            "task_id": task["task_id"], "agent_id": task["client_id"], "reservation": "resume"})
        assert response.status_code == 409
    assert not task.get("execution_reserved")


def test_receipt_cannot_omit_a_configured_stage(managed):
    """A valid output digest cannot compensate for a truncated stage receipt."""
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    task["evidence_status"] = "reported"
    server._agents[task["client_id"]]["total_stage_count"] = 2
    server._refresh_workflow_tasks()
    assert task["evidence_status"] == "rejected" and "final heartbeat" in task["error"]


@pytest.mark.parametrize("historical", [False, True])
def test_submission_key_rejects_changed_instruction(managed, monkeypatch, historical):
    """Current and archived submission identities cannot silently acknowledge different work."""
    server, request = managed
    task = prepare(server, request)
    if historical:
        complete(server, task)
        def launch(req, ws, prepared):
            """Exercise persisted history without executing the replacement model."""
            return server._create_task_record({"task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
                "client_id": req["client_id"], "cli_args_structured": req})
        monkeypatch.setattr(server, "_launch_validated_task", launch)
        server._run_relaunch({"force_stage_index": 0, "task_id": task["task_id"], "submission_key": "later"})
    with pytest.raises(ValueError, match="conflicts.*instruction"):
        server._run_task_launch({**request, "instruction": "Different requested work"})
    assert len(server._tasks) == 1


@pytest.mark.parametrize("phase", ["preparation", "execution"])
def test_cancelled_work_preserves_failure_budget(managed, phase):
    """Operator cancellation consumes a submission but not an additional failure allowance."""
    server, request = managed
    task = prepare(server, request)
    if phase == "preparation":
        job = SimpleNamespace(done=SimpleNamespace(is_set=lambda: True),
            cancelled=SimpleNamespace(is_set=lambda: True), error=RuntimeError("Cancelled"),
            phase="Preparing workflow workspace", exit_code=None, log_path=Path(task["preparation_log_path"]))
        server._preparation_jobs[task["task_id"]] = job
        task["process_status"] = "preparing"
    else:
        server._agents[task["client_id"]] = {"id": task["client_id"]}
        result = WorkflowRunResult(task_id=task["task_id"], workspace_id=task["workspace_id"],
            client_id=task["client_id"], workflow=task["workflow"], status="cancelled", error="quit")
        server._store_workflow_result(task["client_id"], result.model_dump())
        task.update(process_status="stopped", exit_code=0)
    server._refresh_workflow_tasks()
    assert task["task_outcome"] == "cancelled"
    req = {**request, "submission_key": "after-cancel"}
    server._charge_request(req, previous=task)
    assert req["failure_count"] == 0
    budget = dict(server.store.budgets)
    assert next(iter(budget.values()))["submissions"] == ["submit-1", "after-cancel"]


def test_acceptance_publication_recovers_from_saved_snapshot(managed):
    """A crash between publishing artifacts and saving task state cannot lose accepted evidence."""
    server, request = managed
    task = prepare(server, request)
    target, result = complete(server, task)
    task.update(evidence_status="reported", task_outcome=None)
    target.write_text("workspace edited after acceptance")
    server._refresh_workflow_tasks()
    assert task["evidence_status"] == "accepted" and task["task_outcome"] == "succeeded"
    archived, receipt = server._accepted_artifact(task["task_id"], task["client_id"], "out/result.txt")
    assert archived.read_text() == "evidence" and receipt == result.artifacts[0].model_dump()


@pytest.mark.parametrize("name", [None, "Adder-UT"])
def test_workspace_output_base_and_preparation_exclusions(managed, name):
    """Super and Global are siblings. Neither the controller nor other tasks are DUT inputs."""
    server, request = managed
    root = Path(server.workspace)
    controller = root / "global"
    controller.mkdir()
    (controller / "controller.txt").write_text("generated controller state")
    occupied = root / "task-1@OTHER@multi-evidence@verify"
    occupied.mkdir()
    (occupied / "old-result.txt").write_text("existing unmanaged output")
    if name:
        request["task_name"] = name
    task = prepare(server, request)
    ws = server._get_workspace(task["workspace_id"])
    assert task["task_id"] == "task-2"
    assert Path(ws["workspace_dir"]) == root / ("task-2@DUT@multi-evidence@verify" + (f"@{name}" if name else ""))
    assert ws["workspace_dir"] == ws["workspace_dir"]
    assert Path(ws["base_root"]) == root
    assert not (Path(ws["workspace_dir"]) / "global").exists()
    assert (occupied / "old-result.txt").read_text() == "existing unmanaged output"


def test_workspace_output_root_cannot_escape_master(managed, tmp_path):
    """Neither a direct path nor a directory symlink can allocate outside the project."""
    server, request = managed
    outside = tmp_path / "outside"
    outside.mkdir()
    link = Path(server.workspace) / "task-escape"
    link.symlink_to(outside, target_is_directory=True)
    for name in ("../outside", str(outside), "escape", "000001", "task-duplicate"):
        with pytest.raises(ValueError):
            server._run_task_launch({**request, "task_name": name})
    assert not server._workspaces and not list(outside.iterdir())


@pytest.mark.parametrize("setting, enabled", [(False, False), (True, True), (None, False)])
def test_child_terminal_respects_explicit_choice(managed, monkeypatch, setting, enabled):
    """Disabling the terminal must not allocate a port or enable it in the child."""
    server, _ = managed
    monkeypatch.setattr(server, "_start_task_process", lambda task, env: SimpleNamespace(pid=99999999, poll=lambda: None))
    monkeypatch.setattr(server, "_build_ucagent_command", lambda *args: (["ucagent"], {}))
    ws = reserve_workspace(server)
    req = {"workspace_id": ws["workspace_id"], "launch_mode": "process", "web_terminal": setting}
    prepared = {"workspace_dir": ws["workspace_dir"], "dut_name": "DUT"}
    task = server._launch_validated_task(req, ws, prepared)
    assert task["terminal_api"]["enabled"] is enabled
    assert bool(task["terminal_api"].get("port")) is enabled
    assert task["cli_args_structured"]["service_requests"]["web_terminal"] is setting


def test_pending_child_services_reserve_ports_before_binding(managed, monkeypatch):
    """Rapid Web/Multi launches cannot select ports already assigned to starting children."""
    server, _ = managed
    monkeypatch.setattr("ucagent.interfaces.server.api_master.server.find_available_port", lambda start_port, **kw: start_port)
    monkeypatch.setattr("ucagent.util.functions.is_port_free", lambda *args: True)
    monkeypatch.setattr(server, "_start_task_process", lambda task, env: SimpleNamespace(pid=99999999, poll=lambda: None))
    monkeypatch.setattr(server, "_build_ucagent_command", lambda *args: (["ucagent"], {}))
    tasks = []
    for _ in range(2):
        ws = reserve_workspace(server)
        req = {"workspace_id": ws["workspace_id"], "launch_mode": "process", "web_console": True, "web_terminal": ""}
        prepared = {"workspace_dir": ws["workspace_dir"], "dut_name": "DUT"}
        tasks.append(server._launch_validated_task(req, ws, prepared))
    assert [task["cmd_api"]["port"] for task in tasks] == [8765, 8766]
    assert [task["web_console"]["port"] for task in tasks] == [8001, 8003]
    assert [task["terminal_api"]["port"] for task in tasks] == [8000, 8002]
    assert all(task["process_status"] == "starting" for task in tasks)
    assert tasks[0]["cli_args_structured"]["service_requests"]["export_cmd_api"] is None
    ws = reserve_workspace(server)
    with pytest.raises(ValueError, match="CMD API port 8765 is reserved"):
        server._launch_validated_task({"workspace_id": ws["workspace_id"], "launch_mode": "process",
            "export_cmd_api": "127.0.0.1:8765"}, ws, prepared)


@pytest.mark.parametrize("console", [None, True])
def test_relaunch_reallocates_automatic_service_ports(managed, monkeypatch, console):
    """Persist user choices at admission so a retry never reuses generated bindings."""
    server, request = managed
    task = prepare(server, {**request, "web_console": console})
    assert task["cli_args_structured"]["service_requests"] == {
        "export_cmd_api": None, "web_console": console, "web_terminal": None}
    complete(server, task)
    task["cli_args_structured"].update(export_cmd_api="127.0.0.1:8765 generated", web_console="localhost:8000 generated")

    def launch(req, ws, prepared):
        """Observe normalized intent before allocating this execution's services."""
        assert not req.get("export_cmd_api")
        assert req["web_console"] is console
        return server._create_task_record({"task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
            "client_id": req["client_id"], "cli_args_structured": req})
    monkeypatch.setattr(server, "_launch_validated_task", launch)
    next_task = server._run_relaunch({"force_stage_index": 0, "task_id": task["task_id"], "expected_client_id": task["client_id"],
                                    "submission_key": "retry-ports", "request_id": "retry"})
    assert next_task["workspace_id"] == task["workspace_id"]


def test_relaunch_requires_saved_super_service_settings(managed):
    """An incomplete task record cannot authorize reuse of a prior execution's resolved address."""
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    del task["cli_args_structured"]["service_requests"]
    with pytest.raises(ValueError, match="Missing saved service settings"):
        server._run_relaunch({"force_stage_index": 0, "task_id": task["task_id"], "expected_client_id": task["client_id"]})
    assert task["process_status"] == "stopped"


def test_catalog_config_sources_survive_master_queue_and_command(managed):
    """Queue persistence forwards pinned providers while backend discovery defers refs."""
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
    server, request = managed
    config = Path(request["config"])
    from ucagent.core.plugins import load_plugin
    provider = load_plugin(request["application_sources"][0], check_dependencies=False)
    (provider.plugin.root / "DUT.yaml").write_text("stage: {name: evidence, desc: evidence, task: [verify]}\n")
    with config.open("a") as stream:
        stream.write('\nstage: ["$(ref: multi-evidence:{DUT}.yaml::stage)"]\n')
    sources = {"installed": "installed", "local": str(config.parent / "provider/ucagent-plugin.toml")}
    request["env"] = {CONFIG_APPLICATION_SOURCES_ENV: json.dumps(sources)}
    task = prepare(server, request)
    persisted = json.loads(server.store.db.connection.execute("SELECT data FROM records WHERE collection='tasks' AND key=?", (task["task_id"],)).fetchone()[0])
    assert "cli_args_structured" not in persisted
    assert server.store.restore_launch(persisted)["cli_args_structured"]["env"] == request["env"]
    req = server._managed_launch_request(copy.deepcopy(task["cli_args_structured"]))
    _, env = server._build_ucagent_command(req, {"workspace_dir": task["workspace_dir"], "dut_name": "DUT"},
                                          {"host": "127.0.0.1", "port": 8765, "password": "test-cmd"})
    assert json.loads(env[CONFIG_APPLICATION_SOURCES_ENV]) == {
        **sources, "multi-evidence": str(Path(request["application_sources"][0]) / "ucagent-plugin.toml")}


def test_relaunch_fingerprint_matches_global_catalog_references(managed):
    """Both admission paths fingerprint the same resolved provider data and DUT context."""
    from ucagent.core.task.business import business_configuration_digest
    from ucagent.core.plugins import load_plugin
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
    server, request = managed
    provider = load_plugin(request["application_sources"][0], check_dependencies=False)
    fragment = provider.plugin.root / "values.yaml"
    fragment.write_text('label: "{DUT} original"\n')
    with Path(request["config"]).open("a") as stream:
        stream.write('\nevidence:\n  label: "$(ref: multi-evidence:values.yaml::label)"\n')
    request["env"] = {CONFIG_APPLICATION_SOURCES_ENV: json.dumps({"multi-evidence": request["application_sources"][0]})}
    from ucagent.runtime.workspace_preparation import resolve_task_workflow
    workflow = resolve_task_workflow(request)
    original = business_configuration_digest(
        request["config"], {}, request["source_workspace"], workflow.config_file,
        agent_mode="multi", dut_name=request["dut_name"], template_context_factory=workflow.template_context_factory,
        config_applications=[provider], applications=request["applications"])
    assert server._workflow_configuration_digest(request, request["source_workspace"], request["config"], {}) == original
    fragment.write_text('label: "{DUT} changed"\n')
    assert server._workflow_configuration_digest(request, request["source_workspace"], request["config"], {}) != original


def test_task_queries_do_not_probe_the_entire_queue(managed, monkeypatch):
    """HTTP reads consume monitor snapshots instead of rescanning/probing every child."""
    server, request = managed
    task = prepare(server, request)
    def unexpected():
        """Detect an all-task probe initiated from a detail or list request."""
        raise AssertionError("queries must not refresh every task")
    monkeypatch.setattr(server, "_refresh_task_states", unexpected)
    with TestClient(server._app) as client:
        client.auth = ("", server.password)
        for path in ["/api/tasks", f"/api/task/{task['task_id']}", f"/api/task/{task['task_id']}/command", f"/api/task/{task['task_id']}/logs"]:
            assert client.get(path).status_code == 200


def test_master_rejects_changed_input_between_admission_and_dispatch(managed):
    """The real Master queue carries its original manifest through asynchronous preparation."""
    server, request = managed
    task = server._run_task_launch(request)
    (Path(request["source_workspace"]) / ".input.vh").write_text("new input after admission")
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[task["task_id"]]
    job.thread.join(5)
    assert job.done.is_set() and "changed while queued" in str(job.error)
    server._refresh_workflow_tasks()
    assert task["task_outcome"] == "failed" and task["evidence_status"] != "accepted"
    assert server._get_workspace(task["workspace_id"])["workflow_preparation"]["status"] == "failed"


def test_deleted_task_clears_history_and_publishes_removal(managed):
    """Web deletion clears accepted executions and persists removal before acknowledgement."""
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    task_id = task["task_id"]
    with TestClient(server._app) as client:
        client.auth = ("", server.password)
        params = {"expected_client_id": task["client_id"]}
        assert client.delete(f"/api/task/{task_id}", params=params).status_code == 409
        assert client.delete(f"/api/task/{task_id}", params={**params, "permanent": True}).status_code == 200
        assert client.get(f"/api/task/{task_id}").status_code == 404
        history = client.get(f"/api/task/{task_id}/history")
        assert history.status_code == 200
        assert history.json()["history"] == []
        assert not Path(task["workspace_dir"]).exists()
        assert not (server.store.root / "task_history" / task_id).exists()
        assert task_id not in server._workspaces and task["client_id"] not in server._agents
    assert server.store.db.connection.execute("SELECT 1 FROM records WHERE collection='tasks' AND key=?", (task_id,)).fetchone() is None


def test_delete_task_pins_identity_and_waits_for_writers_and_consumers(managed, tmp_path):
    """A stale command, a live writer, or a pending evidence handoff must preserve all files."""
    from ucagent.runtime.task_contracts import StaleExecution
    from ucagent.util.persistence import directory_scope

    server, request = managed
    task = prepare(server, request)
    key, client = task["task_id"], task["client_id"]
    delete = server.management.delete_task
    root = Path(task["workspace_dir"])
    with pytest.raises(StaleExecution):
        delete(key, expected_client_id=client)
    target, _ = complete(server, task)
    with pytest.raises(StaleExecution, match="Execution changed"):
        delete(key, expected_client_id="other")
    with directory_scope(root):
        with pytest.raises(RuntimeError, match="in use"):
            delete(key, expected_client_id=client)
    server._agents[client]["client_exit"] = False
    with pytest.raises(StaleExecution, match="client|agent"):
        delete(key, expected_client_id=client)
    server._agents[client]["client_exit"] = True
    consumer = server._run_task_launch(_consumer_request(tmp_path, request, task))
    with pytest.raises(StaleExecution, match=consumer["task_id"]):
        delete(key, expected_client_id=client)
    assert target.read_text() == "evidence" and "deleting" not in task
    server.management.cancel_task(consumer["task_id"], expected_client_id=consumer["client_id"])
    delete(key, expected_client_id=client)
    assert not root.exists()


def test_delete_failure_is_retryable_and_never_follows_a_replacement(managed, monkeypatch):
    """Reject resume and directory substitution between a partial failure and a retry."""
    import shutil
    from ucagent.runtime.task_contracts import StaleExecution

    server, request = managed
    task = prepare(server, request)
    target, _ = complete(server, task)
    key, client = task["task_id"], task["client_id"]
    root = Path(task["workspace_dir"])
    history = server.store.root / "task_history" / key
    history.mkdir(parents=True, exist_ok=True)
    original = shutil.rmtree

    def fail_history(path, *args, **kwargs):
        """Fail after deletion of the workspace but before clearing its history."""
        if Path(path) == history:
            raise PermissionError("history busy")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(shutil, "rmtree", fail_history)
        with pytest.raises(PermissionError, match="history busy"):
            server.management.delete_task(key, expected_client_id=client)
    assert not target.exists() and history.is_dir()
    public = server._task_public(server._tasks[key])
    assert public["deleting"] is True and public["status"] == "deleting"
    assert not server.management.relaunch_status(task_id=key)["can_relaunch"]
    moved = history.with_name("original")
    history.rename(moved)
    history.mkdir()
    with pytest.raises(StaleExecution, match="Directory changed"):
        server.management.delete_task(key, expected_client_id=client)
    history.rmdir()
    moved.rename(history)
    server.management.delete_task(key, expected_client_id=client)
    assert key not in server._tasks and not history.exists()


def test_delete_clears_exact_task_history_and_private_material(managed):
    """A task-1 deletion includes child records across executions and leaves task-10 intact."""
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    key, client = task["task_id"], task["client_id"]
    assert key == "task-1"
    store = server.store
    store.archive({**task, "client_id": "earlier"})
    for owner in (key, "task-10"):
        store.save_display({"task_id": owner, "client_id": client}, {
            "task_id": owner, "client_id": client, "revision": 1, "final": True,
            "mission": {"stages": []}, "children": [{"sub_id": "worker", "status": "completed"}]})
    store.flush()
    assert list((store.root / "private_launch").glob("*.json"))
    task["subs_drained"] = False
    server.management.delete_task(key, expected_client_id=client)
    assert store.execution(key, "earlier") is None
    assert not list((store.root / "private_launch").glob("*.json"))
    for collection in (store.displays, store.display_children, store.subs):
        assert all(not item.startswith("task-1/") for item in collection)
        assert any(item.startswith("task-10/") for item in collection)


def test_unavailable_workflow_stays_within_evidence_failure_boundary(managed, monkeypatch):
    """A missing plugin at acceptance rejects that receipt without breaking the Master monitor."""
    server, request = managed
    task = prepare(server, request)
    def unavailable(_request):
        """Represent workflow declaration loss after a successful launch."""
        raise ValueError("workflow declaration is unavailable")
    monkeypatch.setattr("ucagent.runtime.workflow_evidence.resolve_task_workflow", unavailable)
    complete(server, task)
    assert task["task_outcome"] == "failed" and task["evidence_status"] == "rejected"
    assert "workflow declaration" in task["error"]


def test_missing_receipt_does_not_require_loading_workflow(managed, monkeypatch):
    """Early preparation/cancellation failures remain inspectable after plugin discovery fails."""
    server, request = managed
    task = prepare(server, request)
    task.update(process_status="stopped", task_outcome="cancelled", stop_requested=True)
    def unexpected(_request):
        """Ensure missing-receipt classification precedes optional plugin resolution."""
        raise AssertionError("workflow must not load for a missing receipt")
    monkeypatch.setattr("ucagent.runtime.workflow_evidence.resolve_task_workflow", unexpected)
    server._refresh_workflow_tasks()
    assert task["task_outcome"] == "cancelled" and task["evidence_status"] == "missing"


def test_relaunch_retains_sub_views_and_original_text_log(managed, monkeypatch):
    """Relaunch and Master restart retain completed/interrupted Subs before a new heartbeat."""
    from ucagent.runtime.agent_view import project_task_status
    server, request = managed
    task = prepare(server, request)
    old_client = task["client_id"]
    task["runtime_snapshot"] = {"task_id": task["task_id"], "client_id": old_client, "children": [
        {"sub_id": "stage-001-prepare-sub-001", "stage_index": 0, "status": "verified", "sub_attempt": 1,
         "summary": "Verified first stage", "mission": {"stages": [{"index": 0, "name": "prepare"}]}},
        {"sub_id": "stage-002-implement-sub-001", "stage_index": 1, "status": "running", "sub_attempt": 2,
         "mission": {"stages": [{"index": 1, "name": "implement"}]}}]}
    task.update(process_status="stopped", exit_code=1, task_outcome="failed")
    from ucagent.util.log_files import sub_log_path
    base = Path(server._db_dir) / "logs" / old_client
    task["output_logs"] = {"system": str(base / "system.log"), "messages": str(base / "messages.log")}
    archive = sub_log_path(task["output_logs"]["messages"], "stage-002-implement-sub-001", 2)
    archive.parent.mkdir(parents=True)
    archive.write_text("Original sub message\n")
    original_archive = archive.read_bytes()

    def launch(req, ws, prepared):
        """Exercise real task creation without launching a model process."""
        return server._create_task_record({"task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
            "client_id": req["client_id"], "cli_args_structured": req})

    monkeypatch.setattr(server, "_launch_validated_task", launch)
    replacement = server._run_relaunch({"task_id": task["task_id"], "expected_client_id": old_client,
                                        "submission_key": "resume-with-subs", "request_id": "request-000002"})
    pending = project_task_status(server._task_public(replacement))
    assert pending["children"] == []
    history = server.store.sub_page(task["task_id"], client_id=old_client)
    assert {row["sub_id"] for row in history["subs"]} == {"stage-001-prepare-sub-001", "stage-002-implement-sub-001"}
    live = {"task_id": replacement["task_id"], "client_id": replacement["client_id"], "children": [
        {"sub_id": "stage-002-implement-sub-001", "stage_index": 1, "status": "running", "sub_attempt": 1,
         "mission": {"stages": [{"index": 1, "name": "implement"}]}}]}
    replacement["runtime_snapshot"] = live
    projected = project_task_status(server._task_public(replacement), live)
    assert [row["display_name"] for row in projected["children"]] == ["2-implement-1"]
    assert [row["client_id"] for row in projected["children"]] == [replacement["client_id"]]
    assert project_task_status(projected)["children"] == projected["children"]
    server._save_db()
    server.stop()
    reopened = MasterApiServer(workspace=server.workspace, cfg=server.cfg, password="operator-test")
    try:
        with TestClient(reopened._app) as client:
            client.auth = ("", "operator-test")
            current = client.get(f"/api/task/{task['task_id']}").json()["task"]
            assert project_task_status(current)["children"] == projected["children"]
            archived = client.get(f"/api/task/{task['task_id']}/sub/{old_client}/stage-002-implement-sub-001").json()["sub"]
            assert archived["status"] == "interrupted"
            assert archived["historical"] and archived["readonly"] and not archived["connected"]
            assert archived["sub_attempt"] == 2
            page = client.get(f"/api/task/{task['task_id']}/logs",
                              params={"client_id": old_client, "channel": "messages",
                                      "sub_id": "stage-002-implement-sub-001", "sub_attempt": 2}).json()
            assert page["text"] == "Original sub message\n"
        assert archive.read_bytes() == original_archive
    finally:
        reopened.stop()


def test_logs_select_registered_actor_channel_and_rotation(managed, tmp_path):
    """Text history isolates executions and actors, reports disabled logs and supports downloads."""
    from ucagent.util.log_files import sub_log_path
    server, request = managed
    task = prepare(server, request)
    with TestClient(server._app) as client:
        client.auth = ("", "operator-test")
        url = f"/api/task/{task['task_id']}/logs"
        assert client.get(url, params={"channel": "messages"}).json()["reason"] == "disabled"
        assert "Logging was not enabled" in client.get(url).json()["notice"]
        page = client.get(f"/api/task/{task['task_id']}/events", params={"client_id": task["client_id"]}).json()
        assert page["available"] is False and page["data"] == []
        base = tmp_path / "logs"
        base.mkdir()
        task["output_logs"] = {"system": str(base / "system.log"), "messages": str(base / "messages.log")}
        (base / "messages.log").write_text("parent")
        path = sub_log_path(base / "messages.log", "plan/sub", 2)
        path.parent.mkdir(parents=True)
        path.write_text("sub attempt two")
        backup = Path(str(path) + ".1")
        backup.write_text("previous window")
        params = {"channel": "messages", "sub_id": "plan/sub", "sub_attempt": 2}
        assert client.get(url, params=params).json()["text"] == "sub attempt two"
        assert client.get(url, params={**params, "backup": 1}).json()["text"] == "previous window"
        response = client.get(url, params={**params, "download": True})
        assert response.text == "sub attempt two" and "attachment" in response.headers["content-disposition"]
        assert client.get(url, params={**params, "backup": 5}).json()["reason"] == "missing"
        assert client.get(url, params={**params, "backup": 6}).status_code == 422
        assert client.get(url, params={"channel": "../bad"}).status_code == 400
        assert client.get(url, params={"channel": "messages", "client_id": "../../bad"}).status_code == 400


@pytest.mark.parametrize("exit_code", [0, 7])
def test_super_process_capture_keeps_only_bounded_failure_diagnostics(managed, tmp_path, exit_code):
    """Drained stdout/stderr never produce permanent transcripts; failed exits keep a small tail."""
    import os
    import sys
    server, _ = managed
    workspace = reserve_workspace(server)
    task = server._create_task_record({
        "task_id": workspace["task_id"], "workspace_id": workspace["workspace_id"],
        "workspace_dir": str(tmp_path), "cli_args_structured": {"agent_role": "super", "launch_config": {"layers": [], "overrides": []}},
        "resolved_command": [sys.executable, "-c",
            f"import sys; print('x' * 100000); print('failure detail', file=sys.stderr); sys.exit({exit_code})"],
    })
    proc = server._start_task_process(task, os.environ.copy())
    assert proc.wait(timeout=10) == exit_code
    server._drain_finished_task_runtime(task)
    assert task["stdout_log_path"] == task["stderr_log_path"] == task["web_console_log_path"] == ""
    assert not list(Path(server._db_dir).rglob("stdout.log"))
    assert not list(Path(server._db_dir).rglob("stderr.log"))
    if exit_code:
        assert "failure detail" in task["launch_error"] and len(task["launch_error"]) <= 32768
    else:
        assert not task.get("launch_error")


def test_preparation_failure_logs_survive_without_logging_and_isolate_retries(managed, monkeypatch):
    """A prelaunch failure remains inspectable/downloadable by its exact execution identity."""
    import sys
    from ucagent.runtime.management import service as managed_module
    server, request = managed
    def fail(ctx):
        ctx.progress("Validating simulator interface")
        ctx.run_command([sys.executable, "-c", "print('specific build failure'); raise SystemExit(7)"])
    from dataclasses import replace
    workflow = managed_module.resolve_task_workflow(request)
    monkeypatch.setattr(managed_module, "resolve_task_workflow", lambda req: replace(workflow, prepare_workspace=fail))
    task = server._run_task_launch(request)
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[task["task_id"]]
    job.thread.join(5)
    assert job.done.is_set()
    server._refresh_workflow_tasks()
    assert task["process_status"] == "failed" and not task["output_logs"]
    assert task["preparation_failure"]["exit_code"] == 7
    assert task["preparation_failure"]["phase"] == "Validating simulator interface"
    first_log = Path(task["preparation_log_path"])
    before = first_log.read_bytes()
    assert first_log.parent.name == task["client_id"]
    with TestClient(server._app) as client:
        url = f"/api/task/{task['task_id']}/logs"
        auth = ("", "operator-test")
        display = client.get(url, auth=auth).json()
        assert "specific build failure" in display["preparation"]
        assert "not enabled" in display["notice"]
        log = client.get(url, params={"channel": "preparation"}, auth=auth).json()
        assert log["available"] and "specific build failure" in log["text"]
        assert client.get(url, params={"channel": "preparation", "download": True}, auth=auth).content == before
        assert client.get(url, params={"channel": "preparation", "sub_id": "sub"}, auth=auth).status_code == 400
        retry = server._run_relaunch({"task_id": task["task_id"], "submission_key": "prep-retry", "retry_preparation": True})
        server._dispatch_waiting_tasks()
        job = server._preparation_jobs[retry["task_id"]]
        job.thread.join(5)
        server._refresh_workflow_tasks()
        assert retry["preparation_log_path"] != str(first_log)
        assert first_log.read_bytes() == before
        historical = client.get(url, params={"channel": "preparation", "client_id": task["client_id"]}, auth=auth).json()
        assert historical["path"] == str(first_log) and historical["text"] == before.decode()


def test_preparation_log_survives_waiting_to_starting_record_replacement(managed, monkeypatch):
    """Launching the same client preserves its preparation diagnostic registration."""
    server, request = managed
    task = prepare(server, request)
    path = task["preparation_log_path"]
    def launch(req, ws, prepared):
        return server._create_task_record({"task_id": task["task_id"], "client_id": req["client_id"],
            "workspace_id": ws["workspace_id"], "cli_args_structured": req})
    monkeypatch.setattr(server, "_launch_validated_task", launch)
    server._dispatch_waiting_tasks()
    assert server._get_task(task["task_id"])["preparation_log_path"] == path


def test_managed_automatic_services_bind_in_child(managed, monkeypatch):
    """Managed auto ports remain unassigned until the child reports its actual listeners."""
    server, request = managed
    monkeypatch.setattr(server, "_start_task_process", lambda task, env: SimpleNamespace(pid=99999999, poll=lambda: None))
    monkeypatch.setattr(server, "_build_ucagent_command", lambda *args: (["ucagent"], {}))
    ws = reserve_workspace(server)
    req = {**request, "task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
           "client_id": "auto-ports", "launch_mode": "process", "web_console": True, "web_terminal": ""}
    prepared = {"workspace_dir": ws["workspace_dir"], "dut_name": "DUT"}
    task = server._launch_validated_task(req, ws, prepared)
    for name in ("cmd_api", "terminal_api", "web_console"):
        assert task[name]["port"] == 0 and not task[name]["base_url_internal"]
    args = task["cli_args_structured"]
    assert args["export_cmd_api"].split()[0].endswith(":0")
    assert args["web_console"].split()[0] == "127.0.0.1:0"
    assert args["web_terminal"].split()[0].endswith(":0")


def test_master_web_console_uses_one_loopback_address_and_keeps_explicit_auth():
    """The automatically reported port must identify one listener without losing its password."""
    from ucagent.interfaces.server.api_master.common import _resolve_web_console_spec

    assert _resolve_web_console_spec("localhost:0 test-only", bind_automatically=True) == (
        "127.0.0.1", 0, "test-only")
    assert _resolve_web_console_spec("0.0.0.0:0", bind_automatically=True) == ("0.0.0.0", 0, "")
    with pytest.raises(ValueError, match="Port must be an integer") as exc:
        _resolve_web_console_spec("localhost:invalid test-only", bind_automatically=True)
    assert "test-only" not in str(exc.value)


def test_stop_rejects_stale_execution_before_mutating_task(managed):
    """A delayed stop of an earlier client must not stop the current queued execution."""
    server, request = managed
    task = server._run_task_launch(request)
    client = TestClient(server._app)
    response = client.post(f"/api/task/{task['task_id']}/stop", auth=("", "operator-test"),
                           json={"expected_client_id": "previous-client"})
    assert response.status_code == 409
    assert task['process_status'] == 'waiting' and not task.get('stop_requested')
    response = client.post(f"/api/task/{task['task_id']}/stop", auth=("", "operator-test"),
                           json={"expected_client_id": task['client_id']})
    assert response.status_code == 200
    assert task['process_status'] == 'stopped'


@pytest.mark.parametrize("role", ["single", "super"])
def test_stop_accepts_real_cmd_response_without_signalling_process(managed, tmp_path, monkeypatch, role):
    """An accepted shutdown from the actual CMD route must drain rather than fall back to SIGTERM."""
    from test_runtime_host import make_host
    from ucagent.interfaces.server.api_cmd.server import ControlApiServer
    server, request = managed
    task = prepare(server, request)
    task.update(process_status='running', cmd_api={'status': 'running', 'host': '127.0.0.1',
                                                  'port': 12345, 'password': 'test-password'})
    host, _ = make_host(tmp_path / 'child', mode='console')
    host.agent.cfg.set_value('cmd_api', {'xpra': {}})
    host.start()
    child = ControlApiServer(host.controller, host_control=host, operations=host.operations,
                             registry=host.registry, services=host.services, password='test-password')
    task['agent_role'] = role
    child._console_capture.events.identity['client_id'] = task['client_id']
    terminated = []
    monkeypatch.setattr(server, '_terminate_task', lambda *args, **kwargs: terminated.append(True))
    try:
        with TestClient(child._app) as cmd, TestClient(server._app) as master:
            def post(url, *, json, params, headers, timeout):
                """Bridge the Master stop call to the real child command protocol."""
                assert params == {"expected_client_id": task["client_id"]}
                return cmd.post('/api/cmd', json=json, params=params, auth=('', 'test-password'))
            monkeypatch.setattr('requests.post', post)
            response = master.post(f"/api/task/{task['task_id']}/stop", auth=('', 'operator-test'), json={"expected_client_id": task["client_id"]})
            assert response.status_code == 200, response.text
            assert response.json()['task']['process_status'] == 'stopping'
            assert not terminated
            assert host.wait(5)['instance'] == 'closed'
    finally:
        host.request_shutdown()
        host.wait(5)


@pytest.mark.parametrize('force,command_state', [(False, 'failed'), (True, 'succeeded')])
def test_stop_still_terminates_when_rejected_or_explicitly_forced(managed, monkeypatch, force, command_state):
    """Only an accepted nonfailed graceful operation suppresses process termination."""
    server, request = managed
    task = prepare(server, request)
    task.update(process_status='running', cmd_api={'status': 'running', 'host': '127.0.0.1', 'port': 12345})
    terminated = []
    monkeypatch.setattr(server, '_terminate_task', lambda task, force=False: terminated.append(force))
    monkeypatch.setattr('requests.post', lambda *args, **kwargs: SimpleNamespace(status_code=200, raise_for_status=lambda: None,
        json=lambda: {'status': 'accepted', 'data': {'state': command_state}}))
    with TestClient(server._app) as client:
        response = client.post(f"/api/task/{task['task_id']}/stop", auth=('', 'operator-test'), json={'force': force, 'expected_client_id': task['client_id']})
        assert response.status_code == 200, response.text
    assert terminated == [force]


def _consumer_request(tmp_path, request, *sources):
    from uuid import uuid4
    inputs = {name: {"task_id": source["task_id"], "client_id": source["client_id"], "path": "out/result.txt"}
              for name, source in zip(("inputs/evidence.txt", "inputs/other.txt"), sources, strict=False)}
    plugin = tmp_path / "consumer"
    plugin.mkdir()
    module = "consumer_" + uuid4().hex
    (plugin / "ucagent-plugin.toml").write_text(
        f'schema_version = 1\nname = "evidence-consumer"\nentry = "{module}:get_plugin"\npython_path = "."\n')
    (plugin / (module + ".py")).write_text('''
from pathlib import Path
from ucagent import Plugin, PluginWorkflow

def get_plugin():
    root = Path(__file__).parent
    return Plugin(name="evidence-consumer", version="1.0", description="Consume accepted evidence", root=root,
        workflows=(PluginWorkflow(name="consume", config_file=root / "workflow.yaml",
            inputs=INPUT_DECLARATIONS),))
'''.replace("INPUT_DECLARATIONS", repr({path: "Accepted upstream evidence" for path in inputs})))
    (plugin / "workflow.yaml").write_text("output: result\nstage: []\n")
    return {**copy.deepcopy(request), "workflow": "evidence-consumer:consume",
            "applications": ["evidence-consumer:consume"], "application_sources": [str(plugin)],
            "submission_key": "consume-1", "inputs": inputs}


@pytest.mark.parametrize("tampered", [None, 0, 1])
def test_join_pins_both_single_and_super_receipts_before_allocation(managed, tmp_path, tampered):
    server, request = managed
    sources = []
    for role in ("single", "super"):
        task = prepare(server, {**request, "agent_role": role, "submission_key": role})
        task["receipt_required"] = True
        target, _ = complete(server, task)
        assert task["evidence_status"] == "accepted"
        target.write_text("later edit")
        sources.append(task)
    followup = _consumer_request(tmp_path, request, *sources)
    if tampered is not None:
        source = sources[tampered]
        archived, _ = server._accepted_artifact(source["task_id"], source["client_id"], "out/result.txt")
        archived.chmod(0o600)
        archived.write_text("changed")
        with pytest.raises(ValueError, match="digest"):
            server._run_task_launch(followup)
        assert len(server._tasks) == len(server._workspaces) == 2
        return
    successor = prepare(server, followup)
    for name in followup["inputs"]:
        path = Path(successor["workspace_dir"]) / name
        assert path.read_text() == "evidence" and path.stat().st_mode & 0o222 == 0
    assert server._run_task_launch(followup)["client_id"] == successor["client_id"]
    assert len(server._tasks) == len(server._workspaces) == 3


@pytest.mark.parametrize("upstream", ["accepted", "unaccepted", "tampered", "missing_input"])
def test_followup_workflow_uses_only_accepted_input_snapshots(managed, tmp_path, upstream):
    """Prepare a distinct workflow with verified read-only inputs; reject incomplete or altered evidence."""
    server, request = managed
    source = prepare(server, request)
    if upstream != "unaccepted":
        target, _ = complete(server, source)
        target.write_text("later workspace edits")
        if upstream == "tampered":
            accepted, _ = server._accepted_artifact(source["task_id"], source["client_id"], "out/result.txt")
            accepted.chmod(0o644)
            accepted.write_text("tampered")

    followup = _consumer_request(tmp_path, request, source)
    if upstream == "missing_input":
        followup["inputs"] = {}
    if upstream != "accepted":
        error, message = {"unaccepted": (FileNotFoundError, "receipt.json"),
                          "tampered": (ValueError, "digest"),
                          "missing_input": (ValueError, "exactly these inputs")}[upstream]
        with pytest.raises(error, match=message):
            server._run_task_launch(followup)
        assert len(server._tasks) == 1 and len(server._workspaces) == 1
        return

    successor = prepare(server, followup)
    copied = Path(server._get_workspace(successor["workspace_id"])["workspace_dir"]) / "inputs/evidence.txt"
    assert successor["task_id"] != source["task_id"]
    assert successor["workspace_id"] != source["workspace_id"]
    assert copied.read_text() == "evidence" and copied.stat().st_mode & 0o222 == 0
    assert server._run_task_launch(followup)["task_id"] == successor["task_id"]
    assert len(server._tasks) == 2 and len(server._workspaces) == 2


def test_named_super_reserves_directory_before_preparation(managed):
    """A pending reservation and an unrelated later directory both prevent reuse."""
    server, request = managed
    request["task_name"] = "Adder"
    task = server._run_task_launch(request)
    target = Path(server.workspace) / "task-1@DUT@multi-evidence@verify@Adder"
    assert Path(task["workspace_dir"]) == target
    assert not target.exists()
    with pytest.raises(ValueError, match="already in use"):
        server._run_task_launch({**request, "submission_key": "other"})
    target.mkdir()
    (target / "external").write_text("unchanged")
    server._dispatch_waiting_tasks()
    server._preparation_jobs[task["task_id"]].thread.join(5)
    server._refresh_workflow_tasks()
    assert task["process_status"] == "failed"
    with pytest.raises(ValueError, match="already in use"):
        server._run_relaunch({"task_id": task["task_id"], "retry_preparation": True})
    assert (target / "external").read_text() == "unchanged"


@pytest.mark.parametrize("stop_first", [False, True])
def test_delete_unprepared_super_releases_name(managed, stop_first):
    """Deleting a task that never prepared releases its name without deleting files."""
    server, request = managed
    request["task_name"] = "Adder"
    task = server._run_task_launch(request)
    with TestClient(server._app) as client:
        client.auth = ("", "operator-test")
        if stop_first:
            assert client.post(f"/api/task/{task['task_id']}/stop", json={"expected_client_id": task["client_id"]}).status_code == 200
            response = client.delete(f"/api/task/{task['task_id']}", params={"expected_client_id": task["client_id"], "permanent": True})
        else:
            response = client.post(f"/api/task/{task['task_id']}/cancel", json={"expected_client_id": task["client_id"]})
        assert response.status_code == 200, response.text
    assert not Path(task["workspace_dir"]).exists()
    replacement = server._run_task_launch({**request, "submission_key": "replacement"})
    assert replacement["task_id"] != task["task_id"]
    assert Path(replacement["workspace_dir"]).name == "task-2@DUT@multi-evidence@verify@Adder"


def test_stop_verification_tasks_defaults_to_all_active_managed_tasks(managed, monkeypatch):
    """The Master stop command requests shutdown for every active task, not history."""
    server, _ = managed
    for task_id, status, role in (("task-2", "running", "super"), ("task-3", "starting", "single"),
                                  ("task-4", "stopped", "super"), ("task-5", "running", "global"),
                                  ("task-6", "preparing", "single"), ("task-7", "waiting", "super")):
        server._tasks[task_id] = {"task_id": task_id, "client_id": task_id, "process_status": status,
                                  "task_name": task_id, "agent_role": role}
        if status == "waiting":
            server.queue.enqueue(server._tasks[task_id])
    stopped = []
    monkeypatch.setattr(server, "_stop_managed_task", lambda task_id, expected_client_id: stopped.append((task_id, expected_client_id)) or {})

    result = server.stop_verification_tasks()

    assert set(stopped) == {(key, key) for key in ("task-2", "task-3", "task-6", "task-7")}
    assert {row["task_id"] for row in result["tasks"]} == {"task-2", "task-3", "task-6", "task-7"}
    assert all(row["state"] == "stop_requested" for row in result["tasks"])
    for task_id in ("task-2", "task-3", "task-4", "task-5", "task-6", "task-7"):
        server._tasks.pop(task_id)


def test_stop_verification_tasks_targets_numbered_task(managed, monkeypatch):
    """A task-N argument is validated and limits a stop request to that task."""
    server, _ = managed
    for task_id in ("task-2", "task-20"):
        server._tasks[task_id] = {"task_id": task_id, "client_id": task_id, "process_status": "running",
                                  "task_name": task_id, "agent_role": "super"}
    stopped = []
    monkeypatch.setattr(server, "_stop_managed_task", lambda task_id, expected_client_id: stopped.append((task_id, expected_client_id)) or {})

    result = server.stop_verification_tasks("task-20")

    assert stopped == [("task-20", "task-20")]
    assert [row["task_id"] for row in result["tasks"]] == ["task-20"]
    with pytest.raises(ValueError, match="task-2"):
        server.stop_verification_tasks("task-02")
    for task_id in ("task-2", "task-20"):
        server._tasks.pop(task_id)


def test_stop_verification_tasks_never_infers_ownership_from_external_paths(managed, monkeypatch):
    """External registrations cannot become managed executors by reporting a task-like path."""
    server, _ = managed
    import requests
    from ucagent.interfaces.server.api_master.common import _now

    server._agents["orphan-agent"] = {
        "id": "orphan-agent", "last_seen": _now(), "client_exit": False,
        "extra": {"workspace": str(Path(server.workspace) / "task-9@Adder@toffee-ut@ut")},
        "cmd_api_tcp": "http://127.0.0.1:12345", "cmd_api_password": "test-password",
    }
    def unexpected(*args, **kwargs):
        """An external agent must receive no shutdown request."""
        pytest.fail("Stop reached an external client")

    monkeypatch.setattr(requests, "post", unexpected)
    with pytest.raises(ValueError, match="No running verification task"):
        server.stop_verification_tasks("task-9")
    assert server.stop_verification_tasks() == {"requested": 0, "tasks": []}


def test_cancel_queued_super_resume_restores_the_last_execution(managed, monkeypatch):
    """The queue may withdraw a new attempt without hiding an accepted Super result."""
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    key, previous = task["task_id"], task["client_id"]
    monkeypatch.setattr(server.management, "capacity", lambda req: False)
    queued = server._run_relaunch({"force_stage_index": 0, "task_id": key, "expected_client_id": previous,
                                   "submission_key": "queued-resume"})
    assert queued["process_status"] == "waiting"
    server.management.cancel_task(key, expected_client_id=queued["client_id"])
    assert server._tasks[key]["client_id"] == previous
    assert server._tasks[key]["evidence_status"] == "accepted"
    assert server.store.execution(key, queued["client_id"])["task_outcome"] == "cancelled"


def test_resume_charges_each_new_execution_once(managed, monkeypatch):
    """Manual Resume is a new execution even without a caller-supplied submission key."""
    server, request = managed
    task = prepare(server, request)
    def launch(req, ws, prepared):
        """Reserve the real task row while avoiding an external model process."""
        return server._enqueue_waiting_task(req, ws, prepared)
    monkeypatch.setattr(server, "_launch_validated_task", launch)
    keys = {task["submission_key"]}
    for attempt in (1, 2):
        task.update(process_status="failed", task_outcome="failed", evidence_status="missing")
        task = server._run_relaunch({"task_id": task["task_id"], "expected_client_id": task["client_id"]})
        keys.add(task["submission_key"])
        assert task["failure_count"] == attempt
    assert len(keys) == 3
    task.update(process_status="failed", task_outcome="failed", evidence_status="missing")
    with pytest.raises(ValueError, match="budget"):
        server._run_relaunch({"task_id": task["task_id"], "expected_client_id": task["client_id"]})


@pytest.mark.parametrize("conflict", [False, True])
def test_single_stop_respects_child_identity_and_bounds_shutdown(managed, monkeypatch, conflict):
    """Reject a different child or terminate a non-draining executor once after its grace period."""
    server, request = managed
    task = prepare(server, request)
    task.update(agent_role="single", process_status="running",
                cmd_api={"status": "running", "host": "127.0.0.1", "port": 12345})
    calls = []
    monkeypatch.setattr(server, "_terminate_task", lambda task, force=False: calls.append(task["client_id"]))
    monkeypatch.setattr(server, "_probe_child_service", lambda *args: True)
    monkeypatch.setattr("requests.post", lambda *args, **kwargs: SimpleNamespace(
        status_code=409 if conflict else 200, raise_for_status=lambda: None,
        json=lambda: {"status": "accepted", "data": {"state": "running"}}))
    with TestClient(server._app) as client:
        response = client.post(f"/api/task/{task['task_id']}/stop", auth=("", "operator-test"),
                               json={"expected_client_id": task["client_id"]})
    assert not calls
    if conflict:
        assert response.status_code == 409 and task["process_status"] == "running"
        assert not task.get("stop_requested")
        return
    assert response.status_code == 200 and task["shutdown_deadline"] > 0
    server._refresh_task_states()
    assert not calls
    task["shutdown_deadline"] = 1
    server._refresh_task_states()
    server._refresh_task_states()
    assert calls == [task["client_id"]]


@pytest.mark.parametrize("cancelled", [False, True])
def test_restart_after_preparation_commit_does_not_repeat_hook(managed, cancelled):
    """Crash after the worker's ready marker but before the queue consumes it."""
    server, request = managed
    task = server._run_task_launch({**request, "preparation": {"marker": "prepared once"}})
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[task["task_id"]]
    job.thread.join(5)
    assert job.done.is_set() and job.error is None
    assert task["process_status"] == "preparing"
    server._preparation_jobs.pop(task["task_id"])
    task["stop_requested"] = cancelled
    server._save_db()
    server.stop()
    restored = MasterApiServer(workspace=server.workspace, cfg=server.cfg)
    try:
        row = restored._get_task(task["task_id"])
        assert row["client_id"] == task["client_id"]
        assert row["process_status"] == ("stopped" if cancelled else "waiting")
        assert restored._get_workspace(task["workspace_id"])["workflow_preparation"]["status"] == "ready"
        assert Path(row["workspace_dir"], "prepared.txt").read_text() == "prepared once"
        if cancelled:
            assert row["task_outcome"] == "cancelled"
    finally:
        restored.stop()


@pytest.mark.parametrize("role", ["single", "super"])
@pytest.mark.parametrize("condition", ["valid", "stage_name", "skipped", "review", "missing", "tampered", "no_receipt", "old_client"])
def test_workflow_acceptance_matrix(managed, role, condition):
    """Both executors need a matching final heartbeat, runtime receipt and immutable bytes."""
    server, request = managed
    task = prepare(server, {**request, "agent_role": role})
    task["receipt_required"] = True
    client = task["client_id"]

    def invalidate(target, heartbeat):
        stage = heartbeat["task_list"]["task_list"]["stage_list"][0]
        if condition == "stage_name":
            stage["name"] = "other"
        elif condition == "skipped":
            stage.update(is_completed=False, is_skipped=True)
        elif condition == "review":
            heartbeat["is_mission_complete"] = False
        elif condition == "missing":
            target.unlink()
        elif condition == "tampered":
            target.write_text("modified")

    if condition in {"no_receipt", "old_client"}:
        if condition == "old_client":
            stale = WorkflowRunResult(task_id=task["task_id"], workspace_id=task["workspace_id"],
                client_id="stale", workflow=task["workflow"], status="failed", error="cancelled",
                stages=[], artifacts=[])
            with pytest.raises(ValueError, match="does not belong"):
                server._store_workflow_result(client, stale.model_dump())
        task.update(process_status="stopped", exit_code=0, finished_at=1)
        server._refresh_workflow_tasks()
        assert task["evidence_status"] == "missing"
    else:
        complete(server, task, before_exit=invalidate)
        assert task["evidence_status"] == ("accepted" if condition == "valid" else "rejected")
    if condition == "valid":
        path, info = server.management.artifact(task["task_id"], client, "out/result.txt")
        assert path.read_text() == "evidence" and info["sha256"] == sha256_file(path)
    else:
        with pytest.raises(FileNotFoundError):
            server.management.artifact(task["task_id"], client, "out/result.txt")


def test_redelivery_cannot_reopen_a_settled_receipt(managed):
    server, request = managed
    task = prepare(server, request)
    _, receipt = complete(server, task)
    assert task["evidence_status"] == "accepted"
    server._store_workflow_result(task["client_id"], receipt.model_dump())
    assert task["evidence_status"] == "accepted" and task["task_outcome"] == "succeeded"
    with pytest.raises(ValueError, match="Conflicting"):
        server._store_workflow_result(task["client_id"], {**receipt.model_dump(), "status": "failed"})


@pytest.mark.parametrize("field, value", [("task_id", "task-2"), ("client_id", "another"), ("status", "failed")])
def test_artifact_requires_success_for_the_selected_execution(managed, field, value):
    server, request = managed
    task = prepare(server, request)
    _, receipt = complete(server, task)
    artifact, _ = server._accepted_artifact(task["task_id"], task["client_id"], "out/result.txt")
    atomic_json(artifact.parent.parent / "receipt.json", {**receipt.model_dump(), field: value})
    with pytest.raises(ValueError, match="accepted execution"):
        server._accepted_artifact(task["task_id"], task["client_id"], "out/result.txt")


def test_worker_grant_is_single_use_and_execution_scoped(managed):
    server, request = managed
    task = prepare(server, request)
    task.update(process_status="starting", child_access_key="fixture-grant")
    body = {key: task[key] for key in ("task_id", "client_id", "agent_role")}
    body["workspace"] = task["workspace_dir"]
    with TestClient(server._app) as client:
        def claim(**extra):
            return client.post("/api/execution/claim", headers={"X-Access-Key": "fixture-grant"},
                               json={**body, **extra})
        assert claim(client_id="other").status_code == 409
        assert claim(agent_role="single").status_code == 409
        assert claim(workspace=server.workspace).status_code == 409
        assert claim().json() == {"accepted": True}
        assert claim().status_code == 409


def test_dispatch_rechecks_nested_configuration_before_launch(managed, monkeypatch):
    """Editing a referenced setting after admission must not run an unreviewed plan."""
    server, request = managed
    config = Path(request["config"])
    piece = config.with_name("commands.yaml")
    piece.write_text('commands: ["status"]\n')
    with config.open("a") as stream:
        stream.write('init_cmds: ["$(expand: commands.yaml::commands)"]\n')
    task = prepare(server, request)
    piece.write_text('commands: ["help"]\n')
    monkeypatch.setattr(server, "_launch_validated_task", lambda *_: pytest.fail("changed plan executed"))
    server._dispatch_waiting_tasks()
    assert task["process_status"] == "failed" and "changed while queued" in task["error"]
    assert task["failure"]["phase"] == "dispatch"
    assert task["failure"]["client_id"] == task["client_id"]
    server._refresh_workflow_tasks()
    assert "changed while queued" in task["error"]


@pytest.mark.parametrize("role", ["single", "super"])
def test_failure_and_missing_receipt_are_independent(managed, role):
    """A bounded first cause survives finalization, without promoting an unreported success."""
    from ucagent.runtime.agent_view import task_summary
    from ucagent.runtime.transcript import record_failure
    server, _ = managed
    for code in (0, 2):
        task = dict(task_id="task-1", client_id="run-1", agent_role=role,
                    process_status="failed" if code else "stopped", exit_code=code)
        if code:
            record_failure(task, "startup", "Cannot open the configured output\nTraceback (most recent call last):\n"
                           "token=fixture-private-value", "Check the selected directory.")
            record_failure(task, "execution", "later error", "Retry.")
        task.update(server.management.evidence.finalize(task, {}, {}))
        row = task_summary(task)
        assert row["task_outcome"] == "failed" and row["evidence_status"] == "missing"
        assert "not reported" in row["evidence_error"]
        assert "fixture-private-value" not in str(row) and "Traceback" not in str(row)
        if code:
            assert row["error"] == row["failure"]["message"] == "Cannot open the configured output"
            assert row["failure"]["phase"] == "startup" and row["failure"]["client_id"] == "run-1"
        else:
            assert row["error"] == row["evidence_error"]


@pytest.mark.parametrize("message", ["--key fixture-private-value", "API_KEY=fixture-private-value",
                                     "Bearer fixture-private-value", "https://user:fixture-private-value@localhost"])
def test_worker_diagnostic_hides_credentials(message):
    from ucagent.runtime.transcript import failure_message
    assert "fixture-private-value" not in failure_message(ValueError(message))
    assert len(failure_message(ValueError("x" * 10000))) <= 500


def test_super_resume_validates_stage_before_replacing_execution(managed):
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    for options in ({}, {"force_stage_index": 1, "instruction": "Recheck"}, {"force_stage_index": False}):
        with pytest.raises(ValueError, match="重启失败"):
            server._run_relaunch({"task_id": task["task_id"], **options})
        assert server._get_task(task["task_id"])["client_id"] == task["client_id"]


def test_failed_receipt_preserves_workflow_diagnosis(managed):
    """A failing workflow can report a precise cause even when the process exits nonzero."""
    server, _ = managed
    evidence = server.management.evidence
    task = dict(task_id="task-1", client_id="run-1", workspace_id="ws-1", workflow="app:flow",
                agent_role="single", process_status="failed", exit_code=1)
    report = {key: task[key] for key in ("task_id", "client_id", "workspace_id", "workflow")}
    evidence.report(task, "run-1", dict(report, status="failed", error="Missing design spec\nTraceback ..."),
                    registered=True)
    from unittest.mock import Mock
    from ucagent.runtime.management.resources import close_execution_resources

    task["evidence_status"] = "reported"
    close_execution_resources({"process": Mock(**{"poll.return_value": 1})}, task, 0)
    update = evidence.finalize(task, {}, {})
    assert update["task_outcome"] == "failed" and update["evidence_status"] == "rejected"
    assert update["error"] == "Missing design spec"
    assert update["failure"]["phase"] == "execution"
    assert update["failure"]["client_id"] == "run-1"
    assert "client_id" not in update
