"""Project cleanup preserves other projects and excludes active writers."""
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from ucagent.util.persistence import DirectoryLease, directory_scope
from ucagent.util.project import declare_project
from ucagent.util.workspace_cleanup import clean_project, clean_repository_cache

ROOT = Path(__file__).resolve().parents[1]


def project(root, mode='multi'):
    """Build a project with representative state, logs and user inputs."""
    declare_project(root, mode, 'Adder' if mode == 'single' else None)
    for name in ('.ucagent/master_db/management.sqlite3', 'output/task-000001/workspace/result',
                 'ut_project/results/test.fst', 'log/global/run.log', 'Adder/Adder.sv'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('keep until this project is explicitly cleaned')
    return root


@pytest.mark.parametrize('mode', ['single', 'multi'])
def test_clean_one_project_completely_and_keep_sources(tmp_path, mode):
    """State, outputs and logs disappear together; other roots and links stay safe."""
    a = project(tmp_path / 'workspace A', mode)
    b = project(tmp_path / 'workspace B')
    source = tmp_path / 'examples/Adder/output'
    source.mkdir(parents=True)
    (source / 'input.dat').write_text('source')
    (a / 'source-link').symlink_to(source, target_is_directory=True)
    assert clean_project(a)
    assert not a.exists()
    assert (b / '.ucagent/project.json').is_file()
    assert (b / 'output/task-000001/workspace/result').is_file()
    assert (source / 'input.dat').read_text() == 'source'
    assert clean_project(a) is False
    assert not a.exists()


@pytest.mark.parametrize('lease_path', [
    '.ucagent/controller.lock', '.ucagent/master_db/writer.lock',
    'output/default/controller.lock',
    'output/task-000001/workspace/.ucagent/controller.lock',
])
def test_cleanup_refuses_active_controller_master_or_child(tmp_path, lease_path):
    """A live child still protects the project after its parent controller exits."""
    root = project(tmp_path / 'project')
    with ExitStack() as stack:
        lease = DirectoryLease(root / lease_path)
        stack.callback(lease.close)
        with pytest.raises(RuntimeError, match='in use'):
            clean_project(root)
        assert (root / 'output/task-000001/workspace/result').is_file()
    assert clean_project(root)


def test_cleanup_honors_file_lock_and_accepts_stale_lock_file(tmp_path):
    """Actual OS ownership matters; the presence of a lock file alone is harmless."""
    root = project(tmp_path / 'project')
    lock = root / '.ucagent/master_db/writer.lock'
    with lock.open('w') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match='in use'):
            clean_project(root)
    assert clean_project(root)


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
    assert clean_project(root)


@pytest.mark.parametrize('target', ['', '/', str(Path.home()), str(ROOT)])
def test_dangerous_roots_are_rejected(target):
    """Validation rejects dangerous locations without modifying them."""
    with pytest.raises(ValueError):
        clean_project(target)


def test_unmanaged_symlink_and_relocated_project_are_rejected(tmp_path):
    """Explicit selection cannot bypass identity and root boundary checks."""
    plain = tmp_path / 'plain'
    plain.mkdir()
    (plain / 'input.sv').write_text('input')
    with pytest.raises(ValueError, match='managed workspace'):
        clean_project(plain)
    original = project(tmp_path / 'original')
    link = tmp_path / 'link'
    link.symlink_to(original, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        clean_project(link)
    moved = tmp_path / 'moved'
    original.rename(moved)
    with pytest.raises(ValueError, match='relocated'):
        clean_project(moved)
    assert (plain / 'input.sv').is_file() and moved.exists()


def test_nested_projects_are_not_implicitly_deleted(tmp_path):
    """Even an inactive nested project requires its own explicit cleanup."""
    parent = project(tmp_path / 'parent')
    nested = project(parent / 'other-project')
    with pytest.raises(ValueError, match='Nested project'):
        clean_project(parent)
    assert clean_project(nested)
    assert clean_project(parent)


@pytest.mark.parametrize('kind', ['empty', 'prepared', 'master'])
def test_cleanup_accepts_empty_prepared_and_master_roots(tmp_path, kind):
    """Make init and standalone Master workspaces do not require a project mode."""
    root = tmp_path / kind
    root.mkdir()
    if kind != 'empty':
        runtime = root / '.ucagent'
        runtime.mkdir()
        (runtime / ('preparation.log' if kind == 'prepared' else 'master_db')).mkdir()
    assert clean_project(root)


@pytest.fixture
def repository(tmp_path):
    """Run real Make targets in a disposable source tree, importing the real code."""
    root = tmp_path / 'repository'
    root.mkdir()
    shutil.copy(ROOT / 'Makefile', root / 'Makefile')
    shutil.copytree(ROOT / 'make', root / 'make')
    (root / 'ucagent').mkdir()
    (root / 'ucagent/__init__.py').touch()
    (root / 'tests').mkdir()
    return root


def test_cache_cleanup_preserves_project_sources_venv_and_arbitrary_outputs(repository):
    """Cache cleanup is bounded to build targets and source/test Python caches."""
    removable = ['.pytest_cache/data', 'build/file', 'dist/file', 'site/file',
                 'UCAgent.egg-info/file', 'ucagent/pkg/__pycache__/code.pyc',
                 'tests/__pycache__/test.pyc', '__pycache__/code.pyc']
    preserved = ['examples/Adder/output/input.dat', 'examples/trace.vcd', 'output/keep.fst',
                 '.venv/lib/__pycache__/code.pyc', 'log/run.log']
    for name in removable + preserved:
        path = repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('data')
    project(repository / 'workspace')
    project(repository / 'ucagent/custom-project')
    clean_repository_cache(repository)
    assert all(not (repository / name).exists() for name in removable)
    assert all((repository / name).exists() for name in preserved)
    assert (repository / 'workspace/ut_project/results/test.fst').is_file()
    assert (repository / 'ucagent/custom-project/.ucagent/project.json').is_file()


def test_cache_cleanup_preserves_project_named_like_build_output(repository, tmp_path):
    """A build directory name is not permission to delete a project or link target."""
    project(repository / 'build')
    external = tmp_path / 'external'
    external.mkdir()
    (external / 'keep').touch()
    (repository / 'site').symlink_to(external, target_is_directory=True)
    clean_repository_cache(repository)
    assert (repository / 'build/.ucagent/project.json').is_file()
    assert (external / 'keep').is_file()


@pytest.mark.parametrize('selection', [None, 'workspace B', "workspace 'quoted'"])
def test_make_clean_selects_default_or_custom_project(repository, selection):
    """Exercise real cleanup in a temporary repository, including paths with spaces."""
    project(repository / 'workspace')
    project(repository / (selection or 'workspace B'))
    (repository / '.pytest_cache').mkdir()
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE='1', PYTHONSAFEPATH='1')
    command = ['make', '--no-print-directory', 'clean', f'PYTHON={sys.executable} -S']
    if selection:
        command.append(f'MULTI_WORKSPACE={selection}')
    result = subprocess.run(command, cwd=repository, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (repository / (selection or 'workspace')).exists()
    assert (repository / ('workspace' if selection else 'workspace B')).exists()
    assert not (repository / '.pytest_cache').exists()


def test_make_clean_failure_preserves_caches_and_dut_target_is_bounded(repository):
    """A refused project deletion stops Make before any cache cleanup."""
    root = project(repository / 'workspace')
    cache = repository / '.pytest_cache'
    cache.mkdir()
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE='1', PYTHONSAFEPATH='1')
    lease = DirectoryLease(root / '.ucagent/controller.lock')
    try:
        result = subprocess.run(['make', 'clean', f'PYTHON={sys.executable}'], cwd=repository,
                                env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode and cache.exists() and root.exists()
    finally:
        lease.close()
    dut = project(repository / 'workspace/Adder', 'single')
    result = subprocess.run(['make', 'clean_Adder', f'PYTHON={sys.executable}'], cwd=repository,
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not dut.exists() and root.exists() and cache.exists()


@pytest.mark.parametrize('custom', [None, 'custom/Adder'])
def test_make_clean_preserves_nested_projects_and_honors_dut_override(repository, custom):
    """Global cleanup refuses nested projects; DUT cleanup removes only the selected project."""
    root = project(repository / 'workspace')
    dut = project(root / 'Adder', 'single')
    selected = project(repository / custom, 'single') if custom else dut
    sibling = project(root / 'formal_Adder', 'single')
    cache = repository / '.pytest_cache'
    cache.mkdir()
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONSAFEPATH='1', PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run(['make', 'clean', f'PYTHON={sys.executable}'], cwd=repository,
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode != 0 and 'Nested project' in result.stdout
    assert root.exists() and dut.exists() and sibling.exists() and cache.exists()
    command = ['make', 'clean_Adder', f'PYTHON={sys.executable}']
    if custom:
        command.append(f'CWD={custom}')
    result = subprocess.run(command, cwd=repository, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not selected.exists() and root.exists() and sibling.exists() and cache.exists()
    if custom:
        assert dut.exists()


@pytest.mark.parametrize('target', ['reset_Adder', 'clean_test_Adder'])
def test_partial_cleanup_is_rejected_without_mutation(repository, target):
    """Old partial cleanup cannot silently leave completed state with missing evidence."""
    dut = project(repository / 'workspace/Adder', 'single')
    result = subprocess.run(['make', target], cwd=repository, capture_output=True, text=True, timeout=20)
    assert result.returncode != 0 and 'unsupported' in result.stdout
    assert (dut / 'ut_project/results/test.fst').is_file()


def test_cache_cleanup_skips_active_project_and_symlinked_source_tree(repository, tmp_path):
    """Even reserved build names and symlinked source roots do not extend cache scope."""
    active = project(repository / 'build')
    external = tmp_path / 'external-package'
    external.mkdir()
    (external / '__init__.py').touch()
    (external / '__pycache__').mkdir()
    (external / '__pycache__/keep.pyc').touch()
    shutil.rmtree(repository / 'ucagent')
    (repository / 'ucagent').symlink_to(external, target_is_directory=True)
    lease = DirectoryLease(active / '.ucagent/controller.lock')
    try:
        clean_repository_cache(repository)
    finally:
        lease.close()
    assert (active / '.ucagent/project.json').is_file()
    assert (external / '__pycache__/keep.pyc').is_file()


def test_make_cache_only_preserves_active_projects(repository):
    """The public cache-only target works without stopping any project."""
    active = project(repository / 'workspace')
    cache = repository / '.pytest_cache'
    cache.mkdir()
    lease = DirectoryLease(active / '.ucagent/controller.lock')
    try:
        result = subprocess.run(['make', 'clean_cache', f'PYTHON={sys.executable}'], cwd=repository,
                                env=dict(os.environ, PYTHONPATH=str(ROOT), PYTHONSAFEPATH='1', PYTHONDONTWRITEBYTECODE='1'),
                                capture_output=True, text=True, timeout=20)
    finally:
        lease.close()
    assert result.returncode == 0, result.stdout + result.stderr
    assert active.exists() and not cache.exists()


def test_formal_cleanup_requires_one_explicit_workspace(repository):
    """Formal cleanup selects a single stopped project rather than deleting all outputs."""
    selected = project(repository / "workspace/formal 'Adder'", 'single')
    sibling = project(repository / 'workspace/formal_Other', 'single')
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONSAFEPATH='1', PYTHONDONTWRITEBYTECODE='1')
    command = ['make', 'clean_formal', f'PYTHON={sys.executable}']
    result = subprocess.run(command, cwd=repository, env=env, capture_output=True, text=True, timeout=20)
    assert result.returncode != 0 and selected.exists() and sibling.exists()
    result = subprocess.run(command + [f'FORMAL_CWD={selected}'], cwd=repository, env=env,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not selected.exists() and sibling.exists()


def test_cli_cleanup_uses_same_validation_and_defaults(tmp_path, monkeypatch, capsys):
    """The installed CLI path reports deletion/refusal without starting an Agent."""
    from ucagent.launcher.entry import run
    monkeypatch.chdir(tmp_path)
    root = project(tmp_path / 'workspace')
    lease = DirectoryLease(root / '.ucagent/controller.lock')
    try:
        assert run(['clean-project']) == 1
        assert 'in use' in capsys.readouterr().out
    finally:
        lease.close()
    assert run(['clean-project']) is True
    assert not root.exists()
    assert run(['clean-project']) is True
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
            clean_project(root)
    assert root.exists() and clean_project(root)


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
                (runtime / 'project.json').symlink_to(external)
            else:
                (runtime / 'project.json').write_text('{broken')
    with pytest.raises(ValueError):
        clean_project(root)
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
            clean_project(root)
    with directory_scope(root, exclusive=True, create=False), ExitStack() as cleanup:
        with pytest.raises(RuntimeError, match='in use'):
            prepare_workspace(str(root), 'NewDUT', create_dut=True, cleanup=cleanup)
        assert not (root / 'NewDUT').exists()
    assert clean_project(root)


def test_clean_refuses_source_checkout_without_git_directory(repository):
    """Source archives without .git receive the same repository-root protection."""
    (repository / '.ucagent').mkdir()
    with pytest.raises(ValueError, match='repository root'):
        clean_project(repository)
    assert (repository / 'Makefile').exists()
