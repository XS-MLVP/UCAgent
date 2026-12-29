"""Workspace cleanup scopes and runtime lock handling."""
from contextlib import ExitStack
import json
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from ucagent.util.persistence import DirectoryLease, directory_scope
from ucagent.util.workspace_identity import allocate_task_id, write_workspace_identity, task_directory
from ucagent.util.workspace_cleanup import clean_workspace, main as cleanup_main

ROOT = Path(__file__).resolve().parents[1]


def project(root, mode='global'):
    """Build a project with representative state, logs and user inputs."""
    if mode == 'single':
        task_id = allocate_task_id(root.parent)
        root = task_directory(root.parent, task_id, 'Adder', 'toffee-ut:ut')
        write_workspace_identity(root, mode, 'Adder', task_id=task_id, workflow='toffee-ut:ut')
    else:
        write_workspace_identity(root, mode)
    for name in ('.ucagent/master_db/management.sqlite3', 'task-2@Adder@toffee-ut@ut/result',
                 'ut_project/results/test.fst', 'log/global/run.log', 'Adder/Adder.sv'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('keep until this project is explicitly cleaned')
    return root


@pytest.mark.parametrize('mode', ['single', 'global'])
def test_clean_one_project_completely_and_keep_sources(tmp_path, mode):
    """State, outputs and logs disappear together; other roots and links stay safe."""
    a = project(tmp_path / 'workspace A', mode)
    b = project(tmp_path / 'workspace B')
    source = tmp_path / 'examples/Adder/output'
    source.mkdir(parents=True)
    (source / 'input.dat').write_text('source')
    (a / 'source-link').symlink_to(source, target_is_directory=True)
    assert clean_workspace(a)
    assert not a.exists()
    assert (b / 'global/.ucagent/global.json').is_file()
    assert (b / 'task-2@Adder@toffee-ut@ut/result').is_file()
    assert (source / 'input.dat').read_text() == 'source'
    assert clean_workspace(a) is False
    assert not a.exists()


@pytest.mark.parametrize('lease_path', [
    '.ucagent/controller.lock', '.ucagent/master_db/writer.lock',
    'global/.ucagent/controller.lock',
    'task-2@Adder@toffee-ut@ut/.ucagent/controller.lock',
])
def test_cleanup_refuses_active_controller_master_or_child(tmp_path, lease_path):
    """A live child still protects the project after its parent controller exits."""
    root = project(tmp_path / 'project')
    with ExitStack() as stack:
        lease = DirectoryLease(root / lease_path)
        stack.callback(lease.close)
        with pytest.raises(RuntimeError, match='in use'):
            clean_workspace(root)
        assert (root / 'task-2@Adder@toffee-ut@ut/result').is_file()
    assert clean_workspace(root)


def test_cleanup_honors_file_lock_and_accepts_stale_lock_file(tmp_path):
    """Actual OS ownership matters; the presence of a lock file alone is harmless."""
    root = project(tmp_path / 'project')
    lock = root / '.ucagent/master_db/writer.lock'
    with lock.open('w') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match='in use'):
            clean_workspace(root)
    assert clean_workspace(root)


def test_clean_gate_blocks_new_child_process_and_releases_on_failure(tmp_path):
    """A subprocess cannot create a child runtime while its ancestor is cleaning."""
    root = project(tmp_path / 'project')
    child = root / 'new-child/.ucagent/controller.lock'
    code = 'from ucagent.util.persistence import DirectoryLease; import sys; DirectoryLease(sys.argv[1]).close()'
    with directory_scope(root, exclusive=True, create=False):
        result = subprocess.run([sys.executable, '-c', code, str(child)], cwd=ROOT,
                                capture_output=True, text=True, timeout=20)
        assert result.returncode != 0 and 'in use' in result.stderr
        assert not child.parent.exists()
    DirectoryLease(child).close()
    assert clean_workspace(root)


@pytest.mark.parametrize('target', ['', '/', str(Path.home()), str(ROOT)])
def test_dangerous_roots_are_rejected(target):
    """Validation rejects dangerous locations without modifying them."""
    with pytest.raises(ValueError):
        clean_workspace(target)


def test_unmanaged_symlink_and_relocated_project_are_rejected(tmp_path):
    """Explicit selection cannot bypass identity and root boundary checks."""
    plain = tmp_path / 'plain'
    plain.mkdir()
    (plain / 'input.sv').write_text('input')
    with pytest.raises(ValueError, match='managed workspace'):
        clean_workspace(plain)
    original = project(tmp_path / 'original')
    link = tmp_path / 'link'
    link.symlink_to(original, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        clean_workspace(link)
    moved = tmp_path / 'moved'
    original.rename(moved)
    with pytest.raises(ValueError, match='relocated'):
        clean_workspace(moved)
    assert (plain / 'input.sv').is_file() and moved.exists()


def test_nested_projects_are_not_implicitly_deleted(tmp_path):
    """Even an inactive nested project requires its own explicit cleanup."""
    parent = project(tmp_path / 'parent')
    nested = project(parent / 'other-project')
    with pytest.raises(ValueError, match='Nested workspace'):
        clean_workspace(parent)
    assert clean_workspace(nested)
    assert clean_workspace(parent)


def test_cli_requires_separate_single_cleanup_and_preserves_repository_caches(repository):
    """A Single is independent of the management root, whereas a Super belongs to it."""
    root = project(repository / 'workspace')
    single = project(root / 'Adder', 'single')
    super_task = task_directory(root, 'task-4', 'FIFO', 'toffee-ut:ut')
    write_workspace_identity(super_task, 'super', 'FIFO', task_id='task-4', workflow='toffee-ut:ut')
    cache = repository / '.pytest_cache'
    cache.mkdir()
    with pytest.raises(ValueError, match='Nested workspace'):
        clean_workspace(root)
    assert single.exists() and super_task.exists()
    with pytest.raises(ValueError, match="ucagent delete"):
        clean_workspace(single)
    assert single.is_dir()
    # A separate unregistered workspace can be cleaned without a Master store.
    (root / ".ucagent/master_db/management.sqlite3").unlink()
    assert clean_workspace(single) and clean_workspace(root)
    assert cache.exists() and not root.exists()


@pytest.mark.parametrize('kind', ['empty', 'prepared', 'master'])
def test_cleanup_accepts_empty_prepared_and_master_roots(tmp_path, kind):
    """Make init and standalone Master workspaces do not require a project mode."""
    root = tmp_path / kind
    root.mkdir()
    if kind != 'empty':
        runtime = root / '.ucagent'
        runtime.mkdir()
        (runtime / ('preparation.log' if kind == 'prepared' else 'master_db')).mkdir()
    assert clean_workspace(root)


@pytest.fixture
def repository(tmp_path):
    """Run real Make targets with only the standard-library cleanup dependencies."""
    root = tmp_path / 'repository'
    root.mkdir()
    shutil.copy(ROOT / 'Makefile', root / 'Makefile')
    shutil.copytree(ROOT / 'make', root / 'make')
    (root / 'ucagent/util').mkdir(parents=True)
    for name in ('__init__.py', 'api.py', 'version.py', 'util/__init__.py', 'util/workspace_cleanup.py',
                 'util/workspace_identity.py', 'util/persistence.py'):
        shutil.copy(ROOT / 'ucagent' / name, root / 'ucagent' / name)
    (root / 'tests').mkdir()
    return root


def test_cache_cleanup_preserves_project_sources_venv_and_arbitrary_outputs(repository):
    """Cache cleanup removes known artifacts without touching inputs and virtual environments."""
    removable = ['.pytest_cache/data', 'build/file', 'dist/file', 'site/file',
                 'UCAgent.egg-info/file', 'ucagent/pkg/__pycache__/code.pyc',
                 'tests/__pycache__/test.pyc', '__pycache__/code.pyc']
    preserved = ['examples/Adder/output/input.dat', 'examples/trace.vcd', 'output/keep.fst',
                 '.venv/lib/__pycache__/code.pyc', 'log/run.log',
                 'tests/.venv/pkg/__pycache__/keep.pyc', 'ucagent/custom-project/pkg/__pycache__/keep.pyc',
                 'ucagent/env/pyvenv.cfg', 'ucagent/env/lib/__pycache__/keep.pyc']
    for name in removable + preserved:
        path = repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('data')
    project(repository / 'workspace')
    project(repository / 'ucagent/custom-project')
    result = run_cleanup(repository, "clean_cache")
    assert result.returncode == 0, result.stdout + result.stderr
    assert all(not (repository / name).exists() for name in removable)
    assert all((repository / name).exists() for name in preserved)
    assert (repository / 'workspace/ut_project/results/test.fst').is_file()
    assert (repository / 'ucagent/custom-project/global/.ucagent/global.json').is_file()


@pytest.mark.parametrize('command', ['clean', 'clean_cache'])
def test_repository_artifacts_are_removed_once_and_only_in_scope(repository, command):
    """Collect example and application caches and builds without matching arbitrary DUT paths."""
    app = 'ucagent/applications/Demo'
    removable = [
        'examples/__pycache__/helpers.pyc', 'examples/tool/nested/__pycache__/tool.pyc',
        'examples/tool/.pytest_cache/data', 'tests/.mypy_cache/data', 'ucagent/.ruff_cache/data',
        'tests/loose.pyc', 'ucagent/loose.pyo', 'ucagent/applications/DocsOnly/.pytest_cache/data',
        '.coverage', '.coverage.worker.1', 'coverage.xml', 'htmlcov/index.html',
        f'{app}/build/pkg/file', f'{app}/dist/archive', f'{app}/src/demo.egg-info/PKG-INFO',
        f'{app}/demo.egg-info/PKG-INFO', f'{app}/.pytest_cache/data', f'{app}/.coverage',
        f'{app}/coverage.xml', f'{app}/htmlcov/index.html',
    ]
    preserved = [
        f'{app}/ucagent-plugin.toml', f'{app}/src/design/build/circuit.sv', f'{app}/output/data.fst',
        'ucagent/applications/DocsOnly/build/input.sv', 'examples/Adder/build/Adder.sv',
        'examples/Adder/dist/file', 'examples/Adder/coverage.xml', 'examples/Adder/output/keep.pyc',
        'examples/external/.git/HEAD', 'examples/external/__pycache__/keep.pyc',
        'tests/other-checkout/.git', 'tests/other-checkout/.pytest_cache/data',
        'tests/venv/.pytest_cache/data', 'examples/tool/env/pyvenv.cfg', 'examples/tool/env/pkg/data.pyc',
        'custom/__pycache__/keep.pyc', 'output/__pycache__/keep.pyc', 'log/keep.pyc', '.coveragerc',
    ]
    for name in removable + preserved:
        path = repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('data')
    version = repository / 'ucagent/_version.py'
    version.write_text('__version__ = "test"')
    link = repository / 'tests/linked.pyc'
    link.symlink_to(version)
    result = run_cleanup(repository, command)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f'Removed {len(removable)} development artifacts' in result.stdout
    assert not any((repository / name).exists() for name in removable)
    assert all((repository / name).read_text() == 'data' for name in preserved)
    assert link.is_symlink() and version.is_file()
    again = run_cleanup(repository, command)
    assert again.returncode == 0 and 'Removed 0 development artifacts' in again.stdout
    assert not (repository / 'ucagent/util/__pycache__').exists()


@pytest.mark.parametrize('marker', ['.ucagent', 'pyvenv.cfg'])
def test_cache_cleanup_prunes_unreadable_project_contents(repository, marker):
    """A skipped tree must never be traversed, even to discover caches within it."""
    root = repository / 'examples/isolated'
    private = root / 'private'
    private.mkdir(parents=True)
    if marker == '.ucagent':
        (root / marker).mkdir()
    else:
        (root / marker).touch()
    cache = root / '.pytest_cache'
    cache.mkdir()
    private.chmod(0)
    try:
        result = run_cleanup(repository, 'clean_cache')
        assert result.returncode == 0, result.stdout + result.stderr
        assert cache.is_dir()
    finally:
        private.chmod(0o755)


def test_cache_cleanup_preserves_project_named_like_build_output(repository, tmp_path):
    """A build directory name is not permission to delete a project or link target."""
    project(repository / 'build')
    (repository / 'dist/env').mkdir(parents=True)
    (repository / 'dist/env/pyvenv.cfg').touch()
    (repository / 'htmlcov/dependency/.git').mkdir(parents=True)
    external = tmp_path / 'external'
    external.mkdir()
    (external / 'keep').touch()
    (repository / 'site').symlink_to(external, target_is_directory=True)
    result = run_cleanup(repository, "clean_cache")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (repository / 'build/global/.ucagent/global.json').is_file()
    assert (repository / 'dist/env/pyvenv.cfg').is_file()
    assert (repository / 'htmlcov/dependency/.git').is_dir()
    assert (external / 'keep').is_file()


def run_cleanup(repository, target, *variables):
    """Exercise the Make entrypoints with the interpreter running the tests."""
    command = ['make', '--no-print-directory', target, f'PYTHON={sys.executable}', *variables]
    return subprocess.run(command, cwd=repository, capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize('command', ['clean', 'clean_task-1'])
def test_make_cleanup_expands_workspace_like_the_launcher(repository, command):
    """Resolve Make expressions once and quote the expanded path as a single argument."""
    name = "run 'one' ; touch sentinel"
    selection = f'WORKSPACE=$(CURDIR)/{name}'
    launch = run_cleanup(repository, 'test_Adder', '-n', selection)
    assert launch.returncode == 0 and str(repository / name) in launch.stdout
    selected = project(repository / name / 'Adder', 'single')
    sibling = project(repository / 'workspace/Adder', 'single')
    result = run_cleanup(repository, command, selection)
    assert result.returncode == 0 and 'Removed workspace' in result.stdout
    assert not selected.exists() and sibling.is_dir()
    assert not (repository / 'sentinel').exists()


@pytest.mark.parametrize('selection', [None, 'workspace B', "workspace 'quoted'"])
def test_make_clean_removes_whole_root_and_caches(repository, selection, monkeypatch):
    root = repository / (selection or 'workspace')
    project(root / 'Adder', 'single')
    (root / 'task-2@Adder@toffee-ut@ut').mkdir()
    (root / 'user-file').touch()
    sibling = repository / ('workspace' if selection else 'workspace B')
    sibling.mkdir()
    cache = repository / '.pytest_cache'
    cache.mkdir()
    build = repository / 'build'
    build.mkdir()
    source = repository / 'examples'
    source.mkdir()
    (source / 'keep').touch()
    (root / 'source-link').symlink_to(source, target_is_directory=True)
    variables = [f'WORKSPACE={selection}'] if selection else []
    with ExitStack() as stack:
        for path in ['.ucagent/master_db/writer.lock', 'global/.ucagent/controller.lock',
                     'Adder/.ucagent/controller.lock', 'task-2@Adder@toffee-ut@ut/.ucagent/controller.lock']:
            stack.callback(DirectoryLease(root / path).close)
        monkeypatch.setenv('FORCE', '1')
        blocked = run_cleanup(repository, 'clean', *variables)
        assert blocked.returncode != 0 and 'in use' in blocked.stdout and root.is_dir()
        result = run_cleanup(repository, 'clean', *variables, 'FORCE=1')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not root.exists()
    assert not cache.exists() and not build.exists()
    assert sibling.exists() and (source / 'keep').is_file()
    assert run_cleanup(repository, 'clean', *variables).returncode == 0


def test_make_clean_honors_file_only_lease(repository):
    """An independently locked runtime file protects the whole tree until release."""
    root = project(repository / "workspace")
    lock = root / ".ucagent/master_db/writer.lock"
    with lock.open("w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        result = run_cleanup(repository, "clean")
        assert result.returncode and "in use" in result.stdout
        assert (root / "Adder/Adder.sv").exists()
    assert run_cleanup(repository, "clean").returncode == 0
    assert not root.exists()


@pytest.mark.parametrize('entry', ['clean', 'clean_task-1'])
def test_cleanup_rejects_symlinked_runtime_lease(repository, entry):
    """A runtime lease must be a regular file in the selected tree."""
    child = repository / 'workspace/task-1@Addon@formal@formal'
    child.mkdir(parents=True)
    lock = child / 'workspace.lock'
    lock.symlink_to(repository / 'tests', target_is_directory=True)
    result = run_cleanup(repository, entry)
    assert result.returncode != 0 and str(lock) in result.stdout
    assert lock.is_symlink() and (repository / 'tests').is_dir()


def test_make_clean_refuses_unknown_selector(repository):
    """Do not interpret an unknown variable as permission to delete the default."""
    for name in ("workspace", "workspace_B"):
        (repository / name).mkdir()
    result = run_cleanup(repository, "clean", "WROKSPACE=workspace_B")
    assert result.returncode and "WROKSPACE" in result.stderr
    assert all((repository / name).exists() for name in ("workspace", "workspace_B"))


def test_make_cleanup_preview_and_failure_preserve_inputs(repository, monkeypatch, capsys):
    """Dry runs show the commands, and a failed root removal leaves caches alone."""
    selected = repository / "workspace"
    selected.mkdir()
    cache = repository / ".pytest_cache"
    cache.mkdir()
    for target in ("clean", "clean_task-2", "clean_cache"):
        preview = run_cleanup(repository, target, "-n")
        assert preview.returncode == 0 and "-m ucagent.util.workspace_cleanup" in preview.stdout
        assert "rm -rf" not in preview.stdout and "jq " not in preview.stdout
    assert selected.exists() and cache.exists()

    def refuse_removal(path):
        """Simulate a failed filesystem operation after the preflight."""
        assert path == selected
        raise PermissionError("removal denied")

    monkeypatch.chdir(repository)
    monkeypatch.setattr(shutil, 'rmtree', refuse_removal)
    assert cleanup_main(['clean', '--workspace=workspace']) == 1
    output = capsys.readouterr().out
    assert 'removal denied' in output and 'Removed workspace' not in output
    assert selected.exists() and cache.exists()


@pytest.mark.parametrize("selection", [
    "", "workspace/linked/sub", "workspace/linked/../keep", "workspace/file", "workspace/checkout", "~",
])
def test_make_clean_refuses_invalid_roots(repository, selection, monkeypatch):
    """Reject unsafe paths before deleting either the workspace or its caches."""
    root = repository / "workspace"
    root.mkdir()
    outside = repository / "outside"
    (outside / "sub").mkdir(parents=True)
    (root / "linked").symlink_to(outside)
    (root / "keep").mkdir()
    (root / "file").touch()
    (root / "checkout/.git").mkdir(parents=True)
    (repository / ".pytest_cache").mkdir()
    monkeypatch.setenv("HOME", str(outside))
    result = run_cleanup(repository, "clean", f"WORKSPACE={selection}")
    assert result.returncode != 0
    assert (outside / "sub").exists() and (root / "file").exists() and (root / "checkout/.git").exists()
    assert (root / "keep").exists() and (repository / ".pytest_cache").exists()


def test_make_clean_accepts_unmanaged_tree(repository):
    root = repository / 'workspace'
    (root / 'Adder').mkdir(parents=True)
    (root / 'Adder/input.sv').touch()
    result = run_cleanup(repository, 'clean')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not root.exists()


def test_make_clean_rejects_repository_root_without_cleaning_caches(repository):
    cache = repository / '.pytest_cache'
    cache.mkdir()
    result = run_cleanup(repository, 'clean', 'WORKSPACE=.')
    assert result.returncode != 0 and 'repository root' in result.stdout
    assert (repository / 'Makefile').is_file() and cache.exists()


@pytest.mark.parametrize('selector', ['task-2', 'task-2@Adder@formal@formal'])
def test_make_clean_formal_in_selected_workspace(repository, selector):
    """Select one Formal task without touching the same DUT or ID in other workspaces."""
    root = repository / "workspace 'custom'"
    history = root / '.ucagent/master_db/management.sqlite3'
    history.parent.mkdir(parents=True)
    history.touch()
    sibling = project(root / 'Adder', 'single')
    selected = task_directory(root, 'task-2', 'Adder', 'formal:formal')
    write_workspace_identity(selected, 'single', 'Adder', task_id='task-2', workflow='formal:formal')
    (selected / 'formal_test').mkdir()
    (selected / 'formal_test/.formal_records.yaml').touch()
    default = repository / 'workspace' / selected.name
    default.mkdir(parents=True)
    cache = repository / '.pytest_cache'
    cache.mkdir()
    (repository / f'clean_{selector}').touch()
    for variable in ('CWD', 'WORKSPCE', 'TASK_ROOT'):
        refused = run_cleanup(repository, f'clean_{selector}', f'{variable}={root}')
        assert refused.returncode != 0 and 'WORKSPACE' in refused.stderr and default.exists()
    result = run_cleanup(repository, f'clean_{selector}', f'WORKSPACE={root}')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not selected.exists()
    assert all(path.exists() for path in [history, sibling, default, cache])


def test_make_clean_checks_all_goals_before_removing_tasks(repository):
    """Only the requested tasks may be removed, even across multiple goals."""
    root = repository / 'workspace'
    tasks = [project(root / 'Adder', 'single') for _ in range(3)]
    result = run_cleanup(repository, 'clean_task-1', 'clean_task-2', 'WRONG_NAME=task-3')
    assert result.returncode and all(path.is_dir() for path in tasks)
    result = run_cleanup(repository, 'clean_task-1', 'clean_task-2')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not tasks[0].exists() and not tasks[1].exists() and tasks[2].is_dir()


@pytest.mark.parametrize('name', ['Adder', 'formal_Adder', 'formal', 'test_Adder', 'global', 'log', '.ucagent'])
def test_make_clean_rejects_arbitrary_children(repository, name):
    """A DUT or management directory is never a task selector."""
    task = project(repository / 'workspace/Adder', 'single')
    literal = task.parent / name
    literal.mkdir(exist_ok=True)
    result = run_cleanup(repository, f'clean_{name}')
    assert result.returncode != 0
    assert task.exists() and literal.is_dir()


@pytest.mark.parametrize('name', ['task-0', 'task-01', 'task-2@junk', 'task-2@@formal@formal',
                                  'task-2@Adder@formal@formal@123', 'task-2@Adder@formal@formal@a@b'])
def test_make_clean_rejects_invalid_task_directories(repository, name):
    """Without an identity, only directories created with canonical task names may be removed."""
    target = repository / 'workspace' / name
    target.mkdir(parents=True)
    for selector in {name, name.partition('@')[0]}:
        assert run_cleanup(repository, f'clean_{selector}').returncode != 0
        assert target.is_dir()


def test_make_clean_rejects_global_identity_in_task_directory(repository):
    """A Multi management root cannot masquerade as a Single task."""
    target = project(repository / 'workspace/task-1@Adder@formal@formal')
    result = run_cleanup(repository, 'clean_task-1')
    assert result.returncode != 0 and 'Single or Super' in result.stdout
    assert target.is_dir()


@pytest.mark.parametrize('variables', [(), ('FORCE=1',)])
def test_make_clean_child_rejects_active_target_and_preserves_active_sibling(repository, variables):
    """Only a full-root cleanup can bypass the lock on a live task."""
    root = repository / 'workspace'
    selected = project(root / 'Adder', 'single')
    sibling = project(root / 'FIFO', 'single')
    with ExitStack() as stack:
        stack.callback(DirectoryLease(sibling / '.ucagent/controller.lock').close)
        lease = DirectoryLease(selected / '.ucagent/controller.lock')
        try:
            result = run_cleanup(repository, 'clean_task-1', *variables)
            assert result.returncode != 0 and 'in use' in result.stdout
            assert (selected / 'Adder/Adder.sv').is_file()
        finally:
            lease.close()
        result = run_cleanup(repository, 'clean_task-1')
        assert result.returncode == 0, result.stdout + result.stderr
        assert not selected.exists() and (sibling / 'Adder/Adder.sv').is_file()


@pytest.mark.parametrize('suffix', ['', '@AAA@toffee-ut@ut@CCC', '@AA'])
def test_make_clean_super_matches_only_the_complete_number(repository, suffix):
    """The task ID and any specified suffix must match in full."""
    root = repository / 'workspace'
    selected = root / 'task-2@AAA@toffee-ut@ut@CCC'
    sibling = root / 'task-20@AAA@toffee-ut@ut@CCC'
    for path in (selected, sibling):
        path.mkdir(parents=True)
        (path / 'result.txt').touch()
    unrelated_file = root / 'task-2@notes.txt'
    unrelated_file.touch()
    result = run_cleanup(repository, f'clean_task-2{suffix}')
    if suffix == '@AA':
        assert result.returncode != 0 and 'does not match' in result.stdout
        assert selected.exists() and sibling.exists()
        return
    assert result.returncode == 0, result.stdout + result.stderr
    assert not selected.exists()
    assert (sibling / 'result.txt').is_file() and unrelated_file.is_file()


def test_make_child_accepts_named_super_with_launch_settings(repository):
    """Valid Super launch metadata and an optional task name are safe to clean."""
    path = task_directory(repository / "workspace", "task-7", "Adder", "toffee-ut:ut", "demo")
    write_workspace_identity(path, "super", "Adder", task_id="task-7", workflow="toffee-ut:ut", task_name="demo",
                    launch={"config": "config.yaml", "applications": ["toffee-ut:ut"],
                            "output": "output"})
    result = run_cleanup(repository, "clean_task-7")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not path.exists()


@pytest.mark.parametrize("invalid", ["relocated", "malformed", "launch", "task_id", "created_at",
                                     "config_is_input", "has_source_selection", "resume_blocker"])
def test_make_child_checks_declared_task_identity(repository, invalid):
    """Invalid identity, path or launch metadata must block a task deletion."""
    target = project(repository / "workspace/Adder", "single")
    identity = target / ".ucagent/workspace.json"
    data = json.loads(identity.read_text())
    if invalid == "relocated":
        data["workspace"] = str(repository / "other")
    elif invalid == "launch":
        data["launch"] = {"applications": "invalid"}
    elif invalid == "task_id":
        data["task_id"] = "task-2"
    elif invalid == "created_at":
        del data["created_at"]
    elif invalid in {"config_is_input", "has_source_selection", "resume_blocker"}:
        data[invalid] = 1
    identity.write_text("{" if invalid == "malformed" else json.dumps(data))
    result = run_cleanup(repository, "clean_task-1")
    assert result.returncode != 0 and "identity" in result.stdout
    assert identity.is_file()


def test_make_child_holds_directory_and_file_locks_until_removal(repository, monkeypatch, capsys):
    """Verify lock ownership at the deletion boundary and release after a failed deletion."""
    target = repository / "workspace/task-1@Addon@formal@formal"
    target.mkdir(parents=True)
    lock = target / "controller.lock"
    with lock.open("w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        result = run_cleanup(repository, "clean_task-1")
        assert result.returncode != 0 and "in use" in result.stdout

    def probe_locks(path):
        """Other open descriptions must fail to acquire conflicting locks until removal."""
        assert path == target
        for entry, mode in ((target.parent, fcntl.LOCK_EX), (target, fcntl.LOCK_SH), (lock, fcntl.LOCK_EX)):
            fd = os.open(entry, os.O_RDONLY)
            try:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(fd, mode | fcntl.LOCK_NB)
            finally:
                os.close(fd)
        raise PermissionError('all locks held')

    with monkeypatch.context() as patch:
        patch.chdir(repository)
        patch.setattr(shutil, 'rmtree', probe_locks)
        assert cleanup_main(['task', '--workspace=workspace', '--name=task-1']) == 1
        output = capsys.readouterr().out
        assert "all locks held" in output and "Removed workspace" not in output and lock.exists()
    assert run_cleanup(repository, "clean_task-1").returncode == 0
    assert not target.exists()


def test_make_clean_super_refuses_duplicate_number(repository):
    """Duplicate numbers block cleanup even if a full task name is supplied."""
    root = repository / 'workspace'
    targets = [root / f'task-2@{dut}@toffee-ut@ut' for dut in ('AAA', 'BBB')]
    for target in targets:
        target.mkdir(parents=True)
    result = run_cleanup(repository, 'clean_task-2@AAA@toffee-ut@ut')
    assert result.returncode != 0 and 'Multiple workspace paths for task-2' in result.stdout
    assert all(target.is_dir() for target in targets)


def test_make_clean_super_honors_lease_and_rejects_symlink(repository):
    """A locked or redirected task cannot be removed through either selector."""
    root = repository / 'workspace'
    selected = root / 'task-2@AAA@toffee-ut@ut'
    with ExitStack() as stack:
        stack.callback(DirectoryLease(selected / '.ucagent/controller.lock').close)
        result = run_cleanup(repository, 'clean_task-2@AAA@toffee-ut@ut')
        assert result.returncode != 0 and 'in use' in result.stdout
    outside = repository / 'outside'
    selected.rename(outside)
    selected.symlink_to(outside, target_is_directory=True)
    result = run_cleanup(repository, 'clean_task-2')
    assert result.returncode != 0 and 'symlink' in result.stdout
    assert outside.is_dir() and selected.is_symlink()


@pytest.mark.parametrize('name', ['..', '.', '../external', 'nested/path', 'link', 'task-1@../external', 'task-1@A@b@c/../link'])
def test_make_clean_task_cannot_escape_selected_directory(repository, name):
    """Reject paths and non-task selectors before touching the selected root."""
    root = repository / 'workspace'
    root.mkdir()
    external = project(repository / 'external', 'single')
    (root / 'link').symlink_to(external, target_is_directory=True)
    result = run_cleanup(repository, f'clean_{name}')
    assert result.returncode != 0
    assert root.is_dir() and (external / 'Adder/Adder.sv').is_file()


def test_cache_cleanup_skips_active_project_and_symlinked_source_tree(repository, tmp_path):
    """Even reserved build names and symlinked source roots do not extend cache scope."""
    active = project(repository / 'build')
    external = tmp_path / 'external-package'
    (repository / 'ucagent').rename(external)
    (external / '__pycache__').mkdir()
    (external / '__pycache__/keep.pyc').touch()
    (repository / 'ucagent').symlink_to(external, target_is_directory=True)
    lease = DirectoryLease(active / '.ucagent/controller.lock')
    try:
        result = run_cleanup(repository, "clean_cache")
    finally:
        lease.close()
    assert result.returncode == 0, result.stdout + result.stderr
    assert (active / 'global/.ucagent/global.json').is_file()
    assert (external / '__pycache__/keep.pyc').is_file()


def test_make_cache_only_preserves_active_projects(repository):
    """The public cache-only target works without stopping any project."""
    active = project(repository / 'workspace')
    cache = repository / '.pytest_cache'
    cache.mkdir()
    lease = DirectoryLease(active / '.ucagent/controller.lock')
    try:
        result = run_cleanup(repository, "clean_cache")
    finally:
        lease.close()
    assert result.returncode == 0, result.stdout + result.stderr
    assert active.exists() and not cache.exists()


def test_cli_cleanup_uses_same_validation_and_defaults(tmp_path, monkeypatch, capsys):
    """The installed CLI path reports deletion/refusal without starting an Agent."""
    from ucagent.launcher.entry import run
    monkeypatch.chdir(tmp_path)
    root = project(tmp_path / 'workspace')
    lease = DirectoryLease(root / '.ucagent/controller.lock')
    try:
        assert run(['clean-workspace', 'workspace']) == 1
        assert 'in use' in capsys.readouterr().out
    finally:
        lease.close()
    assert run(['clean-workspace', 'workspace']) is True
    assert not root.exists()
    assert run(['clean-workspace', 'workspace']) is True
    assert 'already absent' in capsys.readouterr().out


def test_cleanup_failures_release_gates_and_report_errors(tmp_path, monkeypatch):
    """A filesystem error is visible and leaves the gate available for repair/retry."""
    root = project(tmp_path / 'workspace')
    def fail_delete(path):
        """Simulate a filesystem permission failure before deleting any data."""
        raise PermissionError(f'Cannot remove {path}')
    with monkeypatch.context() as patch:
        patch.setattr('ucagent.util.workspace_cleanup.shutil.rmtree', fail_delete)
        with pytest.raises(PermissionError, match='Cannot remove'):
            clean_workspace(root)
    assert root.exists() and clean_workspace(root)


@pytest.mark.parametrize('kind', ['runtime-link', 'identity-link', 'invalid-identity', 'repository', 'file'])
def test_invalid_workspace_boundaries_leave_inputs_intact(tmp_path, kind):
    """Malformed runtime metadata and repository/source roots are never removed."""
    root = tmp_path / 'workspace'
    if kind == 'file':
        root.write_text('source')
    else:
        root.mkdir()
        (root / 'source.sv').write_text('source')
        runtime = root / '.ucagent'
        if kind == 'runtime-link':
            external = tmp_path / 'runtime'
            external.mkdir()
            runtime.symlink_to(external, target_is_directory=True)
        else:
            runtime.mkdir()
            if kind == 'repository':
                (root / '.git').mkdir()
            elif kind == 'identity-link':
                external = tmp_path / 'identity.json'
                external.write_text('{}')
                (runtime / 'workspace.json').symlink_to(external)
            else:
                (runtime / 'workspace.json').write_text('{broken')
    with pytest.raises(ValueError):
        clean_workspace(root)
    assert root.exists()
    if root.is_dir():
        assert (root / 'source.sv').read_text() == 'source'


def test_workspace_preparation_gate_prevents_deletion_and_new_input_writes(tmp_path):
    """All launched roles hold their workspace gate before creating DUT inputs."""
    from ucagent.launcher.workspace import prepare_workspace
    root = project(tmp_path / 'project')
    with ExitStack() as cleanup:
        prepare_workspace(str(root), 'Adder', cleanup=cleanup)
        with pytest.raises(RuntimeError, match='in use'):
            clean_workspace(root)
    with directory_scope(root, exclusive=True, create=False), ExitStack() as cleanup:
        with pytest.raises(RuntimeError, match='in use'):
            prepare_workspace(str(root), 'NewDUT', create_dut=True, cleanup=cleanup)
        assert not (root / 'NewDUT').exists()
    assert clean_workspace(root)


def test_clean_refuses_source_checkout_without_git_directory(repository):
    """Source archives without .git receive the same repository-root protection."""
    (repository / '.ucagent').mkdir()
    with pytest.raises(ValueError, match='repository root'):
        clean_workspace(repository)
    assert (repository / 'Makefile').exists()


@pytest.mark.parametrize("entry, variables", [
    ("clean", ()), ("clean", ("FORCE=1",)), ("clean_task-1", ()), ("cli", ()),
])
def test_protected_directory_refuses_cleanup_before_removing_inputs(repository, entry, variables):
    """A failed cleanup preflight must leave project identity and inputs usable."""
    task = project(repository / "workspace" / "Adder", "single")
    guide = task / "guide_doc"
    guide.mkdir()
    (guide / "guide.md").write_text("protected")
    guide.chmod(0o555)
    try:
        if os.access(guide, os.W_OK):
            pytest.skip("Privileged users can remove files from a read-only directory")
        if entry == "cli":
            with pytest.raises(PermissionError, match="guide_doc"):
                clean_workspace(task)
        else:
            result = run_cleanup(repository, entry, *variables)
            assert result.returncode and "guide_doc" in result.stdout
        assert (task / ".ucagent/workspace.json").is_file()
        assert (task / "Adder/Adder.sv").is_file()
        assert (guide / "guide.md").is_file()
    finally:
        guide.chmod(0o755)


def copy_makefile(repository, relative):
    """Run a project's own Makefile under the disposable checkout."""
    project_dir = repository / relative
    project_dir.mkdir(parents=True)
    shutil.copy(ROOT / relative / 'Makefile', project_dir)
    return project_dir


@pytest.mark.parametrize('name', ['CustomChecker', 'CustomTools', 'MiniWorkflow', 'Gencov', 'MultiRun'])
def test_example_clean_is_local_and_respects_locks(repository, name):
    """Example cleanup must not follow links, override leases or touch other projects."""
    example = copy_makefile(repository, f'examples/{name}')
    output = example / 'output'
    other = repository / 'output'
    other.mkdir()
    (other / 'keep').touch()
    (repository / '.pytest_cache').mkdir()
    task = project(repository / 'workspace/Adder', 'single')
    output.symlink_to(other, target_is_directory=True)
    result = run_cleanup(example, 'clean')
    assert result.returncode != 0 and 'symlink' in result.stdout
    output.unlink()
    with directory_scope(output / 'nested/.ucagent'):
        result = run_cleanup(example, 'clean')
        assert result.returncode != 0 and 'in use' in result.stdout
    result = run_cleanup(example, 'clean')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not output.exists()
    assert (other / 'keep').is_file() and task.is_dir() and (repository / '.pytest_cache').is_dir()
    wrong_dir = run_cleanup(repository, 'clean', '-f', str(example / 'Makefile'))
    assert wrong_dir.returncode != 0 and (other / 'keep').is_file()


@pytest.mark.parametrize('name,target', [
    ('CustomChecker', 'mcp_joke'), ('CustomTools', 'mcp_tool'), ('MiniWorkflow', 'run'),
])
def test_example_launch_preserves_existing_output(repository, name, target):
    """Even parallel launches must leave existing user output intact."""
    example = copy_makefile(repository, f'examples/{name}')
    output = example / 'output'
    (output / '.ucagent').mkdir(parents=True)
    (output / '.hidden').touch()
    (output / 'old').touch()
    (example / 'Calculator').mkdir()
    (example / 'Calculator/source').touch()
    result = run_cleanup(example, target, '-j4', 'CMD=true')
    assert result.returncode == 0, result.stdout + result.stderr
    assert (output / '.hidden').is_file() and (output / 'old').is_file() and (output / '.ucagent').is_dir()
    if target == 'run':
        assert (example / 'Calculator/source').is_file()
        assert not (output / 'Calculator').exists()
        assert 'run "./Calculator" --root ./output' in result.stdout


def test_gencov_preparation_owns_only_local_output(repository):
    """Prepare real GenCov support files and never clear an externally supplied directory."""
    example = copy_makefile(repository, 'examples/Gencov')
    source = ROOT / 'examples/Gencov/GenCov'
    shutil.copytree(source / 'skeletons', example / 'GenCov/skeletons')
    shutil.copy(source / 'check_tp_consistency.py', example / 'GenCov')
    shutil.copy(source / 'prepare.py', example / 'GenCov')
    for name in ('rtl/IFU.sv', 'doc/spec.md', 'chisel/IFU.scala'):
        path = example / 'IFU' / name
        path.parent.mkdir(parents=True)
        path.write_text('example')
    (example / 'IFU/hvp').mkdir(parents=True)
    (example / 'IFU/hvp/plan.hvp').write_text('CK-EXAMPLE')
    external = repository / 'output'
    external.mkdir()
    (external / 'keep').touch()
    output = example / 'output'
    (output / '.ucagent').mkdir(parents=True)
    for target in ('clean', 'gencov_IFU'):
        result = run_cleanup(example, target, f'UNDECLARED={external}')
        assert result.returncode != 0 and 'UNDECLARED' in result.stderr
        assert (output / '.ucagent').is_dir()
    missing = run_cleanup(example, 'gencov_Missing')
    assert missing.returncode != 0 and (output / '.ucagent').is_dir()
    result = run_cleanup(example, 'prepare_IFU')
    assert result.returncode == 0, result.stdout + result.stderr
    script = output / 'IFU/gencov/check_tp_consistency.py'
    assert script.read_bytes() == (source / 'check_tp_consistency.py').read_bytes()
    (output / 'IFU/keep').touch()
    result = run_cleanup(example, 'prepare_IFU')
    assert result.returncode == 0 and (output / 'IFU/keep').exists()
    result = run_cleanup(example, 'gencov_IFU', 'CMD=true')
    assert result.returncode == 0, result.stdout + result.stderr
    assert (external / 'keep').is_file() and (output / '.ucagent').exists()
    assert (output / 'IFU/spec/IFU_verification_plan.hvp').read_text() == 'CK-EXAMPLE'
    assert (output / 'IFU/gencov/skeletons/fcov.sv').is_file()
    assert (output / 'IFU/gencov/check_tp_consistency.py').is_file()
    for target in ('gencov_IFU', 'gencov_mcp_IFU'):
        result = run_cleanup(example, target, '-n')
        assert result.returncode == 0
        assert 'run "output/IFU" --root output --dut IFU --config' in result.stdout


@pytest.mark.parametrize('target,root', [('api_mul', 'api'), ('mcp_mul', 'mcp')])
def test_multirun_start_does_not_clean(repository, target, root):
    """The tmux recipes start jobs without running any cleanup prerequisites."""
    example = copy_makefile(repository, 'examples/MultiRun')
    result = run_cleanup(example, target, '-n')
    assert result.returncode == 0, result.stdout + result.stderr
    if target == "mcp_mul":
        assert f'-m examples.MultiRun.mcp "examples/MultiRun/output/{root}" --timeout "120"' in result.stdout
    else:
        assert result.stdout.count(f'WORKSPACE="examples/MultiRun/output/{root}"') == 2
        assert 'kill-session' not in result.stdout
    assert 'clean' not in result.stdout and 'rm -rf' not in result.stdout


def test_plugin_clean_requires_plugin_root_and_stopped_tasks(repository):
    """A missing descriptor or a live plugin task blocks output, log and cache cleanup."""
    relative = 'ucagent/applications/DesignWithPPA'
    plugin = copy_makefile(repository, relative)
    for name in ('output', 'log', 'build'):
        (plugin / name).mkdir()
    result = run_cleanup(plugin, 'clean')
    assert result.returncode != 0 and 'plugin root' in result.stdout
    shutil.copy(ROOT / relative / 'ucagent-plugin.toml', plugin)
    with directory_scope(plugin / 'output/workspace_A/.ucagent'):
        result = run_cleanup(plugin, 'clean')
        assert result.returncode != 0 and 'in use' in result.stdout
    assert all((plugin / name).is_dir() for name in ('output', 'log', 'build'))


def test_builder_cleanup_preserves_incremental_history(repository):
    """Only disposable Builder state is removed, including hidden temporary files."""
    builder = copy_makefile(repository, 'examples/workflow_builder')
    workspace = repository / "builder's workspace"
    keep = ['input', 'wfgen', 'eval', 'res', 'tmp/inc_runs']
    remove = ['.ucagent', 'workflow', 'tmp/.hidden', 'tmp/log']
    for name in keep + remove:
        (workspace / name).mkdir(parents=True)
        (workspace / name / 'data').touch()
    args = ('clean', 'LOCAL_CONFIG=/dev/null', f'WS={workspace}')
    with directory_scope(workspace / '.ucagent'):
        assert run_cleanup(builder, *args).returncode != 0
        assert all((workspace / name / 'data').is_file() for name in keep + remove)
    result = run_cleanup(builder, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert all((workspace / name / 'data').is_file() for name in keep)
    assert all(not (workspace / name).exists() for name in remove)
    link = repository / 'linked'
    link.symlink_to(workspace, target_is_directory=True)
    (workspace / 'workflow').mkdir()
    assert run_cleanup(builder, 'clean', 'LOCAL_CONFIG=/dev/null', f'WS={link}').returncode != 0
    assert (workspace / 'workflow').is_dir()


@pytest.mark.parametrize("state", [".ucagent/workspace.json", ".ucagent/master_db", "workflow/.ucagent/master_db"])
def test_builder_cleanup_protects_managed_state(repository, state):
    """Builder must not remove numbered task history or a Master database."""
    builder = copy_makefile(repository, 'examples/workflow_builder')
    workspace = repository / "managed project"
    marker = workspace / state
    marker.parent.mkdir(parents=True)
    if marker.suffix:
        marker.touch()
    else:
        marker.mkdir()
    result = run_cleanup(builder, 'clean', 'LOCAL_CONFIG=/dev/null', f'WS={workspace}')
    assert result.returncode != 0 and 'managed state' in result.stderr
    assert marker.exists()


def test_builder_cleanup_rejects_redirected_tmp(repository):
    """Validate the temporary area before removing any Builder state."""
    builder = copy_makefile(repository, 'examples/workflow_builder')
    workspace = repository / 'builder'
    (workspace / 'workflow').mkdir(parents=True)
    outside = repository / 'other'
    outside.mkdir()
    (outside / 'data').touch()
    (workspace / 'tmp').symlink_to(outside, target_is_directory=True)
    result = run_cleanup(builder, 'clean', 'LOCAL_CONFIG=/dev/null', f'WS={workspace}')
    assert result.returncode != 0 and 'Unsafe Builder workspace' in result.stderr
    assert (workspace / 'workflow').is_dir() and (outside / 'data').is_file()
