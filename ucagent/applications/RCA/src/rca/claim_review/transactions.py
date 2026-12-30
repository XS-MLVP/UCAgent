"""Account for handshakes and fixed-latency valid-only outputs at sampled rising edges."""
import hashlib
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator
from toffee_ut.workspace.paths import cached_digest, direct_path, file_revision, local_path

from .cycle_trace import cycle_trace


class TransactionCheck(BaseModel):
    """Sample after reset. A valid_only output has a fixed delay in rising edges.

    That mode requires a signed flat DUT with matching req/request and resp/response
    port prefixes and no ambiguous backpressure. It cannot infer a delay from a trace.
    """
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True, str_min_length=1)

    waveform: str
    clock: str
    reset: str
    req_valid: str
    req_ready: str
    resp_valid: str
    resp_ready: str | None = None
    reset_active_low: bool = False
    response_mode: Literal['ready_valid', 'valid_only'] = 'ready_valid'
    response_delay: int | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def _contract(self):
        if self.response_mode == 'valid_only':
            if self.resp_ready is not None or self.response_delay is None:
                raise ValueError('valid_only requires an explicit response_delay and no resp_ready')
        elif self.resp_ready is None or self.response_delay is not None:
            raise ValueError('ready_valid requires resp_ready and does not assume a fixed delay')
        return self

    @model_serializer(mode='wrap')
    def _serialize(self, handler):
        fields = handler(self)
        # The nested plan's serialized bytes are part of pre-existing signed bindings.
        if self.response_mode == 'ready_valid':
            fields.pop('response_mode', None)
            fields.pop('response_delay', None)
        return fields


def _fire(valid, ready):
    """One low input rules out a transfer even if the other is X or Z."""
    if valid == 0 or ready == 0:
        return False
    return True if valid == ready == 1 else None


def _count(rows, check, unknown_clocks):
    # A later request cannot justify an earlier transfer. Both can fire on one edge.
    requests, responses, offered, extra, resets = [], [], [], [], []
    unknown = []
    pending = discarded = 0
    for row in rows:
        time, before = row['time'], row['before']
        reset = before[check.reset]
        if reset == int(not check.reset_active_low):
            discarded += pending
            pending = 0
            resets.append(time)
            continue
        if not resets:
            continue
        if reset not in (0, 1):
            unknown.append(time)
            continue
        req = _fire(before[check.req_valid], before[check.req_ready])
        resp = _fire(before[check.resp_valid], before[check.resp_ready])
        if req is None or resp is None:
            unknown.append(time)
        if before[check.resp_valid] == 1:
            offered.append(time)
        if req:
            requests.append(time)
            pending += 1
        if resp:
            responses.append(time)
            if pending:
                pending -= 1
            else:
                extra.append(time)

    gaps = []
    if not resets:
        gaps.append('No sampled reset establishes an empty initial queue')
    elif any(t > resets[0] for t in unknown_clocks):
        gaps.append('Unknown clock transitions after reset')
    if unknown:
        gaps.append('Unknown reset or indeterminate handshake')
    if not gaps and not requests and not responses:
        gaps.append('No transfers after reset')
    # Partial counts can explain a gap, but cannot prove an unmatched response.
    if gaps:
        status, pending, discarded, extra = 'inconclusive', None, None, []
    elif extra:
        status = 'unmatched_response'
    elif pending:
        status = 'pending'
    else:
        status = 'balanced'
    return dict(status=status, gaps=gaps, requests=len(requests), responses=len(responses),
                request_times=requests, response_times=responses, response_valid_times=offered,
                unmatched_response_times=extra, pending=pending, cleared_by_reset=discarded,
                reset_times=resets, unknown_times=unknown, unknown_clock_times=unknown_clocks)


def _valid_only_ports(workspace, dut, run, case, paths, wave, check):
    """Require a signed, flat ANSI top. An omitted trace signal cannot prove absence."""
    if not workspace or not dut or not run or not case or run['record']['dut'] != dut:
        raise ValueError('valid_only requires the signed DUT source and CASE')
    tops = [name for name in case['signed_rtl'] if Path(name).stem == dut]
    if len(tops) != 1:
        raise ValueError('Select exactly one signed DUT top for valid_only')
    source = direct_path(local_path(workspace, tops[0]))
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if run['record']['source_after'].get('workspace:' + tops[0]) != digest:
        raise ValueError('Changed signed DUT top')
    # Accept a closed subset of ANSI declarations. Reject unknown types, directives,
    # generated port lists and non-ANSI modules rather than infer missing directions.
    text = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', raw.decode(), flags=re.S)
    matches = list(re.finditer(r'\bmodule\s+' + re.escape(dut) + r'\b', text))
    if len(matches) != 1 or re.search(r'\x60(?:include|pragma\s+protect)\b', text):
        raise ValueError('Expected a single self-contained DUT declaration')
    header = re.match(r'\s*\(([^;\x60]*)\)\s*;', text[matches[0].end():])
    if not header:
        raise ValueError('Expected explicit ANSI ports on the signed DUT')
    ports = {}
    direction = None
    for item in header[1].split(','):
        port = re.fullmatch(r'(?:(input|output)\s+(?:wire\s+)?(?:(?:logic|reg|bit)\s+)?'
                            r'(\[\s*\d+\s*:\s*\d+\s*\]\s*)?)?([A-Za-z_]\w*)', item.strip())
        if not port or port[3] in ports:
            raise ValueError('Unsupported or duplicate ANSI port')
        if port[1]:
            direction, scalar = port[1], not port[2]
        if not direction:
            raise ValueError('Unknown port direction')
        ports[port[3]] = (direction, scalar)

    scope = paths[check.clock].rpartition('.')[0]
    if scope not in (dut, f'TOP.{dut}_top.{dut}'):
        raise ValueError('Select ports in the signed DUT instance')
    pins = {}
    for field in ('clock', 'reset', 'req_valid', 'req_ready', 'resp_valid'):
        prefix, _, leaf = paths[getattr(check, field)].rpartition('.')
        expected = 'output' if field in ('req_ready', 'resp_valid') else 'input'
        if prefix != scope or ports.get(leaf) != (expected, True):
            raise ValueError(f'Wrong DUT port, direction or width for {field}')
        pins[field] = leaf
    channel = re.fullmatch(r'(\w+_)?(resp|response)_valid', pins['resp_valid'])
    if not channel:
        raise ValueError('Expected a named response channel ending in resp_valid or response_valid')
    prefix = channel[1] or ''
    if not any((pins['req_valid'], pins['req_ready']) == (prefix + req + '_valid', prefix + req + '_ready')
               for req in ('req', 'request')):
        raise ValueError('Choose the matching request valid and ready pair')
    # Other ready inputs may be aliases or a shared throttle. Unsupported interfaces
    # need a separate contract; never substitute a constant or infer acceptance.
    resp = prefix + channel[2]
    for name, (direction, _) in ports.items():
        if direction == 'input' and (name.lower().startswith(resp.lower()) or re.search('ready|rdy', name, re.I)):
            raise ValueError(f'Cannot establish valid-only response: possible backpressure on {name}')
    sibling = re.compile(re.escape(resp) + '_?(ready|rdy)', re.I)
    signals = set()
    for v in wave.all_vars():
        if v.full_name.rpartition('.')[0] == scope and sibling.fullmatch(v.name):
            raise ValueError('Response ready is present in the waveform')
        if v.full_name in paths.values():
            signals.add(str(v.signal_id))
    if len(signals) != len(pins) or any(sibling.fullmatch(name) for name in ports):
        raise ValueError('Aliased transaction signals or declared response ready')
    return dict(source=tops[0], sha256=digest, scope=scope, ports=pins, response_ready_pin=False)


def _count_valid_only(rows, check, unknown_clocks):
    """One output sample per valid edge. Keep timing mismatches separate from excess output."""
    delay = check.response_delay
    requests, outputs, resets, unknown = [], [], [], []
    matched, missing, unexpected, excess = [], [], [], []
    due = {}
    credit = discarded = 0
    for cycle, row in enumerate(rows):
        time, before = row['time'], row['before']
        reset = before[check.reset]
        if reset == int(not check.reset_active_low):
            resets.append(time)
            discarded += len(due)
            due.clear()
            credit = 0
            continue
        if not resets:
            continue
        fire = _fire(before[check.req_valid], before[check.req_ready])
        valid = before[check.resp_valid]
        if reset not in (0, 1) or fire is None or valid not in (0, 1):
            unknown.append(time)
            continue
        if fire:
            requests.append(time)
            due[cycle + delay] = time
            credit += 1
        request = due.pop(cycle, None)
        if valid:
            outputs.append(time)
            if credit:
                credit -= 1
            else:
                excess.append(time)
            if request is not None:
                matched.append([request, time])
            else:
                # Never associate a new epoch with an input sampled before its reset.
                source = rows[cycle - delay] if cycle >= delay else None
                event = dict(cycle=cycle, time=time)
                if source and source['time'] > resets[-1]:
                    event.update(request_cycle=cycle - delay, request_time=source['time'],
                                 req_valid=source['before'][check.req_valid],
                                 req_ready=source['before'][check.req_ready])
                unexpected.append(event)
        elif request is not None:
            missing.append([request, time])

    gaps = []
    if not resets:
        gaps.append('No sampled reset establishes an empty initial queue')
    elif any(t > resets[0] for t in unknown_clocks):
        gaps.append('Unknown clock transitions after reset')
    if unknown:
        gaps.append('Unknown reset, request handshake or response valid')
    if not gaps and not requests and not outputs:
        gaps.append('No transfers after reset')
    pending = len(due)
    if gaps:
        status, pending, discarded = 'inconclusive', None, None
        matched, missing, unexpected, excess = [], [], [], []
    elif excess and not missing and set(excess) <= {e['time'] for e in unexpected}:
        status = 'unmatched_response'
    elif unexpected or missing:
        status = 'latency_mismatch'
    else:
        status = 'pending' if pending else 'balanced'
    return dict(status=status, gaps=gaps, response_mode='valid_only', response_delay=delay,
                requests=len(requests), request_times=requests, responses=len(outputs),
                response_times=outputs, response_valid_times=outputs, response_handshake_times=None,
                matched_request_response_times=matched, missing_request_due_times=missing,
                unexpected_response_samples=unexpected, excess_response_times=excess,
                unmatched_response_times=excess if status == 'unmatched_response' else [],
                pending=pending, cleared_by_reset=discarded, reset_times=resets,
                unknown_times=unknown, unknown_clock_times=unknown_clocks)


def analyze(path: Path, check: TransactionCheck, *, workspace=None, dut=None, run=None, case=None) -> dict:
    """Decode the caller-selected waveform; the caller binds its path to the CASE receipt."""
    try:
        from pywellen import Waveform
    except ImportError as error:
        raise ValueError('Transaction analysis requires pywellen') from error

    revision = file_revision(path)
    wave = Waveform(str(path))
    valid_only = check.response_mode == 'valid_only'
    signals = [check.reset, check.req_valid, check.req_ready, check.resp_valid]
    if not valid_only:
        signals.append(check.resp_ready)
    clocks = [v for v in wave.all_vars() if check.clock in (v.name, v.full_name)]
    if len(clocks) != 1 or clocks[0].bitwidth != 1:
        raise ValueError('Select exactly one single-bit clock')
    clock = clocks[0].tv
    # cycle_trace defaults to a short window. A prefix is insufficient for accounting.
    trace = cycle_trace(wave, check.clock, signals, count=max(1, len(clock)))
    paths = trace['paths']
    if len(set(paths.values())) != len(signals) + 1:
        raise ValueError('Use distinct clock, reset and handshake signals')
    if any(v.bitwidth != 1 for v in wave.all_vars() if v.full_name in paths.values()):
        raise ValueError('Reset and handshake signals must be single-bit')
    unknown_clocks = [t for t, v in clock if v not in (0, 1)]
    if valid_only:
        proof = _valid_only_ports(workspace, dut, run, case, paths, wave, check)
        counts = _count_valid_only(trace['rows'], check, unknown_clocks)
        counts['interface'] = proof
    else:
        counts = _count(trace['rows'], check, unknown_clocks)
    sha = cached_digest(path, revision)
    if file_revision(path) != revision:
        raise ValueError('Waveform changed during transaction analysis')
    return dict(**counts, waveform=check.waveform, paths=paths, sha256=sha, edges=len(trace['rows']))
