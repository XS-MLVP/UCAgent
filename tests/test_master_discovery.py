"""Cold starts and listener ownership in real, isolated management processes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import time

import pytest

from test_management_runtime import _workflow_request
from test_multi_launch import process_fixture
from ucagent.interfaces.server.api_client import ApiClient, RequestError
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.launcher.master import ensure_master, WebPublication
from ucagent.util.persistence import DirectoryLease, atomic_json


def wait_for_exit(root):
    """Wait for actual writer release before deleting a test workspace."""
    with closing(DirectoryLease(root / ".ucagent/master_db/writer.lock", timeout=10)):
        assert MasterTaskClient.discover(root) is None


def test_concurrent_start_reuse_and_private_public_lifetimes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "project"
    with ThreadPoolExecutor(max_workers=5) as pool:
        clients = list(pool.map(lambda path: ensure_master(path, idle_seconds=10),
                                [root, root / ".", root, str(root), root.resolve()]))
    client = clients[0]
    try:
        assert len({(item.generation, item.url) for item in clients}) == 1
        assert client.automatic and client.url.startswith("http://127.0.0.1:")
        with pytest.raises(RequestError, match="403"):
            client.request("POST", "/api/management/local", body={"action": "stop"})
        with pytest.raises(RuntimeError, match="active controller"):
            DirectoryLease(root / ".ucagent/master_db/writer.lock")
        web = WebPublication(client, host="127.0.0.1", port=0, sock="", password="test-web")
        assert web.start()[0]
        try:
            assert ApiClient(web.url(), "test-web").request("GET", "/api/management")["workspace"] == str(root)
            with pytest.raises(RequestError, match="409"):
                client.local("stop")
            with pytest.raises(RequestError, match="409"):
                client.local("web-close", {"lease": "stale"})
            assert MasterTaskClient.discover(root).generation == client.generation
        finally:
            assert web.stop()[0]
        assert client.task_page()["tasks"] == []
    finally:
        assert client.local("stop")["stopping"]
        wait_for_exit(root)
    from ucagent.runtime.task_contracts import TaskUnavailable
    with pytest.raises(TaskUnavailable):
        client.refresh_endpoint(reconnect=True)
    next_client = ensure_master(root, idle_seconds=1)
    assert next_client.generation != client.generation
    assert client.refresh_endpoint(reconnect=True)
    assert client.generation == next_client.generation
    assert client.local("ping") == {"ready": True}
    wait_for_exit(root)


def test_admission_dispatches_once_without_reader(process_fixture, monkeypatch):
    workspace, plugin, config = process_fixture
    monkeypatch.setenv("HOME", str(workspace.parent))
    client = ensure_master(workspace, idle_seconds=10)
    try:
        request = {**_workflow_request(workspace, plugin, config), "backend": "langchain", "loop": False}
        preview = client.local("preview", request)
        assert preview["source_count"] and not list(client.tasks())
        first = client.local("submit", request)
        assert client.local("submit", request)["client_id"] == first["client_id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            task = client.task(first["task_id"])
            if task["process_status"] in {"starting", "running", "stopped", "failed"}:
                break
            time.sleep(.1)
        assert task["client_id"] == first["client_id"] and task["process_status"] != "failed", task
        assert Path(task["workspace_dir"], "prepared.txt").read_text() == "prepared once"
        assert task.get("pid") or task.get("started_at")
        if task["process_status"] != "stopped":
            client.stop_task(task["task_id"], expected_client_id=first["client_id"])
            deadline = time.monotonic() + 20
            while client.task(first["task_id"])["process_status"] not in {"stopped", "failed"}:
                assert time.monotonic() < deadline
                time.sleep(.1)
        assert ensure_master(task["workspace_dir"]).generation == client.generation
    finally:
        client.local("stop")
        wait_for_exit(workspace)


def test_discovery_rejects_wrong_root_host_and_generation(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "project"
    client = ensure_master(root, idle_seconds=10)
    path = root / ".ucagent/master_db/connection.json"
    identity = json.loads(path.read_text())
    try:
        for key in ("workspace", "machine", "protocol", "generation"):
            atomic_json(path, {**identity, key: "other"}, private=True)
            with pytest.raises(ValueError):
                MasterTaskClient.discover(root)
    finally:
        atomic_json(path, identity, private=True)
        client.local("stop")
        wait_for_exit(root)


def test_web_has_no_global_entrypoint(tmp_path, monkeypatch):
    """A Web listener cannot create, discover or proxy an orchestration session."""
    import requests

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "workspace"
    client = ensure_master(root, idle_seconds=45)
    web = WebPublication(client, host="127.0.0.1", port=0, sock="", password="test-web")
    assert web.start()[0]
    try:
        with requests.Session() as browser:
            browser.auth = ("", "test-web")
            dashboard = browser.get(web.url() + "/", timeout=5)
            assert dashboard.ok and 'href="/launch/"' in dashboard.text
            assert browser.get(web.url() + "/launch/", timeout=5).ok
            assert browser.get(web.url() + "/api/launch/config", timeout=5).ok
            paths = browser.get(web.url() + "/openapi.json", timeout=5).json()["paths"]
            assert "post" in paths["/api/launch/start"]
            assert not any("global" in route.split("/") for route in paths)
            response = browser.get(web.url() + "/api/relaunch/status", params={"sub_unknown": "child"}, timeout=5)
            assert response.status_code == 400 and "sub_workspace" in response.text
            response = browser.post(web.url() + "/api/relaunch", json={"sub_unknown": "child"}, timeout=5)
            assert response.status_code == 400 and "sub_unknown" in response.text
        assert not (root / "global").exists()
        assert not list(client.tasks())
    finally:
        web.stop()
        assert MasterTaskClient.discover(root).generation == client.generation
        client.local("stop")
        wait_for_exit(root)


def test_explicit_policy_survives_discovery_and_refuses_a_conflict(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "managed"
    policy = {"management.max_task_count": 1}
    owner = ensure_master(root, settings=policy)
    try:
        assert owner.task_page()["max_task_count"] == 1
        assert ensure_master(root, settings=policy).generation == owner.generation
        with pytest.raises(ValueError, match="different management"):
            ensure_master(root, settings={"management.max_task_count": 2})
        assert owner.task_page()["max_task_count"] == 1
    finally:
        owner.local("stop")
        wait_for_exit(root)


def test_cold_cli_web_global_share_one_owner_and_capacity(process_fixture, monkeypatch):
    """Race three callers, retry their original submissions and observe one preparation slot."""
    import requests
    import threading
    import yaml

    source, plugin, config = process_fixture
    (source / "README.md").write_text("Verify the DUT.")
    parent = source.parent
    monkeypatch.setenv("HOME", str(parent))
    monkeypatch.chdir(parent)
    root = parent / "managed"
    (root / ".ucagent").mkdir(parents=True)
    configs = parent / "configs"
    configs.mkdir()
    selected = configs / "task.yaml"
    selected.write_bytes(config.read_bytes())
    (root / ".ucagent/setting.yaml").write_text(yaml.safe_dump({
        "management": {"max_task_count": 1, "file_browser_roots": [str(source), str(configs)],
                       "catalog": {"application_selectors": [str(plugin)],
                                   "allowed_workflows": ["multi-evidence:verify"]}}}))
    barrier = threading.Barrier(3)

    def submit(origin):
        client = ensure_master(Path("managed") if origin == "cli" else root, idle_seconds=30)
        assert client.task_page()["max_task_count"] == 1
        barrier.wait(timeout=20)
        if origin == "web":
            publication = WebPublication(client, host="127.0.0.1", port=0, sock="", password="test-web")
            assert publication.start()[0]
            try:
                web = ApiClient(publication.url(), "test-web")
                roots = web.request("GET", "/api/launch/file-roots")["roots"]
                fields = {"source_root": next(item["id"] for item in roots if item["name"] == source.name),
                          "source_path": "", "agent_mode": "single", "dut_name": "DUT",
                          "workflow": "multi-evidence:verify", "config": str(selected),
                          "source_files": '["DUT.v","README.md"]',
                          "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}',
                          "submission_key": "a" * 32}
                preview = web.request("POST", "/api/launch/preview",
                                      body={k: v for k, v in fields.items() if k != "submission_key"})["effective"]
                assert preview["backend"] == "fixture_multi" and not preview["use_skill"]
                def start():
                    response = requests.post(web.url + "/api/launch/start", data=fields, auth=("", web.password), timeout=10)
                    assert response.ok, response.text
                    return response.json()["task"]
                task = start()
                assert start()["client_id"] == task["client_id"]
            finally:
                assert publication.stop()[0]
        else:
            role = "super" if origin == "global" else "single"
            payload = {**_workflow_request(source, plugin, config, role),
                       "submission_source": origin, "submission_key": origin}
            def start():
                return client.local("submit", payload) if origin == "cli" else client.submit(payload)
            task = start()
            assert start()["client_id"] == task["client_id"]
        return client.generation, task["task_id"]

    try:
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(submit, ("cli", "web", "global")))
        assert len({generation for generation, _ in results}) == 1
        assert {task for _, task in results} == {"task-1", "task-2", "task-3"}
        client = MasterTaskClient.discover(root)
        deadline = time.monotonic() + 70
        stopped = set()
        while True:
            tasks = list(client.tasks())
            assert len(tasks) == 3
            assert sum(task["process_status"] == "preparing" for task in tasks) <= 1
            assert sum(t["process_status"] not in {"waiting", "failed", "stopped"} for t in tasks) <= 1
            for task in tasks:
                if task["process_status"] == "running" and task["task_id"] not in stopped:
                    client.stop_task(task["task_id"], expected_client_id=task["client_id"])
                    stopped.add(task["task_id"])
            if all(t["process_status"] in {"stopped", "failed"} for t in tasks):
                assert all(Path(t["workspace_dir"], "DUT.v").is_file() for t in tasks)
                assert all(t.get("started_at") for t in tasks)
                break
            assert time.monotonic() < deadline, tasks
            time.sleep(.1)
        assert len(list(root.glob("task-*@*"))) == 3
    finally:
        owner = MasterTaskClient.discover(root)
        if owner:
            deadline = time.monotonic() + 15
            while True:
                try:
                    owner.local("stop")
                    break
                except ValueError:
                    assert time.monotonic() < deadline
                    time.sleep(.2)
            wait_for_exit(root)


def test_named_master_config_and_backend_reach_the_shared_management_service(tmp_path, monkeypatch):
    from contextlib import ExitStack
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.master import management_settings
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch

    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "root"
    config = tmp_path / ".ucagent/operator.yaml"
    config.parent.mkdir()
    config.write_text("applications: []\nstage: []\nmanagement:\n  max_task_count: 3\n")
    from ucagent.launcher.management import management_request
    args = get_args(["master", str(root), "--config", str(config), "--default-backend", "codex"])
    request = management_request(args)
    with ExitStack() as cleanup:
        settings = request.settings
        assert settings["management"]["task_defaults"]["common"]["agent"]["backend"]["key_name"] == "codex"
        assert settings["management"]["max_task_count"] == 3
        client = ensure_master(root, settings=settings)
        try:
            assert client.task_page()["max_task_count"] == 3
            assert ensure_master(root, settings=settings).generation == client.generation
        finally:
            client.local("stop")
            wait_for_exit(root)


def test_global_controller_directory_resolves_to_the_declared_management_root(tmp_path):
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.master import management_root
    from ucagent.util.workspace_identity import write_workspace_identity

    root = tmp_path / "project"
    controller = root / "global"
    # A name alone must not redirect a project to its parent.
    assert management_root(controller) == controller
    write_workspace_identity(root, "global")
    assert management_root(controller) == root
    from ucagent.launcher.management import management_request
    assert management_request(get_args(["master", str(controller)])).root == root
    assert parse_launch_options(get_args(["global", "--root", str(controller), "--ui", "tui"]))["task_options"]["workspace"] == str(root)
    assert not (controller / ".ucagent/master_db").exists()
    marker = controller / ".ucagent/global.json"
    marker.write_text(json.dumps({**json.loads(marker.read_text()), "workspace": str(tmp_path)}))
    with pytest.raises(ValueError, match="relocated"):
        management_root(controller)
