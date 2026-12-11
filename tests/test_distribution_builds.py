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
    """Both build routes resolve ToffeeUT by default and still load UnitTest explicitly."""
    source = tmp_path / "source"
    source.mkdir()
    for name in ("pyproject.toml", "MANIFEST.in", "LICENSE", "NOTICE.md", "README.en.md"):
        shutil.copy2(ROOT / name, source / name)
    shutil.copytree(ROOT / "ucagent", source / "ucagent",
                    ignore=shutil.ignore_patterns("__pycache__", ".venv", "build", "plugins", "*.egg-info"))
    # Keep the checkout example present so the source probe detects hidden fallback loading.
    shutil.copy2(ROOT / "config.yaml", source / "config.yaml")
    source_report = runtime_probe(source, tmp_path / "source-run")
    direct = build_artifact(source, "wheel")
    sdist = build_artifact(source, "sdist")
    unpacked = tmp_path / "sdist"
    with tarfile.open(sdist) as archive:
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
            assert {Requirement("uc-toffee[runner]>=2.4,<3"), Requirement("pydantic>=2.7,<3"),
                    Requirement("markdown-it-py>=3,<5")} <= requirements
            assert "ucagent/applications/ToffeeUT/src/toffee_ut/plugin.py" in names
            assert "ucagent/applications/UnitTest/src/unit_test/plugin.py" in names
            assert "ucagent/applications/UnitTest/src/unit_test/templates/unit_test/.pytest.ini" in names
            # Compare complete shipped runtime trees, including hidden files, not just glob declarations.
            runtime_roots = [source / "ucagent" / path for path in (
                "core/backends/assets", "core/locales", "launcher/presets", "scripts",
                "interfaces/server/static", "interfaces/server/templates", "interfaces/terminal/tui/styles",
                "applications/ToffeeUT/src", "applications/UnitTest/src")]
            for directory in runtime_roots:
                for file in directory.rglob("*"):
                    if not file.is_file() or "__pycache__" in file.parts or file.suffix in {".pyc", ".pyo"}:
                        continue
                    member = file.relative_to(source).as_posix()
                    assert member in names, f"Runtime resource missing from {wheel.name}: {member}"
                    assert archive.read(member) == file.read_bytes(), member
            assert not any(name.startswith("ucagent/applications/" + plugin + "/") for name in names
                           for plugin in ("Formal", "DesignWithPPA", "RTL2Spec", "ACT4"))
            assert not any(name.startswith(f"ucagent/applications/{plugin}/tests/") for name in names
                           for plugin in ("ToffeeUT", "UnitTest"))
            assert not any("/__pycache__/" in name for name in names)
            archive.extractall(installed)
        installed_report = runtime_probe(installed, tmp_path / f"installed-run-{index}")
        assert installed_report == source_report
        script = """
from pathlib import Path
import ucagent
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import load_plugin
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
assert [item.plugin.name for item in task.plugins] == ['toffee-ut']
legacy = resolve_task_configuration(workspace, 'DUT', applications=['unittest'])
assert legacy.workflow_ref == 'unittest:unittest' and legacy.output == 'unit_test'
from ucagent.interfaces.cli.arguments import get_args
for app in ('unittest', 'toffee-ut'):
    assert get_args([app, 'workspace', 'DUT']).applications == [app]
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
    build_artifact(standalone, "wheel")
    for policy in ("LICENSE", "NOTICE.md"):
        assert (standalone / policy).read_bytes() == (ROOT / policy).read_bytes()


def test_standalone_unittest_wheel_keeps_pytest_template(tmp_path):
    """The independently distributed UnitTest plugin retains its hidden runtime config too."""
    project = tmp_path / "UnitTest"
    shutil.copytree(ROOT / "ucagent/applications/UnitTest", project,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "build", "*.egg-info"))
    direct = build_artifact(project, "wheel")
    sdist = build_artifact(project, "sdist")
    unpacked = tmp_path / "sdist"
    with tarfile.open(sdist) as archive:
        archive.extractall(unpacked, filter="data")
    rebuilt = build_artifact(next(unpacked.iterdir()), "wheel")
    template = "unit_test/templates/unit_test/.pytest.ini"
    for wheel in (direct, rebuilt):
        with zipfile.ZipFile(wheel) as archive:
            assert archive.read(template) == (project / "src" / template).read_bytes()
