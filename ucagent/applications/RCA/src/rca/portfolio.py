"""Operator-only grouping of separately authenticated RCA workspaces."""
from pathlib import Path

from pydantic import Field
from toffee_ut.workspace.paths import direct_path, local_path
from .claim_review import Contract, Id, Text
from .claim_review.rtl_trace import drivers
from .evidence_workflows import bind_plan, checked, checked_audit
from .validation import fingerprint
from .validation.attempts import validate


class Source(Contract):
    """A selected workspace and its independently verified validation plans."""
    workspace: Text
    project: Id = 'ut_project'
    dut: Id
    review_id: Id
    plans: list[Text] = []


class Portfolio(Contract):
    """The complete operator-selected set of review sources."""
    sources: list[Source] = Field(min_length=1)


def physical_key(dut, anchor, graph):
    """Match elaborated assignments across moves. Ignore line shifts and local labels."""
    signal = anchor.get('instance_signal', anchor['signal'])
    matches = [item for name, edges in graph.items() for item in edges
               if item['kind'] == 'assignment' and signal in (name, name.split('.')[-1])
               and item['path'] == anchor['path'] and item['line'] == anchor['line']]
    if len(matches) != 1:
        raise ValueError('Re-audit ambiguous or missing drivers with an explicit hierarchical signal')
    edge = matches[0]
    return fingerprint([dut, anchor['failure_mode'], {k: v for k, v in edge.items() if k not in ('path', 'line')}])


def collect(path, *, execute=False):
    """Enumerate every source task before executing any requested validations."""
    path = Path(path).resolve()
    manifest = Portfolio.model_validate_json(path.read_bytes())
    tasks, jobs, publications = {}, {}, []
    for source in manifest.sources:
        workspace = (path.parent / source.workspace).resolve()
        project, dut = source.project, source.dut
        folder = direct_path(local_path(workspace, f'{project}/results/bug-review/{source.review_id}'))
        audit = checked_audit(workspace, project, dut, folder)
        if audit['status'] != 'reviewed' or not audit.get('attribution'):
            raise ValueError('Require a complete review with physical attribution')
        publications.append((workspace, project, dut, folder, fingerprint(audit)))
        graph = audit.get('drivers') or drivers(dut, {p: (workspace / p).read_text() for p in audit['plan']['rtl']})
        for root, group in audit['attribution'].items():
            anchor = group['anchor']
            key = physical_key(dut, anchor, graph)
            for original, selectors in group['tasks'].items():
                identity = fingerprint([str(workspace), project, dut, original, key])
                if identity in tasks:
                    raise ValueError('Duplicate physical task in the same source')
                tasks[identity] = dict(workspace=str(workspace), review=source.review_id, root=root,
                    physical_key=key, revision=anchor['revision'], original=original, cases=selectors,
                    status='pending', confirmation_eligible=False)
                tasks[identity]['violations'] = {
                    c['claim_id']: c['decision'] for c in audit['review']['claims']
                    if c['root_id'] == root and set(c['case_refs']).intersection(selectors)}
        for plan in source.plans:
            args = (workspace, project, dut, plan, 'validate-fix')
            target, native, token = bind_plan(*args)
            request = native.request
            if request.review_id != source.review_id:
                raise ValueError('Validation must explicitly reference this review')
            key = physical_key(dut, audit['attribution'][request.root_id]['anchor'], graph)
            identity = fingerprint([str(workspace), project, dut, native.scope['original'], key])
            if identity in jobs or identity not in tasks or set(tasks[identity]['cases']) != set(request.triggers):
                raise ValueError('Missing, duplicate or incomplete source validation')
            jobs[identity] = (args, target, native, token)
    if execute:
        for args, target, native, _ in jobs.values():
            validate(native, target, rebind=lambda: bind_plan(*args)[1])
    for identity, (args, target, native, token) in jobs.items():
        if token != bind_plan(*args)[2]:
            raise ValueError('Plan changed during aggregation')
        result = checked(*args[:3], target, native)
        tasks[identity].update(status=result['status'], confirmation_eligible=result['confirmation_eligible'],
                               evidence=fingerprint(result), patch=result['patch_sha256'])
    for workspace, project, dut, folder, expected in publications:
        if fingerprint(checked_audit(workspace, project, dut, folder)) != expected:
            raise ValueError('Source changed during aggregation')
    if not tasks or manifest != Portfolio.model_validate_json(path.read_bytes()):
        raise ValueError('Empty portfolio or changed source selection')
    groups = {}
    for identity, task in tasks.items():
        groups.setdefault(task['physical_key'], []).append(identity)
    pending = [key for key, task in tasks.items() if not task['confirmation_eligible']]
    outstanding = [key for key, task in tasks.items()
                   if set(task['violations'].values()) != {'confirmed'}]
    return dict(groups=groups, tasks=tasks, unresolved=pending, all_repairs_qualified=not pending,
                unresolved_contracts=outstanding, all_selected_confirmed=not pending and not outstanding)
