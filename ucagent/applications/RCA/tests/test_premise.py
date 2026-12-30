"""Bounded event checks must not infer a violation from a missed prerequisite."""

from copy import deepcopy

import pytest

from rca.claim_review import premise as pm
from rca.validation import fingerprint


def frame(**overrides):
    # C0 is uninitialized, C1 reset, C2 ready request, C3 response,
    # C4 unrelated response. A second transaction cannot fill a C3 gap.
    values = dict(
        rst=[0, 1, 0, 0, 0],
        valid=[1, 0, 0, 1, 1],
        ready=[1, 1, 1, 1, 1],
        hit=[1, 0, 1, 0, 1],
        tag=[3, 0, 0, 3, 4],
        req=[0, 0, 1, 0, 1],
        permission=[1, 1, 1, 1, 1],
    )
    values.update(overrides)
    body = dict(
        schema=1,
        clock='clk',
        start=0,
        edges=5,
        times=[1, 3, 5, 7, 9],
        scope='top.demo',
        wave_sha256='d' * 64,
        directions={k: 'Input' if k in ['rst', 'ready', 'req', 'permission'] else 'Output' for k in values},
        widths={k: 4 if k == 'tag' else 1 for k in values},
        io_delta={
            k: [[i, *v] if isinstance(v, tuple) else [i, v] for i, v in enumerate(seq)]
            for k, seq in values.items()
        },
    )
    return stamp(body)


def stamp(body):
    body.pop('context_sha256', None)
    body['context_sha256'] = fingerprint(body)
    return body


def check(**changes):
    return pm.PremiseCheck.model_validate(
        dict(reset='rst', valid='valid', ready='ready', failure_cycle=3, requires=[dict(pin='hit', value=1)])
        | changes
    )


@pytest.mark.parametrize('value,expected', [(0, 'observed'), (1, 'contradicted')])
def test_first_response_window_is_distinct_from_later_hit(value, expected):
    result = pm.check_premise(frame(), check(requires=[dict(pin='hit', value=value)]))
    assert result['status'] == expected and not result['gaps']
    assert result['event']['cycle'] == 3 and result['event']['handshake']
    assert result['samples'] == [
        dict(pin='hit', cycle=3, time=7, phase='before', observed=0, expected=value, matches=value == 0)
    ]
    assert result['evidence'] == 'trace_only'
    assert not {'verdict', 'decision', 'violation', 'mechanism'} & result.keys()


def test_later_response_does_not_create_earlier_evidence():
    f = frame(valid=[1, 0, 0, 0, 1])
    assert pm.check_premise(f, check())['gaps'] == ['no_valid_event']
    assert pm.check_premise(f, check(failure_cycle=4))['status'] == 'observed'


def test_ambiguous_event_cannot_be_selected_by_the_requirement():
    out = pm.check_premise(frame(), check(failure_cycle=4))
    assert out['gaps'] == ['multiple_valid_events'] and out['event'] is None
    chosen = pm.check_premise(frame(), check(failure_cycle=4, event={'tag': 3}))
    assert chosen['status'] == 'contradicted' and chosen['event']['cycle'] == 3


def test_held_valid_is_not_a_handshake():
    f = frame(ready=[1, 1, 1, 0, 1])
    assert pm.check_premise(f, check())['gaps'] == ['no_valid_event']
    result = pm.check_premise(f, check(ready=None))
    assert not result['event']['handshake'] and result['status'] == 'contradicted'


def test_settled_output_and_no_same_edge_future():
    f = frame(valid=[1, 0, 0, (0, 1), 0], hit=[1, 1, 0, (1, 0), 0])
    before = pm.check_premise(f, check())
    after = pm.check_premise(f, check(phase='settled', ready=None))
    cutoff = pm.check_premise(f, check(phase='settled', ready=None, failure_phase='before'))
    assert before['gaps'] == cutoff['gaps'] == ['no_valid_event']
    assert after['status'] == 'contradicted' and after['samples'][0]['phase'] == 'settled'


def test_distinct_scope_retained_and_earlier_operand_held():
    conditions = [dict(pin='req', value=1, offset=-1), dict(pin='permission', value=1)]
    f = frame()
    f['io_delta']['permission'] = [[0, 1]]
    o = pm.check_premise(stamp(f), check(scope='integration', event={'tag': 3}, requires=conditions))
    assert o['scope'] == 'integration' and o['status'] == 'observed'
    assert [s['cycle'] for s in o['samples']] == [2, 3]


@pytest.mark.parametrize('unknown', [None, 'X', 'Z', '1X', -1, 2, False])
def test_unknown_selection_never_refutes(unknown):
    f = frame(valid=[1, 0, unknown, 1, 0])
    answer = pm.check_premise(f, check())
    assert answer['status'] == 'unresolved' and answer['gaps'] == ['ambiguous_unknown_event']
    # A known low ready does rule out the simultaneous response.
    f = frame(valid=[1, 0, unknown, 1, 0], ready=[0, 0, 0, 1, 1])
    assert pm.check_premise(f, check())['status'] == 'contradicted'


@pytest.mark.parametrize('unknown', [None, 'X', 'Z'])
def test_unknown_sample_cannot_be_promoted_by_known_disagreement(unknown):
    result = pm.check_premise(
        frame(permission=[0, 0, 0, unknown, 0]),
        check(requires=[dict(pin='hit', value=1), dict(pin='permission', value=1)]),
    )
    assert result['status'] == 'unresolved'
    assert result['samples'][0]['matches'] is False and result['samples'][1]['matches'] is None


@pytest.mark.parametrize(
    'reset', [[0] * 5, [0, 1, None, 0, 0], [0, 1, 0, 1, 0], [0, 1, 0, (0, 1), 0], [0, 1, 0, (0, None), 0]]
)
def test_reset_missing_unstable_or_overlaps_event(reset):
    assert pm.check_premise(frame(rst=reset), check())['status'] == 'unresolved'


def test_pre_reset_and_window_offsets_cannot_win():
    f = frame(rst=[1, 0, 1, 0, 0], valid=[1, 1, 1, 1, 0])
    result = pm.check_premise(f, check(requires=[dict(pin='req', offset=-1, value=1)]))
    assert result['status'] == 'unresolved' and result['gaps'] == ['premise_before_window:req']
    assert (
        pm.check_premise(frame(), check(start=3, requires=[dict(pin='req', offset=-1, value=1)]))['status']
        == 'unresolved'
    )
    assert (
        pm.check_premise(frame(rst=[1, 0, 1, 1, 1]), check(reset_active_low=True))['status'] == 'contradicted'
    )


@pytest.mark.parametrize(
    'change',
    [
        dict(reset='missing'),
        dict(valid='absent'),
        dict(ready='gone'),
        dict(event={'bad': 1}),
        dict(event={'tag': 16}),
        dict(ready='hit', requires=[dict(pin='req', value=1)]),
        dict(valid='req'),
        dict(valid='tag'),
        dict(failure_cycle=10),
        dict(requires=[dict(pin='missing', value=1)]),
        dict(requires=[dict(pin='hit', value=2)]),
    ],
)
def test_missing_misdirected_or_out_of_scope(change):
    result = pm.check_premise(frame(), check(**change))
    assert result['status'] == 'unresolved' and result['gaps']


@pytest.mark.parametrize(
    'change',
    [
        dict(phase='settled'),
        dict(ready='valid'),
        dict(reset='valid'),
        dict(event={'valid': 1}),
        dict(event={'hit': 1}),
        dict(start=4),
        dict(requires=[]),
        dict(failure_cycle=-1),
        dict(failure_cycle=True),
        dict(requires=[dict(pin='hit', value=1), dict(pin='hit', value=0, phase='before')]),
        dict(requires=[dict(pin='hit', value=1, phase='settled')]),
        dict(requires=[dict(pin='hit', value=1, offset=1)]),
        dict(requires=[dict(pin='rst', value=0)]),
        dict(requires=[dict(pin='hit', value=True)]),
        dict(requires=[dict(pin='hit', value=-1)]),
        dict(unknown='ignored'),
    ],
)
def test_reject_invalid_operator_plan(change):
    with pytest.raises(ValueError):
        check(**change)


def test_missing_and_tampered_context():
    with pytest.raises(ValueError, match='checksum'):
        pm.check_premise(dict(frame(), context_sha256='wrong'), check())
    assert pm.check_premise(None, check())['gaps'] == ['missing_waveform']


def signed_fixture(monkeypatch):
    trace = frame()
    provenance = dict(run_signature='one', nodeid='test', seed=37, waveform='results/a/dut.fst')
    trace = stamp(dict(trace, provenance=provenance))
    text = 'E   assert 0 == 1\ntests/test_bus.py:7: AssertionError'
    run = dict(
        record=dict(dut='demo', seed=37, signature='one'),
        cases={
            'cases': {
                'test': dict(
                    phases={'call': {'failure': text}},
                    status='FAIL',
                    selftest=False,
                    native_duts=['demo'],
                    declared_native_seed=37,
                )
            }
        },
    )
    case = dict(
        nodeid='test',
        original_signature='one',
        seed=37,
        replayed=True,
        replay_signature='two',
        first_failure=fingerprint(pm.first_failure(text)),
        reproduced_failure=True,
        waveforms=['ut/results/a/dut.fst'],
        evidence_context={'clock_data': deepcopy(trace)},
    )
    monkeypatch.setattr(pm, 'signed_wave_context', lambda *args: trace)
    monkeypatch.setattr(pm, '_unknown_clock', lambda *args: False)
    return run, case


def test_signed_case_reopened(monkeypatch, tmp_path):
    run, case = signed_fixture(monkeypatch)
    o = pm.verify_premise(tmp_path, 'ut', 'demo', run, case, check())
    assert o['status'] == 'contradicted' and o['evidence'] == 'signed_original'
    assert o['replay_signature'] == 'two' and o['first_failure'] == case['first_failure']
    case['evidence_context'] = {}
    assert pm.verify_premise(tmp_path, 'ut', 'demo', run, case, check())['gaps'] == ['missing_waveform']


@pytest.mark.parametrize(
    'key,value',
    [
        ('first_failure', 'other'),
        ('reproduced_failure', False),
        ('nodeid', 'different'),
        ('seed', 38),
        ('waveforms', ['ut/results/a/unbound.fst']),
        ('original_signature', 'stale'),
        ('replay_signature', None),
        ('replay_signature', 'one'),
    ],
)
def test_unbound_anchors_rejected(monkeypatch, tmp_path, key, value):
    run, case = signed_fixture(monkeypatch)
    case[key] = value
    with pytest.raises(ValueError):
        pm.verify_premise(tmp_path, 'ut', 'demo', run, case, check())


def test_self_rehashed_tamper_rejected(monkeypatch, tmp_path):
    run, case = signed_fixture(monkeypatch)
    fake = case['evidence_context']['clock_data']
    fake['io_delta']['hit'][3] = [3, 1]
    stamp(fake)
    with pytest.raises(ValueError, match='signed observation'):
        pm.verify_premise(tmp_path, 'ut', 'demo', run, case, check())


def test_unknown_raw_clock_invalidates_sequence(monkeypatch, tmp_path):
    run, case = signed_fixture(monkeypatch)
    monkeypatch.setattr(pm, '_unknown_clock', lambda *args: True)
    actual = pm.verify_premise(tmp_path, 'ut', 'demo', run, case, check())
    assert actual['gaps'] == ['unknown_clock_before_boundary']
    assert actual['samples'] == [] and actual['event'] is None and actual['status'] == 'unresolved'


@pytest.mark.parametrize('bad_time,unknown', [(0, True), (7, True), (8, False), (11, False)])
def test_only_clock_through_boundary_inspected(monkeypatch, tmp_path, bad_time, unknown):
    from types import SimpleNamespace as NS
    import toffee_ut.simulation.waveform as wf

    pywellen = pytest.importorskip('pywellen')
    fake = NS(full_name='top.demo.clk', bitwidth=1, tv=[(0, 0), (bad_time, 'X')])
    context = frame()
    context['provenance'] = dict(waveform='wf.fst')
    monkeypatch.setattr(pywellen, 'Waveform', lambda name: NS(all_vars=lambda: [fake]))
    monkeypatch.setattr(wf, 'waveform_revision', lambda *args: ('wf.fst', 'sig'))
    assert pm._unknown_clock(tmp_path, 'ut', {}, context, 3) == unknown
