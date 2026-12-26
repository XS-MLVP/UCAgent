"""Managed YAML jobs share admission, identity and control with application workflows."""

from pathlib import Path
import json

import pytest

from ucagent.interfaces.cli.arguments import get_args
from ucagent.launcher.entry import run
from ucagent.launcher.management import management_request
from ucagent.runtime.executions import run_directory, saved_snapshot
from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity


@pytest.mark.parametrize("config,override", [("web", []), ("console", ["--override", "ui.mode=web"])])
def test_master_checks_resolved_interface(tmp_path, monkeypatch, config, override):
    monkeypatch.chdir(tmp_path)
    Path("config.yaml").write_text(f"ui: {{mode: {config}}}\n")
    with pytest.raises(ValueError, match="Master ui.mode"):
        management_request(get_args(["master", *override]))
    assert management_request(get_args(["master", "--ui", "tui"])).interface == "tui"
    assert not Path("workspace").exists()


def test_plan_yaml_source_and_project_layout(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("input").mkdir()
    Path("input/input.txt").write_text("data")
    config = Path("config.yaml")
    config.write_text("applications: []\nstage: [{name: work, desc: Inspect, task: [Read]}]\n")
    args = ["plan", "input", "--dut", "Example", "--root", "tasks", "--prepare"]
    run([*args, '{"project_layout":true}'])
    assert json.loads(capsys.readouterr().out)["workflow"] == "ucagent:yaml"
    for invalid in ('{"project_layout":"true"}', '{"unknown":true}'):
        with pytest.raises(ValueError):
            run([*args, invalid])
    config.write_text("applications: []\nstage: []\n")
    with pytest.raises(ValueError, match="at least one stage"):
        run([*args, "{}"])
    assert not Path("tasks").exists()


@pytest.mark.parametrize("field,wrong", [("task_id", "task-2"), ("client_id", "b" * 32),
                                         ("agent_role", "global"), ("workspace_dir", "/another")])
def test_saved_execution_bound_to_its_task(tmp_path, monkeypatch, field, wrong):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    task, path = allocate_task_workspace(tmp_path, "Sample", "ucagent:yaml")
    write_workspace_identity(path, "single", "Sample", task_id=task, workflow="ucagent:yaml", prepared=True)
    client = "a" * 32
    display = run_directory(path, client) / "display.json"
    display.parent.mkdir(parents=True)
    row = dict(task_id=task, client_id=client, agent_role="single", workspace_dir=str(path))
    display.write_text(json.dumps(row))
    assert saved_snapshot(path, client) == row
    display.write_text(json.dumps({**row, field: wrong}))
    with pytest.raises(ValueError, match="mismatch"):
        saved_snapshot(path, client)
