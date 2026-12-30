"""Acceptance tests for audit schema 8. No module/bug name selects a verdict."""

from copy import deepcopy
from types import SimpleNamespace as NS
import pytest
from rca import claim_review as cr, investigation as api
from rca.claim_review.independent import freeze
from rca.claim_review.assurance import check_conditions
from rca.claim_review.premise import PremiseCheck
from rca.claim_review.intent import pending
from rca.evidence_workflows import reviewer_inputs
from test_independent_decisions import experiment as experiment


def judge(args, plan, review):
    freeze(*args, plan)
    state = cr.inventory(*args, plan)
    return cr.adjudicate(args[0], state, review)


def test_contract_alone_is_not_a_root(experiment):
    args, plan, review, row = experiment
    plan.source_roles = {'design.adoc': 'interface'}
    result = judge(args, plan, review)
    d = result['decisions']['c']
    assert d['violation'] == 'confirmed'
    assert d['assurance']['status'] == 'contract_only'
    refs = d['assurance']['authority']
    assert refs[0]['primary'] and refs[0]['role'] == 'interface'
    assert refs[0]['sha256'] == result['files']['design.adoc']['sha256']
    (task,) = pending(result)['investigations']['c']['actions']
    assert task['action'] == 'mechanism'
    assert d['repair'] == {'status': 'not_evaluated'}


@pytest.mark.parametrize(
    'variant',
    ['wrong_role', 'unknown_source', 'unknown_scope', 'not_design', 'unbound', 'legacy', 'unsampled'],
)
def test_bad_registration_cannot_get_evidence_credit(experiment, variant):
    args, p, r, _ = experiment
    schema = 8
    check = PremiseCheck(reset='rst', valid='resp', failure_cycle=3, requires=[dict(pin='hit', value=1)])
    if variant == 'wrong_role':
        p.source_roles = {'Unit.sv': 'interface'}
    if variant == 'unknown_source':
        p.source_roles = {'not-a-source': 'architecture'}
    if variant == 'unknown_scope':
        p.claim_scopes = {'other': 'unit'}
    if variant == 'not_design':
        p.source_roles = {'design.adoc': 'design_intent'}
    if variant == 'unbound':
        p.waveforms = True
        p.premise_checks = {'unbound': check}
    if variant == 'legacy':
        schema = 7
        p.claim_scopes = {'c': 'integration'}
    if variant == 'unsampled':
        p.premise_checks = {'s': check}
    with pytest.raises(ValueError):
        cr.inventory(*args, p, schema=schema, preparing=True)


def test_unproved_system_claim_does_not_get_unit_credit(experiment):
    args, p, r, _ = experiment
    p.claim_scopes = {'c': 'integration'}
    d = judge(args, p, r)['decisions']['c']
    assert d['violation'] == 'inconclusive'
    assert d['assurance']['scope'] == 'integration'
    assert 'reachability' in {a['action'] for a in d['assurance']['actions']}


@pytest.mark.parametrize('status', ['observed', 'unresolved', 'contradicted'])
@pytest.mark.parametrize(
    'scope,condition',
    [('integration', 'integration'), ('unit', 'integration'), ('unit', 'unit'), ('integration', 'unit')],
)
def test_premises_have_directional_scope(status, scope, condition):
    data = dict(status=status, scope=condition)
    p = NS(
        premise_checks={'z': NS(scope=condition)},
        claim_scopes={'id': scope},
        interface_anchor='top',
        interface_rtl=['up', 'down'],
    )
    issues = {'z': []}
    check = NS(producer=NS(path='up'), consumer=NS(path='down'))
    check_conditions(
        p, 'id', {'z': dict(premise_check=data)}, [], issues, 'confirmed', NS(checks={'z': check})
    )
    assert ('premise_' + status in issues['z']) == (
        status != 'observed' and (condition == 'unit' or scope == 'integration')
    )
    assert ('integration_premise_missing' in issues['z']) == (scope == 'integration' and condition == 'unit')


def test_control_changes_are_detected_after_freeze(experiment):
    args, p, r, _ = experiment
    freeze(*args, p)
    facts = cr.inventory(*args, p)
    facts['cases']['s']['premise_check'] = dict(status='observed')
    with pytest.raises(ValueError, match='changed'):
        cr.adjudicate(args[0], facts, r)
    p.source_roles = {'design.adoc': 'architecture'}
    with pytest.raises(ValueError, match='changed'):
        cr.inventory(*args, p)


def test_untrusted_document_cannot_attest_itself(experiment):
    args, p, r, _ = experiment
    (args[0] / 'duty.md').write_bytes((args[0] / 'Unit.sv').read_bytes())
    p.specifications.append('duty.md')
    with pytest.raises(ValueError, match='duplicates observation'):
        cr.inventory(*args, p, preparing=True)


def test_conflict_explains_disagreement_without_leaking_frozen_review(experiment):
    args, p, r, _ = experiment
    r.test_reviews['s'].validity = 'invalid'
    result = judge(args, p, r)
    state = cr.inventory(*args, p)
    visible = reviewer_inputs(state)
    assert 'operator' not in visible['plan'] and 'test_checks' not in visible['plan']
    d = result['decisions']['c']
    assert d['assurance']['status'] == 'contested'
    assert d['violation'] == 'inconclusive'
    assert any(
        x['action'] == 'oracle' and x['node'] == state['cases']['s']['nodeid']
        for x in d['assurance']['actions']
    )


def test_no_evidence_and_duplicate_source_stop(monkeypatch, tmp_path):
    audit = {'decisions': {'k': {'assurance': {'actions': []}}}, 'cases': {}}
    monkeypatch.setattr(api, '_read', lambda *a: deepcopy(audit))
    result = api.investigate(tmp_path, 'ut', 'D', 'X')
    assert result['stop'] == 'no_new_matching_evidence' and result['independent_findings'] == []
    with pytest.raises(ValueError, match='Duplicate'):
        api.investigate(tmp_path, 'ut', 'D', 'X', sources=[(tmp_path, 'X')])
    with pytest.raises(ValueError, match='matching signed'):
        api.investigate(
            tmp_path,
            'ut',
            'D',
            'X',
            checks=dict(
                premise_checks={
                    'k': dict(reset='rst', valid='resp', failure_cycle=2, requires=[dict(pin='hit', value=1)])
                }
            ),
        )


def test_source_changes_abort_read_only_investigation(monkeypatch, tmp_path):
    audit = {'decisions': {}, 'cases': {}}
    snapshots = iter([audit, dict(audit, changed=True)])
    monkeypatch.setattr(api, '_read', lambda *a: next(snapshots))
    with pytest.raises(ValueError, match='Base audit changed'):
        api.investigate(tmp_path, 'ut', 'D', 'X')


@pytest.mark.parametrize(
    'change',
    [
        'seed',
        'nodeid',
        'source_scope_id',
        'first_failure',
        'native_classes',
        'replay_signature',
        'original_signature',
    ],
)
def test_case_similarity_cannot_replace_signed_identity(change):
    a = dict(
        nodeid='test::full[1]',
        source_scope_id='a',
        first_failure='A',
        native_classes=['DUT'],
        seed=37,
        original_signature='a',
        replay_signature='b',
        reproduced_failure=True,
    )
    b = dict(a, original_signature='c', replay_signature='d')
    b[change] = a[change] if change.endswith('signature') else 'another'
    r = api._witness(None, 'ut', 'D', {'cases': {'a': a}}, 'a', None, {'cases': {'b': b}}, 'b')
    assert r is None


@pytest.mark.parametrize(
    'fault', ['none', 'altered_offset', 'self', 'effect', 'output', 'config', 'decision']
)
def test_keyed_interference_requires_two_physical_controls(fault):
    def sample(s):
        return {
            'cases': {
                'C': dict(
                    original_signature=s,
                    isolation=dict(
                        status='interference',
                        original=s,
                        diagnostic=s + '-other',
                        inputs_checked=6,
                        observed=0,
                        original_offset=-1,
                        output='ok',
                        pairs=[
                            dict(
                                target=[3, 11],
                                added=[4, 22],
                                requests=[4, 9],
                                original=1,
                                changed=0,
                                response_cycle=10,
                                interference=True,
                            )
                        ],
                    ),
                )
            },
            'plan': {'isolation_checks': {'C': {'response_value': 'ok', 'workspace': s}}},
        }

    a, b = sample('original'), sample('new')
    ctrl = b['cases']['C']['isolation']
    if fault == 'altered_offset':
        ctrl['original_offset'] = 0
    if fault == 'self':
        ctrl['diagnostic'] = 'original-other'
    if fault == 'effect':
        ctrl['pairs'][0]['changed'] = 1
    if fault == 'output':
        ctrl['output'] = 'other'
    if fault == 'config':
        b['plan']['isolation_checks']['C']['response_value'] = 'other'
    if fault == 'decision':
        ctrl['status'] = 'not_observed'
    assert api._isolation_pair(a, b, 'C', 'C') == (fault == 'none')


def test_no_cross_discharge_of_contract_work():
    tasks = [dict(action='nonprogress', case='a'), dict(action='authority', case=None)]
    target = dict(decisions={'q': dict(assurance={'actions': tasks})})
    proof = dict(source_evidence='x', case='a', status='supported', kind='proved_nonprogress')
    pending_items, done = api._resolve_actions(target, {}, [proof])
    assert pending_items == {'q': [tasks[1]]} and len(done) == 1
    assert api._resolve_actions(target, {}, [dict(proof, status='contested')]) == ({'q': tasks}, [])
    assert len(target['decisions']['q']['assurance']['actions']) == 2


@pytest.mark.parametrize(
    "defect",
    [
        "none",
        "unbound",
        "single",
        "inconclusive",
        "altered_source",
        "same_id",
        "different_driver",
        "system",
        "historical",
    ],
)
def test_separate_claim_requires_same_physical_driver_and_bound_package(monkeypatch, defect):
    """A successful different test is insufficient on its own. Only its separate claim can qualify."""

    def fixture(name):
        case = dict(
            nodeid='tests/test.py::' + name,
            source_scope_id=name,
            first_failure='failure',
            seed=37,
            native_classes=['DUT'],
            original_signature=name,
            replay_signature='replay-' + name,
            run=name,
            reproduced_failure=True,
        )
        claim = dict(claim_id='check', root_id='cause', case_refs=['C'], expected='unit obligation')
        return dict(
            schema=8,
            plan={'review_id': name},
            cases={'C': case},
            attribution={'cause': dict(signature='driver1')},
            review=dict(claims=[claim]),
            decisions={
                'check': dict(
                    assurance=dict(status='supported', scope='unit', authority=[], counterchecks={})
                )
            },
        )

    a, b = fixture('baseline'), fixture('control')
    a['decisions']['check']['assurance']['status'] = 'rebutted'
    if defect == 'different_driver':
        b['attribution']['cause']['signature'] = 'driver2'
    if defect == 'unbound':
        b['cases']['C']['reproduced_failure'] = False
    if defect == 'single':
        b['review']['claims'][0]['case_refs'].append('another')
    if defect == 'same_id':
        b['cases']['C']['nodeid'] = a['cases']['C']['nodeid']
    if defect == 'inconclusive':
        b['decisions']['check']['assurance']['status'] = 'contract_only'
    if defect == 'system':
        b['decisions']['check']['assurance']['scope'] = 'integration'
    if defect == 'historical':
        b['schema'] = 7

    def archived(work, project, name, **kwargs):
        files = {'workspace:Unit.sv': 'src', 'dut/Unit/main.so': 'lib', 'tests/test.py': name}
        if defect == 'altered_source' and name == 'control':
            files['dut/Unit/main.so'] = 'different'
        return dict(record=dict(dut='Unit', signature=name, source_after=files, runtime='same'))

    monkeypatch.setattr(api, 'archived_run', archived)
    result = api._related_case(None, 'ut', 'Unit', a, 'C', None, b, 'C')
    assert len(result) == int(defect == 'none')
    assert a['decisions']['check']['assurance']['status'] == 'rebutted'
    if result:
        assert result[0]['witness_node'] != result[0]['node']


@pytest.mark.parametrize(
    'fault',
    [
        'none',
        'no_root',
        'missing_duty',
        'intent_not_pinned',
        'no_control',
        'scope',
        'timing',
        'no_review',
        'unresolved',
    ],
)
def test_independent_credit_requires_origin_duty_and_positive_control(fault):
    kind = 'proved_nonprogress'
    ref = dict(path='dut.md', line=12)
    check = dict(claim_id='A', case_refs=['test'], root_id='driver')
    base = dict(adopted=True, spec_path='dut.md', spec_line=12)
    value = dict(
        schema=8,
        plan=dict(
            operator=dict(clauses={'A': [dict(source=ref, effect='requires_expected')]}),
            bindings={'A': base},
            test_checks={'test': dict(obligation='eventual')},
        ),
        independent=dict(basis='frozen'),
        review=dict(assessments={'A': dict(checks={'test': dict(timing='nonprogress')})}),
        decisions={
            'A': dict(
                observation=dict(status='reproduced'),
                violation='confirmed',
                assurance=dict(status='supported'),
                mechanism=dict(status='established', evidence={'test': kind}),
            )
        },
        assessment={'A': dict(clause_gaps=[], case_confirmation_gaps={'test': []})},
    )
    if fault == 'no_root':
        check['root_id'] = None
    if fault == 'missing_duty':
        base['spec_line'] = 4
    if fault == 'intent_not_pinned':
        kind = 'verified_key_interference'
        value['decisions']['A']['mechanism']['evidence']['test'] = kind
        value['decisions']['A']['basis'] = 'supplemental_design_intent'
    if fault == 'no_control':
        value['decisions']['A']['mechanism']['status'] = 'localized'
    if fault == 'scope':
        value['plan']['claim_scopes'] = {'A': 'integration'}
    if fault == 'timing':
        value['review']['assessments']['A']['checks']['test']['timing'] = 'deadline'
    if fault == 'no_review':
        value.pop('independent')
    if fault == 'unresolved':
        value['assessment']['A']['clause_gaps'].append('no_contract')
    assert api._eligible(value, check, 'test', kind) == (fault == 'none')


def test_legacy_review_rejects_dynamic_authority(experiment):
    args, p, r, _ = experiment
    p.source_roles = {'design.adoc': 'module'}
    with pytest.raises(ValueError, match='schema 8'):
        cr.inventory(*args, p, schema=7, preparing=True)


def test_checked_diagnostics_must_survive_reread(monkeypatch, tmp_path):
    snapshots = iter([dict(fact=1), dict(fact=2)])
    monkeypatch.setattr(api, '_read', lambda *a: dict(decisions={}, cases={}))
    monkeypatch.setattr(api, '_diagnose', lambda *a: next(snapshots))
    with pytest.raises(ValueError, match='Evidence changed'):
        api.investigate(tmp_path, 'ut', 'D', 'X')
