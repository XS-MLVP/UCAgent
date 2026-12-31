"""Focused tests for framework read-only input_bundles handoff and validation."""

import json
from pathlib import Path
import stat

import pytest

from ucagent.core.plugins import PluginError, PluginWorkflow
from ucagent.core.task.contracts import AgentArtifactRef, AgentBundleRef, WorkflowRequest, WorkflowRunResult
from ucagent.core.task.result import sha256_file
from ucagent.runtime.workflow_evidence import WorkflowEvidence
from ucagent.runtime.workspace_preparation import PreparationJob


def _seed_accepted(history_root: Path, task_id: str, client_id: str, files: dict[str, bytes], workflow: str = "toffee-ut:ut"):
    accepted = history_root / "task_history" / task_id / client_id / "accepted"
    artifacts = []
    for rel, raw in files.items():
        path = accepted / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        artifacts.append({"path": rel, "size": len(raw), "sha256": sha256_file(path)})
    receipt = WorkflowRunResult(
        task_id=task_id,
        workflow=workflow,
        client_id=client_id,
        workspace_id="ws-1",
        status="succeeded",
        artifacts=artifacts,
    )
    (accepted / "receipt.json").write_text(receipt.model_dump_json(), encoding="utf-8")


def test_workflow_request_and_plugin_validate_input_bundles(tmp_path):
    cfg = tmp_path / "wf.yaml"
    cfg.write_text("output: output\n", encoding="utf-8")
    wf = PluginWorkflow(
        name="audit",
        config_file=cfg,
        inputs={"inputs/topology.json": "Topology"},
        input_bundles={"inputs/peer_a": "Peer A bundle", "inputs/peer_b": "Peer B bundle"},
    )
    assert set(wf.input_bundles) == {"inputs/peer_a", "inputs/peer_b"}

    with pytest.raises(PluginError, match="overlaps"):
        PluginWorkflow(
            name="bad",
            config_file=cfg,
            inputs={"inputs/peer_a/file.json": "Conflict"},
            input_bundles={"inputs/peer_a": "Peer A"},
        )

    with pytest.raises(PluginError, match="nest"):
        PluginWorkflow(
            name="nested",
            config_file=cfg,
            input_bundles={"inputs/peer_a": "Outer", "inputs/peer_a/sub": "Inner"},
        )

    req = WorkflowRequest(
        agent_mode="single",
        workflow="cross-verify:audit",
        instruction="Audit link",
        inputs={"inputs/topology.json": AgentArtifactRef(task_id="task-1", client_id="c1", path="output/topology.json")},
        input_bundles={
            "inputs/peer_a": AgentBundleRef(task_id="task-2", client_id="c2", prefix="ut_project", include=["docs/*", "env/*"])
        },
    )
    assert req.input_bundles["inputs/peer_a"].prefix == "ut_project"

    with pytest.raises(ValueError, match="overlaps"):
        WorkflowRequest(
            agent_mode="single",
            workflow="cross-verify:audit",
            instruction="Conflict",
            inputs={"inputs/peer_a/summary.json": AgentArtifactRef(task_id="task-1", client_id="c1", path="a.json")},
            input_bundles={"inputs/peer_a": AgentBundleRef(task_id="task-2", client_id="c2")},
        )


def test_evidence_bundle_mounts_readonly_and_rejects_tamper(tmp_path):
    evidence = WorkflowEvidence(tmp_path / "master_db")
    _seed_accepted(
        tmp_path / "master_db",
        "task-2",
        "client-2",
        {
            "ut_project/docs/cross-evidence.json": b'{"dut":"uart_tx"}\n',
            "ut_project/env/driver.py": b"def drive():\n    return 1\n",
            "ut_project/tests/test_tx.py": b"def test_ok():\n    assert True\n",
            "ut_project/results/r1/wave.fst": b"\x00\x01\x02FST",
            "other/ignore.txt": b"skip",
        },
    )

    entries, metadata = evidence.bundle(
        "task-2",
        "client-2",
        prefix="ut_project",
        include=["docs/*", "env/*", "tests/*", "results/*"],
        exclude=["*.tmp"],
    )
    assert sorted(rel for rel, _, _ in entries) == [
        "docs/cross-evidence.json",
        "env/driver.py",
        "results/r1/wave.fst",
        "tests/test_tx.py",
    ]
    assert metadata["task_id"] == "task-2"
    assert metadata["prefix"] == "ut_project"

    source = tmp_path / "src"
    source.mkdir()
    (source / "Top.sv").write_text("module Top; endmodule\n", encoding="utf-8")
    cfg = tmp_path / "wf.yaml"
    cfg.write_text("output: output\n", encoding="utf-8")
    wf = PluginWorkflow(name="audit", config_file=cfg, input_bundles={"inputs/peer_a": "Peer A"})
    workspace = tmp_path / "ws"
    job = PreparationJob(wf, source, workspace, "Top", {}, input_bundles=[("inputs/peer_a", entries, metadata)])
    job.execute()
    assert job.error is None

    mounted_env = workspace / "inputs/peer_a/env/driver.py"
    assert mounted_env.read_text(encoding="utf-8") == "def drive():\n    return 1\n"
    assert stat.S_IMODE(mounted_env.stat().st_mode) == 0o444

    manifest = json.loads((workspace / "inputs/peer_a/.bundle_manifest.json").read_text(encoding="utf-8"))
    assert manifest["workflow"] == "toffee-ut:ut"
    assert "env/driver.py" in manifest["files"]

    with pytest.raises(ValueError, match="No accepted artifacts matched"):
        evidence.bundle("task-2", "client-2", prefix="nonexistent")

    # Tamper with an archived artifact and verify rejection.
    archived = tmp_path / "master_db/task_history/task-2/client-2/accepted/ut_project/env/driver.py"
    archived.chmod(0o644)
    archived.write_text("tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="digest does not match"):
        evidence.bundle("task-2", "client-2", prefix="ut_project")


def test_optional_inputs_validation_and_policy(tmp_path):
    from types import SimpleNamespace
    from ucagent.core.orchestration import policy
    from ucagent.core.orchestration.session_contracts import OrchestrationRequest

    cfg = tmp_path / "wf.yaml"
    cfg.write_text("output: output\n", encoding="utf-8")
    wf = PluginWorkflow(
        name="incremental",
        config_file=cfg,
        optional_inputs={"inputs/extra_spec.md": "Optional supplement"},
        input_bundles={"inputs/baseline": "Baseline UT bundle"},
    )
    assert set(wf.optional_inputs) == {"inputs/extra_spec.md"}

    with pytest.raises(PluginError, match="disjoint"):
        PluginWorkflow(
            name="dup",
            config_file=cfg,
            inputs={"inputs/extra_spec.md": "Req"},
            optional_inputs={"inputs/extra_spec.md": "Opt"},
        )

    catalog = SimpleNamespace(entries={"toffee-ut:incremental": SimpleNamespace(workflow=wf, unavailable=None)})
    settings = SimpleNamespace(launch=SimpleNamespace(profiles={"standard": object()}))
    bundle_ref = AgentBundleRef(task_id="task-1", client_id="c1", prefix="ut_project")

    # Allowed without optional_inputs
    req_standalone = OrchestrationRequest(
        workflow="toffee-ut:incremental",
        instruction="RTL diff incremental",
        input_bundles={"inputs/baseline": bundle_ref},
    )
    assert policy.select_entry(catalog, settings, req_standalone).workflow is wf

    # Allowed with optional_inputs
    req_with_opt = OrchestrationRequest(
        workflow="toffee-ut:incremental",
        instruction="Supplement incremental",
        inputs={"inputs/extra_spec.md": AgentArtifactRef(task_id="task-2", client_id="c2", path="output/supplements/peer_b.md")},
        input_bundles={"inputs/baseline": bundle_ref},
    )
    assert policy.select_entry(catalog, settings, req_with_opt).workflow is wf

    # Unknown input key rejected
    req_bad = OrchestrationRequest(
        workflow="toffee-ut:incremental",
        instruction="Unknown input",
        inputs={"inputs/unknown.md": AgentArtifactRef(task_id="task-2", client_id="c2", path="output/x.md")},
        input_bundles={"inputs/baseline": bundle_ref},
    )
    with pytest.raises(ValueError, match="optional_inputs"):
        policy.select_entry(catalog, settings, req_bad)
