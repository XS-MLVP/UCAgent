"""Cross-entry regression tests for live checks, stage admission and command ownership."""
from pathlib import Path
import os
import subprocess
import sys
import time

import pytest
import yaml

from ucagent.core.checkers import BashScriptChecker, OrginFileMustExistChecker
from ucagent.launcher.entry import run


def stage(name, **fields):
    return dict(name=name, desc=name, task="inspect", **fields)


def exercise(tmp_path, stages, *flags):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "steps.yaml").write_text(yaml.safe_dump({
        "applications": [], "runtime_options": {"agent_model_enabled": False}, "stage": stages,
    }))
    result = subprocess.run(
        [sys.executable, "-m", "ucagent", "config", "test", "steps.yaml", *flags],
        cwd=tmp_path, env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(root), os.getenv("PYTHONPATH", "")])),
        capture_output=True, text=True, timeout=60,
    )
    return result.returncode, result.stdout + result.stderr


@pytest.mark.parametrize("fields", [[], [stage("ignored", ignore=True)],
                                     [stage("group", stage=[stage("ignored", ignore=True)])]])
def test_empty_executable_tree_rejected_before_launch(tmp_path, monkeypatch, fields):
    monkeypatch.chdir(tmp_path)
    Path("DUT").mkdir()
    Path("steps.yaml").write_text(yaml.safe_dump({"applications": [], "stage": fields}))
    for command in (["config", "validate", "steps.yaml"], ["config", "test", "steps.yaml"],
                    ["plan", "DUT", "--config", "steps.yaml"]):
        with pytest.raises(ValueError, match="at least one stage"):
            run(command)
    assert not Path("workspace").exists()


def test_stage_input_timing_and_local_import(tmp_path):
    local = tmp_path / "local plugins"
    local.mkdir()
    (local / "local_binding.py").write_text(
        "from ucagent.core.checkers import OrginFileMustExistChecker as Required\n")
    def inputs(name, path, **kw):
        return stage(name, checker=[{"clss": "local_binding.Required", "args": {"files": path}}], **kw)
    status, output = exercise(tmp_path, [
        inputs("disabled", "missing", skip=True),
        inputs("generate", "a.txt", pre_cmds=["echo ok > a.txt"]),
        inputs("consume", ["a.txt", "b.txt"], pre_cmds=["echo ok > b.txt"]),
        inputs("missing", "required.txt"), stage("last"),
    ], "--append-py-path", local.name)
    assert status == 1 and "REQUIRED_INPUT_UNAVAILABLE" in output and "required.txt" in output
    assert "4 checked, 3 passed, 0 blocked, 1 skipped" in output


def test_required_inputs_are_live_and_workspace_relative(tmp_path):
    workspace = tmp_path / "task"
    workspace.mkdir()
    (tmp_path / "external").write_text("external")
    (workspace / "escape").symlink_to(tmp_path / "external")
    (workspace / "folder").mkdir()
    for bad in ([], "", " ", None, [False], ["ok", ""], ".", "../external", str(tmp_path / "external")):
        with pytest.raises(ValueError):
            OrginFileMustExistChecker(files=bad)
    for bad in ("folder", "escape", "missing"):
        check = OrginFileMustExistChecker(files=bad).set_workspace(str(workspace))
        ok, detail = check.do_check()
        assert not ok and detail["artifact"] == bad and detail["next_action"]
    check = OrginFileMustExistChecker(files="data").set_workspace(str(workspace))
    with pytest.raises(ValueError):
        check.get_path("../external")
    with pytest.raises(ValueError):
        check.get_path("escape")
    (workspace / "data").write_text("ok")
    assert check.do_check()[0]
    (workspace / "data").rename(workspace / "gone")
    assert not check.do_check(is_complete=True)[0]


@pytest.mark.parametrize("command,passed", [
    ("echo good", True), ("echo good >&2", True), ("echo good; exit 11", False),
    ("echo incomplete", False), ("echo good; echo bad >&2", False),
    ("printf go; printf od >&2", False),
])
def test_script_patterns_require_successful_execution(command, passed):
    checker = BashScriptChecker("sh", ["-c", command], pass_pattern={"good": "done"}, fail_pattern={"bad": "failed"})
    assert checker.do_check()[0] is passed


def test_script_deadline_stops_descendants_even_with_continuous_output(tmp_path):
    marker = tmp_path / "late"
    command = ('(sleep 1.5; echo late > "$1") & '
               'for i in 1 2 3 4 5 6 7 8; do echo tick; sleep .25; done; wait')
    checker = BashScriptChecker("sh", ["-c", command, "probe", str(marker)], timeout=1)
    ok, result = checker.do_check()
    assert not ok and "timed out" in str(result)
    time.sleep(.8)
    assert not marker.exists()


def test_script_explicit_cancel_and_literal_arguments(tmp_path):
    from threading import Event
    from ucagent.util.functions import PROCESS_CANCELLATION
    event = Event()
    event.set()
    token = PROCESS_CANCELLATION.set(event)
    try:
        ok, result = BashScriptChecker("touch", [str(tmp_path / "ran")]).do_check()
        assert not ok and "cancel" in str(result).lower()
        assert not (tmp_path / "ran").exists()
    finally:
        PROCESS_CANCELLATION.reset(token)
    literal = "value with spaces $HOME"
    assert BashScriptChecker("echo", [literal], pass_pattern={r"value with spaces \$HOME": "ok"}).do_check()[0]


def test_parent_with_entry_actions_is_executable(tmp_path):
    status, output = exercise(tmp_path, [
        stage("group", stage=[stage("child")], pre_cmds=["exit 6"]), stage("last"),
    ])
    assert status == 1 and "status 6" in output and "2 checked, 2 passed, 1 blocked" in output


def test_script_cannot_match_partial_or_invalid_output_evidence():
    with pytest.raises(ValueError, match="pattern"):
        BashScriptChecker("echo", fail_pattern={"[": "broken"})
    command = "print('failure'); print('x'*1100000); print('finished')"
    ok, failure = BashScriptChecker(sys.executable, ["-c", command],
                                    pass_pattern={"finished": "ok"}, fail_pattern={"failure": "bad"}).do_check()
    assert not ok and "truncated" in failure["message"]
