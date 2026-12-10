"""Input discovery, safe paths and non-destructive project adoption contracts."""

import json
from pathlib import Path
import sys
import types

import pytest

from toffee_ut.audit import audit_project
from toffee_ut.cli import main
from toffee_ut.layout import project_layout
from toffee_ut.paths import local_path, source_identity, write_json
from toffee_ut.project import check_layout, inspect_inputs, package_root, scaffold
from toffee_ut.tools import UTProject
from ucagent.util.config import Config


@pytest.mark.parametrize("path", ["../outside", "/abs", "nested/../../outside", "", "a\\b", "\x00"])
def test_paths_reject_escape_and_invalid_input(tmp_path, path):
    """Never permit lexical paths that escape or have ambiguous separator semantics."""
    with pytest.raises(ValueError):
        local_path(tmp_path, path)


def test_symlink_paths_cannot_escape_workspace(tmp_path):
    """An otherwise relative path cannot bypass the workspace through a link."""
    (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        scaffold(tmp_path, "Block", project="link/ut_project")
    with pytest.raises(ValueError):
        inspect_inputs(tmp_path, "Block", documents=["link/source.md"])


def test_inspection_routes_real_inputs_not_empty_skeleton(tmp_path):
    """Empty/generated specification files are not independent provided documentation."""
    assert inspect_inputs(tmp_path, "Block")["document_mode"] == "derive"
    scaffold(tmp_path, "Block")
    assert inspect_inputs(tmp_path, "Block")["document_mode"] == "derive"
    root = tmp_path / "ut_project"
    design = root / "docs/spec/design/Block.md"
    design.write_text("# Maintained design specification\n")
    assert inspect_inputs(tmp_path, "Block")["documents"] == {}
    (tmp_path / "Block_Doc").mkdir()
    (tmp_path / "Block_Doc/interface.md").write_text("Independent contract\n")
    (tmp_path / "Block_Doc/derived.md").symlink_to(design)
    found = inspect_inputs(tmp_path, "Block")
    assert found["document_mode"] == "provided"
    assert set(found["documents"]) == {"Block_Doc/interface.md"}
    assert inspect_inputs(tmp_path, "Block", mode="derive")["document_mode"] == "derive"


@pytest.mark.parametrize("kwargs", [{"documents": ["missing.md"]}, {"rtl_dirs": ["missing"]}, {"mode": "provided"}])
def test_explicit_missing_inputs_are_not_silently_ignored(tmp_path, kwargs):
    """Explicitly requested inputs must be usable before routing or writing files."""
    with pytest.raises((ValueError, FileNotFoundError)):
        inspect_inputs(tmp_path, "Block", **kwargs)


def test_scaffold_is_minimal_and_idempotent(tmp_path):
    """A new project uses the actual Toffee skeleton, not generated Python tests or fixtures."""
    result = scaffold(tmp_path, "Block")
    root = tmp_path / "ut_project"
    assert result["created"]
    assert not (root / 'testbenches').exists()
    assert all((root / p).is_dir() for p in ['env', 'tests', 'dut'])
    assert (root / 'toffee.toml').read_text() == 'dut_package = "dut"\n'
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert scaffold(tmp_path, "Block")["created"] == []
    assert all(path.read_bytes() == contents for path, contents in before.items())
    assert not list(root.rglob('*.py'))


def test_toffee_owns_reference_diagnostics_and_missing_api_fails_closed(tmp_path, monkeypatch):
    """Exercise the actual public checker, then ensure the old runtime cannot silently bypass it."""
    scaffold(tmp_path, 'Block')
    root = tmp_path / 'ut_project'
    (root / 'env/driver.py').write_text('VALUE = 1\n')
    (root / 'model.py').write_text('from env.driver import VALUE\n')
    with pytest.raises(ValueError, match=r'dependency.*model must not import driver'):
        check_layout(root)
    monkeypatch.setitem(sys.modules, 'toffee.project', None)
    with pytest.raises(ValueError, match='toffee.project'):
        scaffold(tmp_path, 'Other', 'other')
    assert not (tmp_path / 'other').exists()


def test_incomplete_toffee_exports_fail_before_scaffolding(tmp_path, monkeypatch):
    """A mixed Toffee installation reports its repair path before writing a project."""
    import toffee

    project_api = types.ModuleType("toffee.project")
    project_api.check_project = lambda *_: None
    project_api.init_project = lambda *_: None
    monkeypatch.setitem(sys.modules, "toffee.project", project_api)
    monkeypatch.delattr(toffee, "Driver")
    with pytest.raises(ValueError, match=r"Driver.*uc-toffee"):
        scaffold(tmp_path, "Block", project="broken")
    assert not (tmp_path / "broken").exists()


def test_adoption_preserves_mapping_namespace_fixtures_and_tests(tmp_path):
    """A ucv4xs-style mapped DUT gets no guessed env.py or failing new placeholder."""
    root = tmp_path / "suites/group/suite"
    for part in (tmp_path / "suites", tmp_path / "suites/group", root):
        part.mkdir(parents=True, exist_ok=True)
        (part / "__init__.py").write_text('"""Existing project namespace."""\n')
    write_json(root / "workspace.json", {"schema": 2, "fixtures": "conftest.py", "duts": {"variant": {
        "testbench": "common", "environment": "testbenches/common/env/agent.py",
        "tests": ["testbenches/common/tests"], "design_spec": ["docs/spec/design/common.md"],
        "verification_spec": ["docs/spec/verification/common.md"]}}})
    write_json(root / "ucv.json", {"duts": {"variant": {"top": "ActualTop", "export_name": "VariantDut"}}})
    for name in ("conftest.py", "pytest.ini", "testbenches/common/env/agent.py", "testbenches/common/tests/test_real.py"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# existing content\n")
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = scaffold(tmp_path, "variant", project="suites/group/suite")
    assert result["adopted"] and not result["created"]
    assert result["package"] == "suites.group.suite"
    assert package_root(root) == tmp_path
    assert all(path.read_bytes() == contents for path, contents in before.items())
    layout = project_layout(tmp_path, "variant", "suites/group/suite")
    assert layout["testbench"] == "common" and layout["export_name"] == "VariantDut"
    assert not (root / "testbenches/variant").exists()


def test_invalid_native_input_fails_before_any_scaffolding(tmp_path):
    """Invalid native-package options cannot leave a partially generated project."""
    with pytest.raises(ValueError, match="Picker"):
        scaffold(tmp_path, "Block", native_package="missing")
    assert not (tmp_path / "ut_project").exists()


def test_native_package_link_stays_in_workspace_and_is_hashed(tmp_path):
    """Local exported packages can be linked without losing their source fingerprints."""
    native = tmp_path / "Block"
    native.mkdir()
    (native / "__init__.py").write_text("# exported package input, not executed\n")
    scaffold(tmp_path, "Block")
    link = tmp_path / "ut_project/dut/Block"
    assert link.resolve() == native
    first = source_identity(tmp_path / "ut_project", tmp_path)
    (native / "__init__.py").write_text("# modified export input\n")
    assert source_identity(tmp_path / "ut_project", tmp_path) != first


@pytest.mark.parametrize("protected", ["ut_project/toffee.toml", "ut_project/*/spec/design/Block.md", "ut_project/env"])
def test_scaffold_checks_entire_write_footprint_before_writing(tmp_path, protected):
    """Protected leaf files block the complete creation operation, including wildcard rules."""
    cfg = Config({"write_dirs": ["ut_project"], "un_write_dirs": [protected], "runtime_options": {}})
    tool = UTProject(workspace=str(tmp_path), project="ut_project", dut="Block", cfg=cfg)
    result = tool._run("scaffold")
    assert not result["ok"], result
    assert not (tmp_path / "ut_project").exists()


def test_cli_inspection_writes_auditable_inventory(project, capsys):
    """The non-Skill CLI and UCAgent inspect action produce the same reusable input record."""
    assert main(["inspect", str(project), "Block", "--rtl-dir", "inputs/Block.sv"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["rtl"]
    assert audit_project(project, "Block", phase="inputs")["ok"]
    (project / "inputs/Block.sv").write_text("// input changed\n")
    assert not audit_project(project, "Block", phase="inputs")["ok"]


@pytest.mark.parametrize("protected", ["ut_project/docs/README.md", "ut_project/docs/delivery-summary.json"])
def test_summary_checks_both_outputs_before_writing(project, checked_evidence, protected):
    """A blocked Markdown or machine artifact must leave both files unchanged."""
    cfg = Config({"write_dirs": ["ut_project"], "un_write_dirs": [protected], "runtime_options": {}})
    tool = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    docs = project / "ut_project/docs"
    for name in ("README.md", "delivery-summary.json"):
        (docs / name).write_text("preexisting bytes")
    assert not tool._run("summary")["ok"]
    assert [(docs / name).read_text() for name in ("README.md", "delivery-summary.json")] == ["preexisting bytes"] * 2


def test_summary_cli_json_and_tool_paths_identify_the_same_complete_evidence(project, checked_evidence, capsys):
    """CLI consumers still receive full JSON; tool callers get paths for both durable views."""
    cfg = Config({"write_dirs": ["ut_project"], "un_write_dirs": [], "runtime_options": {"ut_line_coverage": False}})
    result = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)._run("summary")
    assert result["ok"], result
    assert "(delivery-summary.json)" in (project / result["report"]).read_text()
    machine = json.loads((project / result["machine_report"]).read_text())
    assert main(["summary", str(project), "Block"]) == 0
    assert json.loads(capsys.readouterr().out) == machine
