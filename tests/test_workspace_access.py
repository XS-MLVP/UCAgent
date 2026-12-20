"""Operator file operations, child deletion and HTTP workspace confinement."""

import io
import json
import os
from pathlib import Path
import tarfile
from urllib.parse import quote

import pytest

from test_control_api_runtime import api
from ucagent.core.workspace.files import WorkspaceAccessError, WorkspaceFiles
from ucagent.runtime.project_runs import project_id
from ucagent.runtime.workspace.access import WorkspaceAccess
from ucagent.util.project import declare_project, task_directory


def saved_workspace(root):
    """Create a minimal canonical saved workspace without a running Agent."""
    (root / ".ucagent").mkdir(parents=True)
    (root / ".ucagent/ucagent_info.json").write_text(json.dumps({
        "mission_name": "saved mission", "stage_index": 0, "stages_info": {},
        "all_completed": False, "is_agent_exit": False}))
    return root


def test_file_operations_preserve_permissions_and_confine_renames(tmp_path):
    """Exercise actual reads, exclusive creation, overwrite, rename and recursive delete."""
    files = WorkspaceFiles(tmp_path)
    assert files.write_text("a.txt", "first", create=True)["size"] == 5
    with pytest.raises(WorkspaceAccessError) as error:
        files.write_text("a.txt", "replace", create=True)
    assert error.value.code == "conflict"
    files.write_text("a.txt", "second")
    assert files.read_text("a.txt")["content"] == "second"
    assert files.rename("a.txt", "b.txt") == "b.txt"
    for name in ("../escape", "nested/name", ".", ".."):
        with pytest.raises(WorkspaceAccessError):
            files.rename("b.txt", name)
    (tmp_path / "folder").mkdir()
    files.write_text("folder/inside.txt", "data")
    files.delete("folder")
    assert not (tmp_path / "folder").exists()
    for root in ("", ".", "/"):
        with pytest.raises(WorkspaceAccessError):
            files.delete(root)
    assert files.read_text("b.txt")["content"] == "second"


@pytest.mark.parametrize("operation", ["read", "write", "upload", "rename", "delete"])
def test_final_symlink_targets_cannot_escape(tmp_path, operation):
    """All file operations reject an existing final symlink outside the selected root."""
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("protected")
    (root / "linked.txt").symlink_to(outside)
    files = WorkspaceFiles(root)
    with pytest.raises(WorkspaceAccessError):
        if operation == "read":
            files.read_text("linked.txt")
        elif operation == "write":
            files.write_text("linked.txt", "changed")
        elif operation == "upload":
            with files.upload("", "linked.txt") as (stream, _):
                stream.write(b"changed")
        elif operation == "rename":
            files.rename("linked.txt", "renamed.txt")
        else:
            files.delete("linked.txt")
    assert outside.read_text() == "protected"
    assert (root / "linked.txt").is_symlink()


def test_deleting_in_root_symlink_keeps_its_target(tmp_path):
    """Deleting a link acts on the entry, not the in-root directory it points at."""
    directory = tmp_path / "directory"
    directory.mkdir()
    (directory / "keep.txt").write_text("keep")
    (tmp_path / "alias").symlink_to(directory, target_is_directory=True)
    WorkspaceFiles(tmp_path).delete("alias")
    assert (directory / "keep.txt").read_text() == "keep"


def test_parent_cleanup_preserves_ordinary_files_and_siblings(tmp_path):
    """Deletion cannot reclaim wrappers containing ordinary files or another workspace."""
    child = saved_workspace(tmp_path / "wrapper/child")
    sibling = saved_workspace(tmp_path / "wrapper/sibling")
    note = tmp_path / "wrapper/keep.txt"
    note.write_text("operator data")
    access = WorkspaceAccess(tmp_path)
    result = access.delete_subworkspace("wrapper/child")
    assert result["cleaned_parent_paths"] == []
    assert not child.exists() and sibling.is_dir() and note.read_text() == "operator data"
    access.delete_subworkspace("wrapper/sibling")
    assert note.read_text() == "operator data"


def test_parent_cleanup_removes_only_empty_wrappers(tmp_path):
    """Empty wrappers are reclaimed, while the base and explicit opt-out are preserved."""
    saved_workspace(tmp_path / "outer/inner/child")
    access = WorkspaceAccess(tmp_path)
    result = access.delete_subworkspace("outer/inner/child")
    assert result["cleaned_parent_paths"] == ["outer/inner", "outer"]
    assert tmp_path.is_dir()
    saved_workspace(tmp_path / "outer/child")
    access.delete_subworkspace("outer/child", cleanup_parents=False)
    assert (tmp_path / "outer").is_dir()
    with pytest.raises(WorkspaceAccessError):
        access.delete_subworkspace("")


def test_web_operator_policy_and_child_selection(api, tmp_path):
    """Web writes use operator permissions without updating LLM tools or parent workflow."""
    client, host, runtime = api
    runtime.agent.cfg.set_value("write_dirs", ["out"])
    runtime.agent.cfg.set_value("un_write_dirs", ["operator"])
    (tmp_path / "operator").mkdir()
    result = client.post("/api/file/new", json={"path": "operator/file.txt", "content": "operator edit"})
    assert result.status_code == 200, result.text
    assert client.post("/api/file/new", json={"path": "operator/file.txt"}).status_code == 409
    child = saved_workspace(tmp_path / "child")
    before = host.controller.stage_state()
    result = client.post("/api/file/edit?sub_workspace=child", json={"path": "child.txt", "content": "child data"})
    assert result.status_code == 200, result.text
    assert (child / "child.txt").read_text() == "child data"
    assert not (tmp_path / "child.txt").exists()
    assert host.controller.stage_state() == before
    assert client.get("/api/file", params={"path": "operator/file.txt"}, auth=("user", "wrong")).status_code == 401
    assert client.delete("/api/file", params={"path": ""}).status_code == 403
    assert client.delete("/api/file", params={"path": "child"}).status_code == 400
    assert client.delete("/api/file?sub_workspace=child", params={"path": "."}).status_code == 403
    assert child.is_dir()


def test_http_upload_rename_download_and_os_readonly(api, tmp_path):
    """Exercise multipart bytes, downloads, renaming and actual OS permission errors."""
    client, _, _ = api
    response = client.post("/api/file/upload", files={"file": ("upload.txt", b"uploaded")})
    assert response.status_code == 200 and response.json()["size"] == 8
    assert client.post("/api/file/rename", json={"path": "upload.txt", "new_name": "renamed.txt"}).status_code == 200
    assert client.get("/api/file/download", params={"path": "renamed.txt"}).content == b"uploaded"
    assert client.get("/workspace/renamed.txt").content == b"uploaded"
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle/item.txt").write_text("archive")
    response = client.get("/api/file/download", params={"path": "bundle"})
    assert response.status_code == 200
    with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as archive:
        assert archive.extractfile("bundle/item.txt").read() == b"archive"
    target = tmp_path / "renamed.txt"
    target.chmod(0o400)
    try:
        if os.geteuid() != 0:
            response = client.post("/api/file/edit", json={"path": "renamed.txt", "content": "denied"})
            assert response.status_code == 403, response.text
            assert target.read_text() == "uploaded"
            assert target.stat().st_mode & 0o222 == 0
    finally:
        target.chmod(0o600)


def test_http_final_targets_and_child_cleanup(api, tmp_path):
    """HTTP never overwrites a symlink target and preserves nonempty wrapper parents."""
    client, _, _ = api
    child = saved_workspace(tmp_path / "wrapper/child")
    keep = tmp_path / "wrapper/keep.txt"
    keep.write_text("keep")
    (child / "escape.txt").symlink_to(keep)
    response = client.post("/api/file/upload?sub_workspace=wrapper/child", files={"file": ("escape.txt", b"bad")})
    assert response.status_code == 403, response.text
    for endpoint in ("/api/file", "/api/file/download", "/workspace/escape.txt"):
        response = client.get(endpoint, params={"sub_workspace": "wrapper/child", "path": "escape.txt"})
        assert response.status_code == 403, response.text
    response = client.delete("/api/sub_workspace", params={"path": "wrapper/child"})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["cleaned_parent_paths"] == []
    assert keep.read_text() == "keep" and not child.exists()


def test_child_queries_keep_http_contract(api, tmp_path):
    """Discovery, search, task and stage views work with a saved snapshot alone."""
    client, host, _ = api
    child = saved_workspace(tmp_path / "job/workspace")
    info = {"mission_name": "saved mission", "stage_index": 0, "stages_info": {
        "0": {"task": {"title": "Saved stage", "output_files": []},
              "meta_data": {"journal": "saved journal"}, "reached": True}}, "all_completed": False}
    (child / ".ucagent/ucagent_info.json").write_text(json.dumps(info))
    before = host.controller.stage_state()
    response = client.get("/api/sub_workspaces", params={"q": "saved", "sort_by": "mission_name"})
    assert response.status_code == 200, response.text
    assert response.json()["count"] == 1
    assert client.get("/api/sub_workspace", params={"task_id": "job"}).json()["data"]["path"] == "job/workspace"
    for endpoint in ("/api/status", "/api/tasks", "/api/task/0", "/api/stage/0/task", "/api/mission"):
        response = client.get(endpoint, params={"sub_workspace": "job/workspace"})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "ok"
    assert client.get("/api/task/0", params={"sub_workspace": "job/workspace"}).json()["data"]["journal"] == "saved journal"
    assert host.controller.stage_state() == before


@pytest.mark.parametrize("mode", ["single", "super"])
def test_master_saved_task_selection_and_confinement(api, tmp_path, tmp_path_factory, mode):
    """The private control workspace can select saved tasks without exposing the management root."""
    client, host, _ = api
    root = tmp_path_factory.mktemp("management")
    host.controller.workspace_access.task_root = root
    child = saved_workspace(task_directory(root, "task-11", "DUT", "toffee-ut:ut", "named"))
    declare_project(child, mode, "DUT", task_id="task-11", workflow="toffee-ut:ut", task_name="named", prepared=True)
    (child / "report").mkdir()
    (child / "report/style.css").write_text("body{}")
    (child / "report/index.html").write_text('<link href="style.css">')
    key = project_id(child) if mode == "single" else "task-11"
    private = saved_workspace(root / ".ucagent/master_db")
    (private / "internal").write_text("private")
    saved_workspace(root / "task-1@DUT@toffee-ut@ut")
    saved_workspace(child / "nested")
    (root / "task-5@DUT@toffee-ut@ut").symlink_to(child, target_is_directory=True)
    partial = saved_workspace(task_directory(root, "task-6", "DUT", "toffee-ut:ut"))
    declare_project(partial, mode, "DUT", task_id="task-6", workflow="toffee-ut:ut", prepared=False)
    listing = client.get("/api/sub_workspaces").json()
    assert listing["summary"]["can_delete"] is False
    assert [row["path"] for row in listing["data"]] == [child.name]
    for params in ({"path": child.name}, {"task_id": "task-11"}, {"workspace_id": key},
                   {"path": child.name, "task_id": "task-11", "workspace_id": key}):
        response = client.get("/api/sub_workspace", params=params)
        assert response.json()["data"]["workspace"] == str(child)
    for params in ({"path": child.name, "task_id": "task-1"}, {"task_id": "task-11", "workspace_id": "wrong"}):
        assert client.get("/api/sub_workspace", params=params).status_code == 404
    for path in (".", "..", ".ucagent/master_db", "task-5@DUT@toffee-ut@ut", partial.name,
                 child.name + "/nested", str(tmp_path)):
        assert client.get("/api/files", params={"sub_workspace": path}).status_code == 404
    assert client.get("/api/files").json()["workspace"] == str(tmp_path)
    assert client.get("/api/mission", params={"sub_workspace": child.name}).json()["data"]["mission_name"] == "saved mission"
    assert client.get(f"/workspace/{child.name}/report/index.html").status_code == 200
    assert client.get(f"/workspace/{child.name}/report/style.css").text == "body{}"
    assert client.get("/workspace/.ucagent/master_db/internal").status_code == 404
    assert client.delete("/api/sub_workspace", params={"path": child.name}).status_code == 403
    assert (child / "report/index.html").is_file()


def test_saved_progress_uses_stage_flags_and_execution_end(api, tmp_path):
    """A stopped process does not remain running or accumulate time after its last checkpoint."""
    client, host, _ = api
    child = saved_workspace(tmp_path / "child")
    path = child / ".ucagent/ucagent_info.json"
    info = {"stage_index": 3, "time_begin": 100, "time_end": None, "is_agent_exit": False,
            "stages_info": {"0": {"is_completed": True}, "1": {"is_completed": False},
                            "2": {"is_completed": True, "is_skipped": True}, "3": {"is_completed": False}}}
    path.write_text(json.dumps(info))
    queries = host.controller.workspace_queries
    queries.task_status = lambda root: ("stopped", 112)
    row = client.get("/api/sub_workspaces", params={"state": "exited"}).json()["data"][0]
    assert row["progress_label"] == "1/4 completed · 1 skipped" and row["progress_percent"] == 50
    assert row["time_end"] == 112 and row["is_agent_exit"] and not row["is_running"]
    assert queries.statistics(str(child), info)["Run Time"] == row["run_time"]
    queries.task_status = lambda root: ("stopped", None)
    assert queries.summary(str(child))["run_time"] == ""
    queries.task_status = lambda root: ("running", None)
    assert queries.summary(str(child))["is_running"]
    queries.task_status = lambda root: (None, None)
    row = client.get("/api/sub_workspaces", params={"state": "unknown"}).json()["data"][0]
    assert row["lifecycle"] == "unknown" and not row["is_running"] and row["run_time"] == ""
    assert json.loads(path.read_text()) == info


def test_file_preview_and_raw_fallback_keep_workspace_context(api, tmp_path):
    """Expose standalone previews, retaining raw bytes and encoded fallback URLs."""
    client, _, _ = api
    child = saved_workspace(tmp_path / "child")
    docs = child / "docs"
    docs.mkdir()
    name = 'read me #?"%.MARKDOWN'
    (docs / name).write_text("# Child guide", encoding="utf-8")
    (docs / "report #?.bin").write_bytes(b"\0report")
    path = "/docs/" + quote(name, safe="")
    query = "?sub_workspace=child&other=a%2Bb"

    preview = client.get("/view" + path + query)
    assert preview.status_code == 200, preview.text
    assert preview.headers["content-type"].startswith("text/html")
    assert 'data-kind="markdown"' in preview.text
    assert 'data-sub-root="child"' in preview.text
    assert "/workspace" + path + query.replace("&", "&amp;") in preview.text
    assert "Child guide" not in preview.text
    head = client.head("/view" + path + query)
    assert head.status_code == 200 and head.content == b""
    raw = client.get("/workspace" + path + query)
    assert raw.headers["content-type"].startswith("text/plain")
    assert raw.content == b"# Child guide"
    assert client.get("/api/file", params={"path": "docs/" + name, "sub_workspace": "child"}).json()["content"] == "# Child guide"
    assert client.get("/view" + path).status_code == 404
    assert client.get("/view" + path + query, auth=("user", "wrong")).status_code == 401

    unsupported = "/docs/report%20%23%3F.bin"
    redirect = client.get("/view" + unsupported + query, follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/workspace" + unsupported + query
    assert client.get("/view" + unsupported + query).content == b"\0report"


def test_file_preview_preserves_service_routes_and_path_confinement(api, tmp_path):
    """Existing routes keep priority and previews validate final filesystem targets."""
    client, _, _ = api
    (tmp_path / "api").mkdir()
    (tmp_path / "api/status").write_text("workspace file")
    (tmp_path / "api/status.md").write_text("# workspace file")
    directory = tmp_path / "docs"
    directory.mkdir()
    (directory / "internal.txt").write_text("workspace file")
    child = saved_workspace(tmp_path / "child")
    (child / "escape.txt").symlink_to(directory / "internal.txt")

    assert client.get("/api/status").headers["content-type"].startswith("application/json")
    assert client.get("/api/status.md").status_code == 404
    assert 'data-kind="markdown"' in client.get("/view/api/status.md").text
    assert client.get("/docs").status_code == 200
    assert client.get("/view/docs/").status_code == 200
    assert client.get("/workspace/docs/").status_code == 404
    assert client.get("/view/docs/missing.md").status_code == 404
    assert client.get("/view/escape.txt?sub_workspace=child").status_code == 403
    assert client.post("/api/status").status_code == 405
    assert client.post("/view/docs/internal.txt").status_code == 405
