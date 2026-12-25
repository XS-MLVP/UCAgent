"""Framework-owned Sub identities across dependencies, attempts and process restarts."""
import json

import pytest

from test_multi_agent import make_agent, stage, parallel_agent, parallel_plan, tool, finish, submit_ready


def test_sub_ids_ignore_planner_names_and_preserve_dependency_mapping(tmp_path):
    """Arbitrary plan references cannot choose IDs or bypass a producer dependency."""
    agent = parallel_agent(tmp_path, count=2)
    service = agent.multi_agent
    plan = parallel_plan(count=2, plan_id="model-chosen-plan")
    plan["tasks"][0]["task_ref"] = "work01"
    plan["tasks"][1]["task_ref"] = "arbitrary-review-name"
    plan["tasks"][1]["depends_on"] = ["work01"]
    starts = []

    def run(sub):
        """Check dependency admission and the actual sub message and file identities."""
        starts.append(sub.record.key)
        if sub.record.spec.depends_on:
            assert service.records[starts[0]].state == "verified"
        assert sub.message_sender.endswith("/" + sub.record.key)
        assert sub.session_dir.parent.name == sub.record.key
        tool(sub, "EditTextFile", path=sub.record.spec.outputs[0], content="evidence")
        submit_ready(sub, summary="Verified output")

    service.runner_factory = run
    try:
        invalid = {**plan, "plan_id": "rejected", "tasks": [
            {**plan["tasks"][0], "depends_on": ["missing-reference"]}]}
        with pytest.raises(ValueError, match="dependencies"):
            service.submit(invalid)
        assert service._sub_sequences == {}
        service.submit(plan)
        result = finish(service, plan["plan_id"])
        expected = ["stage-001-parallel-sub-001", "stage-001-parallel-sub-002"]
        assert result["plans"][plan["plan_id"]]["state"] == "completed", result
        assert starts == expected
        assert result["plans"][plan["plan_id"]]["task_refs"] == dict(zip(
            ["work01", "arbitrary-review-name"], expected))
        assert [row["sub_id"] for row in result["tasks"]] == expected
        assert all(row["stage_index"] == 0 and row["plan_id"] == plan["plan_id"] for row in result["tasks"])
        duplicate = service.submit(plan)
        assert duplicate["plans"] == result["plans"]
        assert service._sub_sequences == {0: 2}
    finally:
        service.close(5)
        agent._startup_cleanup.close()


def test_sub_id_survives_internal_retry_and_changes_with_stage(tmp_path):
    """Retries keep one ID; a later stage uses its actual workflow position and name."""
    agent = make_agent(tmp_path, stages=[stage("Build_DUT", output_files=["out/first.txt"]),
                                        stage("run-tests", output_files=["out/second.txt"])])
    service = agent.multi_agent
    starts = []

    def run(sub):
        """Fail once before work, then produce the real artifact for each stage."""
        starts.append((sub.record.key, sub.record.sub_attempt))
        if len(starts) == 1:
            raise RuntimeError("Transient execution failure")
        path = "out/first.txt" if sub.record.stage_index == 0 else "out/second.txt"
        tool(sub, "EditTextFile", path=path, content="evidence")
        submit_ready(sub, summary="Verified stage")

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


def test_sub_sequence_survives_restart_without_rewriting_saved_subs(tmp_path):
    """Checkpoint recovery retains old references and allocates the next stage number."""
    agent = make_agent(tmp_path)
    service = agent.multi_agent
    try:
        # Cancel before the scheduler can start, retaining a genuine admitted sub.
        with service._cv:
            result = service.submit({"plan_id": "before", "tasks": [{"task_ref": "work01", "instruction": "Work"}]})
            original = result["tasks"][0]["sub_id"]
            service.cancel("before")
        finish(service, "before")
        history = service.history("subs")
        assert len(history["entries"]) == 1 and not history["has_more"]
        entry_id = history["entries"][0]["entry_id"]
        saved_sub = service.history("subs", entry_id=entry_id)
        assert saved_sub["entry"]["sub_id"] == original
        assert saved_sub["entry"]["plan_id"] == "before"
        assert saved_sub["entry"]["task_ref"] == "work01"
    finally:
        service.close(5)
        agent._startup_cleanup.close()
    checkpoint = tmp_path / ".ucagent/ucagent_info.json"
    restored = make_agent(tmp_path, no_history=False)
    service = restored.multi_agent

    def run(sub):
        """Finish through the restored service using the existing stage gate."""
        tool(sub, "EditTextFile", path="out/result.md", content="continued evidence")
        submit_ready(sub, summary="Continued work")

    service.runner_factory = run
    try:
        assert service.history("subs", entry_id=entry_id) == saved_sub
        service.recover({"issue_id": service.issue["id"]}, start=False)
        service.submit({"plan_id": "after", "tasks": [{"task_ref": "another-name", "instruction": "Continue"}]})
        result = finish(service, "after")
        assert result["plans"]["after"]["state"] == "completed", result
        assert result["tasks"][0]["sub_id"] == "stage-001-one-sub-002"
        data = json.loads(checkpoint.read_text())["multi_agent"]
        assert service.history("subs", entry_id=entry_id) == saved_sub
        assert data["sub_sequences"] == {"0": 2}
        assert (tmp_path / "out/result.md").read_text() == "continued evidence"
    finally:
        service.close(5)
        restored._startup_cleanup.close()
