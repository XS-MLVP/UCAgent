"""End-to-end standalone acceptance and failure propagation without a model."""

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
    return ["run", "--standalone", str(workspace), "--dut", "Sample", "--config", str(config)]


def test_real_completion_and_stale_progress(tmp_path, monkeypatch):
    """Consecutive startup tools must finish in order and cleanly close the actual host."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    args = _workflow(tmp_path)
    runtime = tmp_path / ".ucagent"
    runtime.mkdir()
    misleading = runtime / "ucagent_info.json"
    misleading.write_text('{"all_completed":false}')
    command = [sys.executable, "-m", "ucagent"]
    launch = [*args, "--embed-tools", "off", "--no-history", "--exit-on-completion",
              "--cmd-api", "--cmd-listen", "127.0.0.1:0",
              "--icmd", 'tool_invoke SetCurrentStageJournal {"journal":"Inspected the provided case"}',
              "--icmd", "tool_invoke Complete {}"]
    assert run(command, launch, tmp_path / "startup.log") == 0
    info = json.loads((runtime / "current.json").read_text())
    assert info["generation"] and info["all_completed"] is True
    assert info["stages_info"]["0"]["is_completed"] is True
    checkpoint = runtime / "current.json"
    resume = [*args, "--exit-on-completion", "--embed-tools", "off", "--cmd-api", "--cmd-listen", "127.0.0.1:0"]
    assert run(command, resume, tmp_path / "resume.log") == 0
    restored = json.loads(checkpoint.read_text())
    assert restored["stages_info"]["0"]["check_pass"] is True
    assert restored["generation"] != info["generation"]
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
def test_private_result_is_bound_to_one_clean_invocation(tmp_path, fault):
    """Only one matching, well-formed result and a successful process exit can be accepted."""
    worker = tmp_path / "worker.py"
    worker.write_text("""import json, os, sys
from ucagent.runtime.executions import workspace_key
from ucagent.runtime.automatic import COMPLETION_FD
fault = sys.argv[1]
with os.fdopen(int(os.environ[COMPLETION_FD]), "r+b") as stream:
    identity = json.loads(stream.readline())
    run = dict(identity, workspace_key=workspace_key(sys.argv[2]), pid=os.getpid(),
               generation="a" * 32, plan="b" * 64, business="c" * 64)
    def emit(name):
        stream.write(json.dumps(dict(event=name, run=run)).encode() + b"\\n")
    emit("started")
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
