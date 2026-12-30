"""Check necessary signal values for one bounded observation, independently of RTL blame."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from rca.case_review import first_failure

from ..validation import fingerprint
from .wave_context import decode_wave_context, signed_wave_context

Pin = Annotated[str, StringConstraints(pattern=r'^[A-Za-z_]\w{0,127}$')]
Value = Annotated[int, Field(ge=0)]
Phase = Literal['before', 'settled']


class _Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class PinRequirement(_Strict):
    """A necessary equality at, or a fixed number of rising edges before, the event."""

    pin: Pin
    value: Value
    offset: int = Field(default=0, ge=-4095, le=0)
    phase: Phase | None = None


class PremiseCheck(_Strict):
    """The operator selects the failure boundary explicitly; pytest supplies no clock index."""

    scope: Literal['unit', 'integration'] = 'unit'
    reset: Pin
    reset_active_low: bool = False
    valid: Pin
    ready: Pin | None = None
    phase: Phase = 'before'
    event: dict[Pin, Value] = Field(default_factory=dict, max_length=32)
    requires: list[PinRequirement] = Field(min_length=1, max_length=32)
    start: int = Field(default=0, ge=0)
    failure_cycle: int = Field(ge=0)
    failure_phase: Phase = 'settled'

    @model_validator(mode='after')
    def _window(self):
        controls = [self.reset, self.valid, *self.event]
        if self.ready:
            controls.append(self.ready)
            if self.phase != 'before':
                raise ValueError('A handshake requires valid and ready before the edge')
        if len(set(controls)) != len(controls) or self.start > self.failure_cycle:
            raise ValueError('Require distinct control pins and an ordered interval')
        sites = set()
        for req in self.requires:
            phase = req.phase or self.phase
            point = (req.pin, req.offset, phase)
            if point in sites or req.pin == self.reset:
                raise ValueError('Use distinct premise samples apart from reset')
            if not req.offset:
                if self.phase == 'before' and phase == 'settled':
                    raise ValueError('A settled output cannot explain an earlier handshake')
                if phase == self.phase and req.pin in controls:
                    raise ValueError('Event selection cannot establish its own premise')
            sites.add(point)
        return self


def _known(value, width):
    return type(value) is int and value >= 0 and value.bit_length() <= width


def check_premise(clock_data, cfg: PremiseCheck):
    """Evaluate a checksum-checked trace. Standalone results carry no signature credit."""
    result = dict(
        scope=cfg.scope,
        status='unresolved',
        gaps=[],
        samples=[],
        event=None,
        window=dict(
            start=cfg.start,
            failure_cycle=cfg.failure_cycle,
            failure_phase=cfg.failure_phase,
            source='operator',
        ),
        evidence='trace_only',
    )

    def gap(reason):
        result['gaps'].append(reason)
        return result

    if not clock_data:
        return gap('missing_waveform')
    rows = decode_wave_context(clock_data)['rows']
    result.update(context_sha256=clock_data['context_sha256'], wave_sha256=clock_data['wave_sha256'])
    if clock_data['start'] != 0 or cfg.failure_cycle >= len(rows):
        return gap('failure_boundary_outside_trace')
    controls = {cfg.reset: 'Input', cfg.valid: 'Output'}
    if cfg.ready:
        controls[cfg.ready] = 'Input'
    selectors = {cfg.valid: 1, **cfg.event}
    if cfg.ready:
        selectors[cfg.ready] = 1
    widths, directions = clock_data['widths'], clock_data['directions']
    for pin in sorted(set(controls) | set(selectors) | {r.pin for r in cfg.requires}):
        if pin not in widths:
            return gap('missing_pin:' + pin)
        if type(widths[pin]) is not int or widths[pin] < 1 or directions[pin] not in ('Input', 'Output'):
            return gap('unknown_pin_shape:' + pin)
        if pin in controls and (widths[pin] != 1 or directions[pin] != controls[pin]):
            return gap('invalid_control:' + pin)
    for pin, value in [*selectors.items(), *((r.pin, r.value) for r in cfg.requires)]:
        if not _known(value, widths[pin]):
            return gap('value_out_of_range:' + pin)

    # Only the reset epoch containing the failure is relevant. No sample
    # after the frozen boundary can select or disambiguate an event.
    epoch = None
    for row in rows[: cfg.failure_cycle + 1]:
        reset = row['before'][cfg.reset]
        if not _known(reset, 1):
            epoch = None
        elif reset == int(not cfg.reset_active_low):
            epoch = row['cycle'] + 1
        if row['cycle'] < cfg.failure_cycle or cfg.failure_phase == 'settled':
            settled = row['settled'][cfg.reset]
            if not _known(settled, 1) or (settled == int(not cfg.reset_active_low) and reset != settled):
                # A newly asserted reset ends the epoch. Require a sampled
                # reset before granting credit to subsequent events.
                epoch = None
    if epoch is None or epoch > cfg.failure_cycle:
        return gap('no_known_post_reset_window')
    start = max(epoch, cfg.start)
    end = cfg.failure_cycle - int(cfg.phase == 'settled' and cfg.failure_phase == 'before')
    result['window'].update(first=start, last=end, phase=cfg.phase)
    matched = []
    for row in rows[start : end + 1]:
        vals = row[cfg.phase]
        if any(_known(vals[k], widths[k]) and vals[k] != v for k, v in selectors.items()):
            continue
        if any(not _known(vals[k], widths[k]) for k in selectors):
            return gap('ambiguous_unknown_event')
        matched.append(row)
    if not matched:
        return gap('no_valid_event')
    if len(matched) > 1:
        return gap('multiple_valid_events')
    (event,) = matched
    result['event'] = dict(
        cycle=event['cycle'],
        time=event['time'],
        phase=cfg.phase,
        values={k: event[cfg.phase][k] for k in selectors},
        handshake=cfg.ready is not None,
    )
    for req in cfg.requires:
        n = event['cycle'] + req.offset
        if n < start:
            return gap('premise_before_window:' + req.pin)
        point = req.phase or cfg.phase
        value = rows[n][point][req.pin]
        known = _known(value, widths[req.pin])
        result['samples'].append(
            dict(
                pin=req.pin,
                cycle=n,
                time=rows[n]['time'],
                phase=point,
                expected=req.value,
                observed=value,
                matches=value == req.value if known else None,
            )
        )
        if not known:
            gap('unknown_premise:' + req.pin)
    if not result['gaps']:
        result['status'] = 'observed' if all(r['matches'] for r in result['samples']) else 'contradicted'
    return result


def _unknown_clock(workspace, project, record, context, last):
    """0-X-1 does not appear as a rising edge in compressed samples. Check the signed raw clock."""
    from pywellen import Waveform
    from toffee_ut.simulation.waveform import waveform_revision

    relative = context['provenance']['waveform']
    base = Path(workspace).resolve() / project
    path, revision = waveform_revision(base, record, relative)
    end = context['times'][last]
    wave = Waveform(str(path))
    target = context['scope'] + '.' + context['clock']
    clocks = [pin for pin in wave.all_vars() if pin.full_name == target]
    if len(clocks) != 1 or clocks[0].bitwidth != 1:
        raise ValueError('Expected a unique one-bit clock in the selected signed scope')
    unknown = any(not _known(value, 1) for time, value in clocks[0].tv if time <= end)
    if waveform_revision(base, record, relative) != (path, revision):
        raise ValueError('Clock trace changed during premise comparison')
    return unknown


def verify_premise(workspace, project, dut, run, case, cfg: PremiseCheck):
    """Bind checks to a reproduced original CASE with a uniquely signed real-DUT trace."""
    record, node = run['record'], case['nodeid']
    test = run['cases']['cases'].get(node)
    failure = first_failure(test['phases'].get('call', {}).get('failure', '')) if test else None
    if (
        record['dut'] != dut
        or case['original_signature'] != record['signature']
        or case['seed'] != record['seed']
        or not test
        or test['selftest']
        or test['status'] != 'FAIL'
        or test.get('declared_native_seed') != record['seed']
        or len(test['native_duts']) != 1
        or not failure
        or case['first_failure'] != fingerprint(failure)
        or not case['reproduced_failure']
        or not case['replay_signature']
        or case['replay_signature'] == case['original_signature']
    ):
        raise ValueError('Unbound native first failure or missing verified replay')
    context = case.get('evidence_context', {}).get('clock_data')
    if context:
        fresh = signed_wave_context(workspace, project, dut, run, node)
        relative = fresh['provenance']['waveform']
        expected = dict(
            nodeid=node, waveform=relative, run_signature=record['signature'], seed=record['seed']
        )
        if (
            context != fresh
            or context['provenance'] != expected
            or (Path(project) / relative).as_posix() not in case['waveforms']
        ):
            raise ValueError('Premise waveform differs from the signed observation')
    result = check_premise(context, cfg)
    if context:
        if cfg.failure_cycle < context['edges'] and _unknown_clock(
            workspace, project, record, context, cfg.failure_cycle
        ):
            result.update(status='unresolved', event=None, samples=[])
            result['gaps'].append('unknown_clock_before_boundary')
        result.update(
            evidence='signed_original',
            provenance=context['provenance'],
            first_failure=case['first_failure'],
            replay_signature=case['replay_signature'],
        )
    return result
