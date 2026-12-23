"""Exercise managed ToffeeUT source preparation without pretending to compile hardware."""

from pathlib import Path
import json

import pytest

from toffee_ut.plugin import get_plugin
from toffee_ut.workspace.project_setup import inspect_inputs
from toffee_ut.workspace.spec_sources import capture_source_documents
from ucagent.runtime.workspace_preparation import PreparationJob


@pytest.mark.parametrize("dut", ["Adder", "IntegerDivider"])
def test_managed_raw_inputs_are_nested_and_discovered(tmp_path, dut):
    """RTL, includes and independent documents survive staging and input inventory."""
    source = tmp_path / "source"
    source.mkdir()
    (source / f"{dut}.v").write_text(f'module {dut}; `include "include/defs.vh" endmodule')
    (source / "README.md").write_text("Supplied independent interface specification")
    (source / f"{dut}.scala").write_text("// Design source")
    (source / "include").mkdir()
    (source / "include/defs.vh").write_text("`define WIDTH 8")
    (source / "Doc").mkdir()
    (source / "Doc/timing.md").write_text("Supplied timing specification")
    (source / ".ucagent").mkdir()
    (source / ".ucagent/private.json").write_text("{}")
    workspace = tmp_path / "task/workspace"
    selected = next(row for row in get_plugin().workflows if row.name == "ut")
    job = PreparationJob(selected, source, workspace, dut, {})
    def no_compile(*args, **kwargs):
        """Compilation belongs to the workflow's BuildToffeeDUT stage."""
        pytest.fail("Source preparation must not compile the native DUT")
    job.context.run_command = no_compile
    job.execute()
    assert job.error is None
    assert not (workspace / f"{dut}.v").exists()
    assert not (workspace / dut / ".ucagent").exists()
    assert (workspace / dut / "include/defs.vh").read_text() == "`define WIDTH 8"
    inventory = inspect_inputs(workspace, dut)
    assert inventory["document_mode"] == "provided"
    assert set(inventory["documents"]) == {f"{dut}/README.md", f"{dut}/Doc/timing.md"}
    assert set(inventory["rtl"]) == {f"{dut}/{dut}.v", f"{dut}/{dut}.scala", f"{dut}/include/defs.vh"}
    assert set(capture_source_documents(workspace, dut, "ut_project")) == set(inventory["documents"])
    assert not (workspace / "ut_project/dut").exists()


@pytest.mark.parametrize("kind", ["rtl", "named", "toffee", "custom_project"])
def test_existing_workspace_keeps_registered_relative_paths(tmp_path, kind):
    """Prepared inputs and Toffee metadata stay at their original relative locations."""
    source = tmp_path / "source"
    source.mkdir()
    if kind == "rtl":
        path = source / "DUT_RTL/DUT.v"
    elif kind == "named":
        path = source / "DUT/DUT.v"
    elif kind == "toffee":
        path = source / "toffee.toml"
    else:
        path = source / "my-verification/workspace.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("existing bytes")
    workspace = tmp_path / "workspace"
    selected = next(row for row in get_plugin().workflows if row.name == "ut")
    job = PreparationJob(selected, source, workspace, "DUT", {})
    job.execute()
    assert job.error is None
    assert (workspace / path.relative_to(source)).read_text() == "existing bytes"
    assert not (workspace / "DUT" / path.relative_to(source)).exists()


@pytest.mark.parametrize("field", ["document_paths", "rtl_paths"])
@pytest.mark.parametrize("malformed", ["missing", "DUT", {}, [False], ["../outside"]])
def test_invalid_input_selectors_cannot_be_inferred_from_hashes(tmp_path, field, malformed):
    """A saved selection must be explicit, valid and confined to the workspace."""
    saved = tmp_path / "ut_project/results/input_inventory.json"
    saved.parent.mkdir(parents=True)
    inventory = inspect_inputs(tmp_path, "DUT")
    if malformed == "missing":
        del inventory[field]
    else:
        inventory[field] = malformed
    saved.write_text(json.dumps(inventory))
    with pytest.raises(ValueError):
        inspect_inputs(tmp_path, "DUT", documents=[], rtl_dirs=[])
    assert json.loads(saved.read_text()) == inventory


@pytest.mark.parametrize("explicit", [False, True])
def test_registered_inputs_exclude_maintained_specs_on_reinspection(tmp_path, explicit):
    """Automatic and explicit selectors exclude maintained specifications from evidence."""
    (tmp_path / "DUT").mkdir()
    (tmp_path / "DUT/DUT.v").write_text("module DUT; endmodule")
    (tmp_path / "DUT/README.md").write_text("Independent original specification")
    specs = ["ut_project/docs/spec/design/DUT.md", "ut_project/docs/spec/verification/DUT.md"]
    for name in specs:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Maintained specification")
    saved = tmp_path / "ut_project/results/input_inventory.json"
    saved.parent.mkdir(parents=True)
    documents = ["DUT/README.md", *specs] if explicit else None
    rtl = ["DUT/DUT.v"] if explicit else None
    first = inspect_inputs(tmp_path, "DUT", documents=documents, rtl_dirs=rtl)
    saved.write_text(json.dumps(first))
    inventory = inspect_inputs(tmp_path, "DUT")
    assert inventory["document_paths"] == documents and inventory["rtl_paths"] == rtl
    assert set(inventory["documents"]) == {"DUT/README.md"}
    assert set(inventory["rtl"]) == {"DUT/DUT.v"}
    empty = inspect_inputs(tmp_path, "DUT", documents=[], rtl_dirs=[])
    saved.write_text(json.dumps(empty))
    resumed = inspect_inputs(tmp_path, "DUT")
    assert resumed["documents"] == {} and resumed["rtl"] == {}


def _stage_selection(tmp_path, categories):
    """Copy exactly the tagged Web inputs with the same manifest as Launch."""
    from ucagent.core.workspace.preparation import preparation_manifest

    source = tmp_path / "source"
    for name, role in categories.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("a & b" if role == "misc" else f"a ^ b - {name}")
    workflow = next(row for row in get_plugin().workflows if row.name == "ut")
    job = PreparationJob(workflow, source, tmp_path / "workspace", "DUT", {},
                         selected_paths=list(categories), source_categories=categories,
                         source_manifest=preparation_manifest(source, selected_paths=categories))
    job.execute()
    if job.error:
        raise job.error
    return job.context.workspace


@pytest.mark.parametrize("main, needs, others, prefix", [
    ("src/DUT.v", "DUT/README.md", {}, ""),
    ("src/DUT.v", "DUT/README.md", {"DUT/DUT.v": "misc"}, ""),
    ("DUT.v", "needs.md", {"README.md": "misc"}, "DUT/"),
    ("src/top.sv", "needs.md", {"lib/defs.svh": "rtl_extra", "Doc/timing.txt": "spec", "extra.v": "misc"}, "DUT/"),
])
def test_web_selection_reaches_configuration_and_inspection_on_resume(
        tmp_path, monkeypatch, main, needs, others, prefix):
    """Startup and subsequent inspections must agree on actual staged paths and bytes."""
    from toffee_ut.tools import UTProject
    from toffee_ut.workspace.paths import digest
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.plugins import LoadedPlugin

    categories = {**others, main: "main_verilog", needs: "requirement"}
    workspace = _stage_selection(tmp_path, categories)
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    rtl = [prefix + main, *(prefix + name for name, role in others.items() if role == "rtl_extra")]
    docs = [prefix + needs, *(prefix + name for name, role in others.items() if role == "spec")]
    for _ in range(2):
        task = resolve_task_configuration(str(workspace), "DUT",
                                          plugins=[LoadedPlugin(get_plugin(), "toffee-ut", "test")],
                                          applications=["toffee-ut:ut"])
        assert task.cfg.runtime_options.ut_rtl_dirs == rtl
        assert task.cfg.runtime_options.ut_documents == docs
        assert task.cfg.runtime_options.ut_document_mode == "provided"
        tool = UTProject(workspace=str(workspace), project="ut_project", dut="DUT", cfg=task.cfg)
        result = tool.invoke({"action": "inspect"})
        assert result["ok"], result
        saved = json.loads((workspace / "ut_project/results/input_inventory.json").read_bytes())
        assert saved["main_verilog"] == prefix + main
        for field, selected in (("documents", docs), ("rtl", rtl)):
            assert saved[field] == {name: digest(tmp_path / "source" / name.removeprefix(prefix)) for name in selected}
            assert inspect_inputs(workspace, "DUT")[field] == saved[field]
        assert set(capture_source_documents(workspace, "DUT", "ut_project")) == set(docs)


def test_web_selection_cannot_be_replaced_by_config_or_build_argument(tmp_path):
    """An equivalent directory selector is valid, a different actual file set is not."""
    from toffee_ut.simulation.dut_build import build_dut

    workspace = _stage_selection(tmp_path, {"src/DUT.v": "main_verilog", "DUT/needs.md": "requirement",
                                            "DUT/DUT.v": "misc", "DUT/README.md": "misc"})
    assert set(inspect_inputs(workspace, "DUT", rtl_dirs=["src"])["rtl"]) == {"src/DUT.v"}
    with pytest.raises(ValueError, match="ut_rtl_dirs"):
        inspect_inputs(workspace, "DUT", rtl_dirs=["DUT"])
    with pytest.raises(ValueError, match="ut_documents"):
        inspect_inputs(workspace, "DUT", documents=["DUT/README.md"])
    with pytest.raises(ValueError, match="Main RTL"):
        build_dut(workspace, "DUT", "ut_project", "DUT/DUT.v")
    assert not (workspace / "ut_project").exists()


@pytest.mark.parametrize("name, role, content", [
    ("empty.v", "main_verilog", " \n"), ("header.svh", "main_verilog", "// header"),
    ("list.f", "rtl_extra", "DUT.v"), ("notes.md", "requirement", "\ufeff\t"),
    ("notes.docx", "requirement", "unsupported"), ("empty.txt", "spec", ""),
])
def test_web_preview_rejects_unusable_role_before_copying(tmp_path, name, role, content):
    """Launch preview and staged inventory require the same input types."""
    workflow = next(row for row in get_plugin().workflows if row.name == "ut")
    (tmp_path / name).write_text(content)
    categories = {name: role}
    for default, selected in (("DUT.v", "main_verilog"), ("needs.md", "requirement")):
        if role != selected:
            (tmp_path / default).write_text("input")
            categories[default] = selected
    with pytest.raises(ValueError, match=name):
        workflow.validate_launch_source(source=tmp_path, dut_name="DUT", categories=categories, output=None)
    assert not (tmp_path / ".ucagent").exists()


def _register_shared_testbench(source, project):
    """Use a distinct testbench for a DUT whose default would be reserved."""
    metadata = source / project / "workspace.json"
    metadata.parent.mkdir(parents=True)
    metadata.write_text(json.dumps({"schema": 2, "fixtures": "conftest.py", "duts": {"Shared": {
        "testbench": "shared_tb", "environment": "env.py", "tests": ["tests"],
        "design_spec": ["docs/spec/design/Shared.md"], "verification_spec": ["docs/spec/verification/Shared.md"],
    }}}))


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_web_dut_name_checked_before_task_allocation(tmp_path, monkeypatch, mode):
    """Both Web endpoints must reject names that cannot form a ToffeeUT project."""
    from fastapi.testclient import TestClient
    from toffee_ut.workspace.layout import project_layout
    from ucagent.interfaces.server.api_master.server import MasterApiServer
    from ucagent.util.config import Config

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    source = tmp_path / "inputs"
    source.mkdir()
    (source / "DUT.v").write_text("module Block_2; endmodule\nmodule Shared; endmodule")
    (source / "needs.md").write_text("Check the output of each block.")
    (source / "task.yaml").write_text("output: custom\n")
    _register_shared_testbench(source, "custom")
    cfg = Config({
        "applications": ["toffee-ut:ut"],
        "launch": {"file_browser_roots": [str(source)], "default_args": {"launch_mode": ["process"]},
                   "catalog": {"application_selectors": [str(Path(__file__).resolve().parents[2])],
                               "allowed_workflows": ["toffee-ut:ut"]},
                   "profiles": {"standard": {}}},
    })
    server = MasterApiServer(workspace=str(tmp_path / "management"), cfg=cfg, password="operator")
    try:
        with TestClient(server._app) as client:
            client.auth = ("", server.password)
            roots = client.get("/api/launch/file-roots").json()["roots"]
            categories = {"DUT.v": "main_verilog", "needs.md": "requirement",
                          "custom/workspace.json": "misc", "task.yaml": "config"}
            fields = {"source_root": next(row["id"] for row in roots if row["path"] == str(source)),
                      "source_path": "", "agent_mode": mode, "workflow": "toffee-ut:ut",
                      "source_files": json.dumps(list(categories)), "source_categories": json.dumps(categories)}
            for dut in ("shared", "Shared", "block-a", "block$a"):
                with pytest.raises(ValueError, match="DUT") as error:
                    project_layout(source, dut)
                request = {**fields, "dut_name": dut}
                for response in (client.post("/api/launch/preview", json=request),
                                 client.post("/api/launch/start", data=request)):
                    assert response.status_code == 400, response.text
                    assert response.json()["detail"] == str(error.value)
            for number, options in enumerate(({"dut_name": "Block_2"},
                                              {"dut_name": "Shared", "config": "task.yaml"}), start=1):
                request = {**fields, **options}
                preview = client.post("/api/launch/preview", json=request)
                assert preview.status_code == 200, preview.text
                start = client.post("/api/launch/start", data=request)
                assert start.status_code == 200, start.text
                assert start.json()["task"]["task_id"] == f"task-{number}"
    finally:
        server.stop()


@pytest.mark.parametrize("project, output, valid", [
    ("ut_project", None, True), ("custom", "custom", True), ("other", None, False),
    ("nested/custom", "nested/custom", False), ("nested/custom", "Shared/nested/custom", True),
])
def test_web_testbench_uses_only_selected_staged_project(tmp_path, project, output, valid):
    """The selected registration must reach the actual output directory to override a reserved default."""
    from toffee_ut.workspace.layout import project_layout
    from ucagent.core.workspace.preparation import preparation_manifest

    source = tmp_path / "source"
    source.mkdir()
    (source / "DUT.v").write_text("module Shared; endmodule")
    (source / "needs.md").write_text("Check the output of Shared.")
    _register_shared_testbench(source, project)
    workflow = next(row for row in get_plugin().workflows if row.name == "ut")
    categories = {"DUT.v": "main_verilog", "needs.md": "requirement"}
    with pytest.raises(ValueError, match="testbench"):
        workflow.validate_launch_source(source=source, dut_name="Shared", categories=categories, output=output)
    categories[f"{project}/workspace.json"] = "misc"
    workspace = tmp_path / "workspace"
    job = PreparationJob(workflow, source, workspace, "Shared", {},
                         selected_paths=list(categories), source_categories=categories,
                         source_manifest=preparation_manifest(source, selected_paths=categories))
    job.execute()
    assert job.error is None
    if valid:
        workflow.validate_launch_source(source=source, dut_name="Shared", categories=categories, output=output)
        assert project_layout(workspace, "Shared", output or "ut_project")["testbench"] == "shared_tb"
    else:
        with pytest.raises(ValueError, match="testbench"):
            workflow.validate_launch_source(source=source, dut_name="Shared", categories=categories, output=output)
        with pytest.raises(ValueError, match="testbench"):
            project_layout(workspace, "Shared", output or "ut_project")


def test_web_main_rtl_conflict_with_configuration_fails_before_inspection(tmp_path, monkeypatch):
    """A conflicting registered build must not replace the tagged main file on startup."""
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.plugins import LoadedPlugin

    workspace = _stage_selection(tmp_path, {"src/DUT.v": "main_verilog", "DUT/needs.md": "requirement",
                                            "DUT/DUT.v": "misc"})
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    with pytest.raises(ValueError, match="Main RTL"):
        resolve_task_configuration(str(workspace), "DUT", plugins=[LoadedPlugin(get_plugin(), "toffee-ut", "test")],
                                   applications=["toffee-ut:ut"],
                                   cfg_override=[{"runtime_options.ut_native_build_recipe": {"source_file": "DUT/DUT.v"}}])
    assert not (workspace / "ut_project/results/input_inventory.json").exists()
