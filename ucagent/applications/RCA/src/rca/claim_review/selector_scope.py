"""Compare the scope of a keyed operation to a warmed request and a matched control.

The comparison observes membership, not an architectural prohibition on broad
invalidation. Only a separate clause and test review may refute a claim.
"""
from rca.run_records import has_junit, reference as run_reference
from pathlib import Path
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from toffee_ut.workspace.paths import direct_path, local_path
from rca.run_records import archived_run

from .wave_context import decode_wave_context, signed_wave_context


Name = Annotated[str, StringConstraints(pattern=r'^[A-Za-z_]\w*$')]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class MatchKey(_Strict):
    argument: Name
    target: Name
    ignore_low_bits: int = Field(default=0, ge=0)
    wildcard: Name | None = None
    wildcard_value: int = Field(default=1, ge=0, le=1)


class ScopeCheck(_Strict):
    """Explicit test-to-pin mapping. One valid operation between two probes."""
    helper: Name
    arguments: dict[Name, Name] = Field(min_length=1)
    keys: list[MatchKey] = Field(min_length=1)
    event_valid: Name
    request_valid: Name
    request_ready: Name | None = None
    response_valid: Name
    response_value: Name
    reset: Name
    guards: dict[Name, int] = {}
    response_delay: int = Field(default=0, ge=0)
    on_match: int = Field(ge=0, le=1)
    control_workspace: Text
    control_run: Text
    control_node: Text


def _pins(cfg, trace):
    pins = trace['directions']
    widths = trace['widths']
    controls = [cfg.event_valid, cfg.request_valid, cfg.reset]
    selected = [*controls, *cfg.arguments.values(), *(k.target for k in cfg.keys)]
    outputs = [cfg.response_valid, cfg.response_value]
    if cfg.request_ready:
        outputs.append(cfg.request_ready)
    if (len(set(selected)) != len(selected) or len(set(outputs)) != len(outputs)
            or any(d not in ('Input', 'Output', 'Implicit') for d in pins.values())
            or any(pins.get(k) != 'Input' for k in selected + list(cfg.guards))
            or any(pins.get(k) != 'Output' for k in outputs)
            or any(widths[k] != 1 for k in controls + outputs)):
        raise ValueError('Invalid, duplicate or unbound scope pins')
    used = []
    for key in cfg.keys:
        arg = cfg.arguments.get(key.argument)
        if (not arg or widths[arg] != widths[key.target] or key.ignore_low_bits >= widths[arg]
                or (key.wildcard and widths.get(cfg.arguments.get(key.wildcard)) != 1)):
            raise ValueError('Unknown selector or incompatible key width')
        used.append(key.argument)
        if key.wildcard:
            used.append(key.wildcard)
    if len(used) != len(set(used)):
        raise ValueError('Key and wildcard arguments must be distinct')
    return {k for k, v in pins.items() if v == 'Input'}


def _bit(values, pin):
    x = values[pin]
    if type(x) is not int or x not in (0, 1):
        raise ValueError(f'Unresolved control {pin}')
    return x


def _window(rows, cfg):
    resets = [r['cycle'] for r in rows if r['before'][cfg.reset] == 1]
    if not resets:
        raise ValueError('Missing reset before selected operation')
    events, probes = [], []
    for r in rows[resets[-1] + 1:]:
        b = r['before']
        if _bit(b, cfg.reset):
            raise ValueError('Unstable reset')
        if _bit(b, cfg.event_valid):
            events.append(r['cycle'])
        if _bit(b, cfg.request_valid):
            if cfg.request_ready and not _bit(b, cfg.request_ready):
                raise ValueError('Ambiguous request under backpressure')
            probes.append(r['cycle'])
    if len(events) != 1:
        raise ValueError('Require one isolated operation after reset')
    event, = events
    if len(probes) < 2 or not probes[-2] + cfg.response_delay < event < probes[-1]:
        raise ValueError('Expected a warm probe and a single subsequent lookup')
    warm, check = probes[-2:]
    sample = check + cfg.response_delay
    if sample >= len(rows):
        raise ValueError('Response outside observation window')
    for r in rows[warm:sample + 1]:
        if any(r['before'][name] != value for name, value in cfg.guards.items()):
            raise ValueError('Guard changed in selected interval')
    def response(cycle):
        raw = rows[cycle + cfg.response_delay]['settled']
        if not _bit(raw, cfg.response_valid):
            raise ValueError('Probe has no valid response')
        return _bit(raw, cfg.response_value)
    if response(warm) == cfg.on_match:
        raise ValueError('Warm probe did not establish the prior state')
    if any(_bit(r['settled'], cfg.response_valid) for r in rows[warm + cfg.response_delay + 1:sample]):
        raise ValueError('Unexpected response in the selected interval')
    return dict(warm=warm, event=event, lookup=check, sample=sample, observed=response(check))


def _coverage(cfg, rows, window):
    event = rows[window['event']]['before']
    terms = []
    for key in cfg.keys:
        selector = event[cfg.arguments[key.argument]]
        target = rows[window['lookup']]['before'][key.target]
        if (type(target) is not int or type(selector) is not int
                or target != rows[window['warm']]['before'][key.target]):
            raise ValueError('Missing or changed probe key')
        wild = bool(key.wildcard and _bit(event, cfg.arguments[key.wildcard]) == key.wildcard_value)
        match = (selector >> key.ignore_low_bits) == (target >> key.ignore_low_bits)
        terms.append(dict(argument=key.argument, selector=selector, target=target,
                          ignore_low_bits=key.ignore_low_bits, wildcard=wild, covered=wild or match))
    return terms


def compare_scope(cfg, context, other):
    """Fail closed on ambiguous calls, scope values and confounded controls."""
    trace = context['clock_data']
    inputs = _pins(cfg, trace)
    if (trace['directions'] != other['directions'] or trace['widths'] != other['widths']
            or trace['start'] != 0 or other['start'] != 0 or trace['times'] != other['times']):
        raise ValueError('Mismatched traces')
    rows, pair = (decode_wave_context(x)['rows'] for x in (trace, other))
    if (not rows or rows[0]['before'][cfg.reset] != pair[0]['before'][cfg.reset]
            or rows[0]['settled'][cfg.reset] != pair[0]['settled'][cfg.reset]):
        raise ValueError('Mismatched initial reset')
    window, control = (_window(x, cfg) for x in (rows, pair))
    if any(window[k] != control[k] for k in ('warm', 'event', 'lookup', 'sample')):
        raise ValueError('Control shifted transaction timing')
    calls = [item for item in context['source']['calls'] if item['callee']['name'] == cfg.helper]
    if len(calls) != 1 or context['source']['diagnostics']:
        raise ValueError('Require one unambiguous helper invocation')
    call, = calls
    actual = rows[window['event']]['before']
    for name, pin in cfg.arguments.items():
        arg = call['arguments'].get(name)
        if (not arg or not arg['known'] or type(arg['value']) not in (int, bool)
                or type(actual[pin]) is not int or actual[pin] != arg['value']):
            raise ValueError(f'Argument {name} unavailable or inconsistent with sampled input')
    differences = []
    for left, right in zip(rows[1:], pair[1:], strict=True):
        for point in ('before', 'settled'):
            for pin in sorted(inputs):
                a, b = left[point][pin], right[point][pin]
                if type(a) is not int or type(b) is not int:
                    raise ValueError('Unknown input in paired comparison')
                if a != b:
                    differences.append(dict(cycle=left['cycle'], point=point, pin=pin, original=a, control=b))
    allowed = {cfg.arguments[n] for k in cfg.keys for n in (k.argument, k.wildcard) if n}
    changed = {d['pin'] for d in differences}
    if len(changed) != 1 or not changed <= allowed or any(
            d['cycle'] + int(d['point'] == 'settled') != window['event'] for d in differences):
        raise ValueError('Require one changed selector at the operation edge')
    original_terms, control_terms = _coverage(cfg, rows, window), _coverage(cfg, pair, control)
    if (all(t['covered'] for t in original_terms) or not all(t['covered'] for t in control_terms)
            or window['observed'] == cfg.on_match or control['observed'] != cfg.on_match):
        raise ValueError('Matched control does not isolate an out-of-scope observation')
    return dict(status='outside_required_scope', helper=cfg.helper, call=call['caller'],
                arguments={k: call['arguments'][k] for k in cfg.arguments}, pins=cfg.arguments,
                window=window, control=control, terms=original_terms, control_terms=control_terms,
                differences=differences, inputs_checked=len(inputs))


def verify_scope(workspace, project, dut, run, case, cfg):
    work = direct_path(local_path(workspace, cfg.control_workspace))
    control = archived_run(work, project, cfg.control_run, current=False, historical=True)
    a, b = run['record'], control['record']
    baseline = run['cases']['cases'][case['nodeid']]
    other = control['cases']['cases'].get(cfg.control_node)
    if (not other or not case['reproduced_failure'] or run_reference(a) != case['original_signature']
            or a['dut'] != dut or run_reference(a) == run_reference(b)
            or any(a[k] != b[k] for k in ('dut', 'seed', 'runtime', 'extra_inputs'))
            or any(not has_junit(r) for r in (a, b))
            or any(len(r['native_duts']) != 1 or r['selftest'] or r['declared_native_seed'] != a['seed']
                   for r in (baseline, other))
            or baseline['status'] != 'FAIL' or other['status'] != 'PASS'):
        raise ValueError('Unmatched native scope control')
    left, right = a['source_after'], b['source_after']
    added = cfg.control_node.split('::')[0]
    if (not added.startswith('tests/') or not added.endswith('.py') or added in left
            or set(right) - set(left) != {added} or any(right.get(k) != v for k, v in left.items())
            or not any(k.startswith('dut/') and k.endswith('.so') for k in left)):
        raise ValueError('Scope control must add only a diagnostic test to the same signed design')
    ctx = case['evidence_context']
    if 'clock_data' not in ctx:
        raise ValueError('Missing original wave context')
    compared = signed_wave_context(work, project, dut, control, cfg.control_node)
    result = compare_scope(cfg, ctx, compared)
    return dict(result, control_provenance=compared['provenance'], control_wave=compared['wave_sha256'],
                original_wave=ctx['clock_data']['wave_sha256'])


def scope_context(plan, claim, assessment):
    """Only redundant, non-binding context can be excluded from a refutation."""
    if not assessment or not plan.operator or len(claim.case_refs) != 1:
        return []
    key = claim.claim_id
    binding = plan.bindings.get(key)
    if not binding or not binding.adopted:
        return []
    direct = {(binding.spec_path, binding.spec_line)}
    direct.update((r.path, r.line) for r in claim.counterevidence)
    peer = {(c.source.path, c.source.line): c for c in assessment.clauses}
    pinned = {(c.source.path, c.source.line): c for c in plan.operator.clauses.get(key, [])}
    if (peer.keys() != pinned.keys() or not direct <= peer.keys()
            or any(peer[k].source != pinned[k].source or peer[k].version != pinned[k].version
                   for k in peer)
            or any(peer[k].effect != 'allows_observed' or pinned[k].effect != 'allows_observed' for k in direct)):
        return []
    used = {(r.path, r.line) for check in assessment.checks.values()
            for r in (check.producer, check.consumer, check.timing_source)}
    return [dict(path=k[0], line=k[1], operator=pinned[k].effect, reviewer=peer[k].effect,
                 excluded_from_support=True)
            for k in sorted(peer.keys() - direct - used)
            if {peer[k].effect, pinned[k].effect} == {'unspecified', 'allows_observed'}]


def _refutation_objections(issues, interface, operator, case, cfg):
    # A signed valid response and an explicit permission suffice to disprove
    # "must change". They do not show that any downstream action occurred.
    remaining = set(issues) - {'test_not_validated', 'operator_test_not_valid'}
    if interface is None:
        return remaining | {'missing_interface'}
    active = {'consumed', 'required_output'}
    if (interface.observation not in active or operator.get('observation') not in active
            or interface.stimulus != 'reachable' or operator.get('stimulus') != 'reachable'
            or interface.timing != 'sampled' or operator.get('timing') != 'sampled'):
        return remaining | {'unverified_response'}
    # The disputed observation labels are not used as evidence. Require the
    # actual measured output in a signed source, even if both reviewers agree.
    if (interface.consumer.path not in case['signed_rtl']
            or not re.search(r'\b' + re.escape(cfg.response_value) + r'\b', interface.consumer.quote)):
        return remaining | {'missing_response_pin'}
    return remaining - {'output_guarantee_not_cited', 'operator_disagrees_on_observation'}


def _measured_output(facts, plan, key, selector, assessment):
    """A verified physical port is separate from the rule explaining its meaning."""
    cfg = plan.scope_checks[selector]
    entry = facts['contracts']['cases'][selector]
    port = entry['ports'].get(cfg.response_value)
    if (entry['gaps'] or not port or port['direction'] != 'Output' or port['width'] != 1
            or port['declaration']['path'] not in facts['cases'][selector]['signed_rtl']):
        return False
    # No repair of a bad citation. Only a reviewed, applicable permission describing
    # this response may complement the machine-verified observation point.
    ref = assessment.checks[selector].consumer
    if ref.path not in plan.specifications or not plan.operator:
        return False
    return all(any(rule.source == ref and rule.effect == 'allows_observed' for rule in group)
               for group in (plan.operator.clauses.get(key, []), assessment.clauses))


def scope_gaps(facts, plan, review, claim, assessment, issues, goal):
    """Only refute a scoped binary expectation with a separately reviewed permission."""
    if goal != 'refuted' or len(claim.case_refs) != 1:
        return ['scope_requires_single_counterclaim']
    selector, = claim.case_refs
    case = facts['cases'][selector]
    check = plan.scope_checks[selector]
    proof = case.get('scope_check', {})
    peer = review.test_reviews.get(selector)
    frozen = plan.test_checks.get(selector, {})
    context = facts['semantics']['tests'][selector]
    binding = plan.bindings.get(claim.claim_id)
    if (not binding or proof.get('status') != 'outside_required_scope' or not peer or not assessment
            or proof['window']['observed'] != 1 - check.on_match
            or claim.observed != str(proof['window']['observed']) or claim.expected != str(check.on_match)
            or proof['control']['observed'] != check.on_match):
        return ['scope_expectation_unverified']
    if (peer.validity != 'invalid' or frozen.get('validity') != 'invalid'
            or peer.test_expected != claim.expected or frozen.get('test_expected') != claim.expected
            or not case['location'] or peer.source.line not in context.get('lines', [])
            or peer.source.path != (Path(facts['project']) / case['location'][0]).as_posix()
            or context.get('literal_expected') != check.on_match):
        return ['scope_test_not_refuted']
    objections = _refutation_objections(issues[selector], assessment.checks.get(selector), frozen, case, check)
    if facts.get('schema', 0) >= 7:
        if 'missing_response_pin' in objections and _measured_output(facts, plan, claim.claim_id, selector, assessment):
            objections.remove('missing_response_pin')
        if objections:
            return ['scope_evidence_incomplete', *('scope_' + x for x in sorted(objections))]
    elif objections:
        return ['scope_evidence_incomplete']
    clause = next((r for r in assessment.clauses if
                   (r.source.path, r.source.line) == (binding.spec_path, binding.spec_line)), None)
    if (not clause or clause.effect != 'allows_observed' or clause.source not in claim.counterevidence
            or not plan.operator or not any(r.source == clause.source and r.effect == 'allows_observed'
                                           for r in plan.operator.clauses.get(claim.claim_id, []))):
        return ['scope_permission_unreviewed']
    return []
