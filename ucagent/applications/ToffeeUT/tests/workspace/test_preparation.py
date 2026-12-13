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


def test_existing_flat_inputs_recover_empty_inventory_without_moving_files(tmp_path):
    """Old raw-copy tasks find their actual sources and README on the next inspection."""
    (tmp_path / "DUT.v").write_text("module DUT; endmodule")
    (tmp_path / "helper.scala").write_text("// source")
    (tmp_path / "README.md").write_text("Independent input")
    saved = tmp_path / "ut_project/results/input_inventory.json"
    saved.parent.mkdir(parents=True)
    saved.write_text(json.dumps({"dut": "DUT", "project": "ut_project", "documents": {}, "rtl": {}}))
    inventory = inspect_inputs(tmp_path, "DUT")
    assert set(inventory["rtl"]) == {"DUT.v", "helper.scala"}
    assert set(inventory["documents"]) == {"README.md"}
    assert inventory["document_mode"] == "provided"
    assert not (tmp_path / "DUT").exists()
    explicit = inspect_inputs(tmp_path, "DUT", documents=[], rtl_dirs=[])
    assert explicit["documents"] == {} and explicit["rtl"] == {}


@pytest.mark.parametrize("saved_inventory", [False, True])
def test_flat_workspace_excludes_maintained_specs_from_original_documents(tmp_path, saved_inventory):
    """Legacy flat discovery keeps upstream provenance rules on both fresh and resumed scans."""
    (tmp_path / "DUT.v").write_text("module DUT; endmodule")
    (tmp_path / "README.md").write_text("Independent original specification")
    specs = ["ut_project/docs/spec/design/DUT.md", "ut_project/docs/spec/verification/DUT.md"]
    for name in specs:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Maintained specification, not an independent input")
    if saved_inventory:
        saved = tmp_path / "ut_project/results/input_inventory.json"
        saved.parent.mkdir(parents=True)
        saved.write_text(json.dumps({"dut": "DUT", "project": "ut_project", "rtl": {},
                                     "documents": {name: "old-digest" for name in specs}}))
    inventory = inspect_inputs(tmp_path, "DUT")
    assert set(inventory["documents"]) == {"README.md"}
    assert set(inventory["rtl"]) == {"DUT.v"}
