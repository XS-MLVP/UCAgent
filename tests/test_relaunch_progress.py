"""Relaunch keeps progress scoped to the workflow and selected configuration."""

import json
from pathlib import Path
import time

import pytest

from test_workspace_discovery import single_workspace, web_master
from ucagent.runtime.executions import workspace_key, run_directory
from ucagent.util.persistence import atomic_json
from ucagent.util.progress import switch_progress_config


def test_same_name_configs_and_default_checkpoint_are_independent(tmp_path):
    """The display filename is not an identity, even across workflow scopes."""
    first = tmp_path / "first/config.yaml"
    second = tmp_path / "second/config.yaml"
    backups = set()
    for index, name in enumerate(("ucagent_info.json", "other.json")):
        path = tmp_path / ".ucagent" / name
        original = {"config_file": "", "stage_index": index + 1}
        atomic_json(path, original)
        for config, stage in ((first, 5), (second, 9)):
            result = switch_progress_config(path, str(config), launch_root=tmp_path)
            assert result["initialized"] and result["backed_up"]
            backups.add(result["backup_path"])
            assert "stage_index" not in json.loads(path.read_text())
            atomic_json(path, {"config_file": str(config), "stage_index": stage + index})
        for config, stage in (("first/config.yaml", 5), (second, 9)):
            result = switch_progress_config(path, str(config), launch_root=tmp_path)
            assert result["restored"]
            backups.add(result["backup_path"])
            assert json.loads(path.read_text())["stage_index"] == stage + index
        assert switch_progress_config(path, None, launch_root=tmp_path)["restored"]
        assert json.loads(path.read_text()) == original
    assert len(backups) == 6


@pytest.mark.parametrize("contents", ["{incomplete", ""])
def test_switch_preserves_malformed_progress(tmp_path, contents):
    """An unreadable checkpoint cannot be silently replaced with an empty one."""
    path = tmp_path / "ucagent_info.json"
    path.write_text(contents)
    with pytest.raises(ValueError):
        switch_progress_config(path, "other.yaml", launch_root=tmp_path)
    assert path.read_text() == contents


@pytest.mark.parametrize("running", [True, False])
def test_unmanaged_workspace_is_not_a_deleted_project(web_master, tmp_path, monkeypatch, running):
    """A framework-only CLI execution cannot offer a numbered task archive."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    _, browser = web_master
    root = tmp_path / "output"
    root.mkdir()
    task_id, client = workspace_key(root), "c" * 32
    directory = run_directory(root, client)
    owner = {"task_id": task_id, "workspace": str(root), "client_id": client, "role": "single"}
    if running:
        owner["port"] = 12345
    atomic_json(directory.parent / "owner.json", owner)
    atomic_json(directory / "display.json", {"client_id": client, "task_id": task_id, "agent_role": "single"})
    assert browser.get("/api/tasks").json()["tasks"] == []


def test_web_switch_to_scoped_workflow_preserves_default_progress(web_master, tmp_path, monkeypatch):
    """Run a real Single with a workflow-selected progress filename and then return to full UT."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server, browser = web_master
    root = single_workspace(Path(server.workspace))
    (root / "DUT").mkdir()
    (root / "DUT/DUT.v").write_text("module DUT(); endmodule\n")
    scoped = tmp_path / "scoped.yaml"
    scoped.write_text("runtime_options:\n  ut_task: Check the monitor\n"
                      "  ut_task_stages: [env_fixture_implementation, evaluate_env_fixture]\n")
    full = root / ".ucagent/ucagent_info.json"
    assert server.start()[0]
    try:
        task_id = server._resolve_relaunch_target(sub_workspace=root.name)["task_id"]
        client = None
        for options in ({"force_stage_index": 1}, {"config": str(scoped)}, {"config": None}):
            response = browser.post("/api/relaunch", json={"task_id": task_id,
                "expected_client_id": client, "backend": "langchain", "loop": False,
                "no_embed_tools": True, "web_console": False, **options})
            assert response.status_code == 200, response.text
            task = response.json()["task"]
            task_id, client = task["task_id"], task["client_id"]
            for stopping in (False, True):
                if stopping:
                    stopped = browser.post(f"/api/task/{task_id}/stop", json={"expected_client_id": client})
                    assert stopped.status_code == 200, stopped.text
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    server._refresh_task_states()
                    row = server._get_task(task_id)
                    if server._task_is_finished(row) or (not stopping and row["cmd_api"]["status"] == "running"):
                        break
                    time.sleep(.1)
                assert server._task_is_finished(row) == stopping, row.get("error")
                if stopping:
                    assert row["exit_code"] == 0
                else:
                    assert row["cmd_api"]["status"] == "running"
            info = browser.get("/api/relaunch/status", params={"task_id": task_id}).json()["data"]["ucagent_info"]
            state = json.loads(full.read_text())
            assert state["stage_index"] == 1
            if "force_stage_index" in options:
                initial = state
            elif options["config"]:
                assert state == initial
                assert info["exists"] and Path(info["path"]) == next((root / ".ucagent").glob("toffee-ut-task-*.json"))
                assert info["config_file"] == str(scoped)
            else:
                assert Path(info["path"]) == full
                assert state["time_begin"] == initial["time_begin"]
    finally:
        for task in list(server._tasks.values()):
            if not server._task_is_finished(task):
                server._terminate_task(task, force=True)
