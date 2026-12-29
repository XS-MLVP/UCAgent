#!/usr/bin/env python3
"""Safety and Make integration tests for copied workspace asset refresh."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest
from runtime_requirements import require_commands
from ucagent.util.asset_cache import CopiedAssets
from ucagent.util.persistence import DirectoryLease
from ucagent.util.workspace_identity import allocate_task_workspace, controller_lock, write_workspace_identity


def _task(root, role="single", prepared=True):
    task, workspace = allocate_task_workspace(root, "Demo", "ucagent:yaml")
    write_workspace_identity(workspace, role, "Demo", task_id=task, workflow="ucagent:yaml", prepared=prepared)
    return workspace


def _record(workspace, guide="guide_doc"):
    inventory = CopiedAssets(workspace)
    inventory.guide = guide
    for folder in (workspace / guide, workspace / ".ucagent/skills"):
        if not folder.is_symlink():
            for path in folder.rglob("*"):
                if path.is_file():
                    inventory.copied(path)
    inventory.save()


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "ucagent/scripts/refresh_workspace_assets.py"


def _populate_workspace(workspace: Path) -> list[Path]:
    (workspace / ".ucagent/skills/public").mkdir(parents=True)
    (workspace / ".ucagent/skills/public/SKILL.md").write_text(
        "stale skill\n", encoding="utf-8"
    )
    (workspace / "guide_doc").mkdir()
    (workspace / "guide_doc/guide.md").write_text("stale guide\n", encoding="utf-8")
    preserved = [
        workspace / ".ucagent/runtime_config.json",
        workspace / ".ucagent/ucagent_info.json",
        workspace / ".ucagent/receipts.json",
        workspace / ".ucagent/.receipt_key",
        workspace / ".ucagent/state.json",
        workspace / ".ucagent/history/stage.json",
        workspace / ".ucagent/batch_checkpoints/items.json",
        workspace / "output/result.md",
        workspace / "tests/data/session/test_demo.vcd",
        workspace / "reports/report.json",
        workspace / "Demo/build/output.bin",
        workspace / "AGENTS.md",
    ]
    for path in preserved:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("preserve\n", encoding="utf-8")
    _record(workspace)
    return preserved


def _run_script(workspace: Path, guide_doc_cache: str = "guide_doc"):
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--workspace",
            str(workspace),
            "--guide-doc-cache",
            guide_doc_cache,
        ],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def test_refresh_removes_only_copied_workspace_assets(tmp_path):
    workspace = _task(tmp_path)
    preserved = _populate_workspace(workspace)

    result = _run_script(workspace)

    assert result.returncode == 0, result.stderr or result.stdout
    assert not (workspace / ".ucagent/skills").exists()
    assert not (workspace / "guide_doc").exists()
    assert all(path.is_file() for path in preserved)
    assert "removed cache directory: .ucagent/skills" in result.stdout
    assert "removed cache directory: guide_doc" in result.stdout
    assert "Restart UCAgent" in result.stdout


def test_refresh_unlinks_cache_symlink_without_following_it(tmp_path):
    workspace = _task(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "keep.md"
    outside_file.write_text("keep\n", encoding="utf-8")
    (workspace / ".ucagent/skills").symlink_to(outside, target_is_directory=True)
    (workspace / "guide_doc").symlink_to(outside, target_is_directory=True)

    _record(workspace)
    result = _run_script(workspace)

    assert result.returncode == 0, result.stdout
    assert not (workspace / ".ucagent/skills").exists()
    assert not (workspace / "guide_doc").exists()
    assert outside_file.read_text(encoding="utf-8") == "keep\n"


def test_refresh_rejects_unsafe_workspace_and_guide_paths(tmp_path):
    workspace = _task(tmp_path)

    _record(workspace)
    for unsafe_guide in (
        "",
        "../guide_doc",
        "/tmp/guide_doc",
        "docs/../guide_doc",
        ".ucagent/guide_doc",
        "output",
    ):
        result = _run_script(workspace, unsafe_guide)
        assert result.returncode == 2

    result = _run_script(Path("/"))
    assert result.returncode == 2


def test_refresh_rejects_symlinked_cache_parent(tmp_path):
    workspace = _task(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "skills").mkdir()
    (outside / "skills/keep.md").write_text("keep\n", encoding="utf-8")
    (workspace / ".ucagent").rename(workspace / "original")
    (workspace / ".ucagent").symlink_to(outside, target_is_directory=True)
    (workspace / "guide_doc").mkdir()

    result = _run_script(workspace)

    assert result.returncode == 2
    assert (outside / "skills/keep.md").is_file()
    assert (workspace / "guide_doc").is_dir()


def test_refresh_validates_all_targets_before_removing_any_cache(tmp_path):
    workspace = _task(tmp_path)
    (workspace / ".ucagent/skills").mkdir(parents=True)
    skill_file = workspace / ".ucagent/skills/keep.md"
    skill_file.write_text("stale but recoverable\n", encoding="utf-8")
    (workspace / "guide_doc").write_text("not a directory\n", encoding="utf-8")
    _record(workspace)

    result = _run_script(workspace)

    assert result.returncode == 2
    assert skill_file.is_file()
    assert (workspace / "guide_doc").is_file()


def test_make_refresh_target_uses_explicit_workspace(tmp_path):
    """Exercise the real Make target only when Make is installed."""
    require_commands("make")
    workspace = _task(tmp_path)
    preserved = _populate_workspace(workspace)
    make_args = ["make", "refresh_Demo", f"CWD={workspace}"]

    dry_run = subprocess.run(
        ["make", "-n", "refresh_Demo", f"CWD={workspace}"],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert dry_run.returncode == 0, dry_run.stderr
    assert "refresh_workspace_assets.py" in dry_run.stdout
    assert str(workspace) in dry_run.stdout

    result = subprocess.run(
        make_args,
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr or result.stdout
    assert not (workspace / ".ucagent/skills").exists()
    assert not (workspace / "guide_doc").exists()
    assert all(path.is_file() for path in preserved)


def test_refresh_rejects_wrong_identity_and_locked_or_modified_assets(tmp_path):
    for workspace in (tmp_path / "other", _task(tmp_path, prepared=False)):
        _populate_workspace(workspace)
        assert _run_script(workspace).returncode == 2
        assert (workspace / "guide_doc/guide.md").exists()
    for role in ("single", "super"):
        workspace = _task(tmp_path, role)
        _populate_workspace(workspace)
        lock = DirectoryLease(controller_lock(workspace, role))
        try:
            assert _run_script(workspace).returncode == 2
        finally:
            lock.close()
        assert _run_script(workspace, "other_guide").returncode == 2
        result = subprocess.run(["make", "refresh_Other", f"CWD={workspace}"], cwd=REPO_ROOT,
                                capture_output=True, text=True)
        assert result.returncode and "belongs to DUT" in result.stdout
        (workspace / "guide_doc/guide.md").write_text("user edits")
        assert _run_script(workspace).returncode == 2
        assert (workspace / ".ucagent/skills/public/SKILL.md").exists()
        assert (workspace / "guide_doc/guide.md").read_text() == "user edits"


def test_refresh_uses_live_copy_record_preserves_inputs_and_reinstalls(tmp_path):
    """Use the production copy path and a non-default guide directory."""
    from ucagent import VerifyAgent

    workspace = _task(tmp_path)
    source = tmp_path / "source"
    source.mkdir()
    (source / "inputs.md").write_text("original")
    skills = tmp_path / "skills/demo"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text("---\nname: demo\ndescription: example\n---\n")
    config = tmp_path / "flow.yaml"
    config.write_text("applications: []\nguide_doc: {path: reference}\n"
                      "stage: [{name: work, desc: inspect, task: check}]\n")

    def install():
        agent = VerifyAgent(str(workspace), "Demo", None, config_file=str(config),
                            no_embed_tools=True, no_history=True, guide_doc_path=[str(source)],
                            cfg_override=[{"common.agent.backend.key_name": "langchain"},
                                          {"runtime_options.agent_model_enabled": False},
                                          {"skill.extra_path": str(skills.parent)}])
        agent._startup_cleanup.close()

    install()
    copy = workspace / "reference/inputs.md"
    skill = workspace / ".ucagent/skills/ext/demo/SKILL.md"
    assert copy.read_text() == "original" and skill.is_file()
    untracked = workspace / "reference/manual.md"
    untracked.write_text("preserve")
    assert _run_script(workspace, "reference").returncode == 2
    assert copy.is_file() and skill.is_file() and untracked.read_text() == "preserve"
    untracked.rename(tmp_path / "manual.md")
    result = subprocess.run(["make", "refresh_Demo", f"CWD={workspace}", f"PYTHON={sys.executable}"],
                            cwd=REPO_ROOT, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not copy.exists() and not skill.exists()
    (source / "inputs.md").write_text("updated")
    install()
    assert copy.read_text() == "updated" and skill.is_file()


@pytest.mark.parametrize("link", ["skill_root", "skill_file", "skill_hardlink", "guide_parent", "guide_hardlink"])
def test_install_checks_existing_asset_destinations_before_writes(tmp_path, link):
    from ucagent import VerifyAgent

    workspace = _task(tmp_path)
    skills = tmp_path / "skills/demo"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text("---\nname: demo\ndescription: example\n---\n")
    source = tmp_path / "guide"
    source.mkdir()
    (source / "input.md").write_text("installed")
    untouched = tmp_path / "user"
    untouched.mkdir()
    keep = untouched / "keep"
    keep.write_text("preserve")
    keep.chmod(0o600)
    skill_root = workspace / ".ucagent/skills"
    if link == "skill_root":
        skill_root.symlink_to(untouched, target_is_directory=True)
    elif link == "guide_parent":
        (workspace / "docs").symlink_to("user", target_is_directory=True)
        (workspace / "user").mkdir()
    else:
        destination = (workspace / "docs/reference/input.md" if link == "guide_hardlink"
                       else skill_root / "ext/demo/SKILL.md")
        destination.parent.mkdir(parents=True)
        if link.endswith("hardlink"):
            destination.hardlink_to(keep)
        else:
            destination.symlink_to(keep)
    config = tmp_path / "flow.yaml"
    config.write_text("applications: []\nguide_doc: {path: docs/reference}\n"
                      "stage: [{name: work, desc: inspect, task: check}]\n")
    try:
        with pytest.raises(ValueError, match="link"):
            agent = VerifyAgent(str(workspace), "Demo", None, config_file=str(config),
                                no_embed_tools=True, no_history=True, guide_doc_path=[str(source)],
                                cfg_override=[{"common.agent.backend.key_name": "langchain"},
                                              {"runtime_options.agent_model_enabled": False},
                                              {"skill.extra_path": str(skills.parent)}])
            agent._startup_cleanup.close()
    finally:
        assert keep.read_text() == "preserve" and keep.stat().st_mode & 0o777 == 0o600
        assert not (untouched / "ext").exists()
        assert not (workspace / "user/reference").exists()


@pytest.mark.parametrize("enabled", [True, False])
def test_document_index_respects_configured_cache_and_switch(tmp_path, monkeypatch, enabled):
    from langchain_core.embeddings import DeterministicFakeEmbedding
    from ucagent import VerifyAgent
    from ucagent.core.tools import memory

    monkeypatch.setattr(memory, "new_embed", lambda config: {
        "embed": DeterministicFakeEmbedding(size=8), "dims": 8,
    })
    workspace = _task(tmp_path)
    source = tmp_path / "guide"
    source.mkdir()
    (source / "input.md").write_text("installed")
    config = tmp_path / "flow.yaml"
    config.write_text("applications: []\nguide_doc: {path: docs/reference, enable: " + str(enabled).lower()
                      + "}\nstage: [{name: work, desc: inspect, task: check}]\n")
    agent = VerifyAgent(str(workspace), "Demo", None, config_file=str(config),
                        no_embed_tools=False, no_history=True, guide_doc_path=[str(source)],
                        cfg_override=[{"common.agent.backend.key_name": "langchain"},
                                      {"runtime_options.agent_model_enabled": False}])
    try:
        tools = {tool.name: tool for tool in agent.tool_list_base}
        assert "MemoryPut" in tools and "MemoryGet" in tools
        assert ("SemanticSearchInGuideDoc" in tools) is enabled
        directory = workspace / "docs/reference"
        assert directory.exists() is enabled
        if enabled:
            assert Path(tools["SemanticSearchInGuideDoc"].doc_path) == directory
            assert (directory / "input.md").read_text() == "installed"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("path", [".ucagent/history", "docs/../other", " guide", "/tmp/docs", "."])
def test_guide_path_rejected_during_configuration(path):
    from ucagent.core.agent.settings import GuideSettings
    with pytest.raises(ValueError):
        GuideSettings(path=path)
