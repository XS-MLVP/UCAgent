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
from ucagent.util.workspace_cleanup import clean_workspace

ROOT = Path(__file__).resolve().parents[1]


def project(root, mode='multi'):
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


@pytest.mark.parametrize('mode', ['single', 'multi'])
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
    """Run real Make targets in a disposable source tree without a Python cleanup module."""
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


def test_cache_cleanup_preserves_project_named_like_build_output(repository, tmp_path):
    """A build directory name is not permission to delete a project or link target."""
    project(repository / 'build')
    (repository / 'dist/env').mkdir(parents=True)
    (repository / 'dist/env/pyvenv.cfg').touch()
    external = tmp_path / 'external'
    external.mkdir()
    (external / 'keep').touch()
    (repository / 'site').symlink_to(external, target_is_directory=True)
    result = run_cleanup(repository, "clean_cache")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (repository / 'build/global/.ucagent/global.json').is_file()
    assert (repository / 'dist/env/pyvenv.cfg').is_file()
    assert (external / 'keep').is_file()


def run_cleanup(repository, target, *variables):
    """Exercise Make in isolation with a deliberately unavailable Python command."""
    command = ['make', '--no-print-directory', target, 'PYTHON=/no-such-python', *variables]
    return subprocess.run(command, cwd=repository, capture_output=True, text=True, timeout=30)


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


def test_make_clean_refuses_legacy_root(repository):
    """Do not interpret a removed root selector as permission to delete the default."""
    for name in ("workspace", "workspace_B"):
        (repository / name).mkdir()
    result = run_cleanup(repository, "clean", "MULTI_WORKSPACE=workspace_B")
    assert result.returncode and "MULTI_WORKSPACE" in result.stdout
    assert all((repository / name).exists() for name in ("workspace", "workspace_B"))


def test_make_cleanup_preview_and_failure_preserve_inputs(repository, monkeypatch):
    """Dry runs show the commands, and a failed root removal leaves caches alone."""
    selected = repository / "workspace"
    selected.mkdir()
    cache = repository / ".pytest_cache"
    cache.mkdir()
    for target in ("clean", "clean_task-2", "clean_cache"):
        preview = run_cleanup(repository, target, "-n")
        assert preview.returncode == 0 and "rm -rf" in preview.stdout
        assert "python" not in preview.stdout.lower()
    assert selected.exists() and cache.exists()
    (repository / "rm").symlink_to(shutil.which("false"))
    monkeypatch.setenv("PATH", f"{repository}:{os.environ['PATH']}")
    result = run_cleanup(repository, "clean")
    assert result.returncode != 0 and "Removed workspace" not in result.stdout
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


@pytest.mark.parametrize('name', ['Adder', 'formal_Adder', 'formal', 'test_Adder'])
def test_make_clean_child_selects_literal_name_under_workspace(repository, name):
    root = repository / "workspace 'custom'"
    managed = root / '.ucagent/master_db'
    managed.mkdir(parents=True)
    history = managed / 'management.sqlite3'
    history.touch()
    selected = root / name
    (selected / '.ucagent').mkdir(parents=True)  # Prepared, without a project identity.
    (selected / 'input.sv').touch()
    sibling = project(root / 'FIFO', 'single')
    default = project(repository / 'workspace' / name, 'single')
    external = project(repository / 'elsewhere' / name, 'single')
    cache = repository / '.pytest_cache'
    cache.mkdir()
    (repository / f'clean_{name}').touch()
    for legacy in ('CWD', 'FORMAL_CWD', 'MULTI_WORKSPACE'):
        refused = run_cleanup(repository, f'clean_{name}', f'{legacy}={external}')
        assert refused.returncode != 0 and 'WORKSPACE' in refused.stdout and default.exists()
    result = run_cleanup(repository, f'clean_{name}', f'WORKSPACE={root}')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not selected.exists()
    assert all(path.exists() for path in [history, sibling, default, external, cache])


def test_make_clean_child_uses_each_target_even_with_a_name_override(repository):
    """Only the requested children may be removed, even across multiple goals."""
    root = repository / 'workspace'
    for name in ('Adder', 'FIFO', 'keep'):
        (root / name).mkdir(parents=True)
    result = run_cleanup(repository, 'clean_Adder', 'clean_FIFO', 'CLEAN_NAME=keep')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (root / 'Adder').exists() and not (root / 'FIFO').exists()
    assert (root / 'keep').is_dir()


def test_make_clean_child_rejects_active_target_and_preserves_active_sibling(repository):
    root = repository / 'workspace'
    selected = project(root / 'Adder', 'single')
    sibling = project(root / 'FIFO', 'single')
    with ExitStack() as stack:
        stack.callback(DirectoryLease(sibling / '.ucagent/controller.lock').close)
        lease = DirectoryLease(selected / '.ucagent/controller.lock')
        try:
            result = run_cleanup(repository, 'clean_task-1')
            assert result.returncode != 0 and 'in use' in result.stdout
            assert (selected / 'Adder/Adder.sv').is_file()
        finally:
            lease.close()
        result = run_cleanup(repository, 'clean_task-1')
        assert result.returncode == 0, result.stdout + result.stderr
        assert not selected.exists() and (sibling / 'Adder/Adder.sv').is_file()


@pytest.mark.parametrize('suffix', ['', '@AAA@toffee-ut@ut@CCC', '@AA'])
def test_make_clean_super_matches_only_the_complete_number(repository, suffix):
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
                            "override": {"multi.global.policy.workspace_roots": [str(repository)]}})
    result = run_cleanup(repository, "clean_task-7")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not path.exists()


@pytest.mark.parametrize("invalid", ["relocated", "malformed", "launch", "task_id"])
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
    identity.write_text("{" if invalid == "malformed" else json.dumps(data))
    result = run_cleanup(repository, "clean_task-1")
    assert result.returncode != 0 and "identity" in result.stdout
    assert identity.is_file()


def test_make_child_holds_directory_and_file_locks_until_removal(repository, monkeypatch):
    """Verify lock ownership at the deletion boundary and release after a failed rm."""
    target = repository / "workspace/child"
    target.mkdir(parents=True)
    lock = target / "item.import.lock"
    with lock.open("w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        result = run_cleanup(repository, "clean_child")
        assert result.returncode != 0 and "in use" in result.stdout
    probe = repository / "rm"
    probe.write_text("""#!/bin/bash
set -eu
flock -nx workspace true && exit 2
flock -ns workspace/child true && exit 3
flock -nx workspace/child/item.import.lock true && exit 4
echo 'all locks held'
exit 5
""")
    probe.chmod(0o755)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", f"{repository}:{os.environ['PATH']}")
        result = run_cleanup(repository, "clean_child")
        assert result.returncode != 0 and "all locks held" in result.stdout
        assert "Removed workspace" not in result.stdout and lock.exists()
    assert run_cleanup(repository, "clean_child").returncode == 0
    assert not target.exists()


def test_make_clean_super_refuses_duplicate_number(repository):
    root = repository / 'workspace'
    targets = [root / f'task-2@{dut}@toffee-ut@ut' for dut in ('AAA', 'BBB')]
    for target in targets:
        target.mkdir(parents=True)
    result = run_cleanup(repository, 'clean_task-2@AAA')
    assert result.returncode != 0 and 'Multiple workspace paths for task-2' in result.stdout
    assert all(target.is_dir() for target in targets)


def test_make_clean_super_honors_lease_and_rejects_symlink(repository):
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


@pytest.mark.parametrize('name', ['..', '.', '../external', 'nested/path', 'link'])
def test_make_clean_child_cannot_escape_selected_directory(repository, name):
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
    external.mkdir()
    (external / '__init__.py').touch()
    (external / '__pycache__').mkdir()
    (external / '__pycache__/keep.pyc').touch()
    shutil.rmtree(repository / 'ucagent')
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
        assert run(['clean-workspace']) == 1
        assert 'in use' in capsys.readouterr().out
    finally:
        lease.close()
    assert run(['clean-workspace']) is True
    assert not root.exists()
    assert run(['clean-workspace']) is True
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


@pytest.mark.parametrize("entry", ["clean", "clean_task-1", "cli"])
def test_protected_directory_refuses_cleanup_before_removing_inputs(repository, entry):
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
            result = run_cleanup(repository, entry)
            assert result.returncode and "guide_doc" in result.stdout
        assert (task / ".ucagent/workspace.json").is_file()
        assert (task / "Adder/Adder.sv").is_file()
        assert (guide / "guide.md").is_file()
    finally:
        guide.chmod(0o755)
