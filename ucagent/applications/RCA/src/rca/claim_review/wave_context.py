"""Lossless rising-edge context for audit packets, including constant and unknown pins."""
from rca.run_records import reference as run_reference
from bisect import bisect_left
from pathlib import Path

from toffee_ut.workspace.paths import cached_digest, file_revision

from ..validation import fingerprint


def _select(wave, dut, scope, clock, signals):
    scopes = [s for s in wave.all_scopes() if s.name == dut and (scope is None or scope == s.full_name)]
    if len(scopes) != 1:
        raise ValueError(f'{dut}: {len(scopes)} matching scopes, specify a unique full scope')
    top, = scopes
    if isinstance(signals, str):
        raise ValueError('Use a list of exact DUT-relative signal names')
    requested = None if signals is None else set(signals)
    if requested is not None and any(not isinstance(k, str) or not all(k.split('.')) for k in requested):
        raise ValueError('Expected exact DUT-relative signal paths')
    pins = {}
    for var in top.vars():
        name = var.name
        if name != clock:
            if requested is not None:
                if name not in requested:
                    continue
            elif (var.direction not in {'Input', 'Output', 'InOut', 'Inout', 'Unknown'}
                  and not name.startswith('io_') and name != 'reset'):
                continue
        if not var.is_bit_vector:
            if requested is None and name != clock:
                continue
            raise ValueError(f'Not a digital signal: {var.full_name}')
        if name in pins or var.full_name != f'{top.full_name}.{name}':
            raise ValueError(f'Ambiguous pin: {name}')
        pins[name] = var
    if clock not in pins or pins[clock].bitwidth != 1:
        raise ValueError('Choose a one-bit clock in the selected scope')
    # Sample descendants on the selected DUT clock, even if a child has no local clock.
    children = {k.rsplit('.', 1)[0] for k in requested or () if '.' in k}
    if children:
        prefix = top.full_name + '.'
        found = set()
        for child in wave.all_scopes():
            if not child.full_name.startswith(prefix):
                continue
            relative = child.full_name[len(prefix):]
            if relative not in children:
                continue
            if relative in found:
                raise ValueError(f'Ambiguous child scope: {relative}')
            found.add(relative)
            for var in child.vars():
                key = f'{relative}.{var.name}'
                if key not in requested:
                    continue
                if key in pins or var.full_name != prefix + key or not var.is_bit_vector:
                    raise ValueError(f'Ambiguous or non-digital signal: {key}')
                pins[key] = var
    if requested is not None and not requested <= pins.keys():
        raise ValueError(f'Missing signals in {top.full_name}: {sorted(requested - pins.keys())}')
    clk = pins.pop(clock)
    if not pins:
        raise ValueError('Select at least one data or control pin')
    return top.full_name, clk, pins


def _edges(clock, start, count):
    previous = None
    ticks = []
    skipped = 0
    for stamp, value in clock.tv:
        if previous == 0 and value == 1:
            if skipped < start:
                skipped += 1
            else:
                if ticks and stamp <= ticks[-1]:
                    raise ValueError('Ambiguous rising-edge timestamps')
                ticks.append(stamp)
                if len(ticks) == count:
                    break
        previous = value
    if not ticks:
        raise ValueError('No observed rising edges in the requested window')
    return ticks


def _changes(signal, ticks, start):
    """Map transitions to the first sampled edge at or after their timestamp.

    A transition exactly at a tick changes settled only. Multiple changes at
    that time collapse to the last value. No event before a tick means None.
    """
    series = []
    edge = 0
    before = settled = None

    def emit():
        if before != settled:
            series.append([start + edge, before, settled])
        elif not series or before != series[-1][-1]:
            series.append([start + edge, before])

    for stamp, value in signal.tv:
        index = bisect_left(ticks, stamp, edge)
        if index != edge:
            emit()
            if index == len(ticks):
                return series
            edge, before = index, settled
        if stamp < ticks[edge]:
            before = value
        settled = value
    emit()
    return series


def _read(path, dut, *, scope=None, clock='clock', signals=None, start=0, count=None):
    try:
        from pywellen import Waveform
    except ImportError as exc:
        raise ValueError('Install pywellen to read waveform context') from exc
    if type(start) is not int or start < 0 or (count is not None and (type(count) is not int or count <= 0)):
        raise ValueError('Use a nonnegative start and a positive count')
    path = Path(path).resolve(strict=True)
    revision = file_revision(path)
    waveform = Waveform(str(path))
    name, clk, pins = _select(waveform, dut, scope, clock, signals)
    times = _edges(clk, start, count)
    delta = {key: _changes(pins[key], times, start) for key in sorted(pins)}
    widths = {key: pins[key].bitwidth for key in delta}
    directions = {key: str(pins[key].direction) for key in delta}
    digest = cached_digest(path, revision)
    if file_revision(path) != revision:
        raise ValueError('Waveform changed during sampling')
    return dict(schema=1, wave_sha256=digest, scope=name, clock=clock, start=start, edges=len(times),
                times=times, widths=widths, directions=directions, io_delta=delta)


def read_wave_context(path, dut, **options):
    """Read offline FST/VCD by exact DUT instance name. No signed run is inferred.

    Options: scope (full path for disambiguation), clock, signals (DUT-relative paths),
    start and count. Each io_delta sequence starts explicitly at start, with
    [cycle, value] or [cycle, before, settled]. Later omitted cycles hold the
    previous settled value. Null means no sample yet. X/Z strings are retained.
    """
    context = _read(path, dut, **options)
    return dict(context, context_sha256=fingerprint(context))


def signed_wave_context(workspace, project, dut, run, node, *, waveform=None, **options):
    """Bind context to one real DUT trace in an already authenticated archived_run."""
    from toffee_ut.simulation.waveform import WaveArgs, _selected_waveform, waveform_revision

    workspace = Path(workspace).resolve()
    args = WaveArgs(test_case_name=node, waveform=waveform)
    relative = _selected_waveform(workspace, project, dut, run, args)
    record = run['record']
    path, revision = waveform_revision(workspace / project, record, relative)
    context = _read(path, dut, **options)
    if waveform_revision(workspace / project, record, relative) != (path, revision):
        raise ValueError('Signed waveform changed during sampling')
    context['provenance'] = dict(nodeid=node, waveform=relative, run_signature=run_reference(record), seed=record['seed'])
    return dict(context, context_sha256=fingerprint(context))


def decode_wave_context(context):
    """Expand a checked context to the same paths and rows as cycle_trace, using local keys."""
    body = dict(context)
    checksum = body.pop('context_sha256', None)
    if body.get('schema') != 1 or fingerprint(body) != checksum:
        raise ValueError('Unknown waveform context or checksum mismatch')
    start, times, delta = body['start'], body['times'], body['io_delta']
    if (not times or len(times) != body['edges'] or any(a >= b for a, b in zip(times, times[1:]))
            or not delta or delta.keys() != body['widths'].keys() or delta.keys() != body['directions'].keys()
            or body['clock'] in delta):
        raise ValueError('Incomplete waveform time or pin inventory')
    paths = {key: f"{body['scope']}.{key}" for key in [body['clock'], *delta]}
    rows = [dict(cycle=i, time=stamp, before={}, settled={}) for i, stamp in enumerate(times, start)]
    for key, events in delta.items():
        last = start - 1
        for event in events:
            if (len(event) not in (2, 3) or type(event[0]) is not int or not last < event[0] < start + len(times)
                    or (last < start and event[0] != start)):
                raise ValueError(f'Invalid first sample or event order for {key}')
            last = event[0]
        if last < start:
            raise ValueError(f'Missing initial value for {key}')
        values = iter(events)
        event = next(values)
        held = None
        for row in rows:
            if event and event[0] == row['cycle']:
                before, held = event[1], event[-1]
                event = next(values, None)
            else:
                before = held
            row['before'][key] = before
            row['settled'][key] = held
    return dict(paths=paths, rows=rows)
