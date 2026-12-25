"""Cross-interface Super Resume using the real offline worker and isolated Master."""
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

import pytest
import yaml

from test_master_managed import managed
from test_workflow_entrypoints import ROOT, command, invoke, offline_project, process_fixture
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient


def finished(client, previous):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        row = client.task("task-1")
        if row["client_id"] != previous and row.get("evidence_status") in {"accepted", "rejected", "missing"}:
            assert row["evidence_status"] == "accepted", row.get("error")
            return row
        time.sleep(.2)
    pytest.fail("Super restart did not settle")


def test_cli_web_effective_restart(offline_project):
    root, plugin, config = offline_project
    cfg = yaml.safe_load(config.read_text())
    cfg.setdefault("multi", {}).setdefault("super", {})["delegation"] = {"max_parallel_subs": 4}
    config.write_text(yaml.safe_dump(cfg))
    invoke(command(root, plugin, config, "multi"))
    client = MasterTaskClient.discover(root)
    first = client.task("task-1")
    cli = [sys.executable, str(ROOT / "ucagent.py"), "resume", "--root", str(root), "task-1"]
    stage = ["--from-stage", "0"]
    cfg["multi"]["super"]["delegation"]["max_parallel_subs"] = 6
    config.write_text(yaml.safe_dump(cfg))
    for flags in ([], [*stage, "--override", "output=bad"], [*stage, "--max-subs", "0"],
                  ["--from-stage", "1"], [*stage, "--override", "multi.super.delegation.max_parallel_subs=0"]):
        failed = subprocess.run(cli + flags, cwd=ROOT, text=True, capture_output=True, timeout=30)
        assert failed.returncode != 0 and "重启失败" in failed.stderr, failed.stderr[-500:]
        assert client.task("task-1")["client_id"] == first["client_id"]
    def preview(*flags):
        return json.loads(invoke([*cli, *stage, "--preview", *flags]).stdout)
    directory = [sys.executable, str(ROOT / "ucagent.py"), "resume", "--root", str(root), "task-1", *stage, "--preview"]
    assert json.loads(invoke([*directory, "--log", "--message", "Check output"]).stdout)["log"] is True
    for extra in (["--override", "multi.super.execution.loop_msg=changed"], ["--log-file", "run.log"]):
        failed = subprocess.run([*directory, *extra], cwd=ROOT, capture_output=True, text=True, timeout=30)
        assert failed.returncode and "重启失败" in failed.stderr + failed.stdout
    assert preview()["max_subs"] == 4
    assert preview("--reload-config")["max_subs"] == 6
    overlay = root.parent / "override.yaml"
    overlay.write_text("multi: {super: {delegation: {max_parallel_subs: 7}}}\n")
    assert preview("--config", str(overlay))["max_subs"] == 7
    assert preview("--config", str(overlay), "--max-subs", "2")["max_subs"] == 2
    invoke([*cli, *stage, "--config", str(overlay), "--max-subs", "2", "--log",
            "--message", "Verify input @ reset"])
    second = finished(client, first["client_id"])
    path = Path(second["workspace_dir"]) / ".ucagent/ucagent_info.json"
    assert json.loads(path.read_text())["multi_agent"]["previous_result"]["max_parallel_subs"] == 2
    current = json.loads(path.read_text())["multi_agent"]
    assert current["instruction"] != "Verify input @ reset"
    assert [row["message"] for row in current["instructions"] if row.get("execution_only")] == ["Verify input @ reset"]
    assert preview()["max_subs"] == 2 and preview()["log"] is True
    assert preview("--no-log")["log"] is False
    assert preview("--reload-config")["max_subs"] == 7
    client.relaunch(dict(task_id="task-1", expected_client_id=second["client_id"], submission_key=uuid.uuid4().hex,
                         force_stage_index=0, max_subs=3))
    third = finished(client, second["client_id"])
    assert third["workspace_dir"] == first["workspace_dir"]
    assert preview()["max_subs"] == 3
    assert all(row["message"] != "Verify input @ reset" for row in json.loads(path.read_text())["multi_agent"]["instructions"])
    assert json.loads(path.read_text())["multi_agent"]["previous_result"]["max_parallel_subs"] == 3


def test_restart_stage_bounds_and_invalid_progress(tmp_path):
    from ucagent.runtime.management.resume import stage_choices
    path = tmp_path / ".ucagent/ucagent_info.json"
    path.parent.mkdir()
    saved = {"stage_index": 2, "all_completed": False, "stages_info": {
        str(i): {"is_completed": i == 0, "is_skipped": i == 1} for i in range(4)}}
    path.write_text(json.dumps(saved))
    assert stage_choices({}, tmp_path) == {"stage_required": False, "stage_choices": [0, 2]}
    saved["stage_index"] = 5
    path.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="stage history"):
        stage_choices({}, tmp_path)


def test_restart_inherits_ready_execution_only(managed, monkeypatch):
    from test_master_managed import prepare, complete
    server, request = managed
    base = prepare(server, request)
    complete(server, base)
    key, previous = base["task_id"], base["client_id"]
    monkeypatch.setattr(server.management, "capacity", lambda req: False)
    queued = server._run_relaunch(dict(task_id=key, expected_client_id=previous, max_subs=9, force_stage_index=0))
    assert queued["process_status"] == "waiting"
    queued.update(process_status="failed", task_outcome="failed", evidence_status="missing")
    replay = dict(task_id=key, expected_client_id=queued["client_id"], force_stage_index=0)
    assert server._run_relaunch(replay, preview=True)["max_subs"] == 5
    queued["resume_ready"] = True
    assert server._run_relaunch(replay, preview=True)["max_subs"] == 9


def test_resume_denies_mixed_overrides_and_live_process(managed):
    from test_master_managed import prepare, complete
    server, request = managed
    task = prepare(server, request)
    body = dict(task_id=task["task_id"], expected_client_id=task["client_id"], force_stage_index=0)
    with pytest.raises(ValueError, match="重启失败"):
        server._run_relaunch(body)
    complete(server, task)
    charges = json.dumps(dict(server.store.budgets), sort_keys=True)
    for extra in ({"override": {"multi": {"super": {"agent": {"backend": {"fixture_multi": {"clss": "bad"}}}}}}},
                  {"output": "another"}, {"config": "absent.yaml"}, {"reload_config": True, "config": "a"},
                  {"resume_patch": {}}, {"unknown": "bad"}, {"max_subs": True}, {"loop": 1},
                  {"agent_role": "single"}, {"instruction": " "}, {"override": {"stage[0].skip": True}}):
        with pytest.raises(ValueError, match="重启失败"):
            server._run_relaunch({**body, "max_subs": 3, **extra})
        assert server._get_task(task["task_id"])["client_id"] == task["client_id"]
        assert json.dumps(dict(server.store.budgets), sort_keys=True) == charges


def test_no_loop_starts_controllable_super_without_dispatch(offline_project):
    root, plugin, config = offline_project
    invoke(command(root, plugin, config, "multi"))
    client = MasterTaskClient.discover(root)
    previous = client.task("task-1")
    receipt = json.loads(invoke([sys.executable, str(ROOT / "ucagent.py"), "resume", "--root", str(root), "task-1",
                                "--from-stage", "0", "--no-loop", "--no-exit-on-completion"]).stdout)
    assert receipt["client_id"] != previous["client_id"]
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        row = client.task("task-1")
        assert row["process_status"] not in {"failed", "stopped"}, row.get("error")
        if row.get("cmd_api", {}).get("status") == "running":
            status = client.cmd("task-1", "runtime/status")["data"]
            if status["instance"] == "ready":
                assert status["execution"] == "idle"
                assert status["stage_index"] == 0
                break
        time.sleep(.2)
    else:
        pytest.fail("No controllable Super appeared")
    client.stop_task("task-1", expected_client_id=receipt["client_id"])
    deadline = time.monotonic() + 30
    while client.task("task-1")["process_status"] not in {"stopped", "failed"}:
        assert time.monotonic() < deadline
        time.sleep(.2)
    # A controllable run becomes the base even if the operator stops it before its first turn.
    preview = json.loads(invoke([sys.executable, str(ROOT / "ucagent.py"), "resume", "--root", str(root),
                                 "task-1", "--preview"]).stdout)
    assert preview["loop"] is False and preview["exit_on_completion"] is False
    assert preview["force_stage_index"] is None


def test_resume_frozen_scope_and_full_configuration(managed, tmp_path):
    from test_master_managed import prepare, complete
    server, request = managed
    path = Path(request["config"])
    cfg = yaml.safe_load(path.read_text())
    cfg.setdefault("multi", {}).setdefault("super", {})["agent"] = {"openai": {"model_name": "native"}}
    path.write_text(yaml.safe_dump(cfg))
    task = prepare(server, request)
    complete(server, task)
    body = dict(task_id=task["task_id"], expected_client_id=task["client_id"], force_stage_index=0)

    def preview(**options):
        return server._run_relaunch({**body, **options}, preview=True)

    assert preview()["model"] == "native"
    assert preview(model="explicit")["model"] == "explicit"
    cfg["multi"].setdefault("sub", {})["agent"] = {"backend": {"key_name": "unknown_backend"}}
    path.write_text(yaml.safe_dump(cfg))
    assert preview()["sub_backend"] == "fixture_multi"
    with pytest.raises(ValueError, match="重启失败"):
        preview(reload_config=True)
    del cfg["multi"]["sub"]
    path.write_text(yaml.safe_dump(cfg))
    copy = tmp_path / "next.yaml"
    copy.write_text(yaml.safe_dump({"output": "out", "multi": {"super": {"delegation": {"max_parallel_subs": 8}}}}))
    assert preview(config=str(copy), override={"output": "out"})["max_subs"] == 8
    for invalid in ("output: changed", "multi: {super: {agent: {cmd_timeout: false}}}", "multi: ["):
        copy.write_text(invalid)
        with pytest.raises(ValueError, match="重启失败"):
            preview(config=str(copy))


def test_restart_retry_cannot_add_an_override(managed, monkeypatch):
    from test_master_managed import prepare, complete
    server, request = managed
    previous = prepare(server, request)
    complete(server, previous)
    monkeypatch.setattr(server.management, "capacity", lambda req: False)
    body = dict(task_id=previous["task_id"], expected_client_id=previous["client_id"],
                submission_key="restart-once", force_stage_index=0)
    first = server._run_relaunch(body)
    assert server._run_relaunch(body)["client_id"] == first["client_id"]
    with pytest.raises(ValueError, match="conflicts.*max_subs"):
        server._run_relaunch({**body, "max_subs": 2})
    assert server._get_task(previous["task_id"])["client_id"] == first["client_id"]


def test_stage_choices_use_ordered_unskipped_receipts(tmp_path):
    from ucagent.core.task.contracts import StageReceipt
    from ucagent.runtime.management.resume import stage_choices

    rows = [StageReceipt(index=i, name=f"stage-{i}", completed=True, skipped=i == 1).model_dump()
            for i in range(3)]
    task = {"evidence_status": "accepted", "stages": rows}
    assert stage_choices(task, tmp_path) == {"stage_required": True, "stage_choices": [0, 2]}
    for invalid in ([], rows[::-1], [dict(rows[0], skipped="false")], [dict(rows[0], unknown=True)]):
        with pytest.raises(ValueError):
            stage_choices({**task, "stages": invalid}, tmp_path)


def test_super_progress_is_owned_by_resume(managed):
    """Manual Single configuration changes cannot alter a Super checkpoint."""
    from fastapi.testclient import TestClient
    from test_master_managed import prepare, complete

    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    path = Path(task["workspace_dir"]) / ".ucagent/ucagent_info.json"
    path.write_text(json.dumps({"config_file": request["config"], "stage_index": 1, "all_completed": True,
                                "stages_info": {"0": {"is_completed": True, "is_skipped": False}}}))
    original = path.read_bytes()
    with TestClient(server._app) as client:
        client.auth = ("", "operator-test")
        for selector in ({"task_id": task["task_id"]}, {"workspace_id": task["workspace_id"]},
                         {"sub_workspace": Path(task["workspace_dir"]).name}):
            for target in ("", "next.yaml"):
                response = client.delete("/api/relaunch/ucagent-info", params={**selector, "target_config": target})
                assert response.status_code == 400 and "Single" in response.text
                assert path.read_bytes() == original
                assert not list(path.parent.glob("ucagent_info_*.json"))


def test_super_resume_only_accepts_explicit_execution_options(managed):
    """A saved management value does not grant the caller permission to submit it."""
    from fastapi.testclient import TestClient
    from test_master_managed import prepare, complete

    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    body = dict(task_id=task["task_id"], expected_client_id=task["client_id"], force_stage_index=0)
    charges = json.dumps(dict(server.store.budgets), sort_keys=True)
    with TestClient(server._app) as client:
        client.auth = ("", "operator-test")
        for options in ({"resources": request["resources"]}, {"unexpected": 1},
                        {"override": {"runtime_options": {"agent_mode": "single"}}},
                        {"override": {"runtime_options.agent_mode": "single"}},
                        {"override": []}, {"client_launch": {}}, {"force_stage_index": True},
                        {"config": None}, {"instruction": None}, {"log": None}, {"submission_key": []}):
            for endpoint in ("/api/relaunch/preview", "/api/relaunch"):
                response = client.post(endpoint, json={**body, **options})
                assert response.status_code == 400 and "重启失败" in response.json()["detail"]
                assert server._get_task(task["task_id"])["client_id"] == body["expected_client_id"]
                assert json.dumps(dict(server.store.budgets), sort_keys=True) == charges
        previews = []
        for patch in ({"runtime_options": {"agent_model_enabled": False}},
                      {"runtime_options.agent_model_enabled": False}):
            response = client.post("/api/relaunch/preview", json={**body, "loop": False, "override": patch})
            assert response.status_code == 200, response.text
            previews.append(response.json()["data"])
        assert previews[0] == previews[1]
        assert previews[0]["agent_model_enabled"] is False


def test_invalid_resume_snapshot_blocks_review_preview_and_submission(managed):
    from copy import deepcopy
    from test_master_managed import prepare, complete

    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    body = dict(task_id=task["task_id"], expected_client_id=task["client_id"], force_stage_index=0)
    saved = task["cli_args_structured"]
    state = deepcopy(saved["resume_state"])
    for invalid in (None, {}, {**state, "public": {**state["public"], "unexpected": "private"}},
                    {**state, "values": {}}, {**state, "plan": None}):
        saved["resume_state"] = invalid
        status = server._relaunch_status(task_id=task["task_id"])
        assert not status["can_relaunch"] and not status["resume"]
        for preview in (True, False):
            with pytest.raises(ValueError, match="重启失败"):
                server._run_relaunch(body, preview=preview)
            assert server._get_task(task["task_id"])["client_id"] == body["expected_client_id"]
    saved["resume_state"] = state
    assert server._relaunch_status(task_id=task["task_id"])["can_relaunch"]


def test_queue_cancel_restores_previous_attempt_but_inherits_last_ready_settings(managed, monkeypatch):
    """Execution history and the effective settings can point to different attempts."""
    from test_master_managed import prepare, complete

    server, request = managed
    first = prepare(server, request)
    complete(server, first)
    monkeypatch.setattr(server.management, "capacity", lambda req: False)
    body = {"task_id": first["task_id"], "force_stage_index": 0}
    failed = server._run_relaunch({**body, "expected_client_id": first["client_id"], "max_subs": 9})
    failed.update(process_status="failed", task_outcome="failed", evidence_status="missing")
    retry = {**body, "expected_client_id": failed["client_id"]}
    queued = server._run_relaunch({**retry, "max_subs": 7})
    server.management.cancel_task(first["task_id"], expected_client_id=queued["client_id"])
    assert server._get_task(first["task_id"])["client_id"] == failed["client_id"]
    assert server._run_relaunch(retry, preview=True)["max_subs"] == 5
    assert server.store.execution(first["task_id"], queued["client_id"])["task_outcome"] == "cancelled"
