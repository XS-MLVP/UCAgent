"""Ordered attempts with per-phase checkpoints, signed evidence and read-only verification."""
import fcntl
from pathlib import Path
from uuid import uuid4

from toffee_ut.workspace.paths import direct_path
from ..review_reporting import publish, read, seal, verify
from . import fingerprint, validation_status

PHASES = ('targeted_clean', 'targeted_patched', 'full_clean', 'full_patched')
VALIDATION_SCHEMA = 6


def require_intent(native, schema):
    """Legacy records may predate intent binding; never create a new probe from a repair."""
    if schema >= 6:
        contract = getattr(native, 'plan', {}).get('validation_contract') or {}
        if contract.get('probe_only', False) is not native.scope.get('probe_only', False):
            raise ValueError('Probe intent must match the signed pre-edit contract (default probe_only=false)')
        if contract.get('replay_binding') != native.scope.get('replay_binding'):
            raise ValueError('Independent replay differs from the signed pre-edit contract')


def history(workspace, folder, scope):
    """Reject gaps, mixed scopes and broken parent links, including unfinished attempts."""
    entries = []
    parent = None
    # The start journal lives outside attempt directories, so a missing attempt
    # never exposes an older successful report as current.
    paths = [(path.parent.name, path) for path in direct_path(folder).glob('*/start.json')]
    paths.extend((path.stem, path) for path in direct_path(folder / 'starts').glob('*.json'))
    for number, path in sorted(paths):
        start = read(workspace, path)
        if (start['attempt'] != f'{len(entries) + 1:06d}' or start['attempt'] != number
                or start['task'] != fingerprint(scope) or start['parent'] != parent):
            raise ValueError('Validation history or frozen task has changed')
        entries.append(start)
        parent = fingerprint(start)
    return entries


def reconstruct(native, folder, start, *, execute=False, timeout=1200, cancelled=lambda: False, progress=lambda _: None):
    """Reopen all signed runs and recompute both comparisons on every Check."""
    workspace = native.workspace
    if start['binding'] != fingerprint(native.binding):
        raise ValueError('Candidate changed. Start a new validation attempt.')
    schema = start.get('schema', 1)
    require_intent(native, schema)
    runs = {}
    for phase in PHASES:
        marker = direct_path(folder / (phase + '.json'))
        if execute and not marker.exists():
            if cancelled():
                raise ValueError('Validation paused. Resume the same signed attempt.')
            name = phase + '-' + uuid4().hex
            output = direct_path(folder / name)
            output.mkdir()
            try:
                run = native.execute(output, phase, timeout, cancelled, progress)
                checked = native.inspect(output, phase, run)
            except Exception as error:
                seal(workspace, output / 'interruption.json',
                     dict(attempt=fingerprint(start), phase=phase, folder=name,
                          error=type(error).__name__, reason=str(error)))
                raise
            seal(workspace, marker, dict(attempt=fingerprint(start), phase=phase, folder=name, run=run,
                                         run_signature=checked['signature']))
        saved = read(workspace, marker)
        if (saved['attempt'] != fingerprint(start) or saved['phase'] != phase
                or Path(saved['folder']).name != saved['folder'] or not saved['folder'].startswith(phase + '-')):
            raise ValueError('Invalid phase binding')
        result = native.inspect(direct_path(folder / saved['folder']), phase, saved['run'])
        if saved['run_signature'] != result['signature']:
            raise ValueError('The signed run has been replaced')
        if schema < 6:
            # Recreate the rows exactly as the original signed publication encoded them.
            for row in result['rows'].values():
                row.pop('role', None)
                row.pop('helper', None)
                if schema < 5:
                    row.pop('first_failure', None)
        runs[phase] = result
    targeted = native.compare(runs, 'targeted')
    full = native.compare(runs, 'full')
    if schema < 5:
        for stage in (targeted, full):
            stage.pop('first_failure_changes', None)
            stage.pop('control_regressions', None)
    status = validation_status(targeted, full, probe_only=native.scope.get('probe_only', False))
    if targeted['confirmation_eligible']:
        targeted['status'] = 'targeted_pass'
    return dict(schema=schema, kind='validation', dut=native.scope['dut'], start=start, **native.binding,
                runs=runs, targeted=targeted, full=full, status=status,
                confirmation_eligible=status == 'regression_confirmed')


def lifecycle(native, folder, record):
    """Preserve the raw outcome and advise the next authorized action across batches."""
    start = record['start']
    if record['confirmation_eligible']:
        return 'regression_confirmed'
    if start.get('patch_number', int(start['attempt'])) % native.request.batch_size == 0:
        return 'batch_checkpoint_reached'
    patches = {record["patch_sha256"]}
    for index in range(int(start['attempt']) - 1, 0, -1):
        path = folder / f'{index:06d}' / 'report/evidence.json'
        if not path.is_file():
            break
        prior = read(native.workspace, path)
        if any(record[key] != prior[key] for key in ('status', 'targeted', 'full')):
            break
        patches.add(prior['patch_sha256'])
        if len(patches) >= 3:
            return 'repair_stalled'
    return record['status']


def check(native, folder):
    if hasattr(native, 'refresh'):
        native.refresh()
    entries = history(native.workspace, folder, native.scope)
    if not entries:
        raise ValueError('No validation attempt')
    current = entries[-1]
    attempt = folder / current['attempt']
    record = reconstruct(native, attempt, current)
    if current.get('schema', 1) >= 2:
        record['lifecycle'] = lifecycle(native, folder, record)
    return verify(native.workspace, attempt / 'report', record)


def validate(native, folder, *, fresh=False, rebind, **options):
    """Resume matching work, preserving failed logs. Explicit retries receive a new sequence."""
    workspace = native.workspace
    direct_path(folder).mkdir(parents=True, exist_ok=True)
    with direct_path(folder / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        entries = history(workspace, folder, native.scope)
        current = entries[-1] if entries else None
        binding = fingerprint(native.binding)
        if fresh or not current or current['binding'] != binding:
            require_intent(native, VALIDATION_SCHEMA)
            sequence = len(entries) + 1
            patches = {entry['patch_sha256'] for entry in entries}
            patches.add(native.request.patch_sha256)
            current = dict(schema=VALIDATION_SCHEMA, patch_number=len(patches), task=fingerprint(native.scope), attempt=f'{sequence:06d}', binding=binding,
                           parent=fingerprint(current) if current else None, patch_sha256=native.request.patch_sha256,
                           batch=(len(patches) - 1) // native.request.batch_size + 1)
            attempt = direct_path(folder / current['attempt'])
            attempt.mkdir(exist_ok=True)
            journal = direct_path(folder / 'starts')
            journal.mkdir(exist_ok=True)
            seal(workspace, journal / (current['attempt'] + '.json'), current)
        attempt = direct_path(folder / current['attempt'])
        if (attempt / 'report').exists():
            return check(native, folder)
        record = reconstruct(native, attempt, current, execute=True, **options)
        if rebind().binding != native.binding:
            raise ValueError('Inputs changed during execution. Keep the checkpoint for inspection.')
        if current.get('schema', 1) >= 2:
            record['lifecycle'] = lifecycle(native, folder, record)
        publish(workspace, attempt / 'report', record)
        return check(native, folder)
