"""Use a second DUT vocabulary and perturb exactly one independent input event."""

from copy import deepcopy
import pytest
from rca.claim_review.isolation import IsolationCheck, compare_events, _original_event, matching_effect


def test_interference_and_original_observation_must_share_a_pair():
    a = dict(target=[6, 4], requests=[[8, 4], [13, 4]], original=1, interference=True)
    b = dict(target=[7, 4], requests=[[8, 4], [13, 4]], original=0, interference=False)
    with pytest.raises(ValueError, match='No reference'):
        matching_effect([a], -1, 0)
    assert not matching_effect([a, b], -1, 0)
    assert not matching_effect([dict(b, original=1, interference=True), b], -1, 0)
    assert matching_effect([a, dict(b, interference=True)], -1, 0)
    assert matching_effect([a, b], -2, 1)


@pytest.fixture
def events():
    cfg = IsolationCheck(
        workspace='diag',
        run='results/run',
        pairs=[dict(reference='ref', perturbation='add')],
        clock='clk',
        reset='rst',
        event_valid='release',
        event_key='addr',
        request_valid='valid',
        request_ready='ready',
        request_key='key',
        response_valid='out',
        response_value='value',
        key_shift=2,
    )
    inputs = ['rst', 'release', 'addr', 'valid', 'key', 'enable']
    a = [
        dict(
            time=i * 2,
            cycle=i,
            before=dict(
                rst=int(i == 0),
                release=int(i == 1),
                addr=16 if i == 1 else 0,
                valid=int(i in (3, 6)),
                ready=1,
                key=16,
                enable=1,
            ),
            settled=dict(out=int(i in (3, 6)), value=int(i == 6)),
        )
        for i in range(8)
    ]
    b = deepcopy(a)
    b[2]['before'].update(release=1, addr=24)
    b[6]['settled']['value'] = 0
    return a, b, inputs, cfg


def test_counterfactual_uses_valid_window(events):
    a, b, inputs, cfg = events
    assert _original_event(a, cfg) == (-2, 1)
    assert compare_events(a, b, inputs, cfg)['interference']
    b[6]['settled']['value'] = 1
    assert not compare_events(a, b, inputs, cfg)['interference']


@pytest.mark.parametrize(
    'index,phase,field,value',
    [
        (0, 'before', 'rst', 0),
        (1, 'before', 'enable', 0),
        (2, 'before', 'addr', 17),
        (3, 'before', 'ready', 0),
        (4, 'before', 'rst', 1),
        (5, 'before', 'valid', None),
        (6, 'settled', 'out', 0),
        (6, 'settled', 'value', None),
        (2, 'before', 'release', 0),
        (5, 'before', 'release', 1),
        (1, 'before', 'addr', 12),
        (6, 'before', 'key', 12),
    ],
)
def test_reject_ambiguous_or_confounded_effect(events, index, phase, field, value):
    a, b, inputs, cfg = events
    b[index][phase][field] = value
    with pytest.raises(ValueError):
        compare_events(a, b, inputs, cfg)


def test_reject_unrelated_original(events):
    a, b, inputs, cfg = events
    a[1]['before']['addr'] = 32
    with pytest.raises(ValueError, match='relation'):
        _original_event(a, cfg)
    with pytest.raises(ValueError, match='windows'):
        compare_events(a[:-1], b, inputs, cfg)
