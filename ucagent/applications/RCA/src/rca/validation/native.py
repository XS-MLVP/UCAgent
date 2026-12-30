"""Bind one existing ToffeeUT fix to a complete, deterministic validation plan."""
from rca.run_records import has_junit, reference as run_reference
from inspect import signature as call_signature
import re
import shutil
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from rca.case_review import publication_id
from rca.case_review import _bound_plan, _review_root
from rca.case_review import select_history, verified_publications
from ..claim_review import Contract, Id, Text, case_facts, distinct
from toffee_ut.workspace.paths import cached_digest, direct_path, local_path, source_identity
from rca.case_review import _files, _inputs, _inspect, _run, first_failure, verify_execution
from rca.run_records import archived_run, runtime_info
from . import compare_runs, failure_outcome, fingerprint, subject_fields, trusted_helper

SHA = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$')]


class CandidatePlan(Contract):
    admission: Literal['case', 'independent'] = 'case'
    probe_only: bool = False
    task_id: Id
    root_id: Id
    triggers: list[Text] = Field(min_length=1)
    controls: list[Text] = Field(min_length=1)
    allowed_rtl: list[Text] = Field(min_length=1)
    candidate_case: Text
    review_id: Id | None = None
    batch_size: int = Field(default=5, ge=1, le=100)


class ValidationPlan(CandidatePlan):
    patch_sha256: SHA
    candidate_run_signature: SHA | None = None


def trial_inputs(workspace, project, dut, request):
    """Rebuild the trigger identity before preparation, build and every validation."""
    for group in (request.triggers, request.controls, request.allowed_rtl):
        distinct(group, 'plan entry')
    if request.candidate_case not in request.triggers:
        raise ValueError('Select a candidate from the planned trigger CASEs')
    independent = request.admission == 'independent'
    facts = case_facts(workspace, project, dut, request.triggers, independent=independent)
    match = 'reproduced_failure' if independent else 'same_native_failure'
    if (set(facts) != set(request.triggers) or len({item['original_signature'] for item in facts.values()}) != 1
            or not all(item[match] for item in facts.values())):
        raise ValueError('Every trigger needs an accepted original native replay from the same signed run')
    triggers = [facts[key]['nodeid'] for key in request.triggers]
    distinct(triggers + request.controls, 'trigger/control')
    selected = select_history(workspace, project, dut, [request.candidate_case])
    node, (original, issue) = next(iter(selected.items()))
    replay, fixed = verified_publications(workspace, project, original, issue, node)
    ref = facts[request.candidate_case]
    if (not replay or publication_id(replay) != ref['publication'] or node != ref['nodeid']
            or run_reference(original) != ref['original_signature']):
        raise ValueError('Candidate identity changed during trial admission')
    if independent:
        root = _review_root(workspace, original, node, 'rca-' + request.task_id)
        fixed = None  # CASE fix receipts belong to a separate, immutable delivery.
    else:
        root = _review_root(workspace, original, node, 'fix')
    return facts, triggers, node, original, issue, replay, fixed, root


def trial_contract(request, facts, triggers):
    """Bind a new trial to its actual replay evidence and pre-edit scope."""
    selection = request.model_dump(exclude={'patch_sha256', 'candidate_run_signature'})
    return dict(triggers=triggers, controls=request.controls, allowed_rtl=request.allowed_rtl,
                root_id=request.root_id, probe_only=request.probe_only,
                replay_binding=fingerprint(dict(selection=selection, cases=facts)))


def interface(folder, rtl, top):
    """Compare the top declaration and non-ANSI ports in the signed RTL closure."""
    declarations = []
    dependencies = []
    for name in sorted(rtl):
        text = direct_path(local_path(folder, name)).read_text()
        code = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', text, flags=re.S)
        dependencies.extend(re.findall(r'(?m)^\s*\x60(?:define|undef|include|ifn?def)\b[^\n]*|\b(?:localparam|typedef)\b[^;]*;', code))
        for match in re.finditer(r'\bmodule\s+(?:automatic\s+)?' + re.escape(top) + r'\b(.*?)\bendmodule\b', code, re.S):
            header, end, body = match[0].partition(';')
            if not end:
                raise ValueError('Incomplete DUT declaration')
            ports = re.findall(r'\b(?:input|output|inout)\b[^;]*;', body)
            declarations.append((name, ' '.join(' '.join([header, *ports]).split())))
    if len(declarations) != 1:
        raise ValueError('Expected one top module declaration in the signed RTL inputs')
    return fingerprint([declarations, dependencies])


def outcomes(summary, nodes, required):
    """Reject harness failures and seed or simulator substitution before comparison."""
    rows = {}
    helpers = summary.get('native_helpers', {})
    selftest_helpers = summary.get('selftest_helpers', {})
    if (not (helpers.keys() | selftest_helpers.keys()) <= summary['statuses'].keys()
            or helpers.keys() & selftest_helpers.keys()):
        raise ValueError('Unexpected helper outside the signed selection')
    for node, status in summary['statuses'].items():
        phases = summary['phases'][node]
        if phases.get('setup') != 'passed' or phases.get('teardown') != 'passed':
            raise ValueError(f'Invalid fixture execution for {node}')
        if node in required and nodes[node]['selftest']:
            raise ValueError(f'Self-test selected for a DUT observation {node}')
        functional = not nodes[node]['selftest'] and status in {'PASS', 'FAIL'}
        bound = summary['native_bound'][node]
        helper = helpers.get(node)
        if node in selftest_helpers and (
                not nodes[node]['selftest'] or bound or not trusted_helper(selftest_helpers[node])):
            raise ValueError(f'Invalid self-test registration for {node}')
        if node in helpers and (not trusted_helper(helper) or bound or nodes[node]['selftest']):
            raise ValueError(f'Unexpected companion DUT for {node}')
        if helper and node in required:
            raise ValueError(f'Mixed helper cannot serve as a trigger or native control: {node}')
        if (functional or node in required or helper) and (
                not (bound or helper) or type(summary['native_seeds'][node]) is not int
                or summary['native_seeds'][node] != summary['seed']):
            raise ValueError(f'Unbound functional DUT or seed for {node}')
        detail = first_failure(summary['failures'][node])
        result = {'PASS': 'passed', 'FAIL': 'failure', 'SKIP': 'skipped', 'XFAIL': 'xfail'}.get(status, 'invalid')
        if status in {'PASS', 'FAIL'} and phases.get('call') != ('passed' if status == 'PASS' else 'failed'):
            raise ValueError(f'Inconsistent call outcome for {node}')
        if status == 'FAIL':
            rows[node] = failure_outcome(detail, summary['failures'][node])
        else:
            rows[node] = {'status': result, 'detail': ''}
        if 'native_helpers' in summary:
            if node in selftest_helpers:
                rows[node].update(role='selftest', helper=selftest_helpers[node])
            elif helper:
                rows[node].update(role='mixed_helper', helper=helper)
            else:
                rows[node]['role'] = ('selftest' if nodes[node]['selftest'] else
                                      'native' if bound else 'not_executed')
    return rows


class NativeValidation:
    """An explicit run and patch binding. Construction and verification never execute tests."""

    def __init__(self, workspace, project, dut, request):
        if ('full' not in call_signature(_run).parameters
                or not {'full', 'include_roles'} <= call_signature(_inspect).parameters.keys()):
            raise ValueError('RCA validate-fix requires the ToffeeUT full-selection review execution extension')
        self.workspace = workspace
        self.project = project
        self.dut = dut
        self.request = request
        facts, triggers, node, original, issue, replay, fixed, root = trial_inputs(workspace, project, dut, request)
        self.required = triggers + request.controls
        plan = _bound_plan(root, original, issue, node, 'fix')
        execution = verify_execution(root, 'fix', baseline=(workspace, original, issue) if request.admission=='case' else None)
        if not fixed and not request.candidate_run_signature:
            raise ValueError('Unpublished attempts require an explicit signed candidate run')
        if fixed and (fixed['execution']['run_signature'] != execution['run_signature']
                or fixed['execution']['patch_sha256'] != execution['patch_sha256']
                or fixed['execution']['build']['sha256'] != execution['build_receipt']['sha256']):
            raise ValueError('Candidate differs from the accepted fix')
        if request.candidate_run_signature and request.candidate_run_signature != execution['run_signature']:
            raise ValueError('Selected candidate run has changed')
        if request.patch_sha256 != execution['patch_sha256'] or not execution['changed_rtl']:
            raise ValueError('Select the exact compiled patch digest')
        if not execution['changed_rtl'].keys() <= set(request.allowed_rtl) <= plan['rtl_inputs'].keys():
            raise ValueError('Patch outside the authorized RTL scope')
        if original['runtime'] != runtime_info() or not original['full_selection']:
            raise ValueError('A matching complete original runtime and unfiltered suite are required')
        checked = archived_run(workspace, project, original['run'])
        self.nodes = checked['cases']['cases']
        suite = checked['cases']['collection']
        if set(suite) != self.nodes.keys() or not set(self.required) <= self.nodes.keys():
            raise ValueError('Original collection does not cover the plan')
        distinct(suite, 'collected node')
        contract = dict(triggers=triggers, controls=request.controls, allowed_rtl=request.allowed_rtl,
                        root_id=request.root_id, suite=suite, runtime=original['runtime'])
        frozen = plan.get('validation_contract') or {}
        if request.admission == 'independent':
            contract.update(trial_contract(request, facts, triggers))
        elif 'probe_only' in frozen:
            contract['probe_only'] = request.probe_only
        if frozen != contract or type(frozen.get('probe_only', False)) is not bool:
            raise ValueError('Missing or inconsistent signed pre-edit validation contract')
        if not has_junit(original):
            raise ValueError('Original validation requires checked native JUnit evidence')
        self.plan = dict(plan, nodes=self.nodes)
        summary, _ = _inspect(workspace, workspace, self.plan, original['run'], full=True)
        self.original = outcomes(summary, self.nodes, self.required)
        if any(self.original[n]['status'] != 'passed' for n in request.controls):
            raise ValueError('All original controls must pass')
        self.baseline = direct_path(root / 'baseline')
        _inputs(self.baseline, plan, side='baseline')
        self.candidate = direct_path((root / execution['patch']).parent / 'work')
        top = plan['recipe']['top'] or dut
        signature = interface(self.baseline, plan['rtl_inputs'], top)
        if signature != interface(self.candidate, plan['rtl_inputs'], top):
            raise ValueError('Public DUT interface changed')
        self.sources = {'clean': original['source_after'], 'patched': source_identity(
            self.candidate / project, self.candidate, plan['extra_inputs'])}
        identity = subject_fields(dict(identity_kind='review_root', repair_subject_id=request.root_id))
        self.scope = dict(**identity, task_id=request.task_id, project=project, dut=dut, triggers=triggers,
            controls=request.controls, suite=suite, seed=original['seed'], original=run_reference(original),
            source_scope_id=fingerprint(self.sources['clean']), recipe=plan['recipe'], interface=signature,
            runtime=original['runtime'], allowed_rtl=request.allowed_rtl, cases=facts, review_id=request.review_id,
            batch_size=request.batch_size, line_coverage_required=plan['line_coverage_required'])
        if request.admission == 'independent':
            self.scope['replay_binding'] = contract['replay_binding']
        if request.probe_only:
            self.scope['probe_only'] = True
        if summary['native_helpers']:
            self.scope['mixed_helpers'] = summary['native_helpers']
        if summary.get('selftest_helpers'):
            self.scope['selftest_helpers'] = summary['selftest_helpers']
        self.binding = dict(scope=self.scope, candidate_case=request.candidate_case,
            candidate_signature=execution['run_signature'], candidate_sources=fingerprint(self.sources['patched']),
            build=execution['build_receipt'], patch_sha256=request.patch_sha256, changed_rtl=execution['changed_rtl'])

    def refresh(self):
        from ..evidence_workflows import checked_audit

        live = NativeValidation(self.workspace, self.project, self.dut, self.request)
        if self.request.review_id:
            folder = self.workspace / self.project / 'results/bug-review' / self.request.review_id
            live.scope['audit_sha256'] = fingerprint(checked_audit(self.workspace, self.project, self.dut, folder))
        if live.binding != self.binding:
            raise ValueError('Candidate, inputs or review publication changed')

    def phase_plan(self, phase):
        nodes = self.nodes if phase.startswith('full') else {n: self.nodes[n] for n in self.required}
        return dict(self.plan, nodes=nodes)

    def execute(self, folder, phase, timeout, cancelled, progress):
        """Stage only signed inputs and reuse the two already compiled packages."""
        side = phase.split('_')[1]
        origin = self.baseline if side == 'clean' else self.candidate
        work = folder / 'work'
        expected = self.sources[side]
        plan = self.phase_plan(phase)
        for name, sha in _files(dict(plan, source_identity=expected), baseline=True).items():
            target = local_path(work, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(local_path(origin, name), target)
            if cached_digest(target) != sha:
                raise ValueError(f'Input changed during staging {name}')
        return _run(work, plan, folder, expected, timeout, cancelled, progress, full=phase.startswith('full'))

    def inspect(self, folder, phase, run):
        side = phase.split('_')[1]
        plan = self.phase_plan(phase)
        summary, sources = _inspect(folder, folder / 'work', plan, run, full=phase.startswith('full'),
                                    include_roles=True)
        if sources != self.sources[side]:
            raise ValueError('Run source snapshot differs from the frozen plan')
        rows = outcomes(summary, self.nodes, self.required)
        if any((row['role'], row.get('helper')) !=
               (self.original[n]['role'], self.original[n].get('helper')) for n, row in rows.items()):
            raise ValueError('DUT role or signed helper changed relative to the original run')
        if side == 'clean' and any(row != self.original[node] for node, row in rows.items()):
            raise ValueError('Original outcomes or first failures have drifted')
        return dict(path=(folder / summary['run']).relative_to(self.workspace).as_posix(),
                    signature=summary['run_signature'], rows=rows)

    def compare(self, runs, stage):
        clean = runs[stage + '_clean']['rows']
        patched = runs[stage + '_patched']['rows']
        return compare_runs(clean, patched, self.scope['triggers'], self.request.controls,
                            self.scope['suite'] if stage == 'full' else self.required,
                            expected_failures={n: row['detail'] for n, row in self.original.items()})
