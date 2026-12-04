"""Stage provenance survives live changes without guessing accepted artifact identities."""

import hashlib
from types import SimpleNamespace

import pytest
from git import Actor, Repo

from test_multi_agent import make_agent, stage
from ucagent.core.stage.history import StageHistory
from ucagent.core.stage.vmanager import StageManager
from ucagent.core.multi_agent.super_agent.supervisor import StageLease


def make_history(tmp_path, entries, patterns):
    """Create a real accepted commit and independent live workspace files."""
    history_path = tmp_path / ".ucagent/history"
    history_path.mkdir(parents=True)
    repo = Repo.init(history_path)
    for name, content in entries.items():
        for root in (tmp_path, history_path):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    repo.index.add(list(entries))
    actor = Actor("Handoff test", "handoff@example.invalid")
    commit = repo.index.commit("Accepted outputs", author=actor, committer=actor).hexsha
    repo.close()
    return StageHistory(str(tmp_path), str(history_path), patterns,
                        {"hash": commit, "has_changes": True}, "out")


@pytest.mark.parametrize("mutation", ["unchanged", "changed", "deleted"])
def test_snapshot_keeps_deleted_outputs_and_detects_changes(tmp_path, mutation):
    """A deleted accepted output remains present with a missing status."""
    history = make_history(tmp_path, {"out/result.txt": b"accepted"}, ["out/*.txt"])
    target = tmp_path / "out/result.txt"
    if mutation == "changed":
        target.write_bytes(b"new content")
    elif mutation == "deleted":
        target.unlink()
    artifact, = history.artifact_provenance()["artifacts"]
    assert artifact["path"] == "out/result.txt"
    assert artifact["snapshot_sha256"] == hashlib.sha256(b"accepted").hexdigest()
    assert artifact["current_matches_snapshot"] is (mutation == "unchanged")
    assert artifact["current_status"] == ("missing" if mutation == "deleted" else "compared")
    assert artifact["snapshot_status"] == "compared"


def test_snapshot_never_guesses_output_prefix(tmp_path):
    """Identical basenames outside OUT cannot borrow another file's acceptance."""
    history = make_history(tmp_path, {"out/result.txt": b"same"}, ["result.txt"])
    (tmp_path / "result.txt").write_bytes(b"same")
    rows = {row["path"]: row for row in history.artifact_provenance()["artifacts"]}
    assert rows["result.txt"]["snapshot_sha256"] is None
    assert rows["result.txt"]["snapshot_status"] == "not_in_snapshot"
    assert rows["result.txt"]["current_matches_snapshot"] is None


def test_missing_history_and_large_files_are_not_claimed_equal(tmp_path):
    """Unavailable snapshots and intentionally unhashed data stay incomparable."""
    history = make_history(tmp_path, {"out/large.txt": b"a" * (128 * 1024 + 1)}, ["out/*.txt"])
    artifact, = history.artifact_provenance()["artifacts"]
    assert artifact["current_status"] == artifact["snapshot_status"] == "too_large_to_hash"
    assert artifact["current_matches_snapshot"] is None
    history.hist_sav_dir = str(tmp_path / ".ucagent/missing")
    result = history.artifact_provenance()
    assert result["snapshot_status"] == "unavailable"
    assert result["artifacts"][0]["snapshot_sha256"] is None


def test_provenance_limits_and_glob_path_segments(tmp_path):
    """Bounded rows use exact directory glob semantics and retain deleted matches."""
    entries = {f"out/{index:02d}.txt": str(index).encode() for index in range(14)}
    entries["out/nested/excluded.txt"] = b"nested"
    history = make_history(tmp_path, entries, ["out/*.txt"])
    (tmp_path / "out/00.txt").unlink()
    result = history.artifact_provenance()
    assert len(result["artifacts"]) == 12 and result["artifacts_truncated"]
    assert result["artifacts"][0]["path"] == "out/00.txt"
    assert result["artifacts"][0]["current_status"] == "missing"
    assert all("nested" not in row["path"] for row in result["artifacts"])


def test_provenance_rejects_link_parent(tmp_path):
    """A replaced directory cannot turn accepted provenance into a read through a link."""
    history = make_history(tmp_path, {"out/result.txt": b"accepted"}, ["out/*.txt"])
    (tmp_path / "out").rename(tmp_path / "real-output")
    try:
        (tmp_path / "out").symlink_to(tmp_path / "real-output", target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are unavailable on this host")
    artifact, = history.artifact_provenance()["artifacts"]
    assert artifact["current_status"] == "unavailable"
    assert artifact["current_sha256"] is None
    assert artifact["current_matches_snapshot"] is None


def test_stage_handoffs_only_include_recent_completed_stages(tmp_path):
    """A skipped or invalidated stage never becomes an accepted handoff."""
    history = make_history(tmp_path, {"out/result.txt": b"accepted"}, ["out/*.txt"])
    manager = StageManager.__new__(StageManager)
    manager.stages = [SimpleNamespace(
        name=f"stage-{index}", output_files=["out/*.txt"],
        is_completed=lambda index=index: index != 5,
        history_query=lambda: history, meta_get_journal=lambda: "j" * 450,
    ) for index in range(8)]
    result = manager._accepted_stage_handoffs(8)
    assert [row["source_stage_index"] for row in result] == [2, 3, 4, 6, 7]
    assert all(row["journal_excerpt"] == "j" * 400 + "...[truncated]" for row in result)
    assert all(row["snapshot_commit"] == history.commit_meta["hash"] for row in result)


def test_structured_tips_and_driver_include_todo_once(tmp_path):
    """Structured guidance retains ToDo without serializing the summary twice."""
    agent = make_agent(tmp_path)
    manager = agent.stage_manager
    manager.force_todo = True
    manager.todo_panel = SimpleNamespace(_summary=lambda: "TODO_ONCE_MARKER")
    try:
        assert manager.get_current_tips(structured=True)["todo_summary"] == "TODO_ONCE_MARKER"
        assert manager.get_current_tips().count("TODO_ONCE_MARKER") == 1
        lease = agent.multi_agent.driver.acquire("stage")
        tips = agent.multi_agent.driver.tips(lease)
        assert tips["tips"].count("TODO_ONCE_MARKER") == 1
        assert tips["accepted_stage_handoffs"] == []
        agent.multi_agent.driver.release(lease)
        manager.stage_index = len(manager.stages)
        assert isinstance(manager.get_current_tips(structured=True), dict)
        assert isinstance(manager.get_current_tips(), str)
    finally:
        agent._startup_cleanup.close()


def test_finished_scope_does_not_expose_next_stage_tips(tmp_path):
    """A completed lease offers submission without exposing the next stage's scope."""
    agent = make_agent(tmp_path, stages=[stage("first"), stage("second")])
    driver = agent.multi_agent.driver
    first = agent.stage_manager.stages[0]
    agent.stage_manager.stage_index = 1
    lease = StageLease(first, (first,), 1)
    driver.active_lease = lease
    try:
        tips = driver.tips(lease)
        assert tips["scope_done"] is True and tips["next_action"] == "SubmitTaskResult"
        assert "tips" not in tips and "accepted_stage_handoffs" not in tips
    finally:
        driver.release(lease)
        agent._startup_cleanup.close()
