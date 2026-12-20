"""Project identity, launch paths and shared CLI/Web workspace regressions."""
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch
from ucagent.util.persistence import DirectoryLease
from ucagent.util.project import allocate_task_id, declare_project, project_path, read_project, task_directory
from ucagent.util.config import Config, get_config
from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from test_multi_launch import process_fixture

ROOT = Path(__file__).resolve().parents[1]


def single_workspace(parent, dut="DUT", workflow="toffee-ut:ut", task_name=None):
    """Build a canonical Single task directory under a management root."""
    task_id = allocate_task_id(parent)
    root = task_directory(parent, task_id, dut, workflow, task_name)
    declare_project(root, "single", dut, task_id=task_id, workflow=workflow, task_name=task_name, prepared=True)
    return root


def test_project_default_and_identity(tmp_path, monkeypatch):
    """Defaults use the caller's directory and identities cannot change mode or DUT."""
    monkeypatch.chdir(tmp_path)
    assert project_path() == tmp_path / 'workspace'
    a = single_workspace(tmp_path)
    identity = read_project(a)
    assert declare_project(a, 'single', 'DUT', task_id=identity['task_id'],
                           workflow=identity['workflow']) == identity
    for mode, dut in [('multi', None), ('single', 'Other')]:
        with pytest.raises(ValueError):
            declare_project(a, mode, dut)
    (a / '.ucagent/project.json').write_text('{bad')
    with pytest.raises(ValueError):
            declare_project(a, 'single', 'DUT', task_id='task-1', workflow='toffee-ut:ut')
    assert (a / '.ucagent/project.json').read_text() == '{bad'


@pytest.mark.parametrize('mode', ['single', 'multi'])
def test_project_paths_and_exclusive_execution(tmp_path, monkeypatch, mode):
    """Two roots separate logs; the same root cannot start a second controller."""
    monkeypatch.chdir(tmp_path)
    config = tmp_path / 'config.yaml'
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: blank\n')
    for name in ('A', 'B'):
        project = (single_workspace(tmp_path, "DUT", "toffee-ut:ut", name) if mode == 'single'
                   else tmp_path / name)
        args = [str(project), 'DUT', '--agent-mode', mode, '--config', str(config), '--log']
        request = LaunchRequest(**parse_launch_options(get_args(args)))
        with ExitStack() as cleanup:
            prepared, _, _ = prepare_launch(request, cleanup=cleanup)
            expected = project if mode == 'single' else project / 'global'
            assert Path(prepared.workspace) == expected
            assert prepared.project_root == str(project)
            log = project / 'log' / ('global' if mode == 'multi' else '')
            assert (log / 'ucagent-log.log').is_file()
            assert (log / 'ucagent-msg.log').is_file()
            assert not (tmp_path / 'log').exists()
            assert read_project(project)['mode'] == mode
            with ExitStack() as second, pytest.raises(RuntimeError, match='active controller'):
                prepare_launch(request, cleanup=second)
        # Closing an instance releases the real project lock for either interface.
        lease = DirectoryLease(expected / '.ucagent/controller.lock')
        lease.close()


def test_master_uses_persistent_default_and_separate_control_state(tmp_path, monkeypatch):
    """The management process never writes a single project's execution checkpoint."""
    monkeypatch.chdir(tmp_path)
    request = LaunchRequest(**parse_launch_options(get_args(['--as-master'])))
    assert request.temporary_prefix is None
    prepared, _, _ = prepare_launch(request)
    assert prepared.project_root == str(tmp_path / 'workspace')
    assert Path(prepared.workspace) == tmp_path / 'workspace/.ucagent/master'
    assert read_project(tmp_path / 'workspace') is None


@pytest.fixture
def web_projects(tmp_path):
    """Serve authenticated project APIs using isolated management storage."""
    server = MasterApiServer(workspace=str(tmp_path / 'manager'), host='127.0.0.1', port=0, sock='',
        password='test-password', cfg=Config({'launch': {'file_browser_roots': [str(tmp_path)],
            'default_args': {'launch_mode': ['process']}}}))
    with TestClient(server._app) as client:
        client.auth = ('', 'test-password')
        yield server, client
    server.stop()


@pytest.mark.parametrize('mode', ['single', 'multi'])
def test_web_opens_cli_project_in_place(web_projects, tmp_path, mode):
    """Web and CLI share project identity and never add a wrapper task directory."""
    server, client = web_projects
    root = (single_workspace(tmp_path) if mode == 'single' else tmp_path / mode)
    if mode == 'multi':
        declare_project(root, mode)
    response = client.post('/api/projects', json={'workspace': str(root), 'mode': mode,
        'dut': 'DUT' if mode == 'single' else None,
        'application': 'toffee-ut:ut' if mode == 'single' else None})
    assert response.status_code == 200, response.text
    key = response.json()['project']['project_id']
    ws = server._get_workspace(key)
    assert ws['workspace_dir'] == ws['workspace_dir'] == str(root)
    req = server._normalized_launch_request({'workspace_id': key, 'dut_name': 'DUT'})
    _, prepared = server._validated_launch_context(req)
    command, _ = server._build_ucagent_command(req, prepared, {"host": "127.0.0.1", "port": 0, "password": "fixture"})
    assert str(root) in command and '--agent-mode' in command
    assert command[command.index('--agent-mode') + 1] == mode
    assert not (root / key).exists()
    assert client.get('/api/projects').json()['projects'][0]['mode'] == mode
    assert client.get('/projects/').status_code == 200
    execution = root / 'global' if mode == 'multi' else root
    lease = DirectoryLease(execution / '.ucagent/controller.lock')
    try:
        with pytest.raises(RuntimeError, match='active controller'):
            server._validated_launch_context(req)
    finally:
        lease.close()


def test_web_project_boundary_and_identity_errors(web_projects, tmp_path):
    """Malformed mode, path escapes and identity changes fail before launching."""
    _, client = web_projects
    for body in ({'workspace': '/outside-projects', 'mode': 'single'},
                 {'workspace': 'bad', 'mode': 'unknown'}, {'workspace': ''}):
        assert client.post('/api/projects', json=body).status_code == 400
    path = single_workspace(Path(web_projects[0].workspace), 'DUT')
    response = client.post('/api/projects', json={'workspace': str(path), 'mode': 'single', 'dut': 'DUT',
                                                   'application': 'toffee-ut:ut'})
    assert response.status_code == 200
    task_path = response.json()['project']['workspace']
    assert Path(task_path).name == 'task-1@DUT@toffee-ut@ut'
    assert client.post('/api/projects', json={'workspace': task_path, 'mode': 'multi'}).status_code == 400
    client.auth = ('', 'incorrect')
    assert client.post('/api/projects', json={'workspace': 'blocked', 'mode': 'single'}).status_code == 401


def test_web_starts_real_multi_project_and_preserves_cli_layout(process_fixture):
    """A Web project starts a real Global/Super/Sub and resumes the same project."""
    workspace, plugin, config = process_fixture
    source = workspace.parent / "external"
    source.mkdir()
    (workspace / "DUT.v").rename(source / "DUT.v")
    server = MasterApiServer(workspace=str(workspace), host='127.0.0.1', port=0, sock='',
        cfg=get_config(str(config), cfg_override=[{'launch.file_browser_roots': [str(workspace.parent)],
            'multi.global.policy.workspace_roots': [str(source)]}], workspace=str(workspace)))
    assert server.start()[0]
    try:
        project = server._open_project(str(workspace), 'multi')
        task = server._start_project(project['project_id'], {'dut_name': 'DUT',
            'task_name': 'Adder', 'preparation': {'marker': 'from Web'}, 'applications': ['multi-evidence:verify'], 'application_sources': [str(plugin)],
            'config': str(config), 'backend': 'fixture_multi', 'override': {'multi.global.policy.application_selectors': [str(plugin)]},
            'exit_on_completion': True})
        deadline = time.monotonic() + 55
        while time.monotonic() < deadline:
            server._refresh_task_states()
            if task['process_status'] in {'stopped', 'failed'}:
                break
            time.sleep(.1)
        assert task['process_status'] == 'stopped', server._task_public(task)
        assert task['exit_code'] == 0, Path(task['stderr_log_path']).read_text()[-5000:]
        assert (workspace / 'global/.ucagent/session.json').is_file()
        super_dir = workspace / 'task-1@DUT@multi-evidence@verify@Adder'
        assert (super_dir / 'out/result.txt').read_text() == 'evidence'
        assert (super_dir / 'prepared.txt').read_text() == 'from Web'
        with TestClient(server._app) as client:
            detail = client.get('/api/task/task-1', params={'include_logs': False})
            assert detail.status_code == 200
            assert detail.json()['task']['display_name'] == super_dir.name
            files = client.get('/api/workspace/task-1/files')
            assert files.status_code == 200
            assert 'out/result.txt' in {entry['path'] for entry in files.json()['files']}
        assert (workspace / '.ucagent/master_db/management.sqlite3').is_file()
        assert (workspace / 'log/global/ucagent-log.log').is_file()
        assert not (workspace / project['project_id']).exists()
        # Reopen through CLI using the exact same project and workflow evidence.
        command = [sys.executable, str(ROOT / 'ucagent.py'), str(workspace), 'DUT', '--agent-mode', 'multi',
            '--task-name', 'Adder', '--prepare-options', '{"marker":"from Web"}', '--application',
            'multi-evidence:verify', '--config', str(config), '--exit-on-completion',
            '--override', 'multi.global.policy.application_selectors=' + json.dumps([str(plugin)])]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=55)
        assert result.returncode == 0, result.stdout[-5000:] + result.stderr[-5000:]
        assert read_project(workspace)['mode'] == 'multi'
        outside = workspace.parent / "outside"
        outside.mkdir()
        rejection = subprocess.run([*command, '--override',
            'multi.global.policy.workspace_roots=' + json.dumps([str(outside)])],
            cwd=ROOT, capture_output=True, text=True, timeout=20)
        assert rejection.returncode != 0
        assert "source_workspace must be an existing directory inside the configured workspace roots" in rejection.stdout + rejection.stderr
    finally:
        for task in list(server._tasks.values()):
            if not server._task_is_finished(task):
                server._terminate_task(task)
        server.stop()


@pytest.mark.parametrize("modes", [("single", "single"), ("multi", "multi"), ("single", "multi")])
def test_real_web_projects_run_and_stop_independently(tmp_path, modes):
    """Each execution mode preserves project layout and independent process lifetime."""
    from ucagent.runtime.project_runs import registration
    config = tmp_path / 'offline.yaml'
    config.write_text('applications: []\ntemplate: null\nstage: []\n'
        'common:\n  agent:\n    backend:\n      key_name: blank\n    langfuse:\n      enable: false\n')
    server = MasterApiServer(workspace=str(tmp_path / 'manager'), host='127.0.0.1', port=0, sock='',
        cfg=Config({'launch': {'file_browser_roots': [str(tmp_path)], 'default_args': {'launch_mode': ['process']}},
                    'master_api': {'max_task_count': 4}}))
    assert server.start()[0]
    tasks = []
    try:
        for name, mode in zip(('A', 'B'), modes):
            source = tmp_path / name
            source.mkdir()
            if mode == 'single':
                source = single_workspace(Path(server.workspace), 'DUT')
            project = server._open_project(str(source), mode, 'DUT')
            tasks.append(server._start_project(project['project_id'], {'config': str(config),
                'backend': 'blank', 'loop': False, 'no_embed_tools': True}))
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            server._refresh_task_states()
            if all(task['cmd_api']['status'] == 'running' for task in tasks):
                break
            time.sleep(.1)
        assert all(task['cmd_api']['status'] == 'running' for task in tasks), [server._task_public(t) for t in tasks]
        assert tasks[0]['cmd_api']['port'] != tasks[1]['cmd_api']['port']
        for index, mode in enumerate(modes):
            root = Path(server._get_workspace(tasks[index]['workspace_id'])['workspace_dir'])
            execution = root if mode == 'single' else root / 'global'
            logs = root / 'log' if mode == 'single' else root / 'log/global'
            assert (execution / '.ucagent/ucagent_info.json').is_file()
            assert registration(root)["client_id"] == tasks[index]["client_id"]
            info = server._relaunch_status(task_id=tasks[index]["task_id"])["ucagent_info"]
            assert info["exists"] and Path(info["path"]) == execution / ".ucagent/ucagent_info.json"
            assert (logs / 'ucagent-log.log').is_file()
            if mode == 'multi':
                assert MasterTaskClient.discover(root) is not None
            assert not list(root.glob('task-*'))
            assert not (root / 'workspace').exists()
        with TestClient(server._app) as client:
            client.auth = ("", server.password)
            stopped = client.post(f"/api/task/{tasks[0]['task_id']}/stop",
                                  json={"expected_client_id": tasks[0]["client_id"]})
            assert stopped.status_code == 200, stopped.text
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            server._refresh_task_states()
            if server._task_is_finished(tasks[0]):
                break
            time.sleep(.1)
        assert server._task_is_finished(tasks[0])
        assert not server._task_is_finished(tasks[1])
        old = tasks[0]
        with TestClient(server._app) as client:
            client.auth = ("", server.password)
            task_events = client.get(f"/api/task/{old['task_id']}/events",
                                     params={"client_id": old["client_id"], "view": "console"}).json()
            project_events = client.get(f"/api/projects/{old['workspace_id']}/history/{old['client_id']}/events",
                                        params={"view": "console", "after": 0}).json()
            assert task_events["available"] and task_events["data"]
            assert task_events["data"] == project_events["data"]
        assert server._start_project(tasks[1]['workspace_id'], {})['client_id'] == tasks[1]['client_id']
        result = subprocess.run([sys.executable, str(ROOT / 'ucagent.py'), tasks[0]['workspace_dir'], 'DUT',
            '--agent-mode', modes[0], '--config', str(config), '--backend', 'blank', '--no-embed-tools', '--human'],
            cwd=ROOT, input='quit\n', capture_output=True, text=True, timeout=25)
        assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
        # Web resumes the same project after CLI exits and retains its saved launch choices.
        resumed = server._start_project(tasks[0]['workspace_id'], {'loop': False})
        tasks.append(resumed)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            server._refresh_task_states()
            if resumed['cmd_api']['status'] == 'running':
                break
            time.sleep(.1)
        assert resumed['cmd_api']['status'] == 'running', server._task_public(resumed)
        assert resumed['client_id'] != tasks[0]['client_id']
        assert resumed['workspace_id'] == tasks[0]['workspace_id']
        assert resumed['cli_args_structured']['config'] == str(config)
        assert resumed['cli_args_structured']['loop'] is False
        assert not server._task_is_finished(tasks[1])
    finally:
        for task in tasks:
            if not server._task_is_finished(task):
                server._terminate_task(task)
        server.stop()


def stopped_cli_single(root):
    """Publish a finished CLI run and its final snapshot without a Master registration."""
    from ucagent.runtime.project_runs import run_directory

    single = single_workspace(root)
    task_id = read_project(single)["task_id"]
    declare_project(single, "single", "DUT", task_id=task_id, workflow="toffee-ut:ut",
                    launch={"applications": ["toffee-ut:ut"]})
    client_id = "a" * 32
    run = run_directory(single, client_id)
    run.mkdir(parents=True)
    (run.parent / "owner.json").write_text(json.dumps({
        "workspace": str(single), "client_id": client_id, "role": "single"}))
    (run / "display.json").write_text(json.dumps({
        "task_id": task_id, "client_id": client_id, "final": True, "captured_at": time.time(),
        "stages": [{"is_completed": True, "is_skipped": False}], "instructions": "private instructions"}))
    return single, client_id


def test_web_rechecks_cli_exit_before_the_next_monitor_poll(web_projects, tmp_path, monkeypatch):
    """Starting immediately after CLI exit must apply the new launch options."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, _ = web_projects
    single, client_id = stopped_cli_single(Path(server.workspace))
    project = server._open_project(str(single))
    task = server._create_task_record({"task_id": project["task_id"], "client_id": client_id,
                                       "workspace_id": project["project_id"], "workspace_dir": str(single)})
    task.update(observed=True, process_status="running", runtime_snapshot={}, cli_args_structured={"loop": True})
    monkeypatch.setattr(server, "_run_task_launch", lambda req: req)
    request = server._start_project(project["project_id"], {"loop": False})
    assert request["client_id"] != client_id
    assert request["loop"] is False
    assert server.store.execution(project["task_id"], client_id)["process_status"] == "stopped"


def test_dashboard_discovers_stopped_single_before_another_launch(tmp_path, monkeypatch):
    """A CLI Single is visible on the first page load alongside an earlier Super."""
    from master_workspace_fixture import reserve_workspace

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "manager"
    previous = MasterApiServer(workspace=str(root), cfg=Config({}))
    try:
        with TestClient(previous._app) as client:
            ws = reserve_workspace(previous)
            task = previous._create_task_record({"task_id": ws["task_id"], "client_id": "super",
                                                 "workspace_id": ws["workspace_id"]})
            super_root = Path(ws["workspace_dir"])
            declare_project(super_root, "super", "Adder", task_id=ws["task_id"], workflow="toffee-ut:ut", prepared=True)
            (super_root / ".ucagent/ucagent_info.json").write_text('{"stage_index": 0}')
            task.update(agent_role="super", process_status="stopped", workspace_dir=str(super_root))
            assert client.post("/api/register", json={"id": "super", "client_exit": True}).is_success
    finally:
        previous.stop()

    single, client_id = stopped_cli_single(root)
    (single / ".ucagent/ucagent_info.json").write_text('{"stage_index": 1}')

    server = MasterApiServer(workspace=str(root), cfg=Config({}))
    try:
        with TestClient(server._app) as client:
            page = client.get("/api/dashboard").json()
            assert page["count"] == 2 and page["unregistered_count"] == 1 and page["offline_count"] == 1
            rows = {row["task"]["task_id"]: row for row in page["rows"]}
            assert rows["task-1"]["agent"]["status"] == "exit"
            assert rows["task-1"]["task"]["completed_sub_workspace"] == super_root.name
            assert rows["task-2"]["task"]["completed_sub_workspace"] == single.name
            assert server.saved_task_status(str(single))[0] == "stopped"
            assert server.saved_task_status(str(root / "task-2@Other@toffee-ut@ut")) == (None, None)
            rejected = client.post("/api/projects", json={"workspace": str(super_root)})
            assert rejected.status_code == 400 and "Task page" in rejected.json()["detail"]
            visible = client.get("/api/dashboard?include_offline=false").json()
            assert [row["task"]["task_id"] for row in visible["rows"]] == ["task-2"]
            assert rows["task-2"]["agent"] is None
            assert rows["task-2"]["task"]["process_status"] == "stopped"
            assert rows["task-2"]["task"]["stages"] == [{"is_completed": True, "is_skipped": False}]
            assert "private instructions" not in json.dumps(page)
            assert client.get("/api/agents").json()["count"] == 1
            assert client.get(f"/api/agent/{client_id}").status_code == 404

            web = server._create_task_record({"task_id": allocate_task_id(root), "client_id": "web"})
            web["process_status"] = "running"
            assert client.post("/api/register", json={"id": "web"}).is_success
            page = client.get("/api/dashboard").json()
            assert sorted(row["task"]["task_id"] for row in page["rows"]) == ["task-1", "task-2", "task-3"]
            assert page["online_count"] == 1
    finally:
        server.stop()


def test_dashboard_pages_filter_tasks_and_independent_clients_together(web_projects):
    """Filter before pagination, keep external clients and never attach an archived heartbeat."""
    server, client = web_projects
    server.store.archive({"task_id": "task-1", "client_id": "old", "process_status": "stopped"})
    for number in range(1, 4):
        task = server._create_task_record({"task_id": f"task-{number}", "client_id": f"run-{number}",
                                           "dut_name": "Adder", "cmd_api": {"password": "private cmd value"}})
        task["process_status"] = "running" if number < 3 else "waiting"
    for name in ("old", "run-1", "independent", "self"):
        assert client.post("/api/register", json={"id": name, "host": "host-" + name}).is_success
    response = client.get("/api/dashboard")
    assert "private cmd value" not in response.text
    page = response.json()
    assert page["count"] == 4 and page["waiting_task_count"] == 1
    assert {row["agent"]["id"] for row in page["rows"] if row["agent"]} == {"run-1", "independent"}
    assert client.get("/api/dashboard?include_self=true").json()["count"] == 5
    assert client.get("/api/dashboard?client_status=online").json()["count"] == 2
    assert client.get("/api/dashboard?q=HOST-independent").json()["rows"][0]["task"] is None
    assert client.get("/api/dashboard?q=task-2").json()["rows"][0]["agent"] is None
    for number in (1, 2):
        page = client.get("/api/dashboard", params={"q": "ADD", "client_status": "unregistered",
            "page": number, "page_size": 1, "sort_by": "id", "sort_desc": False}).json()
        assert page["total_pages"] == 2 and page["count"] == 2
        assert [row["task"]["task_id"] for row in page["rows"]] == [f"task-{number + 1}"]
    assert client.get("/api/dashboard?sort_by=invalid").status_code == 422
    assert client.get("/api/dashboard?page_size=101").status_code == 422
    assert client.get("/api/agents").json()["count"] == 4
    assert client.delete("/api/agent/run-1?block_rejoin=false").is_success
    assert client.get("/api/dashboard?q=task-1").json()["rows"][0]["agent"] is None
    client.auth = None
    assert client.get("/api/dashboard").status_code == 401


def test_dashboard_matches_the_registered_client_without_reusing_history(web_projects):
    """A workspace match can supplement a missing heartbeat, never replace an exact one."""
    server, client = web_projects
    server.store.archive({"task_id": "task-1", "client_id": "previous", "registered_agent_id": "old"})
    task = server._create_task_record({"task_id": "task-1", "client_id": "current"})
    task.update(process_status="running", registered_agent_id="old")
    assert client.post("/api/register", json={"id": "old"}).is_success
    page = client.get("/api/dashboard").json()
    assert page["count"] == 1 and page["rows"][0]["agent"] is None

    task["registered_agent_id"] = "matched"
    assert client.post("/api/register", json={"id": "matched"}).is_success
    page = client.get("/api/dashboard").json()
    assert page["count"] == 1 and page["rows"][0]["agent"]["id"] == "matched"
    assert page["rows"][0]["task"]["client_id"] == "current"
    assert client.post("/api/register", json={"id": "current"}).is_success
    page = client.get("/api/dashboard").json()
    assert page["count"] == 1 and page["rows"][0]["agent"]["id"] == "current"


def test_relaunch_checks_the_process_behind_an_archived_heartbeat(web_projects, tmp_path, monkeypatch):
    """A newer CLI run cannot hide a live Web process or revive an exited one."""
    server, _ = web_projects
    root = single_workspace(tmp_path)
    project = server._open_project(str(root))
    ws = server._get_workspace(project["project_id"])
    task_id = ws["task_id"]
    server.store.archive({"task_id": task_id, "client_id": "web", "launch_mode": "process",
                          "process_status": "stopped", "workspace_dir": str(root)})
    server._tasks[task_id] = {"task_id": task_id, "client_id": "cli", "process_status": "stopped"}
    server._agents["web"] = {"id": "web", "last_seen": time.time(),
                             "extra": {"workspace": str(root), "pid": 1234}}
    live = {1234}
    monkeypatch.setattr("ucagent.interfaces.server.api_master.relaunch._is_pid_alive", live.__contains__)
    assert "agent 'web'" in server._relaunch_blockers(task_id, ws)[0]
    live.clear()
    assert server._relaunch_blockers(task_id, ws) == []
    server._agents["other"] = {"id": "other", "extra": {"workspace": str(root), "pid": 5678}}
    assert "agent 'other'" in server._relaunch_blockers(task_id, ws)[0]


def test_relaunch_preserves_config_driven_application_selection(web_projects, tmp_path, monkeypatch):
    """A Web request that left selection to its config must do so on restart too."""
    server, _ = web_projects
    root = single_workspace(tmp_path)
    config = tmp_path / "offline.yaml"
    config.write_text("applications: []\n")
    project = server._open_project(str(root))
    task = server._create_task_record({
        "task_id": project["task_id"], "workspace_id": project["project_id"],
        "workspace_dir": str(root), "cli_args_structured": {"config": str(config)},
    })
    task["process_status"] = "stopped"
    monkeypatch.setattr(server, "_run_task_launch", lambda req: req)
    request = server._start_project(project["project_id"], {})
    assert request["config"] == str(config)
    assert "applications" not in request


def test_web_reports_missing_project_without_hiding_other_projects(web_projects, tmp_path):
    """A damaged registered project has an explicit error, not an empty successful view."""
    _, client = web_projects
    roots = []
    for name in ('A', 'B'):
        source = tmp_path / name
        source.mkdir()
        source = single_workspace(Path(web_projects[0].workspace), 'DUT')
        response = client.post('/api/projects', json={'workspace': str(source), 'mode': 'single',
            'dut': 'DUT', 'application': 'toffee-ut:ut'})
        assert response.status_code == 200
        roots.append(response.json()['project']['workspace'])
    (Path(roots[0]) / '.ucagent/project.json').unlink()
    rows = client.get('/api/projects').json()['projects']
    assert len(rows) == 2
    assert next(row for row in rows if row['workspace'] == roots[0])['error']
    assert 'error' not in next(row for row in rows if row['workspace'] == roots[1])


def test_web_inherits_safe_cli_launch_selection(web_projects, tmp_path, monkeypatch):
    """Opening a CLI project retains its chosen config and workflow without copying secrets."""
    server, _ = web_projects
    root = single_workspace(tmp_path, workflow='toffee-ut:ut')
    config = tmp_path / 'cli.yaml'
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: blank\n')
    request = LaunchRequest(**parse_launch_options(get_args([str(root), 'DUT', '--config', str(config)])))
    prepare_launch(request)
    data = read_project(root)
    assert data['launch']['config'] == str(config)
    assert data['launch']['backend'] == 'blank'
    project = server._open_project(str(root))
    monkeypatch.setattr(server, '_run_task_launch', lambda req: req)
    received = server._start_project(project['project_id'], {})
    assert received['config'] == str(config) and received['applications'] == []


@pytest.mark.parametrize("plugin_root", ["../plugin", "{WORKSPACE}/../plugin"])
def test_web_resolves_applications_from_project_configuration(web_projects, process_fixture, plugin_root):
    """A local CLI workflow opens in Web without adding its plugin to the manager config."""
    server, _ = web_projects
    workspace, plugin, _ = process_fixture
    (workspace / '.ucagent').mkdir()
    (workspace / '.ucagent/setting.yaml').write_text('plugin:\n  search_paths: ' + json.dumps([plugin_root]) + '\n')
    project = server._open_project(str(workspace), 'multi')
    req = server._normalized_launch_request({'workspace_id': project['project_id'],
        'applications': ['multi-evidence:verify']})
    assert req['workflow'] == 'multi-evidence:verify'
    assert req['application_sources'] == [str(plugin / 'ucagent-plugin.toml')]


def test_global_sources_are_separate_from_project_storage(tmp_path, monkeypatch, web_projects):
    """Fresh projects discover launch-directory inputs and Web reopening preserves that root."""
    from ucagent.core.multi_agent.global_agent.duts import DUTCatalog
    monkeypatch.chdir(tmp_path)
    source = tmp_path / 'examples/Adder'
    source.mkdir(parents=True)
    (source / 'Adder.v').write_text('module Adder; endmodule')
    config = tmp_path / 'offline.yaml'
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: blank\n')
    for name in ('workspace', 'workspace_B'):
        root = tmp_path / name
        request = LaunchRequest(**parse_launch_options(get_args([
            str(root), '--agent-mode', 'multi', '--config', str(config)])))
        with ExitStack() as cleanup:
            prepared, _, _ = prepare_launch(request, cleanup=cleanup)
            roots = prepared.cfg.get_value('multi.global.policy.workspace_roots')
            catalog = DUTCatalog(root, roots)
            assert catalog.resolve('Adder', 'examples/Adder') == ('Adder', source)
            assert not (root / 'Adder').exists()
            assert (root / 'global').is_dir()
        assert read_project(root)['launch']['override']['multi.global.policy.workspace_roots'] == [str(tmp_path)]
    # Web execution starts with a different cwd, retaining the original source root.
    server, _ = web_projects
    project = server._open_project(str(tmp_path / 'workspace'), 'multi')
    monkeypatch.setattr(server, '_run_task_launch', lambda req: req)
    received = server._start_project(project['project_id'], {})
    assert received['override']['multi.global.policy.workspace_roots'] == [str(tmp_path)]
    monkeypatch.chdir(tmp_path / 'workspace')
    prepared, _, _ = prepare_launch(request)
    assert prepared.cfg.get_value('multi.global.policy.workspace_roots') == [str(tmp_path)]


def test_real_global_prepares_external_source_in_project(process_fixture):
    """No input is copied into a fresh project before Global launches its real Super/Sub."""
    workspace, plugin, config = process_fixture
    source = workspace.parent / 'examples/DUT'
    source.mkdir(parents=True)
    (workspace / 'DUT.v').rename(source / 'DUT.v')
    command = [sys.executable, str(ROOT / 'ucagent.py'), str(workspace), '--agent-mode', 'multi',
        '--config', str(config), '--exit-on-completion', '--no-embed-tools',
        '--override', 'multi.global.policy.application_selectors=' + json.dumps([str(plugin)]),
        '--override', 'multi.global.policy.allowed_workflows=["multi-evidence:verify"]',
        '--loop-msg', 'Verify examples/DUT using the evidence workflow']
    result = subprocess.run(command, cwd=workspace.parent, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-6000:]
    assert not (workspace / 'DUT.v').exists() and not (workspace / 'DUT').exists()
    assert (source / 'DUT.v').read_text() == 'module DUT; endmodule'
    assert (workspace / 'task-1@DUT@multi-evidence@verify/out/result.txt').read_text() == 'evidence'


def test_configured_source_roots_replace_launch_directory(tmp_path, monkeypatch):
    """An explicit source-root policy keeps launch-directory sources outside its scope."""
    from ucagent.core.multi_agent.global_agent.duts import DUTCatalog
    monkeypatch.chdir(tmp_path)
    root = tmp_path / 'workspace'
    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    outside = tmp_path / 'examples/Adder'
    outside.mkdir(parents=True)
    config = tmp_path / 'config.yaml'
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: blank\n')
    request = LaunchRequest(**parse_launch_options(get_args([str(root), '--agent-mode', 'multi',
        '--config', str(config), '--override', 'multi.global.policy.workspace_roots=' + json.dumps([str(allowed)])])))
    prepared, _, _ = prepare_launch(request)
    roots = prepared.cfg.get_value('multi.global.policy.workspace_roots')
    assert roots == [str(allowed)]
    with pytest.raises(ValueError, match='workspace roots'):
        DUTCatalog(root, roots).source(str(outside))


def test_master_observes_stops_and_reopens_cli_single_in_place(tmp_path, monkeypatch):
    """A CLI Single keeps its path and identity alongside the same-root Global."""
    from ucagent.runtime.project_runs import project_id, project_task_id, registration
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "workspace"
    single = single_workspace(root, dut="DUT", workflow="toffee-ut:ut", task_name="Adder")
    config = tmp_path / "offline.yaml"
    config.write_text("applications: []\ntemplate: null\nstage: []\ncommon:\n  agent:\n    backend:\n"
                      "      key_name: blank\n    langfuse:\n      enable: false\n")
    args = [sys.executable, str(ROOT / "ucagent.py"), str(single), "DUT", "--config", str(config),
            "--backend", "blank", "--no-embed-tools", "--export-cmd-api", "127.0.0.1:0"]
    log = tmp_path / "cli.log"
    server = MasterApiServer(workspace=str(root), host="127.0.0.1", port=0, sock="",
        cfg=Config({"launch": {"file_browser_roots": [], "default_args": {"launch_mode": ["process"]}}}))
    key = project_task_id(single)
    project_key = project_id(single)
    relaunched = None
    with log.open("w") as output:
        process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 25
            while not registration(single):
                assert process.poll() is None and time.monotonic() < deadline, log.read_text()
                time.sleep(.1)
            assert server.start()[0]
            server._open_project(".", "multi")
            server._discover_singles()
            client = MasterTaskClient.discover(root)
            from ucagent.launcher.launch import run_application
            request = LaunchRequest(**parse_launch_options(get_args([str(root), "--as-master"])))
            assert run_application(request) == 0
            assert MasterTaskClient.discover(root).url == client.url
            first = client.status(key)
            assert first["agent_role"] == "single" and first["process_status"] == "running"
            dashboard = client.request("GET", "/api/dashboard", params={"q": key})
            assert dashboard["count"] == 1 and dashboard["rows"][0]["agent"] is None
            current = dashboard["rows"][0]["task"]
            assert current["client_id"] == first["client_id"] and current["cmd_api"]["status"] == "running"
            assert server._active_task_count() == 0
            assert client.counts([str(root)], [])["active"] == 1
            client.single_command(key, first["client_id"], "workflow_message", "Review the next stage")
            client.stop_task(key, expected_client_id=first["client_id"])
            assert process.wait(timeout=15) == 0, log.read_text()
            server._discover_singles()
            assert client.task(key)["process_status"] == "stopped"
            relaunched = server._start_project(project_key, {"loop": False, "no_embed_tools": True})
            assert relaunched["client_id"] != first["client_id"]
            assert relaunched["agent_role"] == "single" and relaunched["workspace_dir"] == str(single)
            deadline = time.monotonic() + 25
            while relaunched["cmd_api"]["status"] != "running":
                server._refresh_task_states()
                assert time.monotonic() < deadline and not server._task_is_finished(relaunched), server._task_public(relaunched)
                time.sleep(.1)
            assert registration(single)["client_id"] == relaunched["client_id"]
            assert read_project(single)["mode"] == "single"
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            if relaunched and not server._task_is_finished(relaunched):
                server._terminate_task(relaunched, force=True)
            server.stop()


def test_reject_number_collisions_and_inconsistent_selectors(web_projects, tmp_path):
    """Registering a second root must never bind its project to another execution."""
    server, _ = web_projects
    a = server._open_project(str(single_workspace(tmp_path / "a")))
    with pytest.raises(ValueError, match="another project"):
        server._open_project(str(single_workspace(tmp_path / "b")))
    b = server._open_project(str(single_workspace(tmp_path / "a")))
    for left, right in ((a, b), (b, a)):
        with pytest.raises(ValueError, match="same task"):
            server._resolve_relaunch_target(task_id=left["task_id"], workspace_id=right["project_id"])


def test_concurrent_short_sequence_lock(tmp_path):
    """Concurrent allocation waits for other writers without relaxing controller leases."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=12) as pool:
        ids = list(pool.map(allocate_task_id, [tmp_path] * 12))
    assert set(ids) == {f"task-{i}" for i in range(1, 13)}


def test_reopen_inherits_workflow_and_root_settings(tmp_path):
    """Reopening Formal keeps its declared workflow and loads overrides in task order."""
    root = tmp_path / "manager"
    (root / ".ucagent").mkdir(parents=True)
    (root / ".ucagent/setting.yaml").write_text("runtime_options:\n  ut_workers: 7\n  ut_timeout: 741\n")
    def launch(path, *args):
        """Resolve a real CLI launch without running an Agent."""
        request = LaunchRequest(**parse_launch_options(get_args([str(path), "Adder", "--backend", "blank", *args])))
        with ExitStack() as cleanup:
            return prepare_launch(request, cleanup=cleanup)[0]
    prepared = launch(root, "--application", "formal:formal", "--source", str(ROOT / "examples/Adder"), "--prepare-only")
    target = Path(prepared.workspace)
    assert prepared.cfg.get_value("runtime_options.ut_workers") == 7
    (target / ".ucagent/setting.yaml").write_text("runtime_options:\n  ut_timeout: 816\n")
    resumed = launch(target)
    assert resumed.workflow_ref == "formal:formal" and resumed.cfg.get_value("runtime_options.ut_timeout") == 816
    with pytest.raises(ValueError, match="does not match"):
        launch(target, "--application", "toffee-ut:ut")
    assert read_project(target)["launch"]["applications"] == ["formal:formal"]
    source = tmp_path / "empty"
    source.mkdir()
    with pytest.raises(RuntimeError, match="preparation failed"):
        launch(root, "--application", "formal:formal", "--source", str(source), "--prepare-only")
    partial = next(root.glob("task-2@*"))
    with pytest.raises(ValueError, match="incomplete"):
        launch(partial)
    cfg = tmp_path / "empty.yaml"
    cfg.write_text("applications: []\ntemplate: null\nstage: []\n")
    with pytest.raises(ValueError, match="requires an application"):
        launch(root, "--source", str(source), "--prepare-only", "--config", str(cfg))


def test_deleted_single_stays_removed_until_new_execution(web_projects, monkeypatch, tmp_path):
    """Discovery must not resurrect the execution the operator just removed."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_projects
    single, old = stopped_cli_single(Path(server.workspace))
    key = read_project(single)["task_id"]
    server._discover_singles()
    assert client.delete(f"/api/task/{key}", params={"expected_client_id": old}).is_success
    server._discover_singles()
    assert client.get(f"/api/task/{key}").status_code == 404
    declare_project(server.workspace, "multi")
    assert client.post("/api/projects", json={"workspace": "."}).json()["project"]["mode"] == "multi"


def test_single_preserves_relative_management_plugin_roots(process_fixture, monkeypatch):
    """Load a local application from the management root before and after allocation."""
    root, plugin, _ = process_fixture
    (root / ".ucagent").mkdir()
    (root / ".ucagent/setting.yaml").write_text(
        f"plugin:\n  search_paths: [../{plugin.name}]\napplications: [multi-evidence:verify]\n")
    monkeypatch.chdir(root.parent)
    request = LaunchRequest(**parse_launch_options(get_args([
        str(root), "DUT", "--source", str(root), "--prepare-only", "--backend", "blank"])))
    with ExitStack() as cleanup:
        task = prepare_launch(request, cleanup=cleanup)[0]
    assert task.workflow_ref == "multi-evidence:verify"
    monkeypatch.chdir(task.workspace)
    request = LaunchRequest(**parse_launch_options(get_args([task.workspace, "DUT", "--backend", "blank"])))
    with ExitStack() as cleanup:
        resumed = prepare_launch(request, cleanup=cleanup)[0]
    assert resumed.workflow_ref == task.workflow_ref
    assert Path(resumed.plugins[0].source) == plugin / "ucagent-plugin.toml"


def test_prepared_local_task_blocks_external_import_before_discovery(web_projects, tmp_path):
    """An unregistered local directory still owns its task number."""
    server, client = web_projects
    local = single_workspace(Path(server.workspace))
    external = single_workspace(tmp_path / "foreign")
    response = client.post("/api/projects", json={"workspace": str(external)})
    assert response.status_code == 400 and "another project" in response.text
    assert server._open_project(str(local))["task_id"] == "task-1"


def test_in_place_adoption_keeps_primary_workflow(tmp_path, monkeypatch):
    """An explicit in-project workflow must not redirect subsequent resumes."""
    monkeypatch.chdir(tmp_path)
    target = single_workspace(tmp_path / "root", "Adder")
    (target / "ut_project/testbenches/adder/tests").mkdir(parents=True)
    (target / "ut_project/testbenches/adder/env.py").touch()
    (target / "ut_project/__init__.py").touch()
    (target / "Adder").mkdir()
    (target / "Adder/Adder.v").write_text("module Adder; endmodule")
    (target / "Adder/README.md").write_text("Adder")
    for extra, workflow in (([], "ut"), (["--application", "toffee-ut:adopt"], "adopt"), ([], "ut")):
        args = get_args([str(target), "Adder", "--backend", "blank", "--no-embed-tools", *extra])
        with ExitStack() as cleanup:
            task = prepare_launch(LaunchRequest(**parse_launch_options(args)), cleanup=cleanup)[0]
            assert task.workflow_ref == f"toffee-ut:{workflow}"
        assert read_project(target)["launch"]["applications"] == ["toffee-ut:ut"]


def test_import_reserves_number_before_local_allocation_and_after_restart(web_projects, tmp_path):
    """A foreign project reserves only its number, even across a Master restart."""
    server, _ = web_projects
    external = tmp_path / "external"
    first = single_workspace(external)
    second = single_workspace(external)
    local = Path(server.workspace)
    row = server._open_project(str(second))
    assert server._open_project(str(second)) == row
    assert allocate_task_id(local) == "task-1"
    with pytest.raises(ValueError, match="another project"):
        server._open_project(str(first))
    assert allocate_task_id(local) == "task-3"
    # Simulate an existing database created before imports reserved sequence IDs.
    (local / ".ucagent/task_sequence.json").write_text('{"last":1}')
    server._load_db()
    assert allocate_task_id(local) == "task-3"
    assert server._open_project(str(second)) == row


def test_concurrent_import_and_cli_reservation(web_projects, tmp_path):
    """A CLI reservation and a foreign import cannot both claim the first ID."""
    from concurrent.futures import ThreadPoolExecutor
    server, _ = web_projects
    external = single_workspace(tmp_path / "external")
    with ThreadPoolExecutor(max_workers=2) as pool:
        opened = pool.submit(server._open_project, str(external))
        allocated = pool.submit(allocate_task_id, server.workspace).result()
        if allocated == "task-1":
            with pytest.raises(ValueError, match="another project"):
                opened.result()
        else:
            assert allocated == "task-2"
            assert opened.result()["task_id"] == "task-1"


def test_relaunch_rejects_busy_or_missing_project_before_replacing_execution(web_projects, monkeypatch, tmp_path):
    """A stale Task page cannot replace a busy or missing project with a new execution."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_projects
    single, owner = stopped_cli_single(Path(server.workspace))
    server._discover_singles()
    body = {"task_id": read_project(single)["task_id"], "expected_client_id": owner}
    lease = DirectoryLease(single / ".ucagent/controller.lock")
    try:
        response = client.post("/api/relaunch", json=body)
        assert response.status_code == 409 and "active controller" in response.json()["detail"]
    finally:
        lease.close()
    (single / ".ucagent/project.json").unlink()
    response = client.post("/api/relaunch", json=body)
    assert response.status_code == 400 and "identity is missing" in response.json()["detail"]
    assert server._get_task(body["task_id"])["client_id"] == owner
