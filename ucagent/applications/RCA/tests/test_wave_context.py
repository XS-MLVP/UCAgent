"""Round trip sampled bus evidence, especially missing and always-low inputs."""
from copy import deepcopy
import hashlib
import json

import pytest

from rca.claim_review.cycle_trace import cycle_trace
from rca.claim_review.wave_context import read_wave_context, signed_wave_context, decode_wave_context
from rca.validation import fingerprint

Waveform = pytest.importorskip('pywellen').Waveform


@pytest.fixture
def trace_file(tmp_path):
    path = tmp_path / 'trace.vcd'
    path.write_text("""$scope module Fabric $end
$var wire 1 a clk $end
$var wire 1 b io_valid $end
$var wire 1 c reset $end
$var wire 1 d io_gate $end
$var wire 8 e addr $end
$var wire 3 f lane $end
$var wire 1 g late $end
$var wire 1 h missing $end
$var wire 1 i always_high $end
$upscope $end
$enddefinitions $end
#0
0a
0b
1c
0d
b00000000 e
b01x f
1i
#3
1a
#4
0a
0c
1b
#6
b11111111 e
#7
1a
b00000001 e
b01z f
#8
0a
0b
b00000011 e
#9
b00000000 e
#10
1a
0g
#12
0a
#16
1a
1b
#17
0a
0b
#24
1a
b011 f
#25
0a
1d
""")
    return path


def reference(path, encoded):
    scope = encoded['scope'] + '.'
    keys = [encoded['clock'], *encoded['io_delta']]
    record = cycle_trace(Waveform(str(path)), scope + keys[0], [scope + name for name in keys[1:]],
                         start=encoded['start'], count=encoded['edges'])
    record['paths'] = {name.removeprefix(scope): name for name in record['paths']}
    for row in record['rows']:
        for phase in ('before', 'settled'):
            row[phase] = {name.removeprefix(scope): v for name, v in row[phase].items()}
    return record


def test_zero_is_observed_data_and_unknown_is_not_zero(trace_file):
    packet = read_wave_context(trace_file, 'Fabric', clock='clk')
    assert packet['wave_sha256'] == hashlib.sha256(trace_file.read_bytes()).hexdigest()
    assert packet['times'] == [3, 7, 10, 16, 24]
    assert packet['widths']['addr'] == 8
    assert set(packet['directions'].values()) == {'Unknown'}
    assert packet['directions'].keys() == packet['widths'].keys()
    s = packet['io_delta']
    assert len(s) == 8
    assert s['io_gate'] == [[0, 0]]
    assert s['always_high'] == [[0, 1]]
    assert s['reset'] == [[0, 1], [1, 0]]
    assert s['io_valid'] == [[0, 0], [1, 1], [2, 0], [3, 0, 1], [4, 0]]
    assert s['addr'] == [[0, 0], [1, 255, 1], [2, 0]]
    assert s['lane'] == [[0, '01x'], [1, '01x', '01z'], [4, '01z', 3]]
    assert s['late'] == [[0, None], [2, None, 0]]
    assert s['missing'] == [[0, None]]
    assert decode_wave_context(json.loads(json.dumps(packet))) == reference(trace_file, packet)


@pytest.mark.parametrize('start,count', [(0, 1), (1, 2), (2, None), (4, 12)])
def test_window_has_its_own_explicit_initial_samples(trace_file, start, count):
    names = ['reset', 'io_valid', 'io_gate', 'addr', 'lane', 'late']
    packet = read_wave_context(trace_file, 'Fabric', clock='clk', signals=names, start=start, count=count)
    assert packet['edges'] == min(count or 5, 5 - start)
    assert set(packet['io_delta']) == set(names)
    assert all(events[0][0] == start for events in packet['io_delta'].values())
    assert decode_wave_context(packet) == reference(trace_file, packet)


def test_reject_ambiguous_scope(tmp_path):
    path = tmp_path / 'twins.vcd'
    vcd = []
    for parent, a, b in [('north', 'a', 'b'), ('south', 'c', 'd')]:
        vcd.extend([f'$scope module {parent} $end', '$scope module Core $end',
                    f'$var wire 1 {a} clock $end', f'$var wire 1 {b} io_fire $end',
                    '$upscope $end', '$upscope $end'])
    path.write_text('\n'.join(vcd + ['$enddefinitions $end', '#0', '0a', '0c', '0b', '1d', '#1', '1a', '1c']) + '\n')
    with pytest.raises(ValueError, match='unique full scope'):
        read_wave_context(path, 'Core')
    for scope, fire in [('north.Core', 0), ('south.Core', 1)]:
        packet = read_wave_context(path, 'Core', scope=scope)
        assert packet['io_delta'] == {'io_fire': [[0, fire]]}


@pytest.mark.parametrize('options', [
    dict(start=-1), dict(count=0), dict(start=5), dict(start=True),
    dict(signals=['undeclared']), dict(signals=[]), dict(signals='io_gate'), dict(scope='other'),
])
def test_bad_selection_fails_explicitly(trace_file, options):
    with pytest.raises(ValueError):
        read_wave_context(trace_file, 'Fabric', clock='clk', **options)


def test_clock_must_be_one_bit(trace_file):
    with pytest.raises(ValueError, match='one-bit clock'):
        read_wave_context(trace_file, 'Fabric', clock='addr')


def test_descendants_use_only_selected_parent_clock(tmp_path):
    path = tmp_path / 'children.vcd'
    path.write_text("""$scope module Fabric $end
$var wire 1 a clock $end
$var wire 1 b fire $end
$scope module left $end
$scope module queue $end
$var wire 1 c fire $end
$upscope $end
$upscope $end
$scope module right $end
$var wire 1 d fire $end
$upscope $end
$upscope $end
$scope module FabricOther $end
$var wire 1 e secret $end
$upscope $end
$enddefinitions $end
#0
0a
0b
0c
1d
1e
#2
1a
1c
#3
0a
0d
#4
1a
""")
    assert set(read_wave_context(path, 'Fabric')['io_delta']) == {'fire'}
    keys = ['fire', 'left.queue.fire', 'right.fire']
    ctx = read_wave_context(path, 'Fabric', signals=keys)
    assert ctx['times'] == [2, 4]
    assert ctx['io_delta'] == {'fire': [[0, 0]], 'left.queue.fire': [[0, 0, 1]],
                               'right.fire': [[0, 1], [1, 0]]}
    assert decode_wave_context(ctx) == reference(path, ctx)
    for bad in ('FabricOther.secret', 'left.fire', '..secret', 'right.*', 'left..queue.fire'):
        with pytest.raises(ValueError):
            read_wave_context(path, 'Fabric', signals=['fire', bad])


def test_missing_pin_or_first_sample_is_not_evidence(trace_file):
    packet = read_wave_context(trace_file, 'Fabric', clock='clk')
    packet['io_delta'].pop('io_gate')
    with pytest.raises(ValueError, match='checksum'):
        decode_wave_context(packet)
    packet.pop('context_sha256')
    with pytest.raises(ValueError, match='inventory'):
        decode_wave_context(dict(packet, context_sha256=fingerprint(packet)))
    packet['io_delta']['io_gate'] = [[1, 0]]
    with pytest.raises(ValueError, match='initial|first'):
        decode_wave_context(dict(packet, context_sha256=fingerprint(packet)))


def test_signed_case_binding(tmp_path, trace_file, monkeypatch):
    from toffee_ut.simulation import waveform
    from toffee_ut.workspace.paths import file_revision

    monkeypatch.setattr(waveform, 'project_layout', lambda *a: {'export_name': 'Fabric','root': project,'dut':'Fabric'})
    project = tmp_path / 'ut'
    rel = 'results/run/sample.vcd'
    path = project / rel
    path.parent.mkdir(parents=True)
    trace_file.rename(path)
    identity = {'class': 'DUTFabric', 'source': str(project/'dut/Fabric/__init__.py')}
    wave = {'native_dut': identity, 'path': rel}
    node = 'tests/test_bus.py::test_accept'
    row = dict(selftest=False, native_duts=[identity], waveforms=[wave])
    record = dict(dut='Fabric', signature='s1', seed=91, run='results/run',
                  waveforms={rel: list(file_revision(path))})
    checked = {'record': record, 'cases': {'cases': {node: row}}}
    args = tmp_path, 'ut', 'Fabric', checked, node
    packet = signed_wave_context(*args, clock='clk')
    assert packet['provenance'] == dict(nodeid=node, run_signature='s1', seed=91, waveform=rel)
    assert decode_wave_context(packet) == reference(path, packet)
    with pytest.raises(ValueError, match='另一个 DUT'):
        signed_wave_context(tmp_path, 'ut', 'Other', checked, node, clock='clk')
    with pytest.raises(ValueError, match='未知节点'):
        signed_wave_context(tmp_path, 'ut', 'Fabric', checked, 'other', clock='clk')
    row['waveforms'].append(deepcopy(wave))
    with pytest.raises(ValueError, match='Select one'):
        signed_wave_context(*args, clock='clk')
    row['waveforms'].pop()
    path.write_text(path.read_text() + '#26\n1a\n')
    with pytest.raises(ValueError, match='被改动'):
        signed_wave_context(*args, clock='clk')
