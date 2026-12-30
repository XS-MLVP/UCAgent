"""Read prior publications without migrating, replacing or re-signing evidence."""
from rca.run_records import validation_identity
from pathlib import Path

from toffee_ut.workspace.paths import direct_path, local_path
from rca.run_records import archived_run
from .evidence_workflows import bind_plan, checked, checked_audit
from .review_reporting import read, render, verify
from .validation import fingerprint
from .validation.attempts import PHASES, VALIDATION_SCHEMA, history
from .claim_review import AUDIT_SCHEMA


def inspect_history(workspace, evidence, plan=None):
    """Recover authenticated observations. Only a live binding permits current reuse."""
    workspace = Path(workspace).resolve()
    path = direct_path(local_path(workspace, evidence))
    folder = path.parent
    record = read(workspace, path)
    kind, schema = record['kind'], record['schema']
    if path.name != 'evidence.json' or type(schema) is not int or schema < 1:
        raise ValueError('Unknown publication layout')
    result = dict(kind=kind, schema=schema, evidence=fingerprint(record), recorded_status=record['status'],
                  grade='archive_only', confirmation_eligible=False)
    if kind == 'audit' and schema <= AUDIT_SCHEMA:
        checked_audit(workspace, record['project'], record['dut'], folder)
        return dict(result, grade='verified_review', review=record['review'], decisions=record.get('decisions'))
    if kind != 'validation' or schema > VALIDATION_SCHEMA or set(record['runs']) != set(PHASES):
        raise ValueError('Unsupported or incomplete validation')
    scope, start = record['scope'], record['start']
    project, dut = scope['project'], record['dut']
    task = direct_path(local_path(workspace, project)) / 'results/repair-validation' / scope['task_id']
    if folder != task / start['attempt'] / 'report' or start not in history(workspace, task, scope):
        raise ValueError('Report does not match the signed task journal')
    phases = {}
    for phase, run in record['runs'].items():
        location = direct_path(local_path(workspace, run['path']))
        work = location.parents[2]
        if (work.parent.parent != folder.parent or not work.parent.name.startswith(phase + '-')
                or location.parent != work / project / 'results'):
            raise ValueError('Historical run belongs to another phase')
        archived = archived_run(work, project, 'results/' + location.name, current=False, historical=True)
        receipt = archived['record']
        if validation_identity(archived) != run['signature']:
            raise ValueError('Historical run signature differs from the publication')
        phases[phase] = dict(signature=run['signature'], signed_xml='junit.xml' in receipt['files'],
                             counts=archived['cases']['counts'])
    result.update(phases=phases, contract='requires_revalidation')
    view = direct_path(folder / 'index.html')
    if not view.is_file() or view.read_text() != render(record, folder, workspace):
        return dict(result, view='missing_or_changed')
    verify(workspace, folder, record)
    result.update(view='verified', grade='verified_observations')
    if schema >= 4 and plan:
        target, native, _ = bind_plan(workspace, project, dut, plan, 'validate-fix')
        current = checked(workspace, project, dut, target, native)
        if target != task or current != record:
            raise ValueError('Selected evidence is not the current attempt for this plan')
        result.update(grade='current', contract='verified', confirmation_eligible=current['confirmation_eligible'])
    return result
