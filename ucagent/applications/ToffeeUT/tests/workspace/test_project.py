"""Input discovery, safe paths and non-destructive project adoption contracts."""

import json
from pathlib import Path
import sys
import types

import pytest

from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.cli import main
from toffee_ut.workspace.layout import project_layout
from toffee_ut.workspace.paths import local_path, source_identity, write_json
from toffee_ut.workspace.project_setup import check_layout, inspect_inputs, package_root, scaffold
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
    workspace_readme = tmp_path / "README.md"
    report = root / "docs/Report.md"
    assert workspace_readme.is_file() and report.is_file()
    assert "ut_project/docs/Report.md" in workspace_readme.read_text()
    assert "## 关键文件与目录" in workspace_readme.read_text()
    assert "| 验证报告，包含本轮结论、检查进度、覆盖率和逐例问题入口。 |" in workspace_readme.read_text()
    assert "[验证报告](ut_project/docs/Report.md)" in workspace_readme.read_text()
    assert "# Block 单元验证报告" in report.read_text()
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
    assert result["adopted"] and "suites/group/suite/docs/Report.md" in result["created"]
    assert "README.md" in result["created"]
    assert result["package"] == "suites.group.suite"
    assert package_root(root) == tmp_path
    assert all(path.read_bytes() == contents for path, contents in before.items())
    layout = project_layout(tmp_path, "variant", "suites/group/suite")
    assert layout["testbench"] == "common" and layout["export_name"] == "VariantDut"
    navigation = (tmp_path / 'README.md').read_text()
    assert 'suites/group/suite/testbenches/common/tests)' in navigation
    assert 'suites/group/suite/docs/spec/design/common.md)' in navigation
    assert 'suites/group/suite/docs/spec/verification/common.md)' in navigation
    assert not (root / "testbenches/variant").exists()


def test_scaffold_preserves_existing_user_readme(tmp_path):
    """A workspace README already used as source material stays byte-identical."""
    original = b"# Block inputs\r\n\r\nKeep this source note.  \r\n"
    readme = tmp_path / "README.md"
    readme.write_bytes(original)

    scaffold(tmp_path, "Block")

    assert readme.read_bytes() == original
    result = scaffold(tmp_path, "Block")
    assert "README.md" not in result["created"]
    assert readme.read_bytes() == original


@pytest.mark.parametrize("existing", [False, True])
def test_scaffold_preserves_readme_changed_after_planning(tmp_path, existing):
    """Concurrent README creation or editing aborts before planned project writes."""
    if existing:
        scaffold(tmp_path, "Block")
        (tmp_path / "Block_Doc").mkdir()
        (tmp_path / "Block_Doc/interface.md").write_text("Independent contract\n")
    readme = tmp_path / "README.md"
    original = b"# Concurrent source note\r\n\r\nPreserve these bytes.  \r\n"
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}

    def concurrent_edit(paths):
        """Simulate an editor changing the README after write planning."""
        assert readme in paths
        readme.write_bytes(original)

    with pytest.raises(ValueError, match="README.md.*变化"):
        scaffold(tmp_path, "Block", authorize=concurrent_edit)

    assert readme.read_bytes() == original
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file() and path != readme} == {
        path: contents for path, contents in before.items() if path != readme}


def test_generated_workspace_readme_does_not_become_input_material(tmp_path):
    """A generated navigation page does not appear in a later source inventory."""
    (tmp_path / "Block.sv").write_text("module Block; endmodule\n")

    scaffold(tmp_path, "Block")
    inventory = inspect_inputs(tmp_path, "Block")

    assert "README.md" not in inventory["documents"]
    assert inventory["document_mode"] == "derive"


def test_readme_guide_example_matches_the_navigation_template():
    """Keep the complete workspace navigation example synchronized with its template."""
    from toffee_ut.verification_report.rendering import render_workspace_readme
    import re

    guide = Path(__file__).parents[2] / 'src/toffee_ut/guide_doc/ut_project.md'
    example = re.search(r'````markdown\n(.*?)^````$', guide.read_text(), re.M | re.S)[1]
    layout = {'environment': 'env/__init__.py', 'tests': ['tests'],
              'design_specs': ['docs/spec/design/Queue.md'],
              'verification_specs': ['docs/spec/verification/Queue.md']}
    assert example == render_workspace_readme('Queue', 'ut_project', layout, {'documents': {}, 'rtl': {}})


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


@pytest.mark.parametrize("protected", ["ut_project/toffee.toml", "ut_project/*/spec/design/Block.md", "ut_project/env", "README.md"])
def test_scaffold_checks_entire_write_footprint_before_writing(tmp_path, protected):
    """Protected leaf files block the complete creation operation, including wildcard rules."""
    cfg = Config({"write_dirs": ["ut_project", "README.md"], "un_write_dirs": [protected], "runtime_options": {}})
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


def test_cli_run_resolves_undeclared_backend_and_rejects_conflicts(project, capsys):
    """The direct runner can select the actual backend without executing an unknown wrapper."""
    root = project / 'ut_project'
    entry = root / 'dut/Block/__init__.py'
    entry.parent.mkdir(parents=True)
    entry.write_text('raise AssertionError("do not import the DUT during discovery")\nclass DUTBlock: pass\n')
    args = ['run', str(project), 'Block']
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 2 and '--simulator' in capsys.readouterr().err
    assert main([*args, '--simulator', 'uvs']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['tests'] == {'PASS': 1}
    assert json.loads((root / result['run'] / 'receipt.json').read_bytes())['line_coverage_required'] is False
    entry.write_text('class DUTBlock:\n    SIMULATOR = "vcs"\n')
    with pytest.raises(SystemExit) as error:
        main([*args, '--simulator', 'uvs'])
    assert error.value.code == 2 and 'disagree' in capsys.readouterr().err


def test_cli_rejects_different_bytes_from_the_inventory(project, monkeypatch, capsys):
    """An edit after discovery must fail before either a new inventory or a new source record is published."""
    from toffee_ut import cli
    from toffee_ut.workspace.spec_sources import source_record_path

    original_record, _ = source_record_path(project, 'Block', 'ut_project')
    before = original_record.read_bytes()

    def inspect_then_edit(*args, **kwargs):
        """Change the input immediately after discovery finishes."""
        inventory = inspect_inputs(*args, **kwargs)
        (project / 'inputs/interface.md').write_text('Changed since inventory')
        return inventory

    monkeypatch.setattr(cli, 'inspect_inputs', inspect_then_edit)
    with pytest.raises(SystemExit) as error:
        main(['inspect', str(project), 'Block', '--document', 'inputs/interface.md'])
    assert error.value.code == 2 and 'inputs/interface.md' in capsys.readouterr().err
    assert original_record.read_bytes() == before
    assert not (project / 'ut_project/results/input_inventory.json').exists()


@pytest.mark.parametrize("protected", ["ut_project/docs/Report.md", "ut_project/docs/delivery-summary.json"])
def test_summary_checks_both_outputs_before_writing(project, checked_evidence, protected):
    """A blocked Markdown or machine artifact must leave both files unchanged."""
    cfg = Config({"write_dirs": ["ut_project"], "un_write_dirs": [protected], "runtime_options": {}})
    tool = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    docs = project / "ut_project/docs"
    for name in ("Report.md", "delivery-summary.json"):
        (docs / name).write_text("preexisting bytes")
    assert not tool._run("summary")["ok"]
    assert [(docs / name).read_text() for name in ("Report.md", "delivery-summary.json")] == ["preexisting bytes"] * 2


def test_summary_cli_json_and_tool_paths_identify_the_same_complete_evidence(project, checked_evidence, capsys):
    """CLI consumers still receive full JSON; tool callers get paths for both durable views."""
    cfg = Config({"write_dirs": ["ut_project"], "un_write_dirs": [], "runtime_options": {"ut_line_coverage": False}})
    result = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)._run("summary")
    assert result["ok"], result
    assert "(delivery-summary.json)" in (project / result["report"]).read_text()
    machine = json.loads((project / result["machine_report"]).read_text())
    assert main(["summary", str(project), "Block"]) == 0
    assert json.loads(capsys.readouterr().out) == machine


def test_registered_recipe_is_checked_before_planning_and_rechecked_live(project):
    """A consistent subset of copied files cannot prove completeness against a recipe."""
    from toffee_ut.checkers.project_audit import StageCheckContext
    from toffee_ut.tools.build_toffee_dut import BuildToffeeDUT

    dep = "inputs/atd_cache/dep.sv"
    recipe = {"source_file": "inputs/Block.sv", "filelist": [dep], "include_dirs": ["inputs/atd_cache"]}
    cfg = Config({"write_dirs": ["ut_project"], "runtime_options": {
        "ut_native_build_recipe": recipe, "ut_rtl_dirs": ["inputs"]}})
    tool = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    build = BuildToffeeDUT(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    ctx = StageCheckContext.from_config(str(project), "ut_project", "Block", "requirements", cfg)
    for result in [tool.invoke({"action": "inspect"}), ctx.check(), build.invoke({})]:
        assert result["error_code"] == "UT_BUILD_INPUT_MISSING"
        assert result["missing_files"] == [dep] and result["missing_count"] == 2
        assert result["missing_directories"] == ["inputs/atd_cache"]
    (project / dep).parent.mkdir()
    (project / dep).write_text("module dep; endmodule\n")
    result = tool.invoke({"action": "inspect"})
    assert result["ok"] and ctx.check()["ok"]
    inventory = project / "ut_project/results/input_inventory.json"
    data = json.loads(inventory.read_text())
    del data["rtl"][dep]
    write_json(inventory, data)
    assert ctx.check()["error_code"] == "UT_BUILD_INPUT_UNREVIEWED"
    cfg = Config({"write_dirs": ["ut_project"], "runtime_options": {
        "ut_native_build_recipe": recipe, "ut_rtl_dirs": ["inputs/Block.sv"]}})
    scoped = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    assert scoped.invoke({"action": "inspect"})["outside_review_files"] == [dep]
    (project / dep).unlink()
    assert scoped.invoke({"action": "audit", "phase": "requirements"})["error_code"] == "UT_BUILD_INPUT_MISSING"


@pytest.mark.parametrize("fault", ["unavailable", "empty", "encrypted", "damaged", "timeout", "protected"])
def test_pdf_extraction_failures_cannot_publish_an_inventory(project, monkeypatch, fault):
    """Extraction, permission and input failures require an actionable recovery."""
    import subprocess

    def extract(*args, **kwargs):
        """Model bounded operator failures independently of installed utilities."""
        if fault == "unavailable":
            raise FileNotFoundError("pdftotext")
        if fault == "timeout":
            raise subprocess.TimeoutExpired("pdftotext", 120)
        return subprocess.CompletedProcess(args, int(fault in {"encrypted", "damaged"}),
                                           b"\n\f" if fault == "empty" else b"some text",
                                           b"Incorrect password" if fault == "encrypted" else b"")

    monkeypatch.setattr("toffee_ut.workspace.pdf_documents.subprocess.run", extract)
    (project / "inputs/spec.pdf").write_bytes(b"fixture")
    cfg = Config({"write_dirs": ["ut_project"], "runtime_options": {"ut_documents": ["inputs/spec.pdf"]},
                  "un_write_dirs": ["ut_project/results/documents"] if fault == "protected" else []})
    tool = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    result = tool.invoke({"action": "inspect"})
    assert not result["ok"] and result["next_action"]
    assert ("no-write entry" if fault == "protected" else "inputs/spec.pdf") in result["error"]
    assert not (project / "ut_project/results/input_inventory.json").exists()


def test_pdf_cli_reuses_exact_companion_and_protects_page_mapping(project, monkeypatch, capsys, contract_writer):
    """Check same-name PDFs, explicit page boundaries, removed entries and altered indexes."""
    from subprocess import CompletedProcess
    from toffee_ut.workspace.source_review import source_review

    raw = "first\n\fsecond\n\f"
    monkeypatch.setattr("toffee_ut.workspace.pdf_documents.subprocess.run",
                        lambda *a, **kw: CompletedProcess(a, 0, raw.encode(), b""))
    (project / "inputs/spec.pdf").write_bytes(b"Version A")
    (project / "inputs/spec.txt").write_text(raw)
    (project / "inputs/sub").mkdir()
    (project / "inputs/sub/spec.pdf").write_bytes(b"Version B")
    assert main(["inspect", str(project), "Block", "--document", "inputs", "--rtl-dir", "inputs"]) == 0
    data = json.loads(capsys.readouterr().out)
    entry, other = (data["pdf_text"][path] for path in ("inputs/spec.pdf", "inputs/sub/spec.pdf"))
    assert entry["text"] == "inputs/spec.txt" and entry["pages"] != other["pages"]
    assert json.loads((project / entry["pages"]).read_bytes())["pages"][1]["start"] == 2
    from ucagent.core.tools.fileops import ReadTextFile

    read = ReadTextFile(str(project)).invoke({"path": entry["text"], "start": 2, "count": 1})
    assert "second" in read and "first" not in read
    assert json.loads((project / other["pages"]).read_bytes())["pages"][1]["start"] == 2
    layout = project_layout(project, "Block", "ut_project")
    assert set(source_review(project, layout, "Block", "line_map")["paths"]) == {
        "inputs/interface.md", "inputs/spec.txt", other["text"]}
    assert audit_project(project, "Block", phase="inputs")["ok"]
    contract_writer(project / "ut_project/docs/spec/verification/Block-line-map.md", {
        "kind": "line_map", "dut": "Block", "sources": [
            {"path": entry["text"], "lines": [{"start": 1, "end": 2, "checkpoint": "C1"}]}]})
    review = source_review(project, layout, "Block", "line_map", checkpoints={"C1"}, record=True)
    assert review["completed"] == [entry["text"]]
    path = project / "ut_project/results/input_inventory.json"
    write_json(path, {**data, "pdf_text": {}, "documents": {}})
    assert not audit_project(project, "Block", phase="inputs")["ok"]
    write_json(path, data)
    (project / other["pages"]).write_text("{}")
    assert not audit_project(project, "Block", phase="inputs")["ok"]


@pytest.mark.parametrize("name, content", [("blank.txt", ""), ("blank.md", "\ufeff\t\n\u3000"), ("file.docx", "unknown")])
def test_explicit_bad_document_never_falls_back_to_partial_inventory(tmp_path, name, content):
    """Each explicitly selected source must be supported and nonblank, even in a mixed list."""
    (tmp_path / "good.md").write_text("Interface specification")
    (tmp_path / name).write_text(content)
    with pytest.raises(ValueError, match=name):
        inspect_inputs(tmp_path, "Block", documents=["good.md", name])


def test_automatic_blank_document_is_not_an_independent_input(tmp_path):
    """A placeholder README does not select provided mode."""
    (tmp_path / "Block").mkdir()
    (tmp_path / "Block/README.md").write_text("  \n\t")
    assert inspect_inputs(tmp_path, "Block")["document_mode"] == "derive"


@pytest.mark.parametrize("option, value", [
    ("ut_documents", ["inputs/new.md"]), ("ut_rtl_dirs", ["inputs/rev_b.sv"]), ("ut_document_mode", "derive"),
])
def test_unchanged_old_inputs_do_not_override_a_changed_task_selection(project, option, value):
    """An earlier document receipt and inventory cannot validate new operator settings."""
    current = {"ut_documents": ["inputs/interface.md"], "ut_rtl_dirs": ["inputs/Block.sv"]}

    def bound_tool(options):
        """Bind a new task instance with its own initial document capture."""
        return UTProject(workspace=str(project), project="ut_project", dut="Block",
                         cfg=Config({"write_dirs": ["ut_project"], "runtime_options": options}))

    first = bound_tool(current)
    assert first.invoke({"action": "inspect"})["ok"]
    assert first.invoke({"action": "audit", "phase": "design"})["ok"]
    (project / "inputs/new.md").write_text("Revised specification")
    (project / "inputs/rev_b.sv").write_text("module Block; endmodule")
    new = bound_tool({**current, option: value})
    path = project / "ut_project/results/input_inventory.json"
    saved = path.read_bytes()
    for phase in ("inputs", "design", "plan", "final"):
        result = new.invoke({"action": "audit", "phase": phase})
        assert result["error_code"] == "UT_INPUT_SELECTION_CHANGED" and option in result["error"], result
        assert path.read_bytes() == saved
    assert new.invoke({"action": "inspect"})["ok"]
    assert new.invoke({"action": "audit", "phase": "inputs"})["ok"]
    assert new.invoke({"action": "audit", "phase": "design"})["ok"] == (option != "ut_documents")


@pytest.mark.parametrize("paths", [None, ["Block"]])
def test_new_rtl_in_discovered_or_registered_directory_requires_inspection(project, paths):
    """An unchanged snapshot of yesterday's files must not hide a new source."""
    (project / "Block").mkdir()
    (project / "Block/top.sv").write_text("module Block; endmodule")
    saved = project / "ut_project/results/input_inventory.json"
    write_json(saved, inspect_inputs(project, "Block", rtl_dirs=paths))
    assert audit_project(project, "Block", phase="inputs")["ok"]
    (project / "Block/lib.sv").write_text("module Library; endmodule")
    result = audit_project(project, "Block", phase="inputs")
    assert result["error_code"] == "UT_INPUT_SELECTION_CHANGED" and "Block/lib.sv" in result["error"]
    assert "Block/lib.sv" in inspect_inputs(project, "Block")["rtl"]


def test_cli_audit_and_run_honor_explicit_input_selection(project, capsys):
    """CLI audit and run cannot ignore changed selectors after a prior inspection."""
    target = [str(project), "Block"]
    assert main(["inspect", *target, "--document", "inputs/interface.md", "--rtl-dir", "inputs/Block.sv"]) == 0
    capsys.readouterr()
    (project / "inputs/new.md").write_text("Revised interface")
    changed = [*target, "--document", "inputs/new.md"]
    assert main(["audit", *changed, "--phase", "design"]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "UT_INPUT_SELECTION_CHANGED"
    with pytest.raises(SystemExit) as error:
        main(["run", *changed])
    assert error.value.code == 2 and "ut_documents" in capsys.readouterr().err
