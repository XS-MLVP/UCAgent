"""Exercise management without creating a listener, browser or model backend."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from ucagent.runtime.agent_view import task_summary
from test_multi_launch import process_fixture
from ucagent.runtime.management import MasterManagement
from ucagent.runtime.task_contracts import StaleExecution, WorkflowSelection, workflow_mode
from ucagent.util.config import Config


@pytest.mark.parametrize("mode, role", [("single", "single"), ("multi", "super")])
@pytest.mark.parametrize("orchestrated", [False, True])
def test_workflow_selection_is_independent_of_global(mode, role, orchestrated):
    """A request association can change without changing the workflow executor."""
    association = ("global-session", "request-1") if orchestrated else ()
    selection = WorkflowSelection(mode, *association)
    fields = selection.task_fields()
    assert fields["agent_role"] == role
    assert fields.get("owner_session_id") == ("global-session" if orchestrated else None)
    assert fields.get("request_id") == ("request-1" if orchestrated else None)
    row = task_summary({**fields, "task_id": "task-1", "client_id": "run", "process_status": "waiting"})
    assert row["agent_mode"] == mode
    assert "agent_mode" not in fields


def test_controllers_and_children_cannot_be_selected_as_workflow_modes():
    """Reject unknown modes and missing ownership fields instead of guessing."""
    for role in ("global", "sub", None):
        with pytest.raises(ValueError, match="Single or Super"):
            workflow_mode(role)
        with pytest.raises(ValueError, match="Single or Multi"):
            WorkflowSelection(role)
    for pair in (("", "request"), (None, "request"), ("session", None)):
        with pytest.raises(ValueError, match="session_id and request_id"):
            WorkflowSelection("single", *pair)


def _workflow_request(workspace, plugin, config, role="single"):
    """Use the same fixture application as the real process integration tests."""
    request = {
        "agent_role": role, "workflow": "multi-evidence:verify", "applications": ["multi-evidence:verify"],
        "application_sources": [str(plugin)], "config": str(config), "source_workspace": str(workspace),
        "dut_name": "DUT", "instruction": "Check evidence", "submission_key": "first",
        "launch_mode": "process", "preparation": {"marker": "prepared once"},
    }
    if role == "super":
        request.update(profile={"max_attempts": 3}, owner_session_id="orchestrator", request_id="operator")
    return request


@pytest.mark.parametrize("role", ["single", "super"])
def test_headless_submission_dispatch_and_fenced_stop(process_fixture, role):
    """A single writer can prepare, execute, stop and reopen without starting any server."""
    workspace, plugin, config = process_fixture
    cfg = Config({"management": {"max_task_count": 1}})
    request = _workflow_request(workspace, plugin, config, role)
    master = MasterManagement(workspace, cfg)
    launched = []
    stopped = []

    def launch(req):
        """Record the prepared task before returning ownership to the monitor."""
        assert (Path(master.workspace_record(req["workspace_id"])["workspace_dir"]) / "prepared.txt").read_text() == "prepared once"
        row = master.task(req["task_id"])
        row["process_status"] = "running"
        launched.append(row["client_id"])

    def terminate(task, *, force):
        stopped.append((task["client_id"], force))

    try:
        with pytest.raises(RuntimeError, match="active controller"):
            MasterManagement(workspace / ".", cfg)
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = list(pool.map(master.submit, [request] * 4))
        first = tasks[0]
        assert {row["task_id"] for row in tasks} == {"task-1"}
        assert {row["client_id"] for row in tasks} == {first["client_id"]}
        assert "client_id" not in request
        assert not (workspace / ".ucagent/master_db/connection.json").exists()
        with pytest.raises(ValueError, match="conflicts"):
            master.submit({**request, "dut_name": "Other"})
        second = master.submit({**request, "submission_key": "second"})
        assert second["task_id"] == "task-2"
        master.dispatch(launch)
        assert first["process_status"] == "preparing"
        assert second["process_status"] == "waiting"
        assert master.preparation_jobs[first["task_id"]].done.wait(5)
        master.refresh()
        master.dispatch(launch)
        assert launched == [first["client_id"]]
        assert master.active_task_count() == 1
        with pytest.raises(StaleExecution):
            master.stop_task("task-1", expected_client_id="different", shutdown=pytest.fail, terminate=terminate)
        assert not stopped and not first.get("stop_requested")
        master.stop_task("task-1", expected_client_id=first["client_id"], shutdown=pytest.fail, terminate=terminate)
        assert stopped == [(first["client_id"], False)]
        assert first["process_status"] == "stopping"
    finally:
        assert master.close()
    assert master.closed and master.close()
    with pytest.raises(RuntimeError, match="shutting down"):
        master.submit(request)
    restored = MasterManagement(workspace, cfg)
    try:
        assert restored.task("task-1")["process_status"] == "stopping"
        assert [row["task_id"] for row in restored.waiting_tasks()] == ["task-2"]
        assert restored.submit(request)["client_id"] == first["client_id"]
        task, _ = restored.stop_task("task-2", expected_client_id=second["client_id"],
                                    shutdown=pytest.fail, terminate=pytest.fail)
        assert task["task_outcome"] == "cancelled" and not restored.waiting_tasks()
    finally:
        assert restored.close()


def test_management_roots_are_isolated(tmp_path):
    """Identical task and execution names never share storage across roots."""
    one = MasterManagement(tmp_path / "one", Config({}))
    two = MasterManagement(tmp_path / "two", Config({}))
    try:
        for owner in (one, two):
            owner.create_task_record({"task_id": "task-1", "client_id": "client-1"})
        one.task("task-1")["process_status"] = "running"
        assert two.task("task-1")["process_status"] == "pending"
        assert one.store is not two.store and one.queue is not two.queue
    finally:
        assert one.close()
        assert two.close()


def test_headless_monitor_drains_before_releasing_a_root(tmp_path):
    """A delayed probe cannot lose the writer lease or start an extra dispatch loop."""
    import threading
    started, release = threading.Event(), threading.Event()
    master = MasterManagement(tmp_path, Config({}))

    def probe():
        started.set()
        assert release.wait(5)

    try:
        master.start_monitor(pytest.fail, probes=[probe], interval=.01)
        assert started.wait(2) and master.monitor.healthy
        with pytest.raises(RuntimeError, match="already running"):
            master.start_monitor(pytest.fail)
        assert not master.close(timeout=0)
        assert not master.closed and not master.monitor.healthy
        with pytest.raises(RuntimeError, match="active controller"):
            MasterManagement(tmp_path, Config({}))
        with pytest.raises(RuntimeError, match="shutting down"):
            master.start_monitor(pytest.fail)
    finally:
        release.set()
        assert master.close()
    assert master.monitor.thread is None


def test_runtime_management_has_no_transport_or_launcher_imports():
    """No protocol, framework UI or launcher constructs the task manager's dependencies."""
    import ast
    root = Path(__file__).resolve().parents[1] / "ucagent" / "runtime" / "management"
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            elif isinstance(node, ast.Import):
                modules = [part.name for part in node.names]
            else:
                continue
            for module in modules:
                assert not module.startswith(("ucagent.interfaces", "ucagent.launcher", "fastapi", "textual", "uvicorn")), path


def test_dispatch_requires_a_recorded_transition(tmp_path):
    """A broken execution adapter cannot repeatedly launch the same waiting task."""
    master = MasterManagement(tmp_path, Config({}))
    calls = []

    def launch(request):
        calls.append(request["task_id"])
        if len(calls) > 1:
            raise RuntimeError("Repeated dispatch")

    try:
        row = master.enqueue({"task_id": "task-1"}, {"workspace_id": "task-1"},
                             {"workspace_dir": str(tmp_path / "one"), "dut_name": "DUT"})
        master.dispatch(launch)
        assert calls == ["task-1"]
        assert row["process_status"] == "failed"
        assert "waiting" in row["error"]
        assert not master.waiting_tasks()
    finally:
        assert master.close()


@pytest.mark.parametrize("role", ["single", "super"])
def test_headless_preparation_retry_archives_and_restarts_once(process_fixture, role):
    """Retry interrupted work without a transport, preserving its task and previous files."""
    from ucagent.util.workspace_identity import write_workspace_identity

    workspace, plugin, config = process_fixture
    cfg = Config({})
    master = MasterManagement(workspace, cfg)
    try:
        task = master.submit(_workflow_request(workspace, plugin, config, role))
        first_id = task["client_id"]
        partial = Path(task["workspace_dir"])
        write_workspace_identity(partial, role, "DUT", task_id=task["task_id"], workflow=task["workflow"])
        (partial / "unfinished").write_text("keep")
        task["process_status"] = "preparing"
        master.workspace_record(task["workspace_id"])["workflow_preparation"]["status"] = "preparing"
        master.flush()
    finally:
        assert master.close()

    owner = MasterManagement(workspace, cfg)
    try:
        request = {"task_id": task["task_id"], "submission_key": "retry", "retry_preparation": True,
                   "expected_client_id": first_id}
        with pytest.raises(StaleExecution):
            owner.retry_preparation({**request, "expected_client_id": "stale"})
        reason = "Cannot change agent_role" if role == "single" else "Unknown Super resume fields: agent_role"
        with pytest.raises(ValueError, match=reason):
            owner.retry_preparation({**request, "agent_role": "super" if role == "single" else "single"})
        assert partial.is_dir() and owner.task(task["task_id"])["client_id"] == first_id
        retry = owner.retry_preparation(request)
        assert retry["client_id"] != first_id and retry["task_id"] == task["task_id"]
        assert owner.retry_preparation(request)["client_id"] == retry["client_id"]
        assert len(owner.waiting_tasks()) == 1
        backup = Path(owner.db_dir) / "task_history" / task["task_id"] / first_id / "preparation"
        assert (backup / "unfinished").read_text() == "keep"
        assert owner.store.execution(task["task_id"], first_id)["process_status"] == "failed"
        owner.dispatch(pytest.fail)
        assert owner.preparation_jobs[task["task_id"]].done.wait(5)
        owner.refresh()
        assert (partial / "prepared.txt").read_text() == "prepared once"
        assert owner.workspace_record(task["workspace_id"])["workflow_preparation"]["status"] == "ready"
    finally:
        assert owner.close()


def test_queue_separates_super_limits_from_shared_resources():
    """A direct workflow can reserve a named resource without owning a Global session."""
    from ucagent.runtime.task_queue import TaskQueue

    policy = {"max_parallel_supers": 1, "resources": {"sim": 1}}
    direct = {"agent_role": "super", "execution_policy": policy}
    single = {"task_id": "task-1", "process_status": "running", "agent_role": "single",
              "resources": ["sim"], "owner_session_id": "session"}
    owned = {**direct, "owner_session_id": "session"}
    assert TaskQueue.capacity([single], owned)
    assert not TaskQueue.capacity([single], {**direct, "resources": ["sim"]})
    assert not TaskQueue.capacity([single], {**direct, "agent_role": "single", "resources": ["sim"]})
    other = {**direct, "task_id": "task-2", "process_status": "running"}
    assert not TaskQueue.capacity([other], direct)
    assert TaskQueue.capacity([other], owned)
    assert TaskQueue.capacity([other], {**direct, "agent_role": "single"})
    assert TaskQueue.capacity([other], direct, exclude="task-2")


def test_global_single_shares_the_queue_but_keeps_its_request_budget(process_fixture):
    """An orchestrated Single has a durable request association independent of role."""
    workspace, plugin, config = process_fixture
    master = MasterManagement(workspace, Config({}))
    try:
        request = _workflow_request(workspace, plugin, config)
        task = master.submit({**request, "profile": {}, **WorkflowSelection("single", "session", "request").task_fields()})
        assert task["agent_role"] == "single" and task["owner_session_id"] == "session"
        assert task["task_id"] == "task-1" and task["request_id"] == "request"
        assert master.submit({**request, "submission_key": "manual"})["task_id"] == "task-2"
    finally:
        assert master.close()


def test_removal_is_fenced_and_preserves_unfinished_files(process_fixture):
    """Remove an unused reservation and keep its history and any user files intact."""
    from ucagent.runtime.task_contracts import TaskNotFound

    workspace, plugin, config = process_fixture
    master = MasterManagement(workspace, Config({}))
    try:
        req = _workflow_request(workspace, plugin, config)
        row = master.submit({**req, "task_name": "reusable"})
        task_id, client_id = row["task_id"], row["client_id"]
        target = Path(row["workspace_dir"])
        target.mkdir()
        (target / "keep").write_text("original")
        with pytest.raises(StaleExecution):
            master.cancel_task(task_id, expected_client_id="older")
        row["process_status"] = "pending"
        with pytest.raises(StaleExecution, match="no longer queued"):
            master.cancel_task(task_id, expected_client_id=client_id)
        row["process_status"] = "waiting"
        master.cancel_task(task_id, expected_client_id=client_id)
        assert (target / "keep").read_text() == "original"
        assert master.store.execution(task_id, client_id)["client_id"] == client_id
        assert not master.waiting_tasks()
        assert not master.store.workspace_name_in_use("reusable")
        with pytest.raises(TaskNotFound):
            master.cancel_task(task_id, expected_client_id=client_id)
    finally:
        assert master.close()


@pytest.mark.parametrize("role", ["single", "super"])
def test_local_execution_uses_prepared_workspace_without_a_listener(process_fixture, role):
    """Run a real local child through the queue, checking identity and each log policy."""
    import os
    import sys

    workspace, plugin, config = process_fixture
    owner = MasterManagement(workspace, Config({}))
    processes = []

    def launch(req):
        row = owner.task(req["task_id"])
        row["cli_args_structured"]["launch_config"] = {"marker": "provided through descriptor"}
        row["resolved_command"] = [sys.executable, "-c", """
from pathlib import Path
import json, os, sys
assert Path("prepared.txt").read_text() == "prepared once"
if sys.argv[1] == "super":
    with os.fdopen(int(os.environ["UCAGENT_LAUNCH_CONFIG_FD"])) as stream:
        assert json.load(stream)["marker"] == "provided through descriptor"
print("prepared child")
print("child diagnostic", file=sys.stderr)
sys.exit(2)
""", role]
        process = owner.start_local_process(row, os.environ.copy())
        row.update(pid=process.pid, process_status="running")
        processes.append(process)

    try:
        task = owner.submit(_workflow_request(workspace, plugin, config, role))
        owner.dispatch(launch)
        assert owner.preparation_jobs[task["task_id"]].done.wait(5)
        owner.refresh()
        owner.dispatch(launch)
        assert len(processes) == 1, task.get("error")
        assert processes[0].wait(timeout=5) == 2
        if role == "super":
            runtime = owner.task_runtime[task["task_id"]]
            runtime["stdout_thread"].join(5)
            assert "prepared child" in runtime["stdout_log"].snapshot()
        owner.refresh()
        assert not owner.task_runtime
        assert task["process_status"] == "failed" and task["exit_code"] == 2
        assert task["finished_at"] is not None
        if role == "super":
            assert task["evidence_status"] == "missing"
            assert task["task_outcome"] == "failed"
            assert owner.store.execution(task["task_id"], task["client_id"])["exit_code"] == 2
            assert "child diagnostic" in task["launch_error"]
            assert task["launch_error"] == task["error"] == "child diagnostic"
            assert task["failure"]["phase"] == "startup"
            assert "not reported" in task["evidence_error"]
        else:
            assert "prepared child" in Path(task["stdout_log_path"]).read_text()
            assert "child diagnostic" in Path(task["stderr_log_path"]).read_text()
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        assert owner.close()


def test_process_group_and_execution_identity_guard_log_draining(tmp_path, monkeypatch):
    """Do not free a new client's slot or finish while descendants still own the workspace."""
    from types import SimpleNamespace

    owner = MasterManagement(tmp_path, Config({}))
    try:
        task = owner.create_task_record({"task_id": "task-1", "client_id": "new"})
        task.update(process_status="running", pid=12345)
        owner.task_runtime["task-1"] = {"process": SimpleNamespace(poll=lambda: 0)}
        monkeypatch.setattr(owner, "process_group_alive", lambda pid: True)
        owner.refresh()
        assert task["process_status"] == "running" and owner.active_task_count() == 1
        monkeypatch.setattr(owner, "process_group_alive", lambda pid: False)
        owner.drain_execution({**task, "client_id": "old"})
        assert task["process_status"] == "running" and owner.task_runtime
        owner.refresh()
        assert task["process_status"] == "stopped" and task["exit_code"] == 0
        assert not owner.task_runtime and not owner.active_task_count()
    finally:
        assert owner.close()


@pytest.mark.parametrize("role", ["single", "super"])
def test_headless_dispatch_rechecks_prepared_task_identity(process_fixture, role):
    """Losing readiness while queued must prevent either executor from being started."""
    from ucagent.util.workspace_identity import write_workspace_identity

    workspace, plugin, config = process_fixture
    owner = MasterManagement(workspace, Config({}))
    launches = []
    try:
        task = owner.submit(_workflow_request(workspace, plugin, config, role))
        owner.dispatch(pytest.fail)
        assert owner.preparation_jobs[task["task_id"]].done.wait(5)
        owner.refresh()
        write_workspace_identity(task["workspace_dir"], role, "DUT", task_id=task["task_id"],
                                 workflow=task["workflow"], prepared=False)
        owner.dispatch(lambda req: launches.append(req["task_id"]))
        assert not launches
        assert task["process_status"] == "failed" and "identity" in task["error"].lower()
    finally:
        assert owner.close()


@pytest.mark.parametrize("role", ["single", "super"])
def test_admission_and_retry_reject_a_conflicting_workflow_mode(process_fixture, role):
    """A client cannot use a mode override to repurpose a task or its checkpoints."""
    workspace, plugin, config = process_fixture
    owner = MasterManagement(workspace, Config({}))
    try:
        req = _workflow_request(workspace, plugin, config, role)
        mode = workflow_mode(role)
        conflicting = "multi" if mode == "single" else "single"
        with pytest.raises(ValueError, match="mode"):
            owner.submit({**req, "agent_mode": conflicting})
        task = owner.submit({**req, "agent_mode": mode})
        assert task["task_id"] == "task-1"
        owner.stop_task(task["task_id"], expected_client_id=task["client_id"],
                        shutdown=pytest.fail, terminate=pytest.fail)
        retry = {"task_id": task["task_id"], "expected_client_id": task["client_id"],
                 "retry_preparation": True, "submission_key": "next"}
        with pytest.raises(ValueError, match="mode"):
            owner.retry_preparation({**retry, "agent_mode": conflicting})
        new = owner.retry_preparation(retry)
        owner.dispatch(pytest.fail)
        assert owner.preparation_jobs[task["task_id"]].done.wait(5)
        owner.refresh()

        def launch(request):
            owner.task(request["task_id"])["process_status"] = "running"

        owner.dispatch(launch)
        assert new["process_status"] == "running"
    finally:
        assert owner.close()


def test_open_root_without_loading_any_frontend(tmp_path):
    """A fresh Python interpreter can manage a root when UI imports are unavailable."""
    import subprocess
    import sys

    script = """
import sys
from pathlib import Path

class ExcludeFrontends:
    def find_spec(self, fullname, path=None, target=None):
        for name in ('ucagent.interfaces', 'ucagent.launcher', 'fastapi', 'starlette', 'uvicorn', 'textual'):
            if fullname == name or fullname.startswith(name + '.'):
                raise AssertionError('Unexpected frontend dependency: ' + fullname)

sys.meta_path.insert(0, ExcludeFrontends())
from ucagent.runtime.management import MasterManagement
from ucagent.util.config import Config
owner = MasterManagement(sys.argv[1], Config({}))
try:
    assert owner.waiting_tasks() == [] and owner.active_task_count() == 0
    assert not (Path(owner.db_dir) / 'connection.json').exists()
finally:
    assert owner.close()
"""
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path)], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("role", ["single", "super"])
def test_offline_relaunch_keeps_identity_history_and_rejects_stale_controls(process_fixture, role):
    """An execution can be replaced under the writer lease without a web adapter."""
    workspace, plugin, config = process_fixture
    master = MasterManagement(workspace, Config({}))
    runs = []

    def launch(req):
        task = master.task(req["task_id"])
        task.update(process_status="running")
        runs.append(task["client_id"])

    try:
        first = master.submit(_workflow_request(workspace, plugin, config, role))
        task_id, client = first["task_id"], first["client_id"]
        master.dispatch(launch)
        assert master.preparation_jobs[task_id].done.wait(5)
        master.refresh()
        master.dispatch(launch)
        request = {"task_id": task_id, "expected_client_id": client, "submission_key": "resume"}
        with pytest.raises(ValueError, match="running task"):
            master.relaunch(request)
        master.stop_task(task_id, expected_client_id=client, shutdown=pytest.fail,
                         terminate=lambda task, force: None)
        master.record_exit(first, 0)
        master.flush()
        assert master.relaunch_status(task_id=task_id)["can_relaunch"]
        second = master.relaunch(request)
        assert second["workspace_dir"] == first["workspace_dir"]
        assert second["client_id"] != client and second["process_status"] == "waiting"
        assert master.relaunch(request)["client_id"] == second["client_id"]
        assert master.store.execution(task_id, client)["process_status"] == "stopped"
        master.dispatch(launch)
        assert runs == [client, second["client_id"]]
        with pytest.raises(StaleExecution):
            master.stop_task(task_id, expected_client_id=client, shutdown=pytest.fail, terminate=pytest.fail)
        with pytest.raises(StaleExecution):
            master.relaunch({**request, "submission_key": "stale"})
        assert master.task(task_id)["process_status"] == "running"
    finally:
        assert master.close()


def test_submission_source_cannot_bypass_policy_or_worker_validation(process_fixture):
    """A display label or caller-provided preview cannot authorize private declarations or a retry."""
    workspace, plugin, config = process_fixture
    cfg = Config({'management': {'catalog': {'allowed_workflows': ['multi-evidence:verify']}}})
    owner = MasterManagement(workspace, cfg)
    try:
        req = {**_workflow_request(workspace, plugin, config), "submission_source": "web",
               "effective_settings": {"backend": "invented"}}
        forged = {**req, "execution_config": {"layers": [], "overrides": [{"global.agent.cmd_timeout": 1}]}}
        for operation in (owner.preview, owner.submit):
            with pytest.raises(ValueError, match="worker declarations"):
                operation(forged)
        task = owner.submit(req)
        assert task["task_id"] == "task-1"
        assert task["cli_args_structured"]["effective_settings"]["backend"] == "fixture_multi"
        owner.stop_task(task["task_id"], expected_client_id=task["client_id"],
                        shutdown=pytest.fail, terminate=pytest.fail)
        cfg.set_value("management.catalog.allowed_workflows", ["toffee-ut:ut"])
        retry = {"task_id": task["task_id"], "expected_client_id": task["client_id"],
                 "retry_preparation": True, "submission_key": "next"}
        with pytest.raises(ValueError, match="allowed_workflows"):
            owner.retry_preparation(retry)
        assert owner.task("task-1")["client_id"] == retry["expected_client_id"]
    finally:
        assert owner.close()


def test_local_orchestration_cannot_expand_configured_roots_via_web_picker(process_fixture):
    """Only a direct local operator or a validated browser selection may use this extra root."""
    source, plugin, config = process_fixture
    root = source.parent / "managed"
    cfg = Config({"management": {"workspace_roots": ["../approved"]}})
    owner = MasterManagement(root, cfg, launch_roots=[{"path": str(source)}])
    try:
        req = _workflow_request(source, plugin, config, "super")
        for local in (True, False):
            with pytest.raises(ValueError, match="allowed workspace root"):
                owner.preview(req, local_source=local)
        direct = _workflow_request(source, plugin, config)
        assert owner.preview(direct, local_source=True)["source_count"]
        assert owner.preview(direct)["source_count"]
        assert not owner.waiting_tasks()
    finally:
        assert owner.close()


@pytest.mark.parametrize("limit_kind", ["simulator", "max_parallel_supers"])
def test_master_restart_rechecks_queue_limits_before_dispatch(process_fixture, limit_kind):
    """Lowering management.resources or max_parallel_supers across a Master restart bounds recovered waiting tasks."""
    workspace, plugin, config = process_fixture
    initial_cfg = Config({"management": {"max_parallel_supers": 2, "resources": {"simulator": 2}}})
    owner = MasterManagement(workspace, initial_cfg)
    try:
        base = {
            **_workflow_request(workspace, plugin, config, "super"),
            "resources": ["simulator"],
            "execution_policy": {"max_parallel_supers": 2, "max_runs_per_request": 3, "resources": {"simulator": 2}},
        }
        first = owner.submit({**base, "submission_key": "sim-1"})
        second = owner.submit({**base, "submission_key": "sim-2"})
        # Mark both waiting tasks as already prepared so dispatch exercises execution limits directly.
        from ucagent.util.workspace_identity import write_workspace_identity
        for row in (first, second):
            owner.workspace_record(row["workspace_id"])["workflow_preparation"]["status"] = "ready"
            write_workspace_identity(Path(row["workspace_dir"]), "super", "DUT",
                                     task_id=row["task_id"], workflow="multi-evidence:verify", prepared=True)
        owner.flush()
    finally:
        assert owner.close()

    lowered = ({"max_parallel_supers": 2, "resources": {"simulator": 1}}
               if limit_kind == "simulator"
               else {"max_parallel_supers": 1, "resources": {"simulator": 2}})
    restarted = MasterManagement(workspace, Config({"management": lowered}))
    try:
        dispatched = []

        def fake_launch(req):
            dispatched.append(req["task_id"])
            restarted.task(req["task_id"])["process_status"] = "running"

        restarted.dispatch(fake_launch)
        assert dispatched == [first["task_id"]]
        assert restarted.task(first["task_id"])["process_status"] == "running"
        assert restarted.task(second["task_id"])["process_status"] == "waiting"

        restarted.task(first["task_id"])["process_status"] = "stopped"
        restarted.dispatch(fake_launch)
        assert dispatched == [first["task_id"], second["task_id"]]
        assert restarted.task(second["task_id"])["process_status"] == "running"
    finally:
        assert restarted.close()


def test_master_restart_blocks_removed_resource_and_preserves_stricter_caller_limit(process_fixture):
    """Removing a resource stops recovered tasks; raising root limits never weakens a stricter caller policy."""
    workspace, plugin, config = process_fixture
    owner = MasterManagement(workspace, Config({"management": {"max_parallel_supers": 2, "resources": {"simulator": 2}}}))
    try:
        base = {
            **_workflow_request(workspace, plugin, config, "super"),
            "resources": ["simulator"],
            "execution_policy": {"max_parallel_supers": 1, "max_runs_per_request": 3, "resources": {"simulator": 2}},
        }
        first = owner.submit({**base, "submission_key": "strict-1"})
        second = owner.submit({**base, "submission_key": "strict-2"})
        from ucagent.util.workspace_identity import write_workspace_identity
        for row in (first, second):
            owner.workspace_record(row["workspace_id"])["workflow_preparation"]["status"] = "ready"
            write_workspace_identity(Path(row["workspace_dir"]), "super", "DUT",
                                     task_id=row["task_id"], workflow="multi-evidence:verify", prepared=True)
        owner.flush()
    finally:
        assert owner.close()

    # Without simulator capacity in the restarted root, neither task can dispatch.
    no_sim = MasterManagement(workspace, Config({"management": {"max_parallel_supers": 3, "resources": {}}}))
    try:
        started = []
        no_sim.dispatch(lambda req: started.append(req["task_id"]))
        assert started == []
        assert [t["task_id"] for t in no_sim.waiting_tasks()] == [first["task_id"], second["task_id"]]
    finally:
        assert no_sim.close()

    # Raising root limits to 3 still respects the caller's stricter max_parallel_supers=1.
    raised = MasterManagement(workspace, Config({"management": {"max_parallel_supers": 3, "resources": {"simulator": 3}}}))
    try:
        started = []

        def fake_launch(req):
            started.append(req["task_id"])
            raised.task(req["task_id"])["process_status"] = "running"

        raised.dispatch(fake_launch)
        assert started == [first["task_id"]]
        assert raised.task(second["task_id"])["process_status"] == "waiting"
    finally:
        assert raised.close()
