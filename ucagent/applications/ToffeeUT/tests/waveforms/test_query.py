"""Physical four-state traces exercise reader selection, exact HDL names and event searches."""

import shutil
import subprocess
import sys
from unittest.mock import Mock

import pytest

from ucagent import Config
from toffee_ut.waveforms.query import WaveQuery, read_waveform_capture
from toffee_ut.waveforms.readers import WaveformUnavailable, configured_readers, reader_scope


@pytest.fixture(params=['vcd', 'fst'])
def capture(tmp_path, request):
    """Create a trace with two independent array elements, nonstandard ranges and quiet tails."""
    path = tmp_path / 'signals.vcd'
    path.write_text('''$timescale 1ps $end
$scope module T $end
$var wire 1 ! clk $end
$var wire 4 " asc [0:3] $end
$var wire 4 % result [-1:-4] $end
$var wire 130 & wide [129:0] $end
$var wire 4 A fifo[1][0] [7:4] $end
$var wire 4 B fifo[1][1] [7:4] $end
$var wire 1 C bits [2] $end
$var wire 1 D bits [3] $end
$upscope $end
$enddefinitions $end
#2
0!
b1010 "
b0000 %
b0 &
b1011 A
b1001 B
0C
1D
#5
1!
b0x1z %
b''' + '1' + '0' * 129 + ''' &
1C
#10
0!
b01zz %
#15
1!
b1001 %
#20
0!
#30
1!
#40
''')
    if request.param == 'vcd':
        return path
    if not shutil.which('vcd2fst'):
        pytest.skip('FST sample creation requires vcd2fst')
    subprocess.run(['vcd2fst', str(path), str(path.with_suffix('.fst'))], check=True)
    return path.with_suffix('.fst')


def order(path, *names):
    """Use the same resolved, format-specific options as the public tool."""
    return configured_readers(Config({'runtime_options': {'ut_waveform_readers': {path.suffix[1:]: list(names)}}}))


@pytest.mark.parametrize('value', ['auto', [], {'fst': []}, {'vcd': 'wavekit'}, {'fst': ['other']},
                                   {'fst': ['pywellen', 'pywellen']}, {'fsdb': ['pywellen']}])
def test_reader_policy_is_closed(value):
    """Reject accidental narrowing, unsupported formats and arbitrary import names."""
    with pytest.raises(ValueError, match='ut_waveform_readers'):
        configured_readers(Config({'runtime_options': {'ut_waveform_readers': value}}))


def test_availability_only_falls_back_at_open(capture, monkeypatch):
    """The same path is retried for missing libraries, never for a bad query or parse failure."""
    import pywellen
    import wavekit

    attr = 'VcdReader' if capture.suffix == '.vcd' else 'FstReader'
    alternate = Mock(wraps=getattr(wavekit, attr))
    monkeypatch.setattr(wavekit, attr, alternate)
    query = WaveQuery(signal_query='T.result')
    original = read_waveform_capture(capture, query)
    with pytest.raises(ValueError):
        read_waveform_capture(capture, WaveQuery(events=[{'signal': 'T.absent', 'event': 'rising'}]))
    with monkeypatch.context() as failed:
        failed.setattr(pywellen, 'Waveform', Mock(side_effect=RuntimeError('bad capture')))
        with pytest.raises(ValueError, match=capture.name):
            read_waveform_capture(capture, query)
    alternate.assert_not_called()
    with reader_scope(order(capture, 'wavekit', 'pywellen')):
        assert read_waveform_capture(capture, query) == original
    alternate.assert_called_once_with(str(capture))
    monkeypatch.setitem(sys.modules, 'pywellen', None)
    with reader_scope(order(capture, 'pywellen')):
        with pytest.raises(WaveformUnavailable):
            read_waveform_capture(capture, query)
    assert read_waveform_capture(capture, query) == original
    assert alternate.call_count == 2
    assert alternate.call_args.args == (str(capture),)


@pytest.mark.parametrize('backend', ['pywellen', 'wavekit'])
def test_exact_hdl_projection_and_statistics(capture, backend):
    """Array words retain their own ranges; an indexed scalar is not an array or a width guess."""
    with reader_scope(order(capture, backend)):
        catalog = read_waveform_capture(capture, WaveQuery(signal_metadata=True))
        assert (catalog['begin_time'], catalog['end_time']) == (2, 40)
        rows = {row['name']: row for row in catalog['signals']}
        assert rows['T.result']['declared_indices'] == [-1, -4]
        assert rows['T.fifo.[1].[0]']['declared_indices'] == [7, 4]
        assert rows['T.bits']['declared_indices'] == [3, 2]
        assert read_waveform_capture(capture, WaveQuery(signal_query='T.asc[1:2]'))['signals'] == [
            {'name': 'T.asc[1:2]', 'width': 2}]
        groups = {'inputs': ['T.asc[1:2]', 'T.bits', 'T.wide[129]'],
                  'outputs': ['T.result[-2:-4]', 'T.fifo.[1].[0][5:4]', 'T.fifo.[1].[1]']}
        result = read_waveform_capture(capture, WaveQuery(signal_groups=groups, begin_time=6, end_time=15, statistics=True))
        assert [row['time'] for row in result['timeline']] == [6, 10]
        assert result['timeline'][0]['values'] == {'T.asc[1:2]': '01', 'T.bits': '11', 'T.wide[129]': '1',
                                                   'T.result[-2:-4]': 'x1z', 'T.fifo.[1].[0][5:4]': '11',
                                                   'T.fifo.[1].[1]': '1001'}
        assert result['timeline'][1]['values']['T.result[-2:-4]'] == '1zz'
        assert result['statistics']['T.result[-2:-4]'] == {'changes': 1, 'unknown_states': 2}
        for bad in ['T.asc[2:1]', 'T.result[0]', 'T.fifo.[1].[0][3:0]']:
            with pytest.raises(ValueError):
                read_waveform_capture(capture, WaveQuery(signal_query=bad))
        with pytest.raises(ValueError, match='重复'):
            read_waveform_capture(capture, WaveQuery(signal_groups={'inputs': ['T.asc'], 'outputs': ['T.asc[0:3]']},
                                                       begin_time=5, end_time=6))


@pytest.mark.parametrize('backend', ['pywellen', 'wavekit'])
def test_clock_candidates_and_trigger_pages(capture, backend):
    """Align by real edges from recording start, distinguish levels and X/Z, and avoid false certainty."""
    with reader_scope(order(capture, backend)):
        edges = [{'signal': 'T.clk', 'event': 'rising'}]
        page = read_waveform_capture(capture, WaveQuery(events=edges, begin_time=5, event_limit=1))
        assert [r['time'] for r in page['matches']] == [5] and page['next_begin_time'] == 15
        cycle = {'clock_signal': 'T.clk', 'logged_cycle': 0, 'cycle_origin': 1}
        exact = read_waveform_capture(capture, WaveQuery(begin_time=15, cycle=cycle,
            events=[{'signal': 'T.result', 'event': 'equals', 'value': '1001'}]))
        assert exact['status'] == 'candidate_selected' and exact['confirmed'] is False
        assert exact['matches'][0]['time'] == 15 and exact['matches'][0]['clock_occurrence_index'] == 1
        ambiguous = read_waveform_capture(capture, WaveQuery(cycle={**cycle, 'cycle_tolerance': 1}, events=edges))
        assert [m['time'] for m in ambiguous['matches']] == [5, 15, 30]
        assert ambiguous['status'] == 'insufficient_anchor'
        edges = read_waveform_capture(capture, WaveQuery(cycle={**cycle, 'clock_edge': 'falling'}))
        assert edges['matches'][0]['time'] == 20
        result = read_waveform_capture(capture, WaveQuery(events=[{'signal': 'T.result', 'event': 'unknown'},
            {'signal': 'T.result[-4]', 'event': 'rising'}, {'signal': 'T.clk', 'event': 'falling'}]))
        assert [m['time'] for m in result['matches']] == [5, 10, 20]  # z -> 1 at 15 is not a rising edge.
        with pytest.raises(ValueError, match='bit'):
            read_waveform_capture(capture, WaveQuery(events=[{'signal': 'T.result', 'event': 'falling'}]))


def test_search_reaches_beyond_an_observation_page(tmp_path):
    """A rare event beyond 512 clock transitions remains discoverable."""
    path = tmp_path / 'long.vcd'
    path.write_text('$timescale 1ns $end\n$scope module T $end\n$var wire 1 ! clk $end\n'
                    '$var wire 1 % error $end\n$upscope $end\n$enddefinitions $end\n#0\n0!\n0%\n'
                    + ''.join(f'#{n}\n{n % 2}!\n' for n in range(1, 602)) + '1%\n#610\n')
    groups = {'inputs': ['T.clk'], 'outputs': ['T.error']}
    with pytest.raises(ValueError, match='512'):
        read_waveform_capture(path, WaveQuery(signal_groups=groups, begin_time=0, end_time=611))
    search = WaveQuery(signal_groups=groups, events=[{'signal': 'T.error', 'event': 'change'}],
                       cycle={'clock_signal': 'T.clk', 'logged_cycle': 300})
    assert read_waveform_capture(path, search)['matches'][0]['time'] == 601
