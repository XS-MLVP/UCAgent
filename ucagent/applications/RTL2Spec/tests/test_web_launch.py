"""Exercise Web Launch admission and preparation against the actual generic frontend."""

import json
from pathlib import Path

import pytest

from rtl2spec.generic_evidence import generic_input_preflight
from rtl2spec.plugin import get_plugin
from ucagent.core.workspace.preparation import preparation_manifest
from ucagent.runtime.workspace_preparation import PreparationJob


def prepare(workflow, source, workspace, categories):
    """Run the Web job and its selected-source integrity checks with no external agent."""
    job = PreparationJob(workflow, source, workspace, "GenericBlock", {},
                         source_manifest=preparation_manifest(source, selected_paths=categories),
                         selected_paths=list(categories), source_categories=categories)
    job.execute()
    if job.error:
        raise job.error


def test_web_launch_only_offers_the_two_generic_workflows():
    """XiangShan requires the original checkout with its Git metadata and submodules."""
    workflows = get_plugin().workflows
    assert {w.name for w in workflows if w.manual_launch} == {
        "generic-design-document", "generic-design-document-fmagent"}
    assert "fmagent.enabled: true" in workflows[3].launch_source_help


@pytest.mark.parametrize("structured", [False, True])
@pytest.mark.parametrize("fmagent", [False, True])
def test_generic_web_uses_selected_compilation_and_stages_config_separately(tmp_path, structured, fmagent):
    """Preserve overrides, keep operator config out of raw RTL and ignore unselected files."""
    source, task = tmp_path / "source", tmp_path / "task"
    module = source / "inputs/GenericBlock" if structured else source
    module.mkdir(parents=True)
    sample = Path(__file__).resolve().parents[1] / "examples/GenericBlock"
    categories = {"runtime.yaml": "config"}
    (source / "runtime.yaml").write_text(f"fmagent:\n  enabled: {str(fmagent).lower()}\n")
    for name, role in (("GenericBlock.sv", "main_verilog"), ("rtl2spec.json", "config")):
        destination = module / name
        destination.write_bytes((sample / name).read_bytes())
        categories[destination.relative_to(source).as_posix()] = role
    (module / "ignored.sv").write_text("module GenericBlock; endmodule")
    if fmagent:
        spec = module / "fm_agent/extracted_functions/a_spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("spec")
        categories[spec.relative_to(source).as_posix()] = "spec"
    workflow = get_plugin().workflows[3 if fmagent else 1]
    workflow.validate_launch_source(source=source, dut_name="GenericBlock", categories=categories, output=None)
    prepare(workflow, source, task, categories)
    inputs = task / "inputs/GenericBlock"
    assert (task / "runtime.yaml").is_file() and not (inputs / "runtime.yaml").exists()
    assert not (inputs / "ignored.sv").exists()
    assert (inputs / "fm_agent/extracted_functions/a_spec.md").is_file() == fmagent
    actual = generic_input_preflight(task, "GenericBlock")
    assert actual["rtl"] == inputs / "GenericBlock.sv"
    assert actual["compilation"]["parameters"] == {"WIDTH": 32}


def test_generic_web_checks_only_selected_compilation_units(tmp_path):
    """A declaration outside the selected files is unavailable, even if it exists on the server."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "actual.sv").write_text("module GenericBlock(input a, output b); assign b=a; endmodule")
    (source / "other.sv").write_text("module Other; endmodule")
    (source / "rtl2spec.json").write_text(json.dumps({
        "files": ["actual.sv"], "defines": {}, "parameters": {}, "include_dirs": []}))
    workflow = get_plugin().workflows[1]
    fields = dict(source=source, dut_name="GenericBlock", output="outputs")
    with pytest.raises(ValueError, match="read-only inputs"):
        workflow.validate_launch_source(source=source, dut_name="GenericBlock", output="inputs/GenericBlock/docs",
                                        categories={"actual.sv": "main_verilog"})
    with pytest.raises(ValueError, match="Verilog"):
        workflow.validate_launch_source(**fields, categories={"rtl2spec.json": "misc"})
    selected = {"other.sv": "main_verilog", "rtl2spec.json": "misc"}
    with pytest.raises(ValueError, match="actual.sv"):
        workflow.validate_launch_source(**fields, categories=selected)
    with pytest.raises(ValueError, match="Main RTL.*other.sv.*actual.sv"):
        prepare(workflow, source, tmp_path / "task", {**selected, "actual.sv": "misc"})
    prepare(workflow, source, tmp_path / "auto", {"actual.sv": "misc"})


@pytest.mark.parametrize("file", ["wrong.sv", "inputs/Other/other.sv", "rtl2spec.json"])
def test_generic_web_rejects_mixed_module_roots(tmp_path, file):
    """Do not let a second HDL root or manifest silently override the selected project."""
    workflow = get_plugin().workflows[1]
    with pytest.raises(ValueError, match="inputs/GenericBlock"):
        workflow.validate_launch_source(source=tmp_path, dut_name="GenericBlock", output=None,
                                       categories={"inputs/GenericBlock/design.sv": "misc", file: "misc"})
