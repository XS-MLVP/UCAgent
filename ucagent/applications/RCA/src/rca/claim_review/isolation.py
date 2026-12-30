"""Recompute keyed-event interference from two controlled, same-build native runs."""
from rca.run_records import reference as run_reference
from pathlib import Path
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from toffee_ut.workspace.paths import digest, direct_path, local_path
from rca.run_records import archived_run
from toffee_ut.simulation.waveform import waveform_revision

from .cycle_trace import cycle_trace

Name = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z_]\w*$')]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Pair(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    reference: Text
    perturbation: Text


class IsolationCheck(BaseModel):
    """Single-clock, two accepted requests, a separate keyed event and a response."""
    model_config = ConfigDict(extra='forbid', strict=True)
    workspace: Text
    run: Text
    pairs: list[Pair] = Field(min_length=1)
    clock: Name
    reset: Name
    event_valid: Name
    event_key: Name
    request_valid: Name
    request_ready: Name
    request_key: Name
    response_valid: Name
    response_value: Name
    key_shift: int = Field(default=0, ge=0)
    response_delay: int = Field(default=0, ge=0)


def _ports(workspace, dut, case, before, cfg):
    try:
        import pyslang as sv
    except ImportError as e:
        raise ValueError('Install the trace dependency to verify isolation') from e
    tops = [f for f in case['signed_rtl'] if Path(f).stem == dut]
    if len(tops) != 1:
        raise ValueError('Select exactly one signed DUT top for isolation')
    source = direct_path(local_path(workspace, tops[0]))
    if digest(source) != before['source_after']['workspace:' + tops[0]]:
        raise ValueError('Top changed before isolation review')
    text = source.read_text()
    if any(x.lstrip().startswith(('\x60include', '\x60pragma protect')) for x in text.splitlines()):
        raise ValueError('Isolation requires a self-contained port declaration')
    comp = sv.Compilation()
    # Only the port list is needed. Do not preprocess directives in the implementation.
    header = re.search(r'(?ms)^module\s+' + re.escape(dut) + r'\s*\([^;]*\)\s*;', text)
    if not header or '\x60' in header[0]:
        raise ValueError('Expected explicit ANSI ports on the signed DUT')
    comp.addSyntaxTree(sv.SyntaxTree.fromText(header[0] + '\nendmodule'))
    top, = comp.getRoot().topInstances
    if any(d.isError() for d in comp.getAllDiagnostics()):
        raise ValueError('Invalid or unresolved DUT ports')
    ports = {p.name: (p.direction, p.type.bitWidth) for p in top.body.portList}
    inputs = {k for k, (direction, _) in ports.items() if direction == sv.ArgumentDirection.In}
    outputs = {k for k, (direction, _) in ports.items() if direction == sv.ArgumentDirection.Out}
    expected_in = {cfg.clock, cfg.reset, cfg.event_valid, cfg.event_key, cfg.request_valid, cfg.request_key}
    expected_out = {cfg.request_ready, cfg.response_valid, cfg.response_value}
    if (len(inputs | outputs) != len(ports) or len(expected_in) != 6 or len(expected_out) != 3
            or not expected_in <= inputs or not expected_out <= outputs):
        raise ValueError('Incorrect direction, ambiguous or missing isolation ports')
    if (any(ports[k][1] != 1 for k in (cfg.clock, cfg.reset, cfg.event_valid, cfg.request_valid,
                                        cfg.request_ready, cfg.response_valid))
            or ports[cfg.request_key][1] != ports[cfg.event_key][1] or cfg.key_shift >= ports[cfg.event_key][1]):
        raise ValueError('Bad isolation signal widths')
    return sorted(inputs - {cfg.clock}), sorted(expected_out)


def _samples(work, project, dut, run, node, case, inputs, outputs, cfg, expected='PASS'):
    row = run['cases']['cases'].get(node)
    if (not row or row['selftest'] or row['status'] != expected or row.get('declared_native_seed') != case['seed']
            or [v['class'] for v in row['native_duts']] != case['native_classes']
            or len(row['native_duts']) != 1 or len(row['waveforms']) != 1
            or row['waveforms'][0]['native_dut'] != row['native_duts'][0]):
        raise ValueError(f'Incomplete or unbound diagnostic case {node}')
    try:
        from pywellen import Waveform
    except ImportError as e:
        raise ValueError('Install pywellen to verify isolation') from e
    rel = row['waveforms'][0]['path']
    f, rev = waveform_revision(work / project, run['record'], rel)
    prefix = f'TOP.{dut}_top.{dut}.'
    wave = Waveform(str(f))
    clock, = [v for v in wave.all_vars() if v.full_name == prefix + cfg.clock]
    if any(v not in (0, 1) for _, v in clock.tv):
        raise ValueError('Uncertain clock in isolation trace')
    rows = cycle_trace(wave, prefix + cfg.clock,
                       [prefix + k for k in inputs + outputs], count=4097)['rows']
    if len(rows) > 4096 or waveform_revision(work / project, run['record'], rel) != (f, rev):
        raise ValueError('Isolation trace too long or changed')
    for r in rows:
        for phase in ('before', 'settled'):
            r[phase] = {k.rsplit('.', 1)[-1]: v for k, v in r[phase].items()}
    return rows, digest(f)


def compare_events(left, right, inputs, cfg):
    """Only one additional, different-key event may differ after reset."""
    if not left or len(left) != len(right):
        raise ValueError('Different observation windows')
    resets = [[r['cycle'] for r in rows if r['before'][cfg.reset] == 1] for rows in (left, right)]
    if not resets[0] or resets[0] != resets[1]:
        raise ValueError('No common reset')
    offset = resets[0][-1] + 1
    changes, requests, events = [], [], []
    for a, b in zip(left[offset:], right[offset:], strict=True):
        x, y, cycle = a['before'], b['before'], a['cycle']
        if (a['time'] != b['time'] or any(type(z[k]) is not int for z in (x, y) for k in inputs)
                or x[cfg.reset] != 0 or y[cfg.reset] != 0):
            raise ValueError('Unknown inputs or different clocks')
        diff = {k for k in inputs if x[k] != y[k]}
        if diff:
            if (diff - {cfg.event_valid, cfg.event_key} or x[cfg.event_valid] != 0
                    or y[cfg.event_valid] != 1):
                raise ValueError('An unrelated input or the original event changed')
            changes.append((cycle, y[cfg.event_key] >> cfg.key_shift))
        if x[cfg.event_valid]:
            events.append((cycle, x[cfg.event_key] >> cfg.key_shift))
        if x[cfg.request_valid]:
            if x[cfg.request_ready] != 1 or y[cfg.request_ready] != 1:
                raise ValueError('Nonidentical or blocked requests')
            requests.append((cycle, x[cfg.request_key] >> cfg.key_shift))
    if (len(changes) != 1 or len(requests) != 2 or len(events) != 1
            or not events[0][1] == requests[0][1] == requests[1][1] or changes[0][1] == requests[0][1]
            or max(changes[0][0], events[0][0]) >= requests[0][0]):
        raise ValueError('Require the same target and a single earlier different-key event')
    cycle = requests[1][0] + cfg.response_delay
    if cycle >= len(left):
        raise ValueError('Missing response sample')
    values = [rows[cycle]['settled'] for rows in (left, right)]
    if any(v[cfg.response_valid] != 1 or type(v[cfg.response_value]) is not int for v in values):
        raise ValueError('Response is invalid or unknown')
    a, b = [v[cfg.response_value] for v in values]
    return dict(requests=[list(x) for x in requests], target=list(events[0]), added=list(changes[0]), response_cycle=cycle,
                original=a, changed=b, interference=a != b)


def _original_event(rows, cfg):
    resets = [r['cycle'] for r in rows if r['before'][cfg.reset] == 1]
    if not resets:
        raise ValueError('No reset in original isolation case')
    requests, events = [], []
    for r in rows[resets[-1] + 1:]:
        b = r['before']
        if b[cfg.reset] != 0 or b[cfg.request_valid] not in (0, 1) or b[cfg.event_valid] not in (0, 1):
            raise ValueError('Unknown original transaction')
        if b[cfg.request_valid] == 1 and b[cfg.request_ready] == 1:
            requests.append((r['cycle'], b[cfg.request_key] >> cfg.key_shift))
        if b[cfg.event_valid]:
            events.append((r['cycle'], b[cfg.event_key] >> cfg.key_shift))
    if (len(requests) != 2 or len(events) != 1 or requests[0][1] != requests[1][1]
            or events[0][1] != requests[0][1]):
        raise ValueError('Original CASE does not exercise this key and event relation')
    idx = requests[1][0] + cfg.response_delay
    if idx >= len(rows) or rows[idx]['settled'][cfg.response_valid] != 1:
        raise ValueError('Missing original response')
    return (events[0][0] - requests[0][0], rows[idx]['settled'][cfg.response_value])


def matching_effect(comparisons, offset, observed):
    """Require the reproduction and the perturbation effect in the same pair."""
    matched = [x for x in comparisons if x['target'][0] - x['requests'][0][0] == offset
               and x['original'] == observed]
    if not matched:
        raise ValueError('No reference reproduces the signed target offset and response')
    return any(x['interference'] for x in matched)


def verify_isolation(workspace, project, dut, original, case, cfg):
    work = direct_path(local_path(workspace, cfg.workspace))
    run = archived_run(work, project, cfg.run, current=False, historical=True)
    before, after = original['record'], run['record']
    if (run_reference(before) != case['original_signature'] or before['dut'] != dut
            or not case['reproduced_failure'] or not before['full_selection']
            or any(before[k] != after[k] for k in ('dut', 'runtime', 'seed', 'extra_inputs'))):
        raise ValueError('Unmatched diagnostic runtime or seed')
    left, right = before['source_after'], after['source_after']
    changes = {k for k in set(left) | set(right) if left.get(k) != right.get(k)}
    allowed = {n.partition('::')[0] for pair in cfg.pairs for n in (pair.reference, pair.perturbation)}
    if (not changes <= allowed or any(not (k.startswith('tests/') and k.endswith('.py')) for k in changes)
            or not any(k.startswith('dut/') and k.endswith('.so') for k in left)):
        raise ValueError('Diagnostic changed the DUT, harness, or other tests')
    inputs, outputs = _ports(workspace, dut, case, before, cfg)
    source, source_hash = _samples(workspace, project, dut, original, case['nodeid'], case,
                                   inputs, outputs, cfg, expected='FAIL')
    offset, observed = _original_event(source, cfg)
    comparisons = []
    seen = set()
    for pair in cfg.pairs:
        nodes = pair.reference, pair.perturbation
        if len(set(nodes)) != 2 or seen.intersection(nodes):
            raise ValueError('Duplicate isolation nodes')
        seen.update(nodes)
        (a, ah), (b, bh) = [_samples(work, project, dut, run, n, case, inputs, outputs, cfg) for n in nodes]
        result = compare_events(a, b, inputs, cfg)
        result.update(nodes=list(nodes), waves=[ah, bh])
        comparisons.append(result)
    return dict(status='interference' if matching_effect(comparisons, offset, observed) else 'not_observed',
                pairs=comparisons, inputs_checked=len(inputs), original=run_reference(before),
                original_wave=source_hash, original_offset=offset, observed=observed,
                diagnostic=run_reference(after), output=cfg.response_value)
