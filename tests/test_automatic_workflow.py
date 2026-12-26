"""End-to-end managed acceptance and failure propagation without a model."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from ucagent.interfaces.cli.automatic import run


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "examples/workflow_builder"


def _workflow(workspace):
    """Create an independent single-stage job with a nondefault checkpoint."""
    config = workspace / "job.yaml"
    config.write_text(yaml.safe_dump({
        "applications": [], "common": {"agent": {"backend": {"key_name": "langchain"}, "langfuse": {"enable": False}}},
        "runtime_options": {"agent_model_enabled": False}, "skill": {"enabled": False},
        "vmanager": {"progress_file": "current.json"}, "mission": {"name": "Local"},
        "stage": [{"name": "inspect", "desc": "Inspect", "task": ["Read the inputs"]}],
    }))
    (workspace / "Sample").mkdir(exist_ok=True)
    return ["run", str(workspace / "Sample"), "--root", str(workspace / "tasks"), "--dut", "Sample", "--config", str(config)]


def test_real_completion_and_stale_progress(tmp_path, monkeypatch):
    """Consecutive startup tools must finish in order and cleanly close the actual host."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    args = _workflow(tmp_path)
    monkeypatch.setenv("UCAGENT_OBSERVER_ID", "builder_run_1")
    runtime = tmp_path / ".ucagent"
    runtime.mkdir()
    misleading = runtime / "ucagent_info.json"
    misleading.write_text('{"all_completed":false}')
    command = [sys.executable, "-m", "ucagent"]
    launch = [*args, "--embed-tools", "off", "--exit-on-completion",
              "--cmd-api", "--cmd-listen", "127.0.0.1:0",
              "--icmd", 'tool_invoke SetCurrentStageJournal {"journal":"Inspected the provided case"}',
              "--icmd", "tool_invoke Complete {}"]
    destination = tmp_path / "accepted-directory"
    assert run(command, launch, tmp_path / "startup.log", result_dir=destination) == 0
    [task] = (tmp_path / "tasks").glob("task-1@Sample@ucagent@yaml")
    assert Path(destination.read_text()) == task
    from ucagent.runtime.automatic import accepted_worker
    [worker] = (tmp_path / "tasks/.ucagent/master_db/task_history/task-1").glob("*/completed_worker.json")
    receipt = json.loads(worker.read_text())
    replay = dict(task_dir=str(task), task_id="task-1", client_id=worker.parent.name,
                  identity={"workspace": str(task.parent), "dut": "Sample"}, nonce="other-invocation")
    with pytest.raises(RuntimeError, match="does not match"):
        accepted_worker(replay)
    proof = accepted_worker({**replay, "nonce": receipt["nonce"]})
    assert proof["generation"] == receipt["generation"]
    runtime = task / ".ucagent"
    info = json.loads((runtime / "current.json").read_text())
    assert info["client_id"] == worker.parent.name
    assert info["generation"] and info["all_completed"] is True
    assert info["observer_id"] == "builder_run_1" and info["task_id"] == "task-1"
    from examples.workflow_builder.tools.workflow_child_supervisor.core import observed_progress
    assert observed_progress(task.parent, "builder_run_1", "Sample") == info
    assert not observed_progress(task.parent, "other_run")
    assert not observed_progress(task.parent, "builder_run_1", "Another")
    from examples.workflow_builder.tools.workflow_child_supervisor import core as supervisor
    run_dir = supervisor._run_dir(tmp_path, "builder_run_1")
    metadata = dict(run_id="builder_run_1", session="sample", target="Sample", workflow_root=str(task.parent),
                    make_target="run", status_file=str(run_dir / "status.json"))
    supervisor._write_json(run_dir / "metadata.json", metadata)
    (run_dir / "make.exit").write_text("0")
    with monkeypatch.context() as patch:
        patch.setattr(supervisor, "_session_exists", lambda _: False)
        stopped = supervisor.stop_child_workflow(tmp_path, "tasks", "builder_run_1")
        assert stopped["state"] == "stopped"
    assert info["stages_info"]["0"]["is_completed"] is True
    checkpoint = runtime / "current.json"
    resume = ["resume", "--path", str(task), "--config", args[-1], "--exit-on-completion", "--embed-tools", "off", "--cmd-api", "--cmd-listen", "127.0.0.1:0"]
    monkeypatch.delenv("UCAGENT_OBSERVER_ID")
    assert run(command, resume, tmp_path / "resume.log") == 0
    restored = json.loads(checkpoint.read_text())
    assert restored["stages_info"]["0"]["check_pass"] is True
    assert restored["generation"] != info["generation"]
    assert restored["client_id"] != info["client_id"]
    assert not observed_progress(task.parent, "builder_run_1")
    with pytest.raises(supervisor.ChildWorkflowError, match="Cannot confirm the child execution"):
        supervisor.stop_child_workflow(tmp_path, "tasks", "builder_run_1")
    original = checkpoint.read_bytes()
    path = Path(args[-1])
    config = yaml.safe_load(path.read_text())
    config["stage"][0]["task"] = ["Different work with the same name"]
    path.write_text(yaml.safe_dump(config))
    assert run(command, resume, tmp_path / "changed.log") != 0
    assert checkpoint.read_bytes() == original
    _workflow(tmp_path)
    restored["stages_info"]["0"]["meta_data"].pop("journal")
    checkpoint.write_text(json.dumps(restored))
    damaged = checkpoint.read_bytes()
    assert run(command, resume, tmp_path / "damaged.log") != 0
    assert checkpoint.read_bytes() == damaged
    assert json.loads(misleading.read_text())["all_completed"] is False
    with pytest.raises(RuntimeError, match="completion receipt"):
        run([sys.executable, "-c", "print('All stages completed')"], args)
    assert run([sys.executable, "-c", "print('All stages completed');raise SystemExit(7)"], args) == 7


@pytest.mark.parametrize("mode", ["run", "run_inc", "smoke"])
@pytest.mark.parametrize("status", [0, 9])
def test_generated_make_requires_current_success(tmp_path, mode, status):
    """Neither success text nor an old checkpoint can hide a failed or empty execution."""
    from examples.workflow_builder.tools.workflow_builder.core import generate_makefile
    (tmp_path / "Makefile").write_text(generate_makefile({
        "workflow": {"name": "sample"},
        "runtime_contract": {"required_input": [{"path": "README", "type": "file"},
                                                {"path": "rtl.v1", "type": "directory"}]},
    }))
    (tmp_path / "input/demo/rtl.v1").mkdir(parents=True)
    (tmp_path / "input/demo/README").touch()
    (tmp_path / ".ucagent").mkdir()
    (tmp_path / ".ucagent/ucagent_info.json").write_text('{"all_completed":true}')
    (tmp_path / "ucagent_setup.sh").touch()
    (tmp_path / "config").mkdir()
    for config in ("config.yaml", "config/inc.yaml"):
        (tmp_path / config).write_text("applications: []")
    (tmp_path / "worker.py").write_text(
        f"from pathlib import Path\nPath('invoked').touch()\nprint('All stages completed')\nraise SystemExit({status})\n")
    make = ["make", mode, "SMOKE_TARGET=demo", "TARGET=demo", f"PYTHON={sys.executable}",
            "UCAGENT_SETUP_CMD=true", f"UCAGENT={sys.executable} worker.py"]
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    failed = subprocess.run([*make, "GENERATED_TOOLS_CMD=false"], env=env, cwd=tmp_path, timeout=15)
    assert failed.returncode and not (tmp_path / "invoked").exists()
    result = subprocess.run([*make, "GENERATED_TOOLS_CMD=true"], env=env, cwd=tmp_path, timeout=15)
    assert result.returncode and (tmp_path / "invoked").is_file()


def test_isolated_evaluation_failure_preserves_main_task(tmp_path):
    """Exercise the real Make target without granting an evaluation the main workspace."""
    from examples.workflow_builder.tools.workflow_evaluation_control.json_store import initialize_workspace
    workspace = tmp_path / "main"
    for path in (".ucagent/history", "wfgen", "workflow", "input"):
        (workspace / path).mkdir(parents=True)
    initialize_workspace(workspace)
    for path in (".ucagent/history/item", ".ucagent/current.json", "workflow/config.yaml"):
        (workspace / path).write_text("original")
    marker = tmp_path / "observed"
    helper = tmp_path / "worker.py"
    helper.write_text("from pathlib import Path\n"
                      "assert not Path('.ucagent/history/item').exists()\n"
                      "Path('workflow/config.yaml').write_text('changed')\n"
                      f"Path({str(marker)!r}).write_text(str(Path.cwd()))\nraise SystemExit(4)\n")
    result = subprocess.run(["make", "-C", str(BUILDER), "run_eval_tools_cli", "LOCAL_CONFIG=/dev/null",
                             f"WS={workspace}", f"PYTHON={sys.executable}", f"UCAGENT={sys.executable} {helper}"],
                            timeout=25)
    assert result.returncode and not Path(marker.read_text()).exists()
    for path in (".ucagent/history/item", ".ucagent/current.json", "workflow/config.yaml"):
        assert (workspace / path).read_text() == "original"


@pytest.mark.parametrize("target", ["run_cli", "run_inc_cli"])
@pytest.mark.parametrize("status", [0, 13])
def test_builder_make_requires_current_success(tmp_path, target, status):
    """Exercise real initialization, incremental setup and the outermost Make status."""
    workspace = tmp_path / "workspace"
    (tmp_path / "input/test_input").mkdir(parents=True)
    (tmp_path / "input/guide.md").write_text("Controlled workflow")
    (workspace / "workflow").mkdir(parents=True)
    (workspace / ".ucagent").mkdir()
    previous = workspace / ".ucagent/ucagent_info.json"
    previous.write_text('{"all_completed":true}')
    helper = tmp_path / "worker.py"
    helper.write_text("from pathlib import Path\nimport sys\n"
                      "Path('invoked').write_text(sys.argv[sys.argv.index('--dut') + 1])\n"
                      f"print('All stages completed')\nraise SystemExit({status})\n")
    result = subprocess.run(["make", "-C", str(BUILDER), target, "LOCAL_CONFIG=/dev/null",
                             f"WS={workspace}", f"PYTHON={sys.executable}", f"UCAGENT={sys.executable} {helper}"],
                            timeout=40)
    assert (workspace / "invoked").read_text() == ("workflow" if target == "run_cli" else "workflow_inc")
    assert result.returncode != 0
    assert json.loads(previous.read_text()) == {"all_completed": True}


@pytest.mark.parametrize("fault", ["generation", "pid", "plan", "business", "nonce", "duplicate", "truncated", "cleanup"])
def test_private_result_is_bound_to_one_clean_invocation(tmp_path, fault, monkeypatch):
    """Only one matching, well-formed result and a successful process exit can be accepted."""
    worker = tmp_path / "worker.py"
    proof = {"generation": "a" * 32, "plan": "b" * 64, "business": "c" * 64}
    monkeypatch.setattr("ucagent.runtime.automatic.accepted_worker", lambda started: proof)
    worker.write_text("""import json, os, sys
from ucagent.runtime.automatic import COMPLETION_FD
fault = sys.argv[1]
with os.fdopen(int(os.environ[COMPLETION_FD]), "r+b") as stream:
    identity = json.loads(stream.readline())
    run = dict(identity, pid=os.getpid(), task_dir="task", task_id="task-1", client_id="a" * 32)
    def emit(name):
        stream.write(json.dumps(dict(event=name, run=run)).encode() + b"\\n")
    emit("started")
    run.update(generation="a" * 32, plan="b" * 64, business="c" * 64)
    if fault in run:
        run[fault] = 1 if fault == "pid" else "e" * len(run[fault])
    if fault == "truncated":
        stream.write(b"{")
    else:
        emit("completed")
        if fault == "duplicate":
            emit("completed")
    if fault == "cleanup":
        raise SystemExit(17)
""")
    command = [sys.executable, str(worker), fault]
    args = _workflow(tmp_path)
    if fault == "cleanup":
        assert run(command, args) == 17
    else:
        with pytest.raises(RuntimeError, match="receipt"):
            run(command, args)
