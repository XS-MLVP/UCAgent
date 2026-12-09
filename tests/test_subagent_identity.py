"""Framework-owned Sub identities across dependencies, attempts and process restarts."""
import json

import pytest

from test_multi_agent import make_agent, stage, parallel_agent, parallel_plan, tool, finish, submit_ready


def test_sub_ids_ignore_planner_names_and_preserve_dependency_mapping(tmp_path):
    """Arbitrary plan references cannot choose IDs or bypass a producer dependency."""
    agent = parallel_agent(tmp_path, count=2)
    service = agent.multi_agent
    plan = parallel_plan(count=2, plan_id="model-chosen-plan")
    plan["tasks"][0]["id"] = "work01"
    plan["tasks"][1]["id"] = "arbitrary-review-name"
    plan["tasks"][1]["depends_on"] = ["work01"]
    starts = []

    def run(worker):
        """Check dependency admission and the actual worker message and file identities."""
        starts.append(worker.record.key)
        if worker.record.spec.depends_on:
            assert service.records[starts[0]].state == "verified"
        assert worker.message_sender.endswith("/" + worker.record.key)
        assert worker.session_dir.parent.name == worker.record.key
        tool(worker, "EditTextFile", path=worker.record.spec.outputs[0], content="evidence")
        submit_ready(worker, summary="Verified output")

    service.runner_factory = run
    try:
        invalid = {**plan, "plan_id": "rejected", "tasks": [
            {**plan["tasks"][0], "depends_on": ["missing-reference"]}]}
        with pytest.raises(ValueError, match="dependencies"):
            service.submit(invalid)
        assert service._worker_sequences == {}
        service.submit(plan)
        result = finish(service, plan["plan_id"])
        expected = ["stage-001-parallel-sub-001", "stage-001-parallel-sub-002"]
        assert result["plans"][plan["plan_id"]]["state"] == "completed", result
        assert starts == expected
        assert result["plans"][plan["plan_id"]]["task_refs"] == dict(zip(
            ["work01", "arbitrary-review-name"], expected))
        assert [row["task_id"] for row in result["tasks"]] == expected
        assert all(row["stage_index"] == 0 and row["plan_id"] == plan["plan_id"] for row in result["tasks"])
        duplicate = service.submit(plan)
        assert duplicate["plans"] == result["plans"]
        assert service._worker_sequences == {0: 2}
    finally:
        service.close(5)
        agent._startup_cleanup.close()


def test_sub_id_survives_internal_retry_and_changes_with_stage(tmp_path):
    """Retries keep one ID; a later stage uses its actual workflow position and name."""
    agent = make_agent(tmp_path, stages=[stage("Build_DUT", output_files=["out/first.txt"]),
                                        stage("run-tests", output_files=["out/second.txt"])])
    service = agent.multi_agent
    starts = []

    def run(worker):
        """Fail once before work, then produce the real artifact for each stage."""
        starts.append((worker.record.key, worker.record.attempt))
        if len(starts) == 1:
            raise RuntimeError("Transient execution failure")
        path = "out/first.txt" if worker.record.stage_index == 0 else "out/second.txt"
        tool(worker, "EditTextFile", path=path, content="evidence")
        submit_ready(worker, summary="Verified stage")

    service.runner_factory = run
    try:
        for name in ("first", "second"):
            service.submit({"plan_id": name, "tasks": [{"instruction": "Verify current stage"}]})
            result = finish(service, name)
            assert result["plans"][name]["state"] == "completed", result
            assert result["tasks"][0]["task_ref"] == "sub-01"
        assert starts == [("stage-001-build-dut-sub-001", 1),
                          ("stage-001-build-dut-sub-001", 2),
                          ("stage-002-run-tests-sub-001", 1)]
    finally:
        service.close(5)
        agent._startup_cleanup.close()


def test_sub_sequence_survives_restart_without_rewriting_saved_workers(tmp_path):
    """Checkpoint recovery retains old references and allocates the next stage number."""
    agent = make_agent(tmp_path)
    service = agent.multi_agent
    try:
        # Cancel before the scheduler can start, retaining a genuine admitted worker.
        with service._cv:
            result = service.submit({"plan_id": "before", "tasks": [{"id": "work01", "instruction": "Work"}]})
            original = result["tasks"][0]["task_id"]
            service.cancel("before")
        finish(service, "before")
        history = service.history("workers")
        assert len(history["entries"]) == 1 and not history["has_more"]
        entry_id = history["entries"][0]["entry_id"]
        saved_worker = service.history("workers", entry_id=entry_id)
        assert saved_worker["entry"]["task_id"] == original
        assert saved_worker["entry"]["plan_id"] == "before"
        assert saved_worker["entry"]["task_ref"] == "work01"
    finally:
        service.close(5)
        agent._startup_cleanup.close()
    checkpoint = tmp_path / ".ucagent/ucagent_info.json"
    restored = make_agent(tmp_path, no_history=False)
    service = restored.multi_agent

    def run(worker):
        """Finish through the restored service using the existing stage gate."""
        tool(worker, "EditTextFile", path="out/result.md", content="continued evidence")
        submit_ready(worker, summary="Continued work")

    service.runner_factory = run
    try:
        assert service.history("workers", entry_id=entry_id) == saved_worker
        service.submit({"plan_id": "after", "tasks": [{"id": "another-name", "instruction": "Continue"}]})
        result = finish(service, "after")
        assert result["plans"]["after"]["state"] == "completed", result
        assert result["tasks"][0]["task_id"] == "stage-001-one-sub-002"
        data = json.loads(checkpoint.read_text())["multi_agent"]
        assert service.history("workers", entry_id=entry_id) == saved_worker
        assert data["worker_sequences"] == {"0": 2}
        assert (tmp_path / "out/result.md").read_text() == "continued evidence"
    finally:
        service.close(5)
        restored._startup_cleanup.close()
