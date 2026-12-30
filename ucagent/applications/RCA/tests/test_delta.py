import json
from shutil import copytree

import pytest

from rca.delta import archive, inventory, stage


@pytest.fixture
def inputs(tmp_path):
    src = tmp_path / "source"
    results = src / "ut_project/results"
    results.mkdir(parents=True)
    (src / "claim.json").write_text("{}")
    (results / "previous.fst").write_bytes(b"original")
    task = tmp_path / "task"
    copytree(src, task)
    (task / ".ucagent").mkdir()
    (task / ".ucagent/runtime_config.json").write_text(json.dumps({
        "DUT": "Top", "OUT": "ut_project", "launch_context": {"workflow_ref": "rca-inquiry:reproduce"}}))
    (task / "ut_project/results/new.fst").write_bytes(b"new")
    return src, task, tmp_path / "increments/first"


def test_only_new_files_and_replay(inputs):
    src, task, dest = inputs
    before = inventory(src)
    result = archive(*inputs)
    assert result["files"] == 1
    assert list(inventory(dest / "files")) == ["ut_project/results/new.fst"]
    assert archive(*inputs, verify=True) == result
    with pytest.raises(FileExistsError):
        archive(*inputs)
    assert inventory(src) == before
    assert archive(src, task, dest.parent / "second") == result


@pytest.mark.parametrize("action", ["changed", "deleted", "link", "unrelated"])
def test_refuse_changed_or_unrelated_files(inputs, action):
    src, task, dest = inputs
    old = task / "ut_project/results/previous.fst"
    if action == "changed":
        old.write_bytes(b"x")
    elif action == "deleted":
        old.unlink()
    elif action == "link":
        (old.parent / "extra").symlink_to(src / "claim.json")
    else:
        (task / "random").touch()
    with pytest.raises(ValueError):
        archive(*inputs)
    assert not dest.exists()
    assert (src / "ut_project/results/previous.fst").read_bytes() == b"original"


def test_refuse_archive_inside_workspaces(inputs):
    src, task, _ = inputs
    for path in [src / "evidence", task / "ut_project/results/archive"]:
        with pytest.raises(ValueError, match="Overlapping"):
            archive(src, task, path)
        assert not path.exists()


def test_detect_changed_increment(inputs):
    _, _, dest = inputs
    archive(*inputs)
    item = dest / "files/ut_project/results/new.fst"
    item.chmod(0o600)
    item.write_bytes(b"changed")
    with pytest.raises(ValueError, match="does not match"):
        archive(*inputs, verify=True)


def test_incomplete_destination_not_reused(inputs):
    _, _, dest = inputs
    dest.mkdir(parents=True)
    (dest / "evidence").write_bytes(b"interrupted")
    with pytest.raises(FileExistsError):
        archive(*inputs)
    assert (dest / "evidence").read_bytes() == b"interrupted"
    assert not (dest / "manifest.json").exists()


def test_stage_independent_before_run(inputs):
    src, task, dest = inputs
    (src / "ut_project/env").mkdir()
    job = dest.parent / "job"
    work = stage(src, job)
    assert (work / "ut_project/env").is_dir()
    baseline = job / "baseline.json"
    assert inventory(work) == json.loads(baseline.read_bytes()) == inventory(src)
    with pytest.raises(FileExistsError):
        stage(src, job)
    archive(work, task, dest, baseline=baseline)
    for root in (work, task):
        (root / "claim.json").write_text("changed")
    assert (src / "claim.json").read_text() == "{}"
    with pytest.raises(ValueError, match="baseline"):
        archive(work, task, dest.parent / "other", baseline=baseline)


def test_stage_rejects_link_and_nested_job(inputs):
    src, _, dest = inputs
    with pytest.raises(ValueError, match="Overlapping"):
        stage(src, src / "job")
    (src / "__pycache__").symlink_to(src)
    with pytest.raises(ValueError, match="link"):
        stage(src, dest)
    assert not dest.exists()
