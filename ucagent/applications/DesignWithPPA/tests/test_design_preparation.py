"""Test actual numbered task layout for both design workflow input contracts."""
from pathlib import Path

import pytest

from design_with_ppa.plugin import get_plugin
from design_with_ppa.checkers.design_contract import DesignInputContractChecker
from ucagent import Config, prepare_new_task


@pytest.mark.parametrize("name,dut", [
    ("unit-design-tdd", "LowPrecisionMatMul2x2"),
    ("repo-module-tdd", "repo_byte_increment"),
])
@pytest.mark.parametrize("structured", [True, False])
def test_design_task_keeps_case_prefix(tmp_path, name, dut, structured):
    """Preserve case-relative inputs and verify the real unit checker consumes the prepared files."""
    root = tmp_path / "root"
    root.mkdir()
    case = Path(__file__).resolve().parents[1] / "cases" / dut
    source = case
    if structured:
        import shutil

        source = tmp_path / "source"
        shutil.copytree(case, source / dut)
    workflow = next(item for item in get_plugin().workflows if item.name == name)
    task = prepare_new_task(workspace_root=root, source=source, dut=dut, workflow=workflow,
                            workflow_ref=f"design-with-ppa:{name}")
    assert (task / dut / "README.md").read_bytes() == (case / "README.md").read_bytes()
    assert not (task / "README.md").exists()
    if name == "unit-design-tdd":
        checker = DesignInputContractChecker(readme_file=f"{dut}/README.md", spec_glob=f"{dut}/spec/**/*.md",
            manifest_file="design/reports/design_input_manifest.json", cfg=Config({}))
        passed, result = checker.set_workspace(task).do_check()
        assert passed and result["input_files"] == 5, result


def test_design_source_preview_uses_only_selected_case(tmp_path):
    """Reject ambiguous inputs early and require a spec only for unit design."""
    unit, repo = get_plugin().workflows
    (tmp_path / "Block").mkdir()
    (tmp_path / "Block/README.md").write_text("Block requirements")
    (tmp_path / "README.md").write_text("Top-level readme")
    fields = dict(source=tmp_path, dut_name="Block", output=None)
    selected = {"Block/README.md": "requirement"}
    repo.validate_launch_source(**fields, categories=selected)
    with pytest.raises(ValueError, match="Block/spec"):
        unit.validate_launch_source(**fields, categories=selected)
    selected["Block/spec/input.md"] = "spec"
    unit.validate_launch_source(**fields, categories=selected)
    for workflow in (unit, repo):
        with pytest.raises(ValueError, match="Conflicting case inputs"):
            workflow.validate_launch_source(**fields, categories={**selected, "Block/input.md": "spec"})
    for invalid in ({}, {**selected, "README.md": "misc"}):
        with pytest.raises(ValueError, match="exactly one"):
            unit.validate_launch_source(**fields, categories=invalid)


def test_dashboard_chooses_one_task_or_requires_explicit_directory(tmp_path):
    """Check the Make target's selected directory without starting the HTTP server."""
    import subprocess

    plugin = Path(__file__).resolve().parents[1]
    folder = tmp_path / "workspace with spaces"
    first = folder / "task-1@Block@design-with-ppa@unit-design-tdd"
    page = first / "design/Block_ppa_dashboard.html"
    page.parent.mkdir(parents=True)
    page.write_text("dashboard")
    command = ["make", "--no-print-directory", "-C", str(plugin), "dashboard", "CASE=Block",
               "PYTHON=echo", f"VERILOG_WORKSPACE={folder}"]
    assert f"--directory {first}" in subprocess.check_output(command, text=True)
    (folder / "task-2@Block@design-with-ppa@unit-design-tdd").mkdir()
    ambiguous = subprocess.run(command, text=True, capture_output=True)
    assert ambiguous.returncode and "DASHBOARD_WORKSPACE" in ambiguous.stderr
    selected = subprocess.check_output([*command, f"DASHBOARD_WORKSPACE={first}"], text=True)
    assert f"--directory {first}" in selected
