"""A generic selective operation and an independent single-input control."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from rca.claim_review.selector_scope import ScopeCheck, compare_scope, scope_gaps
from rca.validation import fingerprint


def trace(addr, extra=0):
    values = {
        'rst': [1, 0, 0, 0, 0], 'miss': [0, 0, 0, 0, int(addr == 32)], 'ack': [0, 1, 0, 0, 1],
        'invalidate': [0, 0, 1, 0, 0], 'probe': [0, 1, 0, 0, 1],
        'probe_key': [0, 32, 0, 0, 32], 'scope_key': [0, 0, addr, 0, 0],
        'any_key': [0] * 5, 'reject': [0] * 5, 'other': [0, 0, extra, 0, 0],
    }
    data = dict(schema=1, times=list(range(5)), start=0, edges=5, clock='clk', scope='top.cache',
                directions={k: 'Output' if k in ('miss', 'ack') else 'Input' for k in values},
                widths={k: 8 if k in ('probe_key', 'scope_key') else 1 for k in values},
                io_delta={k: [[i, v, 0] if k == 'scope_key' and i == 2 else [i, v] for i, v in enumerate(seq)] for k, seq in values.items()})
    return dict(data, context_sha256=fingerprint(data))


@pytest.fixture
def pair():
    cfg = ScopeCheck(helper='drop_key', event_valid='invalidate', request_valid='probe',
                     arguments={'key': 'scope_key', 'wild': 'any_key'}, guards={'reject': 0},
                     keys=[dict(argument='key', target='probe_key', ignore_low_bits=2, wildcard='wild')],
                     reset='rst', response_valid='ack', response_value='miss', on_match=1,
                     control_workspace='extra', control_run='results/run', control_node='control')
    args = {k: dict(source='default', known=True, value=0) for k in ('key', 'wild')}
    site = dict(callee=dict(name='drop_key'), caller=dict(line=85), arguments=args)
    return cfg, dict(clock_data=trace(0), source=dict(calls=[site], diagnostics=[])), trace(32)


def amend(t, key, edge, value):
    t['io_delta'][key][edge][1] = value
    if key == 'any_key' and edge == 2 and value == 1:
        t['io_delta'][key][edge] = [edge, value, 0]
    t.pop('context_sha256')
    t['context_sha256'] = fingerprint(t)


def test_scope_membership_and_single_change(pair):
    check, context, control = pair
    observed = compare_scope(*pair)
    assert observed['status'] == 'outside_required_scope'
    assert observed['terms'][0]['covered'] is False and observed['control_terms'][0]['covered']
    assert observed['window']['observed'] == 0 and observed['control']['observed'] == 1
    # The same selector expression can use a wildcard in another control.
    alternate = trace(0)
    amend(alternate, 'any_key', 2, 1)
    amend(alternate, 'miss', 4, 1)
    assert compare_scope(check, context, alternate)['control_terms'][0]['wildcard']


def test_optional_ready_is_an_output_and_backpressure_blocks_proof(pair):
    cfg, context, control = pair
    cfg.request_ready = 'ready'
    for t in (context['clock_data'], control):
        t['directions']['ready'] = 'Output'
        t['widths']['ready'] = 1
        t['io_delta']['ready'] = [[i, 1] for i in range(5)]
        amend(t, 'ready', 0, 0)
    assert compare_scope(*pair)['status'] == 'outside_required_scope'
    amend(control, 'ready', 4, 0)
    with pytest.raises(ValueError, match='backpressure'):
        compare_scope(*pair)


@pytest.mark.parametrize('scenario', [
    'wrong_default', 'unknown_default', 'unknown_zero', 'held_in_reset', 'inactive',
    'different_request', 'wrong_timing', 'confounding_input', 'no_effect', 'no_coverage',
    'not_warm', 'extra_event', 'ambiguous_call', 'wrong_helper', 'dynamic', 'wrong_direction',
    'wildcard_already', 'scope_pin_is_target', 'skewed_pulse', 'bad_checksum', 'partial_call',
])
def test_uncertain_or_unrelated_observations_never_refute(pair, scenario):
    cfg, context, control = pair
    raw = context['clock_data']
    calls = context['source']['calls']
    if scenario == 'wrong_default':
        calls[0]['arguments']['wild']['value'] = 1
    if scenario == 'unknown_default':
        calls[0]['arguments']['key']['known'] = False
    if scenario == 'unknown_zero':
        amend(raw, 'any_key', 2, None)
    if scenario == 'held_in_reset':
        amend(raw, 'rst', 4, 1)
    if scenario == 'inactive':
        amend(raw, 'ack', 4, 0)
    if scenario == 'different_request':
        amend(control, 'probe_key', 4, 33)
    if scenario == 'wrong_timing':
        cfg.response_delay = 1
    if scenario == 'confounding_input':
        amend(control, 'other', 2, 1)
    if scenario == 'no_effect':
        amend(control, 'miss', 4, 0)
    if scenario == 'no_coverage':
        amend(control, 'scope_key', 2, 4)
    if scenario == 'not_warm':
        amend(raw, 'miss', 1, 1)
    if scenario == 'extra_event':
        amend(control, 'invalidate', 3, 1)
    if scenario == 'ambiguous_call':
        calls.append(deepcopy(calls[0]))
    if scenario == 'wrong_helper':
        cfg.helper = 'different_function'
    if scenario == 'partial_call':
        context['source']['diagnostics'].append('Incomplete inputs')
    if scenario == 'dynamic':
        calls[0]['arguments']['wild']['value'] = None
    if scenario == 'wrong_direction':
        control['directions']['scope_key'] = 'Output'
    if scenario == 'wildcard_already':
        for t in [raw, control]:
            amend(t, 'any_key', 2, 1)
        calls[0]['arguments']['wild']['value'] = 1
    if scenario == 'scope_pin_is_target':
        cfg.keys[0].target = 'scope_key'
    if scenario == 'skewed_pulse':
        amend(control, 'scope_key', 1, 1)
    if scenario == 'bad_checksum':
        control['io_delta']['any_key'][0][1] = 1
    with pytest.raises(ValueError):
        compare_scope(cfg, context, control)


@pytest.mark.parametrize('objection', ['none', 'valid', 'unknown', 'no_counter', 'interface',
                                       'same_reviewer', 'no_clause', 'contradiction', 'missing_test'])
def test_scope_alone_cannot_discard_a_failure(pair, objection):
    from rca.claim_review import Citation, ClauseReview

    ns = SimpleNamespace
    rule = Citation(path='spec.adoc', line=8, quote='A different key may remain cached.')
    clause = ClauseReview(source=rule, version='v2', effect='allows_observed', applicability='key comparison')
    case = dict(scope_check=compare_scope(*pair), location=['tests/test_drop.py', '42'], signed_rtl=['Unit.sv'])
    facts = dict(project='ut', cases={'s': case}, semantics={'tests': {'s': dict(lines=[42], literal_expected=1)}})
    test = ns(validity='invalid', test_expected='1', source=Citation(path='ut/tests/test_drop.py', line=42, quote='miss'))
    review = ns(test_reviews={'s': test})
    pin = Citation(path='Unit.sv', line=9, quote='assign miss = miss_reg;')
    observation = dict(stimulus='reachable', timing='sampled', observation='consumed')
    plan = ns(scope_checks={'s': pair[0]}, operator=ns(clauses={'c': [clause]}),
              test_checks={'s': dict(validity='invalid', test_expected='1', **observation)},
              bindings={'c': ns(spec_path=rule.path, spec_line=rule.line)})
    claim = ns(claim_id='c', case_refs=['s'], expected='1', observed='0', counterevidence=[rule])
    assessment = ns(clauses=[clause], checks={'s': ns(consumer=pin, **observation)})
    issues = {'s': ['test_not_validated', 'operator_test_not_valid']}
    if objection == 'valid':
        test.validity = 'valid'
    if objection == 'unknown':
        test.validity = 'uncertain'
    if objection == 'no_counter':
        claim.counterevidence = []
    if objection == 'interface':
        issues['s'].append('stimulus_unknown')
    if objection == 'same_reviewer':
        issues['s'].append('copied_test_review')
    if objection == 'no_clause':
        assessment.clauses = []
    if objection == 'contradiction':
        clause.effect = 'requires_expected'
    if objection == 'missing_test':
        review.test_reviews.clear()
    assert bool(scope_gaps(facts, plan, review, claim, assessment, issues, 'refuted')) == (objection != 'none')
    assert scope_gaps(facts, plan, review, claim, assessment, issues, 'confirmed')


@pytest.mark.parametrize('reason', ['extra', 'negative', 'unresolved', 'used', 'different_revision', 'counter'])
def test_secondary_reading_is_set_aside_only_when_unnecessary(reason):
    from rca.claim_review import Citation, ClauseReview
    from rca.claim_review.selector_scope import scope_context

    def clause(n, effect='allows_observed'):
        return ClauseReview(source=Citation(path='standard.md', line=n, quote=f'clause {n}'),
                            effect=effect, version='v1', applicability='selector')
    primary, extra = clause(4), clause(7)
    other = clause(7, 'unspecified')
    ns = SimpleNamespace
    plan = ns(operator=ns(clauses={'c': [primary, extra]}),
              bindings={'c': ns(adopted=True, spec_path='standard.md', spec_line=4)})
    claim = ns(claim_id='c', case_refs=['s'], counterevidence=[primary.source])
    port = ns(producer=primary.source, consumer=primary.source, timing_source=primary.source)
    assessment = ns(clauses=[primary, other], checks={'s': port})
    if reason == 'negative':
        other.effect = 'requires_expected'
    if reason == 'unresolved':
        other.effect = 'unresolved'
    if reason == 'used':
        port.timing_source = other.source
    if reason == 'different_revision':
        other.version = 'v2'
    if reason == 'counter':
        claim.counterevidence.append(extra.source)
    diffs = scope_context(plan, claim, assessment)
    assert bool(diffs) == (reason == 'extra')
    if diffs:
        assert diffs[0]['excluded_from_support']
    assert extra.effect == 'allows_observed'
