"""Ready/valid accounting from actual waveforms, independent of DUT-specific names."""
import hashlib

import pytest

from rca.claim_review.transactions import TransactionCheck, analyze

pytest.importorskip('pywellen')

ROLES = ('clock', 'reset', 'req_valid', 'req_ready', 'resp_valid', 'resp_ready')


def run(tmp_path, samples, *, wide=None, at_edge=None, **override):
    """Emit pre-edge values in reset/request/response order, followed by each rising edge."""
    vcd = ['$scope module port $end']
    for name in ROLES:
        vcd.append(f'$var wire {2 if name == wide else 1} {name} {name} $end')
    vcd.extend(['$upscope $end', '$enddefinitions $end'])
    for i, sample in enumerate(samples):
        vcd.append(f'#{2*i}')
        for name, value in zip(ROLES, '0'+sample, strict=True):
            vcd.append(f'b0{value} {name}' if name == wide else value+name)
        vcd.extend([f'#{2*i+1}', (at_edge or {}).get(i, '1clock')])
    path = tmp_path/'test.vcd'
    path.write_text('\n'.join(vcd)+'\n')
    fields = {name:'port.'+name for name in ROLES}
    check = TransactionCheck(waveform=path.name, **(fields | override))
    result = analyze(path, check)
    assert result['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def test_held_valid_is_not_an_extra_transfer(tmp_path):
    result = run(tmp_path, ['11111', '01100', '01100', '00010', '00011'])
    assert result['request_times'] == [3, 5]
    assert result['response_valid_times'] == [7, 9]
    assert result['response_times'] == [9]
    assert result['unmatched_response_times'] == []
    assert result['pending'] == 1 and result['status'] == 'pending'


def test_same_edge_is_legal_but_later_request_cannot_repair_a_prefix(tmp_path):
    result = run(tmp_path, ['00000', '11111'], reset_active_low=True)
    assert result['status'] == 'balanced'
    reverse = run(tmp_path, ['10000', '00011', '01100'])
    assert reverse['requests'] == reverse['responses'] == 1
    assert reverse['status'] == 'unmatched_response'
    assert reverse['unmatched_response_times'] == [3]
    assert reverse['pending'] == 1


def test_edge_updates_do_not_count_as_transfers(tmp_path):
    observed = run(tmp_path, ['10000', '01110'], at_edge={1:'1clock\n0req_valid\n1resp_ready'})
    assert observed['request_times'] == [3] and not observed['response_times']
    assert observed['pending'] == 1


def test_unknown_clock_after_reset_can_hide_a_request(tmp_path):
    result = run(tmp_path, ['10000', '01100', '00011'], at_edge={1:'xclock'})
    assert result['unknown_clock_times'] == [3]
    assert result['status'] == 'inconclusive' and not result['unmatched_response_times']


def test_reset_flushes_without_counting_transfers(tmp_path):
    result = run(tmp_path, ['00011', '1xxxx', '01100', '11111', '00011'])
    assert result['request_times'] == [5]
    assert result['cleared_by_reset'] == 1
    assert result['unmatched_response_times'] == [9]


@pytest.mark.parametrize('samples', [
    ['00011'], ['10000'], ['10000','0x100','00011'],
    ['10000','01x00','00011'], ['10000','x0000','00011'], ['10000','0001x']
])
def test_no_baseline_or_unknown_transfers_are_inconclusive(tmp_path, samples):
    result = run(tmp_path, samples)
    assert result['status'] == 'inconclusive' and result['gaps']
    assert result['pending'] is None and result['unmatched_response_times'] == []


def test_idle_unknown_ready_cannot_hide_a_real_extra_transfer(tmp_path):
    result = run(tmp_path, ['10000', '00x0x'] + ['00000']*64 + ['00011'])
    assert result['unmatched_response_times'] == [133]
    assert result['edges'] == 67


@pytest.mark.parametrize('override', [
    {'wide':'req_valid'}, {'resp_ready':'resp_valid'}, {'req_valid':'port.missing'}
])
def test_require_distinct_scalar_channels(tmp_path, override):
    with pytest.raises(ValueError):
        run(tmp_path, ['10000','01111'], **override)


VALID_PINS = ROLES[:-1]
PINS = {key: 'port.' + key for key in VALID_PINS}
PORTS = 'input wire clock, reset, req_valid, output logic req_ready, resp_valid'


def valid_only(tmp_path, samples, *, delay=1, ports=PORTS, ready_in_wave=False, at_edge=None,
               signed=True, wrong_hash=False, alias=False, **override):
    """A hand-authored trace and the exact top-header digest passed by signed CASE intake."""
    vcd = ['$scope module port $end']
    for name in VALID_PINS:
        code = 'req_valid' if alias and name == 'resp_valid' else name
        vcd.append(f'$var wire 1 {code} {name} $end')
    if ready_in_wave:
        vcd.append('$var wire 1 extra resp_ready $end')
    vcd.extend(['$upscope $end', '$enddefinitions $end'])
    for i, sample in enumerate(samples):
        vcd.append(f'#{2*i}')
        for name, value in zip(VALID_PINS, '0' + sample, strict=True):
            if not (alias and name == 'resp_valid'):
                vcd.append(value + name)
        vcd.extend([f'#{2*i+1}', (at_edge or {}).get(i, '1clock')])
    wave, rtl = tmp_path / 'case.vcd', tmp_path / 'port.sv'
    wave.write_text('\n'.join(vcd) + '\n')
    rtl.write_text(f'module port({ports});\nendmodule\n')
    digest = hashlib.sha256(rtl.read_bytes()).hexdigest()
    record = dict(dut='port', source_after={'workspace:port.sv': 'bad' if wrong_hash else digest})
    check = TransactionCheck(waveform=wave.name, response_mode='valid_only', response_delay=delay,
                             **(PINS | override))
    if not signed:
        return analyze(wave, check)
    return analyze(wave, check, workspace=tmp_path, dut='port', run={'record': record},
                   case={'signed_rtl': ['port.sv']})


def test_legacy_signed_request_bytes_and_ready_handshakes_unchanged(tmp_path):
    from rca.claim_review import AuditPlan
    old = dict(waveform='case.vcd', **PINS, resp_ready='port.resp_ready', reset_active_low=False)
    legacy = TransactionCheck(**old)
    assert legacy.response_mode == 'ready_valid'
    assert legacy.model_dump() == old
    plan = AuditPlan(review_id='audit', specifications=['spec.md'], transactions={'case': old})
    assert plan.model_dump(mode='json')['transactions']['case'] == old
    current = TransactionCheck(waveform='case.vcd', response_mode='valid_only', response_delay=1, **PINS)
    assert TransactionCheck.model_validate_json(current.model_dump_json()) == current
    result = run(tmp_path, ['10000', '01110', '00011'])
    assert result['status'] == 'balanced'
    assert result['response_valid_times'] == [3, 5] and result['response_times'] == [5]
    assert result.keys() == {
        'status', 'gaps', 'requests', 'responses', 'request_times', 'response_times', 'response_valid_times',
        'unmatched_response_times', 'pending', 'cleared_by_reset', 'reset_times', 'unknown_times',
        'unknown_clock_times', 'waveform', 'paths', 'sha256', 'edges'}


@pytest.mark.parametrize('options', [
    {}, {'response_mode': 'valid_only'}, {'response_delay': 1, 'resp_ready': 'port.resp_ready'},
    {'response_mode': 'valid_only', 'response_delay': 1, 'resp_ready': "1'b1"},
    {'response_mode': 'valid_only', 'response_delay': 1, 'resp_ready': 'port.clock'},
    {'response_mode': 'valid_only', 'response_delay': -1},
    {'response_mode': 'valid_only', 'response_delay': True},
])
def test_valid_only_requires_explicit_mode_and_integer_latency(options):
    with pytest.raises(ValueError):
        TransactionCheck(waveform='case.vcd', **PINS, **options)


def test_valid_only_blocked_request_followed_by_extra_response(tmp_path):
    r = valid_only(tmp_path, ['0xx1', '1xxx', '0110', '0101', '0101'])
    assert r['status'] == 'unmatched_response'
    assert r['requests'] == 1 and r['request_times'] == [5]
    assert r['responses'] == 2 and r['response_valid_times'] == [7, 9]
    assert r['matched_request_response_times'] == [[5, 7]]
    assert r['unmatched_response_times'] == [9]
    assert r['response_handshake_times'] is None and not r['interface']['response_ready_pin']
    assert r['unexpected_response_samples'] == [dict(cycle=4, time=9, request_time=7,
                                                      request_cycle=3, req_valid=1, req_ready=0)]
    assert len(r['paths']) == 5 and 'port.resp_ready' not in r['paths']


def test_only_pre_edge_values_and_consecutive_valid_pulses_count(tmp_path):
    r = valid_only(tmp_path, ['1000', '0110', '0111', '0001'], at_edge={2: '1clock\n0resp_valid\n0req_ready'})
    assert r['matched_request_response_times'] == [[3, 5], [5, 7]]
    assert r['status'] == 'balanced' and r['pending'] == 0
    zero = valid_only(tmp_path, ['1000', '0111'], delay=0)
    assert zero['matched_request_response_times'] == [[3, 3]]
    assert zero['status'] == 'balanced'


def test_two_edge_latency_counts_only_post_reset_transfers(tmp_path):
    r = valid_only(tmp_path, ['0001', '1000', '0110', '00x0', '0x01'], delay=2)
    assert r['matched_request_response_times'] == [[5, 9]] and r['status'] == 'balanced'
    assert r['request_times'] == [5] and r['response_valid_times'] == [9]


@pytest.mark.parametrize('schema', [4, 5, 6])
def test_valid_only_never_reinterprets_a_legacy_plan(tmp_path, schema):
    from rca.claim_review import AuditPlan, inventory
    check = TransactionCheck(waveform='test.vcd', response_mode='valid_only', response_delay=1, **PINS)
    plan = AuditPlan(review_id='case', cases=['example'], waveforms=True, specifications=['spec.md'],
                     transactions={'example': check})
    with pytest.raises(ValueError, match='schema 7'):
        inventory(tmp_path, 'ut_project', 'test', plan, schema=schema)


@pytest.mark.parametrize('samples,missing,unexpected', [
    (['1000', '0111', '0000'], [[3, 5]], [3]),
    (['1000', '0110', '0000', '0001'], [[3, 5]], [7]),
    (['1000', '0110', '0000'], [[3, 5]], []),
])
def test_wrong_latency_does_not_establish_an_extra_transfer(tmp_path, samples, missing, unexpected):
    r = valid_only(tmp_path, samples)
    assert r['status'] == 'latency_mismatch' and not r['unmatched_response_times']
    assert r['missing_request_due_times'] == missing
    assert [e['time'] for e in r['unexpected_response_samples']] == unexpected


def test_reset_epoch_and_truncated_end_are_not_missing_responses(tmp_path):
    r = valid_only(tmp_path, ['1111', '0xxx', '1110', '0xxx', '1110'], delay=2, reset_active_low=True)
    assert r['status'] == 'pending' and r['pending'] == r['cleared_by_reset'] == 1
    assert r['request_times'] == [5, 9] and not r['missing_request_due_times']
    r = valid_only(tmp_path, ['1000', '0110', '1000', '0001'], delay=2)
    assert r['unexpected_response_samples'] == [dict(cycle=3, time=7)]
    assert r['cleared_by_reset'] == 1 and r['status'] == 'unmatched_response'


@pytest.mark.parametrize('samples,change', [
    (['0001'], {}), (['1000'], {}), (['1000', '01x0', '0001'], {}),
    (['1000', '010x', '0001'], {}), (['1000', 'x000', '0001'], {}),
    (['1000', '0100', '0001'], {1: 'xclock'}),
])
def test_uncertain_valid_only_trace_does_not_prove_transfer(tmp_path, samples, change):
    r = valid_only(tmp_path, samples, at_edge=change)
    assert r['status'] == 'inconclusive' and r['pending'] is None
    assert not r['unmatched_response_times'] and not r['unexpected_response_samples']


@pytest.mark.parametrize('override', [
    {'ports': PORTS + ', input resp_ready'}, {'ports': PORTS + ', input sink_ready'},
    {'ports': PORTS + ', input resp_stall'}, {'ports': PORTS + ', input respAck'},
    {'ports': PORTS + ', output resp_ready'}, {'ready_in_wave': True}, {'alias': True},
    {'ports': PORTS.replace('output logic', 'input')},
    {'ports': PORTS.replace('output logic', 'output logic [1:0]')},
    {'ports': PORTS + ', inout sink'}, {'ports': PORTS + ', \x60OTHER'},
    {'signed': False}, {'wrong_hash': True}, {'req_ready': 'port.resp_valid'},
])
def test_valid_only_needs_a_bound_output_without_hidden_backpressure(tmp_path, override):
    with pytest.raises(ValueError):
        valid_only(tmp_path, ['1000', '0110', '0001'], **override)
