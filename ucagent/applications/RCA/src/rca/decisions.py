"""Build a read-only view of an audit and explicitly selected repair receipts."""
from copy import deepcopy
from pathlib import Path

from toffee_ut.workspace.paths import direct_path, local_path
from .claim_review import AUDIT_SCHEMA, adjudicate
from .claim_review.intent import pending
from .evidence_workflows import bind_plan, checked, checked_audit
from .review_reporting import publish
from .validation import fingerprint


def run_audit(workspace, project, dut, plan_path, draft, *, commit=False):
    """Use the same signed checks as the workflow. Never derive inputs from a prior verdict."""
    workspace = Path(workspace).resolve()
    folder, facts, token = bind_plan(workspace, project, dut, plan_path, 'audit')
    if facts['schema'] != AUDIT_SCHEMA:
        raise ValueError('Use a new review_id to submit new evidence')
    record = adjudicate(workspace, facts, draft)
    if commit:
        if token != bind_plan(workspace, project, dut, plan_path, 'audit')[2]:
            raise ValueError('Inputs changed before publication')
        if not folder.exists():
            publish(workspace, folder, record)
        record = checked(workspace, project, dut, folder, facts)
    return dict(status=record['status'] if commit else 'draft', evidence=fingerprint(record),
                decisions=record['decisions'], assessment=record['assessment'], **pending(record))


def correlate_progress(workspace, project, dut, audit, origin, review_id):
    """Join exact CASE identities, not DUT labels, roots, or previous verdicts."""
    from .claim_review.progress_proof import ProgressProof, recheck_progress
    origin = Path(origin).resolve()
    folder = direct_path(local_path(origin, f'{project}/results/bug-review/{review_id}'))
    other = checked_audit(origin, project, dut, folder)
    records = {}
    for selector, spec in other['plan'].get('progress_proofs', {}).items():
        old = other['cases'][selector]
        for key, case in audit['cases'].items():
            if old['nodeid'] != case['nodeid']:
                continue
            if key in records:
                raise ValueError('Ambiguous prior progress proof')
            proof = recheck_progress(workspace, project, dut, case, origin, old,
                                     ProgressProof.model_validate(spec))
            records[key] = dict(source_review=review_id, source_audit=fingerprint(other),
                                source_case=selector, source_run=old['original_signature'],
                                replay=case['replay_signature'], mechanism='proved_nonprogress',
                                proof=proof)
    if not records:
        raise ValueError('No exact native CASE matching a verified progress proof')
    if fingerprint(checked_audit(origin, project, dut, folder)) != fingerprint(other):
        raise ValueError('Source proof changed during aggregation')
    return records


def join(workspace, project, dut, review_id, plans, *, progress_sources=(), evidence_sources=()):
    """Validation affects the repair column only. Require the exact review and run."""
    workspace = Path(workspace).resolve()
    folder = direct_path(local_path(workspace, f'{project}/results/bug-review/{review_id}'))
    audit = checked_audit(workspace, project, dut, folder)
    if audit['schema'] < 5:
        raise ValueError('Legacy reviews do not record separate decisions')
    rows = deepcopy(audit['decisions'])
    seen = set()
    for name in plans:
        target, native, _ = bind_plan(workspace, project, dut, name, 'validate-fix')
        if native.request.review_id != review_id or native.scope.get('audit_sha256') != fingerprint(audit):
            raise ValueError('Unlinked or stale validation cannot be attributed to this review')
        evidence = checked(workspace, project, dut, target, native)
        scope = evidence['scope']
        identity = (scope['task_id'], evidence['start']['attempt'])
        if identity in seen:
            raise ValueError('Duplicate validation')
        seen.add(identity)
        for c in audit['review']['claims']:
            if c['root_id'] != native.request.root_id:
                continue
            linked = sorted(set(c['case_refs']) & set(native.request.triggers))
            if not linked:
                continue
            repair = rows[c['claim_id']]['repair']
            repair.setdefault('attempts', []).append(dict(
                cases=linked, task=identity[0], attempt=identity[1], evidence=fingerprint(evidence),
                status=evidence['status'], probe_only=scope.get('probe_only', False),
                eligible=evidence['confirmation_eligible'], patch=evidence['patch_sha256']))
            # Do not collapse different patches or partial source scopes into one pass.
            if len(repair['attempts']) == 1 and set(linked) == set(c['case_refs']):
                repair['status'] = evidence['status']
                repair['eligible'] = evidence['confirmation_eligible']
            else:
                repair['status'] = 'see_attempts'
                repair.pop('eligible', None)
    proofs = {}
    for origin, source_review in progress_sources:
        extra = correlate_progress(workspace, project, dut, audit, origin, source_review)
        if proofs.keys() & extra.keys():
            raise ValueError('More than one proof source selected for the same CASE')
        proofs.update(extra)
    if proofs:
        for claim in audit['review']['claims']:
            linked = {k: proofs[k] for k in claim['case_refs'] if k in proofs}
            if linked:
                rows[claim['claim_id']]['independent_progress'] = linked
    if fingerprint(checked_audit(workspace, project, dut, folder)) != fingerprint(audit):
        raise ValueError('Review changed during aggregation')
    output = dict(audit=fingerprint(audit), decisions=rows, **pending(audit))
    if evidence_sources:
        from .investigation import investigate
        separate = investigate(workspace,project,dut,review_id,sources=evidence_sources)
        if separate['audit']!=output['audit']:
            raise ValueError('Review changed during evidence resolution')
        output['independent_findings']=separate['independent_findings']
        output['source_reviews']=separate['sources']
        for c in audit['review']['claims']:
            matched = {k:separate['design_intent'][k] for k in c['case_refs'] if k in separate['design_intent']}
            if not matched:
                continue
            row=rows[c['claim_id']]
            positive = set(matched)==set(c['case_refs']) and all(
                item['status']=='corroborated_deviation' for item in matched.values())
            row.setdefault('domains',{})['design_intent']=dict(
                status='corroborated_deviation' if positive else 'withheld',cases=matched,
                contract_unchanged=True,scope='unit')
    return output
