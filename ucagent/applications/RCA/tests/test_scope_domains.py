"""The unit observation, source of the obligation, and registered path are separate."""

import hashlib
from types import SimpleNamespace as NS

import pytest

from rca import claim_review as cr
from rca.claim_review.authority import join_authority
from rca.claim_review.domains import domains, verify_path
from rca.claim_review.intent import independent_statements
from rca.claim_review.path_controls import Delta, PathControl, _compare, _compatible, _measure
from test_independent_decisions import evaluate, experiment as experiment, supplement as supplement
from test_premise import check, frame, stamp


def path(local=None):
    local = local or check()
    return cr.PathCheck(
        condition=local.model_copy(
            update={
                'scope': 'integration',
                'requires': check(requires=[dict(pin='permission', value=1)]).requires,
            }
        ),
        producer=dict(path='producer.sv', line=1, quote='assign permission = 1;'),
        consumer=dict(path='consumer.sv', line=1, quote='assign fired = permission && valid;'),
    )


@pytest.mark.parametrize(
    'issue',
    [
        'legacy',
        'no_top',
        'no_unit',
        'wrong_scope',
        'same',
        'time',
        'failure',
        'phase',
        'selector',
        'wrong_case',
    ],
)
def test_unbound_path_plan_rejected(experiment, issue):
    args, p, r, _ = experiment
    p.waveforms = True
    p.interface_anchor = 'top.sv'
    p.interface_rtl = ['producer.sv', 'consumer.sv']
    p.premise_checks = {'s': check()}
    p.path_checks = {'s': path()}
    condition = p.path_checks['s'].condition
    if issue == 'no_top':
        p.interface_anchor = None
    if issue == 'no_unit':
        p.premise_checks = {}
    if issue == 'wrong_scope':
        p.premise_checks['s'].scope = 'integration'
    if issue == 'same':
        condition.requires = p.premise_checks['s'].requires
    if issue == 'time':
        condition.start = 1
    if issue == 'failure':
        condition.failure_cycle = 4
    if issue == 'phase':
        condition.failure_phase = 'before'
    if issue == 'selector':
        condition.event = {'tag': 3}
    if issue == 'wrong_case':
        p.path_checks = {'x': path()}
    with pytest.raises(
        ValueError, match='schema 9|companion RTL|unit premise|same observed event|distinct requirement'
    ):
        cr.inventory(*args, p, schema=8 if issue == 'legacy' else 9, preparing=True)


@pytest.mark.parametrize('fault', ['unregistered', 'comment', 'substring', 'drift', 'duplicate', 'local'])
def test_path_endpoints_are_not_line_hints(tmp_path, fault):
    binding = path()
    record = binding.model_dump()
    info = {}
    for r in (binding.producer, binding.consumer):
        (tmp_path / r.path).write_text(r.quote + '\n')
        info[r.path] = {'sha256': hashlib.sha256((tmp_path / r.path).read_bytes()).hexdigest()}
    if fault == 'duplicate':
        record['links'] = [record['producer']]
    if fault == 'local':
        record['condition']['scope'] = 'unit'
    if fault == 'unregistered':
        record['links'] = [dict(path='other.sv', line=1, quote='assign permission = 0;')]
    if fault == 'comment':
        ref = record['producer']
        ref['quote'] = '// ' + ref['quote']
        (tmp_path / ref['path']).write_text(ref['quote'])
        info[ref['path']]['sha256'] = hashlib.sha256(ref['quote'].encode()).hexdigest()
    if fault == 'substring':
        record['consumer']['quote'] = 'valid;'
    if fault == 'drift':
        info['producer.sv']['sha256'] = '3' * 64
    with pytest.raises(
        ValueError, match='Distinct path|integration predicate|Unregistered path|non-comment|revision'
    ):
        verify_path(
            tmp_path,
            'ut',
            'Unit',
            {},
            dict(signed_rtl=[]),
            cr.PathCheck.model_validate(record),
            list(info),
            info,
        )


@pytest.mark.parametrize(
    'status,state',
    [('observed', 'compatible_only'), ('contradicted', 'path_conflict'), ('unresolved', 'unresolved')],
)
def test_only_unit_contract_can_be_determined_on_unit_trace(status, state):
    row = dict(
        path_check=dict(status=status, gaps=[], check={'samples': []}),
        premise_check=dict(scope='unit', status='observed'),
    )
    d = domains(
        {},
        NS(claim_scopes={}, intent_supplement=None),
        NS(claim_id='c'),
        {'q': row},
        dict(violation='confirmed', mechanism={'status': 'unknown'}),
    )
    assert d['unit']['violation'] == 'confirmed'
    assert d['integration']['reachability'] == state
    assert d['integration']['violation'] == 'not_assessed'
    assert d['integration']['system_observation'] == 'not_measured_by_unit_trace'


def test_compatible_hypothesis_never_grants_system_credit(experiment, monkeypatch):
    args, p, r, _ = experiment
    p.claim_scopes = {'c': 'integration'}
    from rca.claim_review import independent as module

    original = module._mechanism

    def inject(c, cases, p):
        result = original(c, cases, p)
        cases['s']['path_check'] = dict(status='observed', gaps=[], check={'samples': []})
        return result

    monkeypatch.setattr(module, '_mechanism', inject)
    result = evaluate(args, p, r)
    assert 'integration_path_compatible_only' in result['assessment']['c']['clause_gaps']
    assert result['decisions']['c']['domains']['integration']['violation'] == 'inconclusive'


def test_statement_identity_is_not_file_identity():
    assert not independent_statements(['// Must wait', ' // two cycles.'], ['  Must wait two cycles.'])
    assert not independent_statements(['/**/'], ['  '])
    assert independent_statements(
        ['// wait one cycle'], ['Events pair with the address from the prior cycle.']
    )


def test_two_separate_files_containing_one_statement_are_not_corroboration(supplement):
    args, p, r, _ = supplement
    statement = 'Accept the held transfer at the next edge.'
    src = p.intent_supplement.clarification
    (args[0] / src.path).write_text(statement)
    src.sha256 = hashlib.sha256(statement.encode()).hexdigest()
    for rule in (p.operator.clauses['c'][-1], r.assessments['c'].clauses[-1]):
        rule.source.quote = statement
        rule.version = 'sha256:' + src.sha256
    r.claims[0].spec[-1].quote = statement
    with pytest.raises(ValueError, match='copied statement'):
        evaluate(args, p, r)


def test_intent_supplement_does_not_overwrite_contract_or_claim_repair(supplement):
    args, p, r, original = supplement
    d = evaluate(args, p, r)['decisions']['c']
    assert original['decisions']['c']['violation'] == 'inconclusive'
    assert d['basis'] == 'supplemental_design_intent'
    assert d['domains']['design_intent']['status'] == 'corroborated_deviation'
    assert d['repair']['status'] == 'not_evaluated'


def test_conflicting_authorities_do_not_vote_out_a_counterexample():
    target = dict(cases={'k': dict(nodeid='unit')})
    a = dict(
        status='corroborated_deviation',
        anchor={'path': 'top'},
        required='1',
        observed='0',
        measured_effect={'offset': 0},
    )
    ok = dict(case='k', intent_check=a)
    other = dict(case='k', intent_check=dict(a, required='2'))
    counter = dict(case='k', intent_check=dict(a, status='withheld'))
    assert join_authority(target, [ok])['k']['status'] == 'corroborated_deviation'
    for rows in [[ok, other], [counter, ok, ok], [ok, ok, counter]]:
        assert join_authority(target, rows)['k']['status'] == 'withheld'


@pytest.fixture
def control():
    w = frame(permission=[1, 1, 1, 0, 1])
    w['provenance'] = {'nodeid': 'reference'}
    stamp(w)
    ports = {k: {'direction': d} for k, d in w['directions'].items()}
    delta = [Delta(cycle=3, phase=p, pin='permission', original=0, current=1) for p in ('before', 'settled')]

    def trial(**overrides):
        v = frame(**overrides)
        v['provenance'] = {'nodeid': 'diagnostic'}
        return stamp(v)

    return w, trial, ports, delta


@pytest.mark.parametrize(
    'fault', ['phase', 'idle', 'input', 'reset', 'unknown', 'clock', 'time', 'reference']
)
def test_verified_control_does_not_allow_undeclared_differences(control, fault):
    source, trial, ports, deltas = control
    args = {}
    if fault == 'phase':
        deltas = deltas[1:]
    if fault == 'idle':
        args['req'] = [1, 0, 1, 0, 1]
    if fault == 'input':
        deltas[0].pin = 'valid'
    if fault == 'reset':
        args['rst'] = [1, 1, 0, 0, 0]
    if fault == 'unknown':
        args['req'] = [0, 0, 'x', 0, 1]
    if fault == 'reference':
        deltas = []
        args.update(permission=[1, 1, 1, 0, 1], tag=[3, 0, 0, 1, 4])
    new = trial(**args)
    if fault == 'clock':
        new['clock'] = 'other'
    if fault == 'time':
        new['times'][-1] += 2
    with pytest.raises(ValueError):
        _compare(source, stamp(new), ports, deltas, 'rst')


@pytest.mark.parametrize(
    'effect,expected',
    [
        ('same', 'same_outputs'),
        ('changed', 'changed_outputs'),
        ('lost', 'event_absent'),
        ('earlier', 'event_not_aligned'),
        ('premise', 'unit_premise_lost'),
        ('unknown', 'unknown_output'),
    ],
)
def test_control_only_compares_matching_valid_events(control, effect, expected):
    source, trial, ports, deltas = control
    unit = check(requires=[dict(pin='hit', value=0)])
    kwargs = {}
    if effect == 'changed':
        kwargs['tag'] = [3, 0, 0, 0, 4]
    if effect == 'lost':
        kwargs['valid'] = [1, 0, 0, 0, 1]
    if effect == 'earlier':
        kwargs['valid'] = [1, 0, 1, 0, 1]
    if effect == 'premise':
        kwargs['hit'] = [1, 0, 1, 1, 1]
    if effect == 'unknown':
        kwargs['tag'] = [3, 0, 0, 'x', 4]
    m = _measure(source, trial(**kwargs), unit, path().condition, ['tag'], ports, deltas)
    if effect in ('same', 'changed'):
        assert m['observed'] == expected and m['condition']['status'] == 'observed'
    else:
        assert m['comparison'] == expected and not m['outputs'] and m['observed'] == 'unresolved'


@pytest.mark.parametrize(
    'fault',
    [
        'valid',
        'duplicate_node',
        'duplicate_delta',
        'wrong_seed',
        'wrong_signature',
        'no_xml',
        'new_library',
        'different_tests',
    ],
)
def test_only_new_native_test_is_admissible(fault):
    node = 'tests/test_control.py::test_guard'
    delta = dict(cycle=2, phase='before', pin='flag', original=0, current=1)
    one = dict(
        case='c',
        audit='a',
        run='r',
        signature='new',
        watch=['q'],
        reference=node,
        variants=dict(change=dict(node=node + '_new', changes=[delta])),
    )
    a = dict(
        full_selection=True,
        dut='D',
        runtime='runtime',
        seed=37,
        extra_inputs={},
        signature='base',
        files=['junit.xml'],
        source_after={'dut/lib.so': '1', 'tests/test_c.py': 'code'},
    )
    b = dict(a, signature='new', source_after=dict(a['source_after'], **{'tests/test_control.py': 'test'}))
    if fault == 'duplicate_node':
        one['variants']['change']['node'] = node
    if fault == 'duplicate_delta':
        one['variants']['change']['changes'].append(delta)
    if fault == 'wrong_seed':
        b['seed'] = 38
    if fault == 'wrong_signature':
        one['signature'] = 'other'
    if fault == 'no_xml':
        b['files'] = []
    if fault == 'new_library':
        b['source_after']['dut/lib.so'] = '2'
    if fault == 'different_tests':
        b['source_after']['tests/test_c.py'] = 'tampered'
    if fault == 'valid':
        _compatible(a, b, PathControl.model_validate(one))
    else:
        with pytest.raises(ValueError):
            _compatible(a, b, PathControl.model_validate(one))


@pytest.mark.parametrize('when', ['after', 'same_edge_late'])
def test_control_change_after_event_has_no_causal_credit(control, when):
    w, trial, ports, _ = control
    if when == 'after':
        data = trial(permission=[1, 1, 1, 0, 0])
        delta = [
            Delta(cycle=4, phase=p, pin='permission', original=1, current=0) for p in ('before', 'settled')
        ]
    else:
        data = trial(permission=[1, 1, 1, (0, 1), 1])
        delta = [Delta(cycle=3, phase='settled', pin='permission', original=0, current=1)]
    unit = check(requires=[dict(pin='hit', value=0)])
    with pytest.raises(ValueError, match='after the original event'):
        _measure(w, data, unit, path().condition, ['tag'], ports, delta)


@pytest.mark.parametrize(
    'fault', ['permission', 'another_claim', 'wrong_observation', 'cross_scope', 'untested', 'other_source']
)
def test_counter_authority_requires_identical_proposition(fault):
    from rca.claim_review.authority import contrary_clauses

    demand = dict(expected='1', observed='0')
    target = dict(cases={'k': dict(nodeid='same')}, review=dict(claims=[dict(**demand, case_refs=['k'])]))
    claim = dict(**demand, case_refs=['old'], claim_id='c')
    ref = dict(path='spec.md', line=8, quote='May suppress the pulse')
    rule = dict(source=ref, effect='allows_observed', version='v1')
    bind = dict(**demand, adopted=True, spec_path='spec.md', spec_line=8)
    peer = dict(
        independent={'basis': 'verified'},
        plan=dict(operator=dict(clauses={'c': [rule]}), bindings={'c': bind}),
        review=dict(assessments={'c': dict(clauses=[rule])}),
    )
    if fault == 'another_claim':
        claim['case_refs'] = ['other']
    if fault == 'wrong_observation':
        claim['observed'] = '2'
    if fault == 'cross_scope':
        peer['plan']['claim_scopes'] = {'c': 'integration'}
    if fault == 'untested':
        peer.pop('independent')
    if fault == 'other_source':
        ref['path'] = 'another.md'
    objections = contrary_clauses(target, 'k', peer, 'old', claim)
    accepted = dict(
        case='k',
        intent_check=dict(
            status='corroborated_deviation',
            anchor={},
            required='1',
            observed='0',
            measured_effect={'offset': 0},
        ),
    )
    opponent = dict(case='k', contrary_clauses=objections, source_review='other', source_evidence='sealed')
    assert bool(objections) == (fault == 'permission')
    entry = join_authority(target, [accepted, opponent])['k']
    assert entry == join_authority(target, [opponent, accepted])['k']
    assert (entry['status'] == 'withheld') == (fault == 'permission')
