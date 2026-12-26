"""Workspace identity, launch paths and shared CLI/Web workspace regressions."""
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
from ucagent.util.workspace_identity import allocate_task_id, write_workspace_identity, workspace_path, read_workspace_identity, task_directory
from ucagent.util.config import Config, get_config
from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from test_multi_launch import process_fixture
from master_workspace_fixture import allocated_launch

ROOT = Path(__file__).resolve().parents[1]


def single_workspace(parent, dut="DUT", workflow="toffee-ut:ut", task_name=None):
    """Build a canonical Single task directory under a management root."""
    task_id = allocate_task_id(parent)
    root = task_directory(parent, task_id, dut, workflow, task_name)
    write_workspace_identity(root, "single", dut, task_id=task_id, workflow=workflow, task_name=task_name, prepared=True)
    return root


def test_workspace_default_and_identity(tmp_path, monkeypatch):
    """Defaults use the caller's directory and identities cannot change mode or DUT."""
    monkeypatch.chdir(tmp_path)
    assert workspace_path() == tmp_path / 'workspace'
    a = single_workspace(tmp_path)
    identity = read_workspace_identity(a)
    assert write_workspace_identity(a, 'single', 'DUT', task_id=identity['task_id'],
                           workflow=identity['workflow']) == identity
    for mode, dut in [('multi', None), ('single', 'Other')]:
        with pytest.raises(ValueError):
            write_workspace_identity(a, mode, dut)
    (a / '.ucagent/workspace.json').write_text('{bad')
    with pytest.raises(ValueError):
            write_workspace_identity(a, 'single', 'DUT', task_id='task-1', workflow='toffee-ut:ut')
    assert (a / '.ucagent/workspace.json').read_text() == '{bad'


@pytest.mark.parametrize('mode', ['single', 'multi'])
def test_workspace_paths_and_exclusive_execution(tmp_path, monkeypatch, mode):
    """Two roots separate logs; the same root cannot start a second controller."""
    monkeypatch.chdir(tmp_path)
    config = tmp_path / 'config.yaml'
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: langchain\n')
    for name in ('A', 'B'):
        project = (single_workspace(tmp_path, "DUT", "ucagent:yaml", name) if mode == 'single'
                   else tmp_path / name)
        args = [*(['global', '--root', str(project), '--ui', 'tui'] if mode == 'multi' else ['resume', '--path', str(project), '--dut', 'DUT']), '--config', str(config), '--log']
        request = LaunchRequest(**parse_launch_options(get_args(args)))
        with ExitStack() as cleanup:
            prepared, _, _ = prepare_launch(request, cleanup=cleanup)
            expected = project if mode == 'single' else project / 'global'
            assert Path(prepared.workspace) == expected
            assert prepared.launch_root == str(project)
            log = project / 'log' / ('global' if mode == 'multi' else '')
            assert (log / 'ucagent-log.log').is_file()
            assert (log / 'ucagent-msg.log').is_file()
            assert not (tmp_path / 'log').exists()
            assert read_workspace_identity(project)['kind'] == ('global' if mode == 'multi' else 'workflow')
            with ExitStack() as second, pytest.raises(RuntimeError, match='active controller'):
                prepare_launch(request, cleanup=second)
        # Closing an instance releases the real project lock for either interface.
        lease = DirectoryLease(expected / '.ucagent/controller.lock')
        lease.close()


def test_master_uses_persistent_default_and_separate_control_state(tmp_path, monkeypatch):
    """The management process never writes a single project's execution checkpoint."""
    monkeypatch.chdir(tmp_path)
    from ucagent.launcher.management import management_request
    request = management_request(get_args(["master"]))
    assert request.root == tmp_path / "workspace"
    assert not request.root.exists()
    assert read_workspace_identity(tmp_path / 'workspace') is None


@pytest.fixture
def web_master(tmp_path):
    """Serve authenticated task APIs using isolated management storage."""
    server = MasterApiServer(workspace=str(tmp_path / 'manager'), host='127.0.0.1', port=0, sock='',
        password='test-password', cfg=Config({'management': {'file_browser_roots': [str(tmp_path)]}, 'deployment': {'launch_mode': ['process']}}))
    with TestClient(server._app) as client:
        client.auth = ('', 'test-password')
        yield server, client
    server.stop()


def test_master_uses_only_its_management_root(web_master, tmp_path, monkeypatch):
    """External launch roots, links and Global controllers never become task entries."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_master
    root = Path(server.workspace)
    foreign, _ = stopped_cli_single(tmp_path / "external")
    (root / foreign.name).symlink_to(foreign, target_is_directory=True)
    write_workspace_identity(root, "global")
    server._discover_singles()
    assert not server._tasks and not server._workspaces
    assert 'href="/launch/"' in client.get("/").text
    assert client.get("/api/workspaces").json()["workspaces"] == []
    with pytest.raises(ValueError):
        server._resolve_relaunch_target(sub_workspace=foreign.name)
    assert not server._workspaces


def test_registration_validates_current_heartbeat_before_updating(web_master):
    server, client = web_master
    payload = {"id": "child", "client_exit": False, "terminal_api": {"port": 8123},
               "web_console": {"enabled": False, "port": 8124}}
    assert client.post("/api/register", json=payload).is_success
    for invalid in ({"unknown": True}, {"client_exit": 1}, {"force": "false"},
                    {"terminal_api": []}, {"web_console": {"enabled": 1}}, {"meta": []},
                    {"current_stage_index": "bad"}, {"total_stage_count": False},
                    {"exited_at": "bad"}, {"is_mission_complete": "false"}):
        assert client.post("/api/register", json={**payload, **invalid}).status_code == 400
    assert client.post("/api/register", json={"id": "child"}).is_success
    agent = server._agents["child"]
    assert agent["client_exit"] is False
    assert agent["web_console"]["enabled"] is False
    assert agent["terminal_api"]["port"] == 8123 and agent["terminal_api"]["enabled"] is True


def stopped_cli_single(root):
    """Publish a finished CLI run and its final snapshot while Master is offline."""
    from ucagent.runtime.executions import run_directory

    single = single_workspace(root)
    task_id = read_workspace_identity(single)["task_id"]
    write_workspace_identity(single, "single", "DUT", task_id=task_id, workflow="toffee-ut:ut",
                    launch={"applications": ["toffee-ut:ut"]})
    client_id = "a" * 32
    run = run_directory(single, client_id)
    run.mkdir(parents=True)
    (run.parent / "owner.json").write_text(json.dumps({
        "workspace": str(single), "client_id": client_id, "role": "single"}))
    (run / "display.json").write_text(json.dumps({
        "workspace_dir": str(single), "agent_role": "single",
        "task_id": task_id, "client_id": client_id, "final": True, "captured_at": time.time(),
        "stages": [{"is_completed": True, "is_skipped": False}], "instructions": "private instructions"}))
    return single, client_id


def test_web_rechecks_cli_exit_before_the_next_monitor_poll(web_master, tmp_path, monkeypatch):
    """Starting immediately after CLI exit must apply the new launch options."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, _ = web_master
    single, client_id = stopped_cli_single(Path(server.workspace))
    server._discover_singles()
    task = server._get_task("task-1")
    task.update(observed=True, process_status="running", runtime_snapshot={}, cli_args_structured={"loop": True})
    monkeypatch.setattr(server, "_run_task_launch", lambda req: req)
    request = server._run_relaunch({"task_id": "task-1", "expected_client_id": client_id, "loop": False})
    assert request["client_id"] != client_id
    assert request["loop"] is False
    assert server.store.execution("task-1", client_id)["process_status"] == "stopped"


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
            write_workspace_identity(super_root, "super", "Adder", task_id=ws["task_id"], workflow="toffee-ut:ut", prepared=True)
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
            visible = client.get("/api/dashboard?include_offline=false").json()
            assert {row["task"]["task_id"] for row in visible["rows"]} == {"task-1", "task-2"}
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


def test_dashboard_pages_separate_tasks_and_independent_clients(web_master):
    """Filter before pagination, keep external clients and never attach an archived heartbeat."""
    server, client = web_master
    server.store.archive({"task_id": "task-1", "client_id": "old", "process_status": "stopped"})
    for number in range(1, 4):
        task = server._create_task_record({"task_id": f"task-{number}", "client_id": f"run-{number}",
                                           "dut_name": "Adder", "cmd_api": {"password": "private cmd value"}})
        if number < 3:
            task["process_status"] = "running"
        else:
            server.queue.enqueue(task)
    for name in ("old", "run-1", "independent", "self"):
        assert client.post("/api/register", json={"id": name, "host": "host-" + name}).is_success
    response = client.get("/api/dashboard")
    assert "private cmd value" not in response.text
    page = response.json()
    assert page["count"] == 3 and page["waiting_task_count"] == 1
    assert {row["agent"]["id"] for row in page["rows"] if row["agent"]} == {"run-1"}
    assert client.get("/api/dashboard?scope=clients&include_self=true").json()["count"] == 2
    assert client.get("/api/dashboard?scope=clients&client_status=online").json()["count"] == 1
    assert client.get("/api/dashboard?scope=clients&q=HOST-independent").json()["rows"][0]["task"] is None
    assert client.get("/api/dashboard?q=task-2").json()["rows"][0]["agent"] is None
    for number in (1, 2, 3):
        page = client.get("/api/dashboard", params={"q": "ADD",
            "page": number, "page_size": 1, "sort_by": "id", "sort_desc": False}).json()
        assert page["total_pages"] == 3 and page["count"] == 3
        assert [row["task"]["task_id"] for row in page["rows"]] == [f"task-{number}"]
    assert client.get("/api/dashboard?sort_by=invalid").status_code == 422
    assert client.get("/api/dashboard?page_size=101").status_code == 422
    assert client.get("/api/agents").json()["count"] == 4
    assert client.delete("/api/agent/run-1?block_rejoin=false").status_code == 409
    assert client.get("/api/dashboard?q=task-1").json()["rows"][0]["agent"]["id"] == "run-1"
    assert client.delete("/api/agent/independent?block_rejoin=false").is_success
    assert client.get("/api/dashboard?scope=clients").json()["count"] == 0
    client.auth = None
    assert client.get("/api/dashboard").status_code == 401


def test_dashboard_matches_the_registered_client_without_reusing_history(web_master):
    """A workspace match can supplement a missing heartbeat, never replace an exact one."""
    server, client = web_master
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


def test_relaunch_checks_the_process_behind_an_archived_heartbeat(web_master, tmp_path, monkeypatch):
    """A newer CLI run cannot hide a live Web process or revive an exited one."""
    server, _ = web_master
    root = single_workspace(Path(server.workspace))
    ws = server._local_single(root, read_workspace_identity(root))
    task_id = ws["task_id"]
    server.store.archive({"task_id": task_id, "client_id": "web", "launch_mode": "process",
                          "process_status": "stopped", "workspace_dir": str(root)})
    server._tasks[task_id] = {"task_id": task_id, "client_id": "cli", "process_status": "stopped"}
    server._agents["web"] = {"id": "web", "last_seen": time.time(),
                             "extra": {"workspace": str(root), "pid": 1234}}
    live = {1234}
    monkeypatch.setattr("ucagent.runtime.management.continuation._pid_alive", live.__contains__)
    assert "agent 'web'" in server._relaunch_blockers(task_id, ws)[0]
    live.clear()
    assert server._relaunch_blockers(task_id, ws) == []
    server._agents["other"] = {"id": "other", "extra": {"workspace": str(root), "pid": 5678}}
    assert "agent 'other'" in server._relaunch_blockers(task_id, ws)[0]


def test_relaunch_preserves_config_driven_application_selection(web_master, tmp_path, monkeypatch):
    """A Web request that left selection to its config must do so on restart too."""
    server, _ = web_master
    root = single_workspace(Path(server.workspace))
    config = tmp_path / "offline.yaml"
    config.write_text("applications: []\n")
    ws = server._local_single(root, read_workspace_identity(root))
    task = server._create_task_record({
        "task_id": ws["task_id"], "workspace_id": ws["workspace_id"],
        "workspace_dir": str(root), "cli_args_structured": {"config": str(config)},
    })
    task["process_status"] = "stopped"
    monkeypatch.setattr(server, "_run_task_launch", lambda req: req)
    request = server._run_relaunch({"task_id": ws["task_id"]})
    assert request["config"] == str(config)
    assert "applications" not in request


def test_web_inherits_safe_cli_launch_selection(web_master, tmp_path, monkeypatch):
    """Opening a CLI project retains its chosen config and workflow without copying secrets."""
    server, _ = web_master
    root = single_workspace(Path(server.workspace), workflow='ucagent:yaml')
    config = tmp_path / 'cli.yaml'
    config.write_text('applications: []\nstage: [{name: inspect, desc: Inspect, task: [Read]}]\ncommon:\n  agent:\n    backend:\n      key_name: langchain\n')
    request = LaunchRequest(**parse_launch_options(get_args(['resume', '--path', str(root), '--dut', 'DUT', '--config', str(config)])))
    prepare_launch(request)
    data = read_workspace_identity(root)
    assert data['launch']['config'] == str(config)
    assert data['launch']['backend'] == 'langchain'
    ws = server._local_single(root, read_workspace_identity(root))
    monkeypatch.setattr(server, '_run_task_launch', lambda req: req)
    received = server._run_relaunch({"task_id": ws["task_id"]})
    assert received['config'] == str(config) and received['applications'] == []


@pytest.mark.parametrize("plugin_root", ["../../plugin", "{WORKSPACE}/../plugin"])
def test_web_resolves_applications_from_project_configuration(web_master, process_fixture, plugin_root):
    """A local CLI workflow opens in Web without adding its plugin to the manager config."""
    server, _ = web_master
    _, plugin, _ = process_fixture
    workspace = single_workspace(Path(server.workspace), workflow="multi-evidence:verify")
    (workspace.parent / "plugin").symlink_to(plugin, target_is_directory=True)
    (workspace / '.ucagent/setting.yaml').write_text('plugin:\n  search_paths: ' + json.dumps([plugin_root]) + '\n')
    ws = server._local_single(workspace, read_workspace_identity(workspace))
    req = server._normalized_launch_request({'workspace_id': ws["workspace_id"],
        'applications': ['multi-evidence:verify']})
    assert req['workflow'] == 'multi-evidence:verify'
    assert req['application_sources'] == [str(plugin / 'ucagent-plugin.toml')]


def test_global_sources_are_separate_from_workspace_storage(tmp_path, monkeypatch):
    """Global discovers launch-directory inputs and retains its source roots on restart."""
    from ucagent.core.orchestration.duts import DUTCatalog
    monkeypatch.chdir(tmp_path)
    source = tmp_path / 'examples/Adder'
    source.mkdir(parents=True)
    (source / 'Adder.v').write_text('module Adder; endmodule')
    config = tmp_path / 'offline.yaml'
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: langchain\n')
    for name in ('workspace', 'workspace_B'):
        root = tmp_path / name
        request = LaunchRequest(**parse_launch_options(get_args([
            'global', '--root', str(root), '--ui', 'tui', '--config', str(config)])))
        with ExitStack() as cleanup:
            prepared, _, _ = prepare_launch(request, cleanup=cleanup)
            roots = prepared.cfg.get_value('management.workspace_roots')
            catalog = DUTCatalog(root, roots)
            assert catalog.resolve('Adder', 'examples/Adder') == ('Adder', source)
            assert not (root / 'Adder').exists()
            assert (root / 'global').is_dir()
        assert read_workspace_identity(root)['launch']['workspace_roots'] == [str(tmp_path)]
    monkeypatch.chdir(tmp_path / 'workspace')
    prepared, _, _ = prepare_launch(request)
    assert prepared.cfg.get_value('management.workspace_roots') == [str(tmp_path)]


def test_real_global_prepares_external_source_in_project(process_fixture):
    """No input is copied into a fresh project before Global launches its real Super/Sub."""
    workspace, plugin, config = process_fixture
    source = workspace.parent / 'examples/DUT'
    source.mkdir(parents=True)
    (workspace / 'DUT.v').rename(source / 'DUT.v')
    command = [sys.executable, str(ROOT / 'ucagent.py'), 'global', '--root', str(workspace),
        '--config', str(config), '--exit-on-completion', '--embed-tools', 'off',
        '--override', 'management.catalog.application_selectors=' + json.dumps([str(plugin)]),
        '--override', 'management.catalog.allowed_workflows=["multi-evidence:verify"]',
        '--message', 'Verify examples/DUT using the evidence workflow']
    result = subprocess.run(command, cwd=workspace.parent, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-6000:]
    assert not (workspace / 'DUT.v').exists() and not (workspace / 'DUT').exists()
    assert (source / 'DUT.v').read_text() == 'module DUT; endmodule'
    assert (workspace / 'task-1@DUT@multi-evidence@verify/out/result.txt').read_text() == 'evidence'


def test_configured_source_roots_replace_launch_directory(tmp_path, monkeypatch):
    """An explicit source-root policy keeps launch-directory sources outside its scope."""
    from ucagent.core.orchestration.duts import DUTCatalog
    monkeypatch.chdir(tmp_path)
    root = tmp_path / 'workspace'
    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    outside = tmp_path / 'examples/Adder'
    outside.mkdir(parents=True)
    config = tmp_path / 'config.yaml'
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: langchain\n')
    request = LaunchRequest(**parse_launch_options(get_args(['global', '--root', str(root), '--ui', 'tui',
        '--config', str(config), '--override', 'management.workspace_roots=' + json.dumps([str(allowed)])])))
    prepared, _, _ = prepare_launch(request)
    roots = prepared.cfg.get_value('management.workspace_roots')
    assert roots == [str(allowed)]
    with pytest.raises(ValueError, match='workspace roots'):
        DUTCatalog(root, roots).source(str(outside))


def test_master_stops_and_reopens_cli_single_in_place(tmp_path, monkeypatch):
    """Master owns the first execution, preview and every continuation of the same YAML task."""
    from test_runtime_cli import cli_command, run_cli
    from ucagent.runtime.executions import execution_owner
    from ucagent.launcher.master import ensure_master
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "workspace"
    root.mkdir()
    args = cli_command(root, human=True) + ["--loop", "--exit-on-completion"]
    key = "task-1"
    log = tmp_path / "cli.log"
    with log.open("w") as output:
        process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=output)
        client = None
        try:
            deadline = time.monotonic() + 100
            while process.poll() is None and time.monotonic() < deadline:
                client = MasterTaskClient.discover(root)
                first = next(client.tasks(), None) if client else None
                if first and first["cmd_api"]["status"] == "running":
                    break
                time.sleep(.2)
            else:
                pytest.fail(log.read_text())
            assert ensure_master(root).generation == client.generation
            assert MasterTaskClient.discover(root).url == client.url
            first = client.task(key)
            single = root / "task-1@DUT@ucagent@yaml"
            assert first["agent_role"] == "single" and first["process_status"] == "running"
            assert first["workspace_dir"] == str(single)
            dashboard = client.request("GET", "/api/dashboard", params={"q": key})
            assert dashboard["count"] == 1 and dashboard["rows"][0]["task"]["client_id"] == first["client_id"]
            assert client.counts([str(root)], [])["active"] == 1
            client.single_command(key, first["client_id"], "workflow_message", "Review the next stage")
            client.stop_task(key, expected_client_id=first["client_id"])
            assert process.wait(timeout=30) != 0, log.read_text()
            assert client.task(key)["process_status"] == "stopped"
            command = [*args[:2], "resume", key, "--root", str(root), "--no-loop", "--embed-tools", "off"]
            preview = run_cli([*command, "--preview"])
            assert preview.returncode == 0, preview.stderr
            assert json.loads(preview.stdout)["workflow"] == "ucagent:yaml"
            assert client.task(key)["client_id"] == first["client_id"]
            restart = run_cli(command)
            assert restart.returncode == 0, restart.stderr
            relaunched = json.loads(restart.stdout)
            assert relaunched["client_id"] != first["client_id"]
            assert relaunched["workspace_dir"] == str(single)
            deadline = time.monotonic() + 90
            while client.task(key)["cmd_api"]["status"] != "running":
                assert time.monotonic() < deadline and client.task(key)["process_status"] not in {"failed", "stopped"}, client.task(key).get("error")
                time.sleep(.2)
            assert execution_owner(single)["client_id"] == relaunched["client_id"]
            assert read_workspace_identity(single)["agent_mode"] == "single"
        finally:
            if client:
                for row in client.tasks():
                    if row["process_status"] not in {"stopped", "failed"}:
                        client.stop_task(row["task_id"], expected_client_id=row["client_id"])
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def test_reject_inconsistent_workspace_selectors(web_master):
    """Resume cannot combine workspace and task IDs from different local tasks."""
    server, _ = web_master
    for _ in range(2):
        root = single_workspace(Path(server.workspace))
        server._local_single(root, read_workspace_identity(root))
    with pytest.raises(ValueError, match="same task"):
        server._resolve_relaunch_target(task_id="task-1", workspace_id="task-2")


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
    (root / ".ucagent/setting.yaml").write_text("management:\n  task_defaults:\n    vmanager:\n      checker_repeat_failures: 7\n")
    def launch(path, *args, source=None):
        """Resolve a real CLI launch without running an Agent."""
        request = LaunchRequest(**parse_launch_options(get_args(["run", str(source), "--root", str(path), "--dut", "Adder", "--backend", "langchain", *args] if source else ["resume", "--path", str(path), "--dut", "Adder", "--backend", "langchain", *args])))
        with ExitStack() as cleanup:
            return prepare_launch(allocated_launch(request), cleanup=cleanup)[0]
    prepared = launch(root, "--app", "formal:formal", source=ROOT / "examples/Adder")
    target = Path(prepared.workspace)
    assert prepared.cfg.get_value("vmanager.checker_repeat_failures") == 7
    (target / ".ucagent/setting.yaml").write_text("vmanager:\n  checker_repeat_failures: 16\n")
    resumed = launch(target)
    assert resumed.workflow_ref == "formal:formal" and resumed.cfg.get_value("vmanager.checker_repeat_failures") == 16
    with pytest.raises(ValueError, match="does not match"):
        launch(target, "--app", "toffee-ut:ut")
    assert read_workspace_identity(target)["launch"]["applications"] == ["formal:formal"]
    source = tmp_path / "empty"
    source.mkdir()
    with pytest.raises(RuntimeError, match="preparation failed"):
        launch(root, "--app", "formal:formal", source=source)
    partial = next(root.glob("task-2@*"))
    with pytest.raises(ValueError, match="incomplete"):
        launch(partial)
    cfg = tmp_path / "empty.yaml"
    cfg.write_text("applications: []\ntemplate: null\nstage: []\n")
    yaml_task = launch(root, "--config", str(cfg), source=source)
    assert yaml_task.workflow_ref == "ucagent:yaml"


def test_deleted_single_stays_removed_after_discovery(web_master, monkeypatch, tmp_path):
    """Discovery must not resurrect the execution the operator just removed."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_master
    single, old = stopped_cli_single(Path(server.workspace))
    key = read_workspace_identity(single)["task_id"]
    server._discover_singles()
    assert client.delete(f"/api/task/{key}", params={"expected_client_id": old, "permanent": True}).is_success
    assert not single.exists()
    server._discover_singles()
    assert client.get(f"/api/task/{key}").status_code == 404
    write_workspace_identity(server.workspace, "global")
    server._discover_singles()
    assert not server._tasks


def test_single_preserves_relative_management_plugin_roots(process_fixture, monkeypatch):
    """Load a local application from the management root before and after allocation."""
    root, plugin, _ = process_fixture
    (root / ".ucagent").mkdir()
    (root / ".ucagent/setting.yaml").write_text(
        f"plugin:\n  search_paths: [../../{plugin.name}]\napplications: [multi-evidence:verify]\n")
    monkeypatch.chdir(root.parent)
    request = LaunchRequest(**parse_launch_options(get_args([
        "run", str(root), "--root", str(root), "--dut", "DUT", "--backend", "langchain"])))
    with ExitStack() as cleanup:
        task = prepare_launch(allocated_launch(request), cleanup=cleanup)[0]
    assert task.workflow_ref == "multi-evidence:verify"
    monkeypatch.chdir(task.workspace)
    request = LaunchRequest(**parse_launch_options(get_args(["resume", "--path", task.workspace, "--dut", "DUT", "--backend", "langchain"])))
    with ExitStack() as cleanup:
        resumed = prepare_launch(request, cleanup=cleanup)[0]
    assert resumed.workflow_ref == task.workflow_ref
    for launch in (task, resumed):
        sources = [Path(item.source) for item in launch.plugins if item.plugin.name == "multi-evidence"]
        assert sources == [plugin / "ucagent-plugin.toml"]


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
    for extra, workflow in (([], "ut"), (["--app", "toffee-ut:adopt"], "adopt"), ([], "ut")):
        args = get_args(["resume", "--path", str(target), "--dut", "Adder", "--backend", "langchain", "--embed-tools", "off", *extra])
        with ExitStack() as cleanup:
            task = prepare_launch(LaunchRequest(**parse_launch_options(args)), cleanup=cleanup)[0]
            assert task.workflow_ref == f"toffee-ut:{workflow}"
        assert read_workspace_identity(target)["launch"]["applications"] == ["toffee-ut:ut"]


def test_relaunch_rejects_busy_or_missing_project_before_replacing_execution(web_master, monkeypatch, tmp_path):
    """A stale Task page cannot replace a busy or missing project with a new execution."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_master
    single, owner = stopped_cli_single(Path(server.workspace))
    server._discover_singles()
    body = {"task_id": read_workspace_identity(single)["task_id"], "expected_client_id": owner}
    lease = DirectoryLease(single / ".ucagent/controller.lock")
    try:
        response = client.post("/api/relaunch", json=body)
        assert response.status_code == 409 and "active controller" in response.json()["detail"]
    finally:
        lease.close()
    (single / ".ucagent/workspace.json").unlink()
    response = client.post("/api/relaunch", json=body)
    assert response.status_code == 400 and "identity is missing" in response.json()["detail"]
    assert server._get_task(body["task_id"])["client_id"] == owner


def test_first_discovery_retains_offline_execution_history(web_master, tmp_path, monkeypatch):
    """Show prior executions of the same task without attaching a reused path or another task."""
    from ucagent.runtime.executions import run_directory
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_master
    root, owner = stopped_cli_single(Path(server.workspace))
    identity = read_workspace_identity(root)
    for suffix, task_id, captured in (("b", "task-1", time.time()), ("c", "task-2", time.time()),
                                      ("d", "task-1", identity["created_at"] - 10)):
        directory = run_directory(root, suffix * 32)
        directory.mkdir()
        (directory / "display.json").write_text(json.dumps({
            "workspace_dir": str(root), "task_id": task_id, "client_id": suffix * 32, "agent_role": "single",
            "captured_at": captured, "readonly": True, "partial": True}))
    server._discover_singles()
    server._discover_singles()
    history = client.get("/api/task/task-1/history").json()["history"]
    assert {item["client_id"] for item in history} == {owner, "b" * 32}
    detail = client.get("/api/task/task-1").json()["task"]
    assert "private instructions" not in json.dumps(detail)
    assert detail["client_id"] == owner
    assert detail["actions"]["resume"] and "progress" not in detail["actions"]
    assert client.get(detail["actions"]["history"]).status_code == 200
    assert server.store.execution("task-1", "b" * 32)["runtime_snapshot"]["partial"]


def test_reading_resume_status_does_not_reserve_prepared_workspace(web_master):
    server, client = web_master
    root = single_workspace(Path(server.workspace))
    response = client.get("/api/relaunch/status", params={"sub_workspace": root.name})
    assert response.status_code == 200, response.text
    assert not server._workspaces and not server._tasks


def test_workflow_resume_blocker_keeps_the_previous_execution(web_master, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_master
    root, owner = stopped_cli_single(Path(server.workspace))
    write_workspace_identity(root, "single", "DUT", task_id="task-1", workflow="toffee-ut:ut",
                             resume_blocker="Start a fresh task.")
    server._discover_singles()
    actions = client.get("/api/task/task-1").json()["task"]["actions"]
    assert actions["blockers"] == ["Start a fresh task."]
    assert "history" in actions and "resume" not in actions
    response = client.post("/api/relaunch", json={"task_id": "task-1", "expected_client_id": owner})
    assert response.status_code == 400 and "Start a fresh task." in response.text
    assert server._get_task("task-1")["client_id"] == owner


def test_managed_single_archives_each_exit_and_recovers_after_restart(web_master, tmp_path, monkeypatch):
    """Keep Web launch metadata and the exact display, including an exit missed by the monitor."""
    from ucagent.runtime.executions import run_directory

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_master
    root, first = stopped_cli_single(Path(server.workspace))
    server._local_single(root, read_workspace_identity(root))
    for index, current in enumerate([first, "b" * 32], 1):
        run = run_directory(root, current)
        run.mkdir(exist_ok=True)
        (run.parent / "owner.json").write_text(json.dumps({
            "workspace": str(root), "client_id": current, "role": "single"}))
        (run / "display.json").write_text(json.dumps({
            "workspace_dir": str(root), "task_id": "task-1", "client_id": current, "agent_role": "single", "final": True,
            "captured_at": time.time(), "stages": [{"name": current}], "instructions": "private instructions"}))
        server._tasks["task-1"] = {"task_id": "task-1", "workspace_id": "task-1", "workspace_dir": str(root),
            "client_id": current, "agent_role": "single", "process_status": "stopped", "launch_mode": "process",
            "started_at": time.time(), "cli_args_structured": {"backend": "langchain"}, "cmd_api": {}}
        server._save_db()
        if index == 1:
            server._mark_task_services_stopped(server._tasks["task-1"])
        else:
            # Master missed the second exit. Discover the stopped owner on restart.
            server._discover_singles()
        assert len(client.get("/api/task/task-1/history").json()["history"]) == index
        server._discover_singles()
        assert len(client.get("/api/task/task-1/history").json()["history"]) == index
    for current in [first, "b" * 32]:
        detail = client.get(f"/api/task/task-1/execution/{current}").json()["task"]
        assert detail["runtime_snapshot"]["stages"] == [{"name": current}]
        assert "private instructions" not in json.dumps(detail)
        assert detail["cli_args_structured"]["backend"] == "langchain" and not detail.get("observed")


@pytest.mark.parametrize("action", ["cancel", "stop"])
def test_cancelled_resume_preserves_managed_single_history(web_master, tmp_path, monkeypatch, action):
    """An old owner file must never replace the launch or resurrect an archived execution."""
    import copy
    from ucagent.runtime.executions import run_directory

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, client = web_master
    root, previous = stopped_cli_single(Path(server.workspace))
    server._local_single(root, read_workspace_identity(root))
    request = {"backend": "langchain", "loop": False, "mcp_server": False, "agent_role": "single",
               "applications": ["toffee-ut:ut"], "dut_name": "DUT", "workspace_id": "task-1"}
    server._tasks["task-1"] = {"task_id": "task-1", "workspace_id": "task-1", "workspace_dir": str(root),
        "client_id": previous, "agent_role": "single", "process_status": "stopped", "launch_mode": "process",
        "started_at": time.time(), "cli_args_structured": request, "cmd_api": {}}
    server._mark_task_services_stopped(server._tasks["task-1"])
    original = copy.deepcopy(server.store.execution("task-1", previous))
    monkeypatch.setattr(server.management, "capacity", lambda req: False)
    queued = server._run_relaunch({"task_id": "task-1", "expected_client_id": previous, "loop": True})
    assert queued["process_status"] == "waiting"
    args = {"expected_client_id": queued["client_id"]}
    if action == "cancel":
        response = client.post("/api/task/task-1/cancel", json=args)
    else:
        response = client.post("/api/task/task-1/stop", json=args)
    assert response.is_success
    for _ in range(2):
        server._discover_singles()
        assert server.store.execution("task-1", previous) == original
        current = server._get_task("task-1")
        assert current["client_id"] == (previous if action == "cancel" else queued["client_id"])
        assert current["process_status"] == "stopped" and not current.get("observed")
    next_run = server._run_relaunch({"task_id": "task-1", "expected_client_id": current["client_id"]})
    assert next_run["waiting_request"]["loop"] is False
    assert next_run["waiting_request"]["mcp_server"] is False
