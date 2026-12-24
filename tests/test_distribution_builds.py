"""Build isolated source copies to validate wheel contents and standalone plugin sdists."""

from email.parser import BytesParser
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import zipfile

from packaging.requirements import Requirement
import pytest


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    any(importlib.util.find_spec(name) is None for name in ("build", "setuptools", "setuptools_scm", "wheel")),
    reason="Distribution checks require build, setuptools, setuptools-scm and wheel",
)


def build_artifact(project, kind):
    """Build without dependency downloads or touching the live checkout."""
    result = subprocess.run([sys.executable, "-m", "build", "--no-isolation", "--" + kind],
                            cwd=project, env={**os.environ, "SETUPTOOLS_SCM_PRETEND_VERSION": "2.0.0"},
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-12000:] + result.stderr[-12000:]
    return next((project / "dist").glob("*.whl" if kind == "wheel" else "*.tar.gz"))


def runtime_probe(import_root, workspace):
    """Run the same behavior checks in a fresh process outside either package tree."""
    report = workspace.with_suffix(".json")
    script = ROOT / "tests/distribution_probe.py"
    entry = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); sys.argv = sys.argv[2:]; "
             "runpy.run_path(sys.argv[0], run_name='__main__')")
    result = subprocess.run([sys.executable, "-I", "-B", "-c", entry, str(import_root), str(script),
        "--expected-root", str(import_root), "--workspace", str(workspace), "--report", str(report)],
        cwd=workspace.parent, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-8000:]
    return json.loads(report.read_text())


def test_framework_wheel_and_sdist_load_default_workflow_without_source_checkout(tmp_path):
    """Both build routes ship the ToffeeUT workflow and the DVSpec plugin."""
    source = tmp_path / "source"
    source.mkdir()
    for name in ("pyproject.toml", "MANIFEST.in", "LICENSE", "NOTICE.md", "README.en.md"):
        shutil.copy2(ROOT / name, source / name)
    shutil.copytree(ROOT / "ucagent", source / "ucagent",
                    ignore=shutil.ignore_patterns("__pycache__", ".venv", "build", "plugins", "*.egg-info"))
    # A preceding standalone plugin build leaves setuptools metadata alongside its package.
    metadata_dir = source / 'ucagent/applications/ToffeeUT/src/ucagent_toffee_ut.egg-info'
    metadata_dir.mkdir()
    (metadata_dir / 'PKG-INFO').write_text('Name: ucagent-toffee-ut\n')
    # Keep the checkout example present so the source probe detects hidden fallback loading.
    shutil.copy2(ROOT / "config.yaml", source / "config.yaml")
    source_report = runtime_probe(source, tmp_path / "source-run")
    direct = build_artifact(source, "wheel")
    sdist = build_artifact(source, "sdist")
    unpacked = tmp_path / "sdist"
    with tarfile.open(sdist) as archive:
        assert all("/ucagent/applications/UnitTest/" not in name for name in archive.getnames())
        assert not any('/ToffeeUT/src/ucagent_toffee_ut.egg-info/' in name for name in archive.getnames())
        archive.extractall(unpacked, filter="data")
    rebuilt = build_artifact(next(unpacked.iterdir()), "wheel")
    for index, wheel in enumerate((direct, rebuilt)):
        # An ancestor named ucagent must not truncate generated Python import paths.
        installed = tmp_path / "ucagent" / f"installed-{index}"
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
            metadata_file = next(name for name in names if name.endswith(".dist-info/METADATA"))
            metadata = BytesParser().parsebytes(archive.read(metadata_file))
            requirements = set(map(Requirement, metadata.get_all("Requires-Dist", [])))
            assert {Requirement("uc-toffee[runner]>=2.4.2,<3"), Requirement("pydantic>=2.7,<3"),
                    Requirement("markdown-it-py>=3,<5"), Requirement("wavekit>=0.7.0,<0.8")} <= requirements
            assert "ucagent/applications/ToffeeUT/src/toffee_ut/plugin.py" in names
            references = "ucagent/applications/ToffeeUT/src/toffee_ut/skills/ucv4xs-workflow/references/"
            assert metadata["License-Expression"] == "Apache-2.0 AND MPL-2.0"
            assert references + "LICENSE-MPL-2.0.txt" in metadata.get_all("License-File")
            assert references + "sources.md" in names
            # Compare complete shipped runtime trees, including hidden files, not just glob declarations.
            runtime_roots = [source / "ucagent" / path for path in (
                "core/backends/assets", "core/locales", "launcher/presets", "scripts",
                "interfaces/server/static", "interfaces/server/templates", "interfaces/terminal/tui/styles",
                "applications/ToffeeUT/src", "applications/DVSpec/src")]
            for directory in runtime_roots:
                for file in directory.rglob("*"):
                    if (not file.is_file() or metadata_dir in file.parents or "__pycache__" in file.parts
                            or file.suffix in {".pyc", ".pyo"}):
                        continue
                    member = file.relative_to(source).as_posix()
                    assert member in names, f"Runtime resource missing from {wheel.name}: {member}"
                    assert archive.read(member) == file.read_bytes(), member
            assert not any(name.startswith("ucagent/applications/" + plugin + "/") for name in names
                           for plugin in ("Formal", "DesignWithPPA", "RTL2Spec", "ACT4", "UnitTest"))
            assert not any(name.startswith("ucagent/applications/ToffeeUT/tests/") for name in names)
            assert not any(name.startswith("ucagent/applications/DVSpec/tests/") for name in names)
            for document in ("README.md", "docs/integration.md"):
                member = f"ucagent/applications/DVSpec/{document}"
                assert archive.read(member) == (source / member).read_bytes()
            assert not any('/ToffeeUT/src/ucagent_toffee_ut.egg-info/' in name for name in names)
            assert not any("/__pycache__/" in name for name in names)
            archive.extractall(installed)
        installed_report = runtime_probe(installed, tmp_path / f"installed-run-{index}")
        assert installed_report == source_report
        script = """
from pathlib import Path
import ucagent
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import available_plugin_names, load_plugin
from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
from ucagent.util.config import Config
from ucagent.util.config import load_yaml_with_env_vars, resolve_workflow_pointer_path
root = Path(ucagent.__file__).resolve().parent
assert root == Path.cwd() / 'ucagent'
assert not ucagent.SOURCE_TREE_RUNTIME
for name in ('claude', 'codex', 'copilot', 'kilo', 'opencode', 'qwen'):
    backend = UCAgentCmdLineBackend(None, Config({}), client_config=f'config_{name}.yaml')
    assert backend.executable == name
    if backend.files:
        backend.templates.get_template(f'templates/{name}.json.j2')
from ucagent.core.plugins import resolve_default_task_workflow
assert load_yaml_with_env_vars(str(root / 'core/locales/zh.yaml'))['applications'] == ['toffee-ut']
workflow = Path(resolve_default_task_workflow())
assert workflow.is_file() and workflow.is_relative_to(root)
plugin = load_plugin(str(root / 'applications/ToffeeUT'), check_dependencies=False)
assert plugin.plugin.name == 'toffee-ut'
assert load_plugin('toffee-ut', check_dependencies=False).plugin.root == plugin.plugin.root
assert any(entry.config_file.resolve() == workflow for entry in plugin.plugin.workflows)
workspace = Path.cwd() / 'workspace'
workspace.mkdir()
task = resolve_task_configuration(workspace, 'DUT')
assert task.workflow_ref == 'toffee-ut:ut' and task.output == 'ut_project'
assert [item.plugin.name for item in task.plugins] == ['dvspec', 'toffee-ut']
reference = load_plugin('dvspec').plugin
assert reference.kind == 'plugin' and reference.root.is_relative_to(root)
assert reference.root == root / 'applications/DVSpec'
from dvspec import SPEC, DESIGN_TEMPLATE, PLAN_TEMPLATE
from dvspec.reader import ReadDVSpec
from dvspec.verification_model import parse_model
from dvspec.model_views import render_views
assert (SPEC / 'Model/schema.yaml').is_file()
overview = ReadDVSpec().invoke({})
assert overview['path'] == 'README.md'
assert overview['content'] == '\\n'.join((reference.root / 'README.md').read_text().splitlines()[:40])
assert DESIGN_TEMPLATE.is_file() and PLAN_TEMPLATE.is_file()
example = SPEC / 'Model/example'
raw = (example / 'GenericBlock_model.yaml').read_text()
for name, content in render_views(parse_model(raw), raw).items():
    assert content == (example / name).read_text()
assert 'DVSpec' in reference.launch_hooks.cli_help()
assert 'unittest' not in available_plugin_names()
from ucagent.interfaces.cli.arguments import get_args
assert get_args(['toffee-ut', 'workspace', 'DUT']).applications == ['toffee-ut']
"""
        result = subprocess.run([sys.executable, "-c", script], cwd=installed,
                                env={**os.environ, "PYTHONPATH": str(installed), "HOME": str(tmp_path)}, capture_output=True,
                                text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
        launcher = installed / "ucagent/scripts/uvd/launch_uvd.py"
        result = subprocess.run([sys.executable, str(launcher), "--help"], cwd=tmp_path,
                                env={**os.environ, "PYTHONPATH": ""}, capture_output=True,
                                text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "--meta" in result.stdout


@pytest.mark.parametrize("name", ["RTL2Spec", "DesignWithPPA", "ACT4"])
def test_standalone_plugin_builds_from_checkout_and_complete_sdist(tmp_path, name):
    """License roots survive both source-checkout and published-sdist build layouts."""
    repository = tmp_path / "repository"
    project = repository / "ucagent/applications" / name
    if name == "RTL2Spec":
        reference = ROOT / "ucagent/applications/DVSpec"
        shutil.copytree(reference, project.parent / "DVSpec", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "ucagent/applications" / name, project,
                    ignore=shutil.ignore_patterns("__pycache__", ".venv", "build", "*.egg-info"))
    (repository / "ucagent/__init__.py").touch()
    for policy in ("LICENSE", "NOTICE.md"):
        shutil.copy2(ROOT / policy, repository / policy)
    build_artifact(project, "wheel")
    sdist = build_artifact(project, "sdist")
    assert not (project / "LICENSE").exists() and not (project / "NOTICE.md").exists()
    unpacked = tmp_path / "standalone"
    with tarfile.open(sdist) as archive:
        archive.extractall(unpacked, filter="data")
    standalone = next(unpacked.iterdir())
    if name == "RTL2Spec":
        assert "(standards/DVSpec/README.md)" in (standalone / "README.md").read_text()
        assert "(../DVSpec/README.md)" in (project / "README.md").read_text()
        bundled = standalone / "standards/DVSpec"
        expected = {Path("README.md"), Path("docs/integration.md")}
        expected.update(path.relative_to(reference) for path in (reference / "src/dvspec/spec").rglob("*") if path.is_file())
        assert {path.relative_to(bundled) for path in bundled.rglob("*") if path.is_file()} == expected
        for relative in expected:
            assert (bundled / relative).read_bytes() == (reference / relative).read_bytes()
    build_artifact(standalone, "wheel")
    for policy in ("LICENSE", "NOTICE.md"):
        assert (standalone / policy).read_bytes() == (ROOT / policy).read_bytes()
