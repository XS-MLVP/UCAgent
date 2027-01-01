"""Build isolated source copies to validate wheel contents and standalone plugin sdists."""

from email.parser import BytesParser
import importlib.util
import json
import os
from pathlib import Path
import runpy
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
    """Both build routes ship and resolve ToffeeUT, DVSpec and Lemmas."""
    source = tmp_path / "source"
    source.mkdir()
    for name in ("pyproject.toml", "MANIFEST.in", "LICENSE", "NOTICE.md", "README.en.md"):
        shutil.copy2(ROOT / name, source / name)
    def _ignore_dev_artifacts(directory, names):
        ignored = set(shutil.ignore_patterns("__pycache__", ".venv*", "build", "*.egg-info")(directory, names))
        # Preserve bundled capability plugins (e.g. Lemmas) while excluding legacy pre-rename
        # untracked directories that may remain in older developer checkouts under ucagent/plugins/.
        if Path(directory).resolve() == (ROOT / "ucagent/plugins").resolve():
            allowed = {"__init__.py", "Lemmas"}
            ignored.update(name for name in names if name not in allowed)
        return ignored

    shutil.copytree(ROOT / "ucagent", source / "ucagent", ignore=_ignore_dev_artifacts)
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
            assert {Requirement("uc-toffee[runner]>=2.5.0,<3"), Requirement("pydantic>=2.7,<3"),
                    Requirement("markdown-it-py>=3,<5"), Requirement("wavekit>=0.7.0,<0.8.0")} <= requirements
            assert "ucagent/applications/ToffeeUT/src/toffee_ut/plugin.py" in names
            references = "ucagent/applications/ToffeeUT/src/toffee_ut/skills/ucv4xs-workflow/references/"
            assert metadata["License-Expression"] == "Apache-2.0 AND MPL-2.0"
            assert references + "LICENSE-MPL-2.0.txt" in metadata.get_all("License-File")
            assert references + "sources.md" in names
            # Compare complete shipped runtime trees, including hidden files, not just glob declarations.
            runtime_roots = [source / "ucagent" / path for path in (
                "core/backends/assets", "core/locales", "scripts",
                "interfaces/server/static", "interfaces/server/templates", "interfaces/terminal/tui/styles",
                "applications/ToffeeUT/src", "applications/DVSpec/src", "plugins/Lemmas/src")]
            for directory in runtime_roots:
                for file in directory.rglob("*"):
                    if (not file.is_file() or metadata_dir in file.parents or "__pycache__" in file.parts
                            or file.suffix in {".pyc", ".pyo"}):
                        continue
                    member = file.relative_to(source).as_posix()
                    assert member in names, f"Runtime resource missing from {wheel.name}: {member}"
                    assert archive.read(member) == file.read_bytes(), member
            assert not any(name.startswith("ucagent/applications/" + plugin + "/") for name in names
                           for plugin in ("Formal", "DesignWithPPA", "RTL2Spec", "ACT4", "UniUVM", "RCA"))
            assert not any(name.startswith("ucagent/applications/ToffeeUT/tests/") for name in names)
            assert not any(name.startswith("ucagent/applications/DVSpec/tests/") for name in names)
            for document in ("ucagent-plugin.toml", "README.md", "docs/integration.md", "docs/api.md"):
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
from ucagent.core.plugins import load_plugin
from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
from ucagent.util.config import Config
from ucagent.util.config import load_yaml_with_env_vars
root = Path(ucagent.__file__).resolve().parent
assert root == Path.cwd() / 'ucagent'
assert not ucagent.SOURCE_TREE_RUNTIME
for name in ('claude', 'codex', 'copilot', 'kilo', 'opencode', 'qwen'):
    backend = UCAgentCmdLineBackend(None, Config({}), client_config=f'config_{name}.yaml')
    assert backend.executable == name
    if backend.files:
        backend.templates.get_template(f'templates/{name}.json.j2')
from ucagent.core.plugins import resolve_default_task_workflow
assert load_yaml_with_env_vars(str(root / 'setting.yaml'))['applications'] == ['toffee-ut']
workflow = Path(resolve_default_task_workflow())
assert workflow.is_file() and workflow.is_relative_to(root)
plugin = load_plugin(str(root / 'applications/ToffeeUT'), check_dependencies=False)
assert plugin.plugin.name == 'toffee-ut'
assert load_plugin('toffee-ut', check_dependencies=False).plugin.root == plugin.plugin.root
assert any(entry.config_file.resolve() == workflow for entry in plugin.plugin.workflows)
lemmas_plugin = load_plugin('lemmas', check_dependencies=False)
assert lemmas_plugin.plugin.kind == 'plugin' and lemmas_plugin.plugin.workflows == ()
workspace = Path.cwd() / 'workspace'
workspace.mkdir()
task = resolve_task_configuration(workspace, 'DUT')
assert task.workflow_ref == 'toffee-ut:ut' and task.output == 'ut_project'
assert [item.plugin.name for item in task.plugins] == ['dvspec', 'toffee-ut']
reference = load_plugin('dvspec').plugin
assert reference.root == root / 'applications/DVSpec'
from dvspec import SPEC, DESIGN_TEMPLATE, PLAN_TEMPLATE
from dvspec.reader import ReadDVSpec
assert (SPEC / 'Model/schema.yaml').is_file()
assert DESIGN_TEMPLATE.is_file() and PLAN_TEMPLATE.is_file()
assert ReadDVSpec().invoke({})['path'] == 'README.md'
from ucagent.interfaces.cli.arguments import get_args
assert get_args(['run', 'DUT', '--app', 'toffee-ut']).applications == ['toffee-ut']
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


def copy_plugin_project(tmp_path, name):
    """Recreate the checkout layout used to include root license notices."""
    repository = tmp_path / "repository"
    collection = 'ucagent/plugins' if name == 'Lemmas' else 'ucagent/applications'
    project = repository / collection / name
    shutil.copytree(ROOT / collection / name, project,
                    ignore=shutil.ignore_patterns("__pycache__", ".venv", "build", "*.egg-info"))
    if name == "RTL2Spec":
        shutil.copytree(ROOT / "ucagent/applications/DVSpec", project.parent / "DVSpec",
                        ignore=shutil.ignore_patterns("__pycache__"))
    (repository / "ucagent/__init__.py").touch()
    for policy in ("LICENSE", "NOTICE.md"):
        shutil.copy2(ROOT / policy, repository / policy)
    return project


@pytest.mark.parametrize("name", ["Formal", "ToffeeUT", "Lemmas", "ACT4", "RTL2Spec", "DesignWithPPA", "UniUVM", "RCA"])
def test_standalone_launch_plugins_require_a_compatible_host(tmp_path, name):
    """The standard application wheel and its plugin must declare the same host range."""
    project = copy_plugin_project(tmp_path, name)
    wheel = build_artifact(project, "wheel")
    installed = tmp_path / "installed"
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(installed)
    if name == "RCA":
        for workflow in (project / "src/rca/workflows").glob("*.yaml"):
            assert (installed / "rca/workflows" / workflow.name).read_bytes() == workflow.read_bytes()
        assert (installed / "rca/workflows/review.yaml").exists()
    if name == "RTL2Spec":
        for resource in ("assets/artifact_templates.json", "templates/document_quality_review.md",
                         "skills/evidence-figures/SKILL.md"):
            assert (installed / "rtl2spec" / resource).read_bytes() == (project / "src/rtl2spec" / resource).read_bytes()
    script = """
from importlib.metadata import distributions
from pathlib import Path
import sys
from packaging.requirements import Requirement

installed = Path(sys.argv[1])
sys.path[:0] = sys.argv[1:]
distribution, = distributions(path=[str(installed)])
host, = (req for req in map(Requirement, distribution.requires) if req.name.lower() == 'ucagent')
minimum = {
    'ucagent-toffee-ut': '2.8.0',
    'ucagent-lemmas': '2.8.0',
    'ucagent-uniuvm': '2.10.0',
    'ucagent-rca': '2.11.2.dev0',
}.get(distribution.name, '2.6.0')
assert host == Requirement(f'UCAgent>={minimum},<4.0.0'), host
entry, = (ep for ep in distribution.entry_points if ep.group == 'ucagent.plugins')
plugin = entry.load()()
assert plugin.root.is_relative_to(installed)
assert plugin.version == distribution.version
assert host == Requirement('UCAgent' + plugin.requires_ucagent)
"""
    roots = [str(installed), str(ROOT)]
    if name == "UniUVM":
        dependencies = tmp_path / "dependencies"
        with zipfile.ZipFile(build_artifact(project / "packages/ucuvmgen", "wheel")) as archive:
            archive.extractall(dependencies)
        roots.append(str(dependencies))
    result = subprocess.run([sys.executable, "-I", "-B", "-c", script, *roots],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("name", ["RTL2Spec", "DesignWithPPA", "ACT4", "UniUVM", "RCA"])
def test_standalone_plugin_builds_from_checkout_and_complete_sdist(tmp_path, name):
    """License roots survive both source-checkout and published-sdist build layouts."""
    project = copy_plugin_project(tmp_path, name)
    build_artifact(project, "wheel")
    sdist = build_artifact(project, "sdist")
    assert not (project / "LICENSE").exists() and not (project / "NOTICE.md").exists()
    unpacked = tmp_path / "standalone"
    with tarfile.open(sdist) as archive:
        archive.extractall(unpacked, filter="data")
    standalone = next(unpacked.iterdir())
    if name == "UniUVM":
        for asset in ("ucagent-plugin.toml", "tests/test_simulators.py", "examples/adder/rtl/Adder.v",
                      "src/uniuvm/workflows/verify.yaml", "src/uniuvm/guide_doc/uvm-run.md",
                      "packages/ucuvmgen/examples/adder/testbench.yaml"):
            assert (standalone / asset).read_bytes() == (project / asset).read_bytes()
        assert not (standalone / "packages/ucuvmgen/src").exists()
    build_artifact(standalone, "wheel")
    for policy in ("LICENSE", "NOTICE.md"):
        assert (standalone / policy).read_bytes() == (ROOT / policy).read_bytes()


def test_local_build_identity_normalizes_only_numeric_source_segments():
    """PEP 440 strips leading zeroes from numeric local version components."""
    identity = runpy.run_path(str(ROOT / "make/build_local.py"))["build_identity"]
    assert identity("2.6.0", "0012345678901234") == ("2.6.0+src.12345678901234", "src.12345678901234")
    assert identity("2.6.0", "00a3456789012345") == ("2.6.0+src.00a3456789012345", "src.00a3456789012345")


def test_local_wheels_pin_one_source_build_for_installation_and_execution(tmp_path):
    """A development set loads together and rejects another build of the same public version."""
    wheels = tmp_path / "wheels"
    command = [sys.executable, str(ROOT / "make/build_local.py"), str(wheels)]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    installed = tmp_path / "installed"
    for path in wheels.glob("*.whl"):
        with zipfile.ZipFile(path) as archive:
            archive.extractall(installed)
    script = """
from importlib.metadata import distributions
from pathlib import Path
import sys
from packaging.requirements import Requirement
from packaging.version import Version

installed = Path(sys.argv[1])
sys.path[:0] = sys.argv[1:]
import ucagent
from ucagent.core import plugins

assert not ucagent.SOURCE_TREE_RUNTIME and Path(ucagent.__file__).is_relative_to(installed)
packages = {dist.name.lower(): dist for dist in distributions(path=[str(installed)])}
host = Version(packages.pop('ucagent').version)
assert host.local.startswith('src.') and str(host) == ucagent.__version__
assert set(packages) == {
    'ucagent-formal', 'ucagent-rtl2spec', 'ucagent-act4',
    'ucagent-design-with-ppa', 'ucagent-toffee-ut', 'ucagent-uniuvm', 'ucuvmgen', 'ucagent-rca',
}, sorted(packages)
generator = packages.pop("ucuvmgen")
assert Version(generator.version).local == host.local
assert not any(Requirement(raw).name.lower() == "ucagent" for raw in generator.requires)
app = packages["ucagent-uniuvm"]
assert Requirement("ucuvmgen==" + generator.version) in list(map(Requirement, app.requires))
import ucuvmgen
assert Path(ucuvmgen.__file__).is_relative_to(installed)
for dist in (app, generator, packages["ucagent-rtl2spec"]):
    slang, = (req for req in map(Requirement, dist.requires) if req.name.lower() == "pyslang")
    assert "9.1.0" in slang.specifier, slang
other = host.public + '+src.other'
for dist in packages.values():
    assert Version(dist.version).local == host.local
    req, = (req for req in map(Requirement, dist.requires) if req.name.lower() == 'ucagent')
    assert req == Requirement('UCAgent==' + str(host)) and other not in req.specifier
    entry, = (ep for ep in dist.entry_points if ep.group == 'ucagent.plugins')
    plugin = plugins.load_plugin(entry.name, check_dependencies=False).plugin
    assert plugin.root.is_relative_to(installed) and plugin.version == dist.version
    assert plugin.requires_ucagent == '==' + str(host)
    plugins.__version__ = other
    try:
        plugins.validate_plugin(plugin, check_dependencies=False)
    except plugins.PluginError as exc:
        assert str(host) in str(exc) and other in str(exc)
    else:
        raise AssertionError('A mismatched development host was accepted')
    finally:
        plugins.__version__ = str(host)
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(installed)],
                            cwd=tmp_path, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    existing = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=15)
    assert existing.returncode != 0 and "new output directory" in existing.stderr
