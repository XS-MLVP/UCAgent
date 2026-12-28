"""Check edge counting and strict temporal sampling on indexed histories."""

import pytest

from toffee_ut.waveforms.cycles import sample_cycles
from toffee_ut.waveforms.signals import Signal, Trace


@pytest.fixture
def traces():
    """Include a cancelled edge, unknown transitions and repeated writes at a real edge."""
    return {
        'clk': Trace(Signal('clk', 1, object()), [(0, 0), (2, 1), (2, 0), (5, 1), (10, 0),
                                                  (11, 'x'), (12, 1), (13, 0), (15, 1), (20, 0), (25, 1)]),
        'bus': Trace(Signal('bus', 2, object()), [(0, '01'), (5, '10'), (5, 'xz'), (14, '11'), (25, '00')]),
    }


def test_same_tick_phases_and_clock_edges(traces, monkeypatch):
    """Use only the last state of a tick, without random time lookups per sample."""
    monkeypatch.setattr(Trace, 'at', lambda *_: pytest.fail('random lookup'))
    pre = list(sample_cycles(traces, 'clk'))
    assert [(row['time'], row['values']) for row in pre] == [
        (5, {'clk': '0', 'bus': '01'}), (15, {'clk': '0', 'bus': '11'}), (25, {'clk': '0', 'bus': '11'})]
    post = list(sample_cycles(traces, 'clk', sample_phase='post_edge', first=0, last=25))
    assert [row['values']['bus'] for row in post] == ['xz', '11', '00']
    assert all(row['values']['clk'] == '1' for row in post)
    falling = list(sample_cycles(traces, 'clk', clock_edge='falling', last=19))
    assert [row['time'] for row in falling] == [10, 13]


def test_origin_and_half_open_window(traces):
    """Count edges before applying the requested log-cycle interval."""
    rows = sample_cycles(traces, 'clk', cycle_origin=1, start_cycle=-1, end_cycle=1)
    assert [(row['cycle'], row['time']) for row in rows] == [(-1, 5), (0, 15)]
    assert [row['time'] for row in sample_cycles(traces, 'clk', cycle_origin=1, start_cycle=1)] == [25]


def test_no_predecessor(traces):
    """A state first written at the edge is valid only for post-edge sampling."""
    traces['bus'] = Trace(traces['bus'].signal, [(5, '10')])
    with pytest.raises(ValueError, match='bus.*5.*初始值'):
        list(sample_cycles(traces, 'clk'))
    assert next(sample_cycles(traces, 'clk', sample_phase='post_edge'))['values']['bus'] == '10'
    assert next(sample_cycles(traces, 'clk', start_cycle=1))['values']['bus'] == '10'


@pytest.mark.parametrize('name', ['missing', 'bus'])
def test_invalid_clock(traces, name):
    """A missing or multi-bit clock cannot define a cycle domain."""
    with pytest.raises(ValueError, match='clock_signal'):
        list(sample_cycles(traces, name))
