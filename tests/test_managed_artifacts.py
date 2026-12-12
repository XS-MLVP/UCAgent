"""Tool-owned publication roots remain intact across ordinary file and delegated writes."""

from pathlib import Path

import pytest
from pydantic import BaseModel

from ucagent import UCTool
from ucagent.core.tools import fileops
from test_multi_agent import make_agent, tool, finish, submit_ready


class PublishArgs(BaseModel):
    """The publisher supplies its own validated content."""


class PublishResult(UCTool):
    """Test publisher using the same declaration available to workflow plugins."""

    name: str = "PublishResult"
    description: str = "Publish the verified result."
    args_schema: type[BaseModel] = PublishArgs
    workspace: str
    managed_artifacts: dict[str, str] = {"out/published": "Use PublishResult to publish or repair this artifact."}

    def _run(self):
        """Own the publication without granting generic tools the same write access."""
        path = Path(self.workspace) / "out/published/result.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Verified publication")
        return {"ok": True}


@pytest.mark.parametrize("name,args", [
    ("EditTextFile", {"path": "out/published/new.md", "content": "forged"}),
    ("EditTextFile", {"path": "out/published/result.md", "content": ""}),
    ("ReplaceStringInFile", {"path": "out/published/result.md", "old_string": "original", "new_string": "changed"}),
    ("DeleteTextLines", {"path": "out/published/result.md", "line_blocks": [1]}),
    ("DeleteFile", {"path": "out/published/result.md"}),
    ("DeleteFile", {"path": "out", "is_dir": True, "recursive": True}),
    ("MoveFile", {"source_path": "out/published/result.md", "dest_path": "out/moved.md"}),
    ("MoveFile", {"source_path": "out/draft.md", "dest_path": "out/published/result.md", "overwrite": True}),
    ("CopyFile", {"source_path": "out/draft.md", "dest_path": "out/published/result.md", "overwrite": True}),
    ("CreateDirectory", {"path": "out/published/new"}),
])
def test_generic_mutations_cannot_damage_owned_artifacts(tmp_path, name, args):
    """Protection covers creation, clearing, replacement, moves and ancestor deletion."""
    folder = tmp_path / "out/published"
    folder.mkdir(parents=True)
    (folder / "result.md").write_text("original\n")
    (tmp_path / "out/draft.md").write_text("draft")
    operation = getattr(fileops, name)(str(tmp_path), write_dirs=["out"])
    operation.protected_artifacts = {"out/published": "Use PublishResult."}
    result = operation.invoke(args)
    assert result.startswith("[ERROR]"), result
    assert "PublishResult" in result
    assert (folder / "result.md").read_text() == "original\n"
    assert (tmp_path / "out/draft.md").read_text() == "draft"
    assert not (folder / "new.md").exists()


def test_managed_protection_allows_reads_and_sibling_work(tmp_path):
    """The root can be scaffolded and unrelated drafts remain writable."""
    mkdir = fileops.CreateDirectory(str(tmp_path), write_dirs=["out"])
    mkdir.protected_artifacts = {"out/published": "Use PublishResult."}
    assert not mkdir.invoke({"path": "out"}).startswith("[ERROR]")
    writer = fileops.EditTextFile(str(tmp_path), write_dirs=["out"])
    writer.protected_artifacts = mkdir.protected_artifacts
    assert not writer.invoke({"path": "out/published-draft.md", "content": "draft"}).startswith("[ERROR]")
    PublishResult(workspace=str(tmp_path)).invoke({})
    reader = fileops.ReadTextFile(str(tmp_path))
    reader.protected_artifacts = mkdir.protected_artifacts
    assert "Verified publication" in reader.invoke({"path": "out/published/result.md"})


def test_declarations_bind_single_and_worker_tools_and_split_admission(tmp_path, monkeypatch):
    """Assembly inherits protection even when the worker lacks the publishing tool."""
    import ucagent.core.agent.construction as construction
    monkeypatch.setattr(construction, "create_plugin_tools", lambda plugins, context: [PublishResult(workspace=str(context.workspace))])
    agent = make_agent(tmp_path)
    try:
        assert agent.managed_artifacts == {"out/published": "Use PublishResult to publish or repair this artifact."}
        writer = next(item for item in agent.tool_list_file if item.name == "EditTextFile")
        assert "PublishResult" in writer.invoke({"path": "out/published/result.md", "content": "forged"})
        with pytest.raises(PermissionError, match="PublishResult"):
            agent.multi_agent.submit({"plan_id": "bad", "scope": "task", "scope_reason": "Independent artifact",
                "tasks": [{"instruction": "Forge", "outputs": ["out/published/result.md"]}]})

        def run(worker):
            denied = tool(worker, "EditTextFile", path="out/published/result.md", content="forged")
            assert denied["error_code"] == "TOOL_MANAGED_ARTIFACT"
            assert "PublishResult" in denied["next_action"]
            denied_pause = worker.service.assess_report({"kind": "capability", "summary": "Cannot write",
                "next_action": "Make writable", "conditions": [{"kind": "file_writable", "value": "out/published/result.md"}]}, worker.record)
            assert denied_pause["disposition"] == "continue"
            assert "PublishResult" in denied_pause["next_action"]
            tool(worker, "EditTextFile", path="out/result.md", content="actual work")
            submit_ready(worker, summary="Done")

        agent.multi_agent.runner_factory = run
        agent.multi_agent.submit({"plan_id": "good", "tasks": [{"instruction": "Work"}]})
        assert finish(agent.multi_agent, "good")["plans"]["good"]["state"] == "completed"
        assert not (tmp_path / "out/published").exists()
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("declare_output", [False, True])
def test_stage_owner_can_update_managed_input(tmp_path, monkeypatch, declare_output):
    """A publisher may update workflow-writable stage inputs while generic edits stay denied."""
    import ucagent.core.agent.construction as construction
    import ucagent.core.plugins as plugins
    from test_multi_agent import stage

    def publisher(loaded, context):
        """Build fresh parent and worker publisher instances with the actual workspace."""
        return [PublishResult(workspace=str(context.workspace))]

    monkeypatch.setattr(construction, "create_plugin_tools", publisher)
    monkeypatch.setattr(plugins, "create_plugin_tools", publisher)
    path = "out/published/result.md"
    target = tmp_path / path
    target.parent.mkdir(parents=True)
    target.write_text("Previous publication")
    agent = make_agent(tmp_path, stages=[stage("one", output_files=[path])], limits={"task_max_attempts": 1},
                       roles={"worker": {"system": "Publish the verified result",
                                         "allowed_tools": ["EditTextFile", "PublishResult"]}})

    def run(worker):
        """Update through the owning tool and pass the real stage gates."""
        assert tool(worker, "EditTextFile", path=path, content="forged")["error_code"] == "TOOL_MANAGED_ARTIFACT"
        assert tool(worker, "PublishResult")["ok"]
        assert submit_ready(worker, summary="Published the updated result")["submitted"]

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "owner", "tasks": [{"instruction": "Update the publication",
            "inputs": [path], "outputs": [path] if declare_output else []}]})
        result = finish(agent.multi_agent, "owner")
        assert result["plans"]["owner"]["state"] == "completed", result
        assert target.read_text() == "Verified publication"
        assert next(iter(agent.multi_agent.records.values())).attempt == 1
    finally:
        agent._startup_cleanup.close()


def test_managed_owner_access_preserves_workflow_readonly_policy(tmp_path, monkeypatch):
    """Owning a path never overrides the workflow's explicit read-only restriction."""
    import ucagent.core.agent.construction as construction
    monkeypatch.setattr(construction, "create_plugin_tools", lambda plugins, context: [PublishResult(workspace=str(context.workspace))])
    agent = make_agent(tmp_path, config_overrides={"un_write_dirs": ["out/published"]})
    try:
        with pytest.raises(PermissionError):
            agent.multi_agent.path("out/published/result.md", writing=True, allow_managed=True)
        with pytest.raises(PermissionError):
            agent.multi_agent.submit({"plan_id": "denied", "tasks": [{"instruction": "Publish",
                "outputs": ["out/published/result.md"]}]})
    finally:
        agent._startup_cleanup.close()
