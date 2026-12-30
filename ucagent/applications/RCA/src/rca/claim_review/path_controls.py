"""Recheck signed unit interventions on the exact event selected by a dual-scope audit."""

from rca.run_records import has_junit, reference as run_reference
from pathlib import Path
from pydantic import Field, model_validator
from toffee_ut.workspace.paths import digest, direct_path, local_path
from rca.run_records import archived_run

from ..validation import fingerprint
from . import Contract, Id, PathCheck, Text
from .coverage import _top_ports
from .premise import Pin, Value, Phase, PremiseCheck, _unknown_clock, check_premise
from .wave_context import decode_wave_context, signed_wave_context


class Delta(Contract):
    cycle: int = Field(ge=0)
    phase: Phase
    pin: Pin
    original: Value
    current: Value


class Intervention(Contract):
    node: Text
    changes: list[Delta] = Field(min_length=1, max_length=32768)


class PathControl(Contract):
    case: Text
    audit: Text
    run: Text
    signature: Text
    reference: Text
    watch: list[Pin] = Field(min_length=1, max_length=32)
    variants: dict[Id, Intervention] = Field(min_length=1, max_length=64)

    @model_validator(mode='after')
    def distinct(self):
        nodes = [self.reference, *(v.node for v in self.variants.values())]
        if len(set(nodes)) != len(nodes) or len(set(self.watch)) != len(self.watch):
            raise ValueError('Use distinct nodes and outputs')
        for v in self.variants.values():
            keys = {(c.cycle, c.phase, c.pin) for c in v.changes}
            if len(keys) != len(v.changes) or any(c.original == c.current for c in v.changes):
                raise ValueError('Declare every changed sample once')
        return self


def _compatible(before, after, selection):
    if (
        not before['full_selection']
        or run_reference(after) != selection.signature
        or run_reference(before) == run_reference(after)
        or any(before[k] != after[k] for k in ('dut', 'seed', 'runtime', 'extra_inputs'))
        or not all(has_junit(r) for r in (before, after))
    ):
        raise ValueError('Unmatched control signature, runtime, seed or JUnit')
    a, b = before['source_after'], after['source_after']
    paths = {
        n.partition('::')[0] for n in [selection.reference, *(v.node for v in selection.variants.values())]
    }
    if (
        not any(k.startswith('dut/') and k.endswith('.so') for k in a)
        or set(b) - set(a) != paths
        or any(b.get(k) != v for k, v in a.items())
        or any(not n.startswith('tests/') or not n.endswith('.py') for n in paths)
    ):
        raise ValueError('Control may only add the selected diagnostic tests')


def _compare(reference, control, ports, changes, reset):
    """Require every sampled input, including idle payloads, before and after each edge."""
    if any(reference[k] != control[k] for k in ('scope', 'clock', 'start', 'times', 'widths', 'directions')):
        raise ValueError('Different clock, event window or DUT ports')
    rows = decode_wave_context(reference)['rows']
    fresh = decode_wave_context(control)['rows']
    actual = {}
    expected = {(c.cycle, c.phase, c.pin): (c.original, c.current) for c in changes}
    for a, b in zip(rows, fresh, strict=True):
        for phase in ('before', 'settled'):
            for name, meta in ports.items():
                x, y = a[phase][name], b[phase][name]
                if meta['direction'] == 'Input':
                    if type(x) is not int or type(y) is not int:
                        raise ValueError('Uncertain sampled input')
                    if x != y:
                        if name == reset:
                            raise ValueError('Reset is not an intervention')
                        actual[a['cycle'], phase, name] = (x, y)
                elif not changes and x != y:
                    raise ValueError('Reference did not reproduce all outputs')
    if actual != expected:
        raise ValueError('Signed inputs differ from the declared intervention')
    return rows, fresh


def _measure(source, trial, unit, path, watch, ports, changes):
    rows, fresh = _compare(source, trial, ports, changes, unit.reset)
    base = check_premise(source, unit)
    if base['status'] != 'observed':
        raise ValueError('Original unit premise is not established')
    local, route = check_premise(trial, unit), check_premise(trial, path)
    event = base['event']
    n, phase = event['cycle'], event['phase']
    if changes and not any(
        item.cycle < n or item.cycle == n and (item.phase == 'before' or phase == 'settled')
        for item in changes
    ):
        raise ValueError('Intervention occurs after the original event')
    if local['event'] is None and local['gaps'] == ['no_valid_event']:
        state = 'event_absent'
    elif not local['event'] or local['event'] != event or route['event'] != event:
        state = 'event_not_aligned'
    elif local['status'] != 'observed':
        state = 'unit_premise_lost'
    else:
        state = 'aligned'
    outputs = {}
    if state == 'aligned':
        for pin in watch:
            pair = rows[n][phase][pin], fresh[n][phase][pin]
            if any(type(x) is not int for x in pair):
                state = 'unknown_output'
                outputs = {}
                break
            outputs[pin] = dict(original=pair[0], control=pair[1], same=pair[0] == pair[1])
    status = 'unresolved'
    if state == 'aligned':
        status = 'same_outputs' if all(v['same'] for v in outputs.values()) else 'changed_outputs'
    return dict(
        comparison=state,
        observed=status,
        outputs=outputs,
        unit=local,
        condition=route,
        changed_samples=len(changes),
        changed_pins=sorted({c.pin for c in changes}),
        waveform=trial['wave_sha256'],
        provenance=trial['provenance'],
    )


def correlate_path_control(workspace, project, dut, audit, folder, selection):
    """Return a separate intervention result. No change to the contract or to system reachability."""
    if audit['schema'] < 9 or fingerprint(audit) != selection.audit or selection.case not in audit['cases']:
        raise ValueError('Select a matching dual-scope audit')
    key = selection.case
    case = audit['cases'][key]
    if (
        not case.get('reproduced_failure')
        or not case.get('signed_xml')
        or case.get('path_check', {}).get('status') not in ('observed', 'contradicted')
    ):
        raise ValueError('Select an authenticated case with an evaluated path')
    unit = PremiseCheck.model_validate(audit['plan']['premise_checks'][key])
    path = PathCheck.model_validate(audit['plan']['path_checks'][key]).condition
    work = Path(folder).resolve()
    orig = archived_run(workspace, project, case['run'], current=False, historical=True)
    run = archived_run(work, project, selection.run, current=False, historical=True)
    before = orig['record']
    if before['dut'] != dut or run_reference(before) != case['original_signature']:
        raise ValueError('Different signed original')
    _compatible(before, run['record'], selection)
    source = case['evidence_context']['clock_data']
    if signed_wave_context(workspace, project, dut, orig, case['nodeid']) != source:
        raise ValueError('Different original waveform')
    (top,) = [k for k in case['signed_rtl'] if Path(k).stem == dut]
    f = direct_path(local_path(workspace, top))
    if digest(f) != before['source_after']['workspace:' + top]:
        raise ValueError('Top changed since the failing invocation')
    ports, error = _top_ports(f.read_text(encoding='utf-8'), dut)
    clock = ports.pop(source['clock'], None)
    if (
        error
        or not clock
        or clock['direction'] != 'Input'
        or clock['width'] != 1
        or any(
            p['direction'] != source['directions'].get(k) or p['width'] != source['widths'].get(k)
            for k, p in ports.items()
        )
        or not set(selection.watch) <= {k for k, p in ports.items() if p['direction'] == 'Output'}
    ):
        raise ValueError('Incomplete port map or invalid output selection')

    def evaluate(node, changes):
        row = run['cases']['cases'].get(node)
        if (
            not row
            or row['selftest']
            or row['status'] != 'PASS'
            or row.get('declared_native_seed') != case['seed']
            or [v['class'] for v in row['native_duts']] != case['native_classes']
            or len(row['native_duts']) != 1
            or len(row['waveforms']) != 1
            or row['waveforms'][0]['native_dut'] != row['native_duts'][0]
        ):
            raise ValueError('Expected a single signed, passing native diagnostic')
        trace = signed_wave_context(work, project, dut, run, node)
        if trace['edges'] != source['edges'] or _unknown_clock(
            work, project, run['record'], trace, trace['edges'] - 1
        ):
            raise ValueError('Missing or uncertain clock in control')
        return _measure(source, trace, unit, path, selection.watch, ports, changes)

    ref = evaluate(selection.reference, [])
    variants = {k: evaluate(v.node, v.changes) for k, v in selection.variants.items()}
    return dict(
        scope='unit_intervention_only',
        case=key,
        audit=selection.audit,
        inputs_checked=sum(p['direction'] == 'Input' for p in ports.values()),
        original=run_reference(before),
        diagnostic=selection.signature,
        plan=fingerprint(selection.model_dump()),
        reference=ref,
        variants=variants,
        system_observation='not_measured_by_unit_trace',
    )
