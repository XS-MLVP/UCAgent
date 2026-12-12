"""Import selected asset sources and preserve immutable, reproducible generation baselines."""

from contextlib import ExitStack
import fcntl
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from .resources import clone_local
from .xiangshan_bundle import safe_path, sha256


def validation_implementations(*validators) -> dict:
    """Bind cached execution to the bytes of the plugin modules that interpret its results."""
    return {validator.__module__: sha256(Path(inspect.getfile(validator))) for validator in validators}


def permission_diagnostic(error: PermissionError, artifact: str, stage: str) -> dict:
    """Identify the same inaccessible input across randomly named validation checkouts."""
    target = Path(error.filename or artifact)
    parts = target.parts
    checkout = next((index for index, part in enumerate(parts) if part.startswith(('act4-native-', 'act4-checklist-'))), None)
    location = '/'.join(parts[checkout + 1:]) if checkout is not None else str(target)
    return {'error_code': 'act4_validation_permission', 'error': f'Validation cannot access {location or artifact}',
            'artifact': artifact, 'location': location or artifact, 'owner': 'environment',
            'failure_key': f'{stage}:permission:{location}', 'progress_requires_check': True,
            'next_action': f'Check permissions on the disposable validation checkout and its parent. Preserve the read-only import. Retry {stage} after correcting access.'}


def render_report_section(path: Path, name: str, content: str) -> str:
    """Fill an explicitly marked report section atomically, preserving surrounding human text."""
    text = path.read_text(encoding='utf-8')
    start, end = f'<!-- ACT4 {name} -->', f'<!-- /ACT4 {name} -->'
    if start not in text and end not in text:
        return text
    lines = text.splitlines(keepends=True)
    markers = [[index for index, line in enumerate(lines) if line.rstrip('\n') == marker] for marker in (start, end)]
    if any(len(indices) != 1 for indices in markers) or markers[0][0] >= markers[1][0]:
        raise ValueError(f'Use one ordered pair of {name} marker lines in {path.name}')
    first, last = markers[0][0], markers[1][0]
    if any('<!-- ACT4 ' in line or '<!-- /ACT4 ' in line for line in lines[first + 1:last]):
        raise ValueError(f'Keep {name} separate from other report sections')
    updated = ''.join(lines[:first + 1]) + '\n' + content.strip() + '\n\n' + ''.join(lines[last:])
    if updated != text:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            temporary.write_text(updated, encoding='utf-8')
            temporary.chmod(stat.S_IMODE(path.stat().st_mode))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return updated


def git_source_files(root: Path) -> list[str]:
    """List versioned and nonignored files without stripping significant filename whitespace."""
    names = sorted(set(filter(None, subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        check=True, capture_output=True, text=True, timeout=30).stdout.split("\0"))))
    result = []
    for name in names:
        path = root / name
        if path.is_dir() and (path / ".git").exists():
            result.extend(f"{name}/{child}" for child in git_source_files(path))
        else:
            result.append(name)
    return result


def reserve_build_workdir(checkout: Path, settings: dict, initial: dict) -> None:
    """Exclude only the privileged build's untracked products in its private Git checkout."""
    if settings['workflow'] != 'privileged-suite-generation':
        return
    suite = settings['suite']
    if not re.fullmatch(r'[A-Za-z0-9_]+', suite):
        raise ValueError(f'Invalid suite for the native build directory: {suite!r}')
    workdir = f'work_itgen_{suite}'
    inputs = {name for name in initial['files'] if name.startswith(workdir + '/')}
    if inputs:
        tracked = subprocess.run(['git', '-C', str(checkout), 'ls-tree', '-rz', '--name-only', initial['head'], '--', workdir],
                                 check=True, capture_output=True, text=True, timeout=30).stdout.split('\0')
        collisions = inputs.difference(tracked)
        if collisions:
            raise ValueError(f'Imported source overlaps reserved build directory {workdir}: {sorted(collisions)[:5]}; select a native source path')
    rule = f'/{workdir}/'.encode('ascii')
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        parent = None
        for part in (checkout, '.git', 'info'):
            if part == 'info':
                try:
                    os.mkdir(part, dir_fd=parent)
                except FileExistsError:
                    pass
            parent = os.open(part, directory_flags, dir_fd=parent)
            stack.callback(os.close, parent)
        descriptor = os.open('exclude', os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644, dir_fd=parent)
        stream = stack.enter_context(os.fdopen(descriptor, 'a+b'))
        identity = os.fstat(descriptor)
        if not stat.S_ISREG(identity.st_mode) or identity.st_nlink != 1:
            raise ValueError('The generation checkout requires a private regular .git/info/exclude file')
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        stream.seek(0)
        previous = stream.read()
        if rule not in previous.splitlines():
            stream.write((b'\n' if previous and not previous.endswith(b'\n') else b'') + rule + b'\n')


def reviewed_generation(workspace: Path, settings: dict, get_value) -> dict:
    """Check the accepted review and the live generation checkout before formal acceptance."""
    from .checkers.act4_review_checker import tree_state

    suite = settings['suite']
    review_dir = f"{settings['output']}/intermediate/{suite}/review"
    state = get_value(f'act4_review:{review_dir}:{suite}', {})
    accepted = safe_path(workspace, review_dir + '/final-accepted.json')
    content = accepted.read_bytes() if accepted.is_file() else b''
    if not content or hashlib.sha256(content).hexdigest() != state.get('final_snapshot'):
        raise ValueError('Complete review_repair before validating the contribution')
    final = json.loads(content)
    audit = safe_path(workspace, review_dir + '/review-accepted.json')
    if (not audit.is_file() or sha256(audit) != state.get('audit_snapshot')
            or final.get('audit_snapshot') != state['audit_snapshot']):
        raise ValueError('Complete review_repair against the current accepted audit before validating the contribution')
    working = safe_path(workspace, 'riscv-arch-test')
    if tree_state(working, git_source_files(working)) != state.get('generation_snapshot'):
        raise ValueError('Sources changed after post-generation review. Return to review_repair for fresh after evidence, then validate the reviewed sources.')
    return final


def replace_snapshot_file(source: Path | None, destination: Path) -> None:
    """Replace or delete a disposable checkout entry without writing through its old inode."""
    destination.unlink(missing_ok=True)
    if source is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def clone_source_snapshot(source: Path, target: Path, logs: Path, deadline: float, process_started=None, *, baseline_files=None) -> None:
    """Rebuild a pinned input and its overlay, restoring authenticated modes only in the clone."""
    clone_local(source, target, logs, deadline, process_started)
    entries = dict(imported_file_entries(baseline_files)) if baseline_files is not None else None
    for name in git_source_files(source):
        original, destination = source / name, target / name
        if original.is_dir():
            continue
        if original.is_symlink() and destination.is_symlink() and original.readlink() == destination.readlink():
            continue
        if original.is_symlink():
            raise ValueError(f"Modified source overlays require regular files: {name}")
        present = original.is_file()
        replace_snapshot_file(original if present else None, destination)
        if present and entries is not None:
            destination.chmod(entries[name]['mode'])


def source_inventory(root: Path) -> list[str]:
    """Discover candidate files without exposing their content or treating logs as test assets."""
    excluded = {".git", ".ucagent", ".venv", "__pycache__", "node_modules", "asset-validation", "completion-validation", "native-validation"}
    endings = {".yaml", ".yml", ".csv", ".adoc", ".md", ".py", ".S", ".sv", ".svh", ".h", ".c", ".sail", ".json", ".patch"}
    if (root / ".git").exists():
        names = git_source_files(root)
    else:
        names = []
        for current, children, files in os.walk(root, followlinks=False):
            children[:] = [name for name in children if name not in excluded and not (Path(current) / name).is_symlink()]
            names.extend((Path(current) / name).relative_to(root).as_posix() for name in files if not (Path(current) / name).is_symlink())
    return [name for name in names if not set(Path(name).parts) & excluded and Path(name).suffix in endings]


def accepted_design(workspace: Path, output: str, suite: str, get_value) -> dict:
    """Require the authenticated ISA-only design before exposing existing asset contents."""
    review_dir = f"{output}/intermediate/{suite}/review"
    state = get_value(f"act4_review:{review_dir}:{suite}", {})
    path = safe_path(workspace, review_dir + "/isa-plan-accepted.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()
    if state.get("isa_plan") != digest:
        raise ValueError("Complete the independent ISA design before selecting or importing existing assets")
    return document


def imported_file_entries(files, prefix=''):
    """Yield source entries by checkout-relative path, including nested Git submodules."""
    for name, entry in files.items():
        relative = prefix + name
        if 'state' in entry:
            yield from imported_file_entries(entry['state']['files'], relative + '/')
        else:
            yield relative, entry


def reconcile_protected_modes(root, observed, original):
    """Compare an imported tree using its recorded modes under UCAgent's read-only protection."""
    if stat.S_IMODE(root.stat().st_mode) != 0o555:
        return
    expected = dict(imported_file_entries(original))
    for name, entry in imported_file_entries(observed):
        prior = expected.get(name, {})
        if 'mode' not in prior or 'mode' not in entry or entry.get('sha256') != prior.get('sha256'):
            continue
        if entry['mode'] == (0o444 | (prior['mode'] & 0o111)):
            entry['mode'] = prior['mode']


def import_receipt(workspace: Path, settings: dict, get_value) -> dict:
    """Authenticate imported baselines and original input files before any later gate uses them."""
    from .checkers.act4_asset_checklist_checker import source_state

    directory = safe_path(workspace, f"{settings['output']}/intermediate/{settings['suite']}/asset-inputs")
    path = directory / "receipt.json"
    if get_value(f"act4_generation_run:{directory}", None) != sha256(path):
        raise ValueError("Import assets with Check(action=import); current source provenance is missing or changed")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["settings"] != settings:
        raise ValueError("Run configuration changed; use a new workspace")
    if sha256(directory / "selection.yaml") != data["selection_sha256"]:
        raise ValueError("Source selection changed after import; use a new workspace")
    for record in data["repositories"].values():
        baseline = safe_path(workspace, record["baseline"])
        observed = source_state(baseline)
        reconcile_protected_modes(baseline, observed['files'], record['baseline_state']['files'])
        if observed != record["baseline_state"]:
            raise ValueError("Imported input baseline changed; restore it or start a new run")
    for name, facts in data["local_inputs"].items():
        path = Path(name)
        if any(part.is_symlink() for part in [path, *path.parents]) or sha256(path) != facts["sha256"] or stat.S_IMODE(path.stat().st_mode) != facts["mode"]:
            raise ValueError(f"Original local asset changed after import: {name}")
    working = safe_path(workspace, 'riscv-arch-test')
    reserve_build_workdir(working, settings, data['repositories']['act4']['working_initial'])
    return data
