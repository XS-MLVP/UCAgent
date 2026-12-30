"""End-to-end audit checks with a minimal, controlled CASE boundary."""

from copy import deepcopy

import pytest

from rca import claim_review as audit
from rca.claim_review.assessment import transaction_facts
from rca.claim_review.transactions import TransactionCheck
from rca.review_reporting import render
from toffee_ut.workspace.paths import digest


@pytest.fixture
def demo(tmp_path, monkeypatch):
    def ref(path, line, quote):
        return dict(path=path, line=line, quote=quote)

    def put(path, text):
        f = tmp_path / path
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_text(text)
        return digest(f)

    put('bug.md', 'BUG1 accepted result differs\n')
    put('spec.adoc', 'Interface v1 expects 1\n')
    put('arch.md', 'ISA v2 permits both values\n')
    put('chip/Unit.sv', 'module Unit; endmodule')
    put('chip/Bus.sv', 'assign data = done;\nassign fire = valid & ready;')
    rtl = put('Unit.sv', 'module Unit; endmodule')
    path = 'tests/test_d.py'
    source = 'ut/' + path
    sha = put(source, 'def test_out():\n    assert bus.result == 1\n')
    node = path + '::test_out[3]'
    selector = 'B'
    nav = dict(definition=dict(path=source, start=1, end=2), helper_refs=[])
    case = dict(
        nodeid=node,
        run='results/first',
        same_native_failure=True,
        reproduced_failure=True,
        source_context=nav,
        report='bug.md',
        waveforms=[],
        original_signature='first',
        verdict={'verdict': 'rtl'},
    )
    failure = 'E       assert 0 == 1\n' + path + ':2: AssertionError'
    record = dict(source_after={path: sha, 'workspace:Unit.sv': rtl}, files=['junit.xml'])
    signed = dict(record=record, cases=dict(cases={node: dict(phases={'call': dict(failure=failure)})}))
    monkeypatch.setattr(audit, 'case_facts', lambda *a, **kw: {selector: deepcopy(case)})
    monkeypatch.setattr(audit, 'archived_run', lambda *a, **kw: signed)

    binding = dict(
        sources=['bug.md#1'],
        cases=[selector],
        stimulus='a=3',
        observed='0',
        expected='1',
        spec_path='spec.adoc',
        spec_line=1,
        version='v1',
        applicability='legal inputs',
        derivation='bits are set',
        adopted=True,
    )
    plan = audit.AuditPlan(
        review_id='bus',
        documents=['bug.md'],
        specifications=['spec.adoc', 'arch.md'],
        rtl=['Unit.sv'],
        interface_anchor='chip/Unit.sv',
        interface_rtl=['chip/Bus.sv'],
        cases=[selector],
        bindings={'C': binding},
        test_checks={
            'B': dict(
                reset='clear',
                sampling='on transfer',
                model='constant',
                environment='simulated',
                rationale='expected after transfer',
            )
        },
    )
    rule = ref('spec.adoc', 1, 'expects 1')
    other = ref('arch.md', 1, 'permits both')
    claim = dict(
        claim_id='C',
        sources=[ref('bug.md', 1, 'accepted result')],
        spec=[rule, other],
        expected='1',
        observed='0',
        stimulus='a=3',
        fixture='ready bus',
        oracle='constant',
        sampling='on transfer',
        case_refs=['B'],
        decision='confirmed',
        rationale='wrong on handshake',
        next_action='inspect driver',
    )
    check = dict(
        stimulus='reachable',
        producer=ref('chip/Bus.sv', 1, 'assign data'),
        observation='consumed',
        consumer=ref('chip/Bus.sv', 2, 'valid & ready'),
        timing='sampled',
        timing_source=rule,
        reasoning='Stable input was accepted',
    )
    evidence = dict(
        clauses=[
            dict(
                source=rule, version='v1', applicability='current implementation', effect='requires_expected'
            ),
            dict(source=other, version='v2', applicability='other extension', effect='inapplicable'),
        ],
        checks={'B': check},
    )
    review = audit.Review(
        claims=[claim],
        assessments={'C': evidence},
        test_reviews={
            'B': dict(
                source=ref(source, 2, 'assert bus.result'),
                test_expected='1',
                validity='valid',
                rationale='expected after transfer',
            )
        },
    )

    def inspect():
        # Regression fixture for the published schema 4 contract format.
        return audit.inventory(tmp_path, 'ut', 'Unit', plan, schema=4)

    def submit(facts=None):
        return audit.adjudicate(tmp_path, facts or inspect(), review)

    return plan, review, inspect, submit


def test_review_and_html(demo, tmp_path):
    plan, review, inspect, submit = demo
    assert not plan.semantic_review
    result = submit()
    assert result['schema'] == 4 and not result['assessment']['C']['case_confirmation_gaps']['B']
    assert '条款适用性' in render(result, tmp_path / 'reports', tmp_path)
    review.test_reviews['B'].test_expected = '0'
    with pytest.raises(ValueError, match='expectation_mismatch'):
        submit()


def test_literal_contradiction_is_checked_without_sentence_mode(demo):
    _, _, inspect, submit = demo
    facts = inspect()
    assert facts['semantics']['tests']['B']['literal_expected'] == 1
    facts['semantics']['tests']['B']['literal_expected'] = 0
    with pytest.raises(ValueError, match='assertion_literal_mismatch'):
        submit(facts)


def test_parenthesized_pytest_equality_keeps_both_values(demo):
    from rca.claim_review.attribution import equality_operands
    _, _, inspect, submit = demo
    facts = inspect()
    facts['cases']['B']['assertion'] = ['assert (0 == 1)']
    assert submit(facts)['status'] == 'reviewed'
    for expression in ['assert (1 == 0)', 'assert (2 == 1)', 'assert 0 == 2']:
        facts['cases']['B']['assertion'] = [expression]
        with pytest.raises(ValueError, match='native equality failure'):
            submit(facts)
    assert equality_operands('assert (0 == 1)', 3) == ('(0', '1)')
    assert equality_operands('assert (0 == 0 and 1 == 0)', 4) is None


def test_inapplicable_standard_cannot_prove_legal_input(demo):
    _, review, _, submit = demo
    review.assessments['C'].checks['B'].producer = review.claims[0].spec[1]
    with pytest.raises(ValueError, match='interface_clause_not_reviewed'):
        submit()


@pytest.mark.parametrize(
    'field,value,reason',
    [
        ('stimulus', 'invalid', 'stimulus_invalid'),
        ('stimulus', 'unknown', 'stimulus_unknown'),
        ('observation', 'inactive', 'observation_inactive'),
        ('observation', 'unknown', 'observation_unknown'),
        ('observation', 'required_output', 'output_guarantee'),
        ('timing', 'invalid', 'timing_invalid'),
        ('timing', 'extra_response', 'unmatched_response_not_proven'),
    ],
)
def test_guard_invalid_conclusions(demo, field, value, reason):
    _, review, _, submit = demo
    setattr(review.assessments['C'].checks['B'], field, value)
    with pytest.raises(ValueError, match=reason):
        submit()


def test_protocol_evidence(demo):
    _, review, inspect, submit = demo
    review.assessments['C'].checks['B'].timing = 'extra_response'
    facts = inspect()
    for status in ('pending', 'balanced', 'inconclusive'):
        facts['cases']['B']['transactions'] = {'status': status}
        with pytest.raises(ValueError, match='unmatched_response_not_proven'):
            submit(facts)
    facts['cases']['B']['transactions'] = {'status': 'unmatched_response'}
    assert submit(facts)['status'] == 'reviewed'


def test_signed_waveform_not_from_other_case(tmp_path):
    request = TransactionCheck(
        waveform='ut/other.fst',
        clock='clk',
        reset='rst',
        req_valid='v',
        req_ready='r',
        resp_valid='ov',
        resp_ready='or',
    )
    with pytest.raises(ValueError, match='not bound'):
        transaction_facts(tmp_path, 'ut', 'Unit', {}, dict(waveforms=['ut/selected.fst']), request)


def test_timeout_needs_applicable_bound(demo):
    _, review, inspect, submit = demo
    facts = inspect()
    facts['semantics']['tests']['B']['timeout'] = True
    check = review.assessments['C'].checks['B']
    with pytest.raises(ValueError, match='timeout_is_not_a_deadline'):
        submit(facts)
    check.timing = 'deadline'
    check.timing_source = review.claims[0].spec[1]
    with pytest.raises(ValueError, match='missing_independent_deadline'):
        submit(facts)


def test_scope_conflicts_and_revision(demo):
    _, review, inspect, submit = demo
    primary, arch = review.assessments['C'].clauses
    arch.effect = 'allows_observed'
    with pytest.raises(ValueError, match='conflicting_requirements'):
        submit()
    arch.effect = 'unspecified'
    assert submit()['status'] == 'reviewed'
    arch.version = 'v20'
    with pytest.raises(ValueError, match='version'):
        submit()
    arch.version = 'sha256:' + inspect()['files']['arch.md']['sha256']
    assert submit()['status'] == 'reviewed'
    primary.effect = 'unresolved'
    with pytest.raises(ValueError, match='unresolved'):
        submit()


def test_missing_contract_does_not_erase_triage(demo):
    plan, review, _, submit = demo
    review.assessments.clear()
    with pytest.raises(ValueError, match='interface_review_missing'):
        submit()
    review.claims[0].decision = 'inconclusive'
    review.claims[0].gaps = ['input reachability']
    result = submit()
    assert 'missing_clause_review' in result['assessment']['C']['clause_gaps']
    assert not result['attribution']


def test_operator_contract_and_source_integrity(demo, tmp_path):
    plan, review, inspect, submit = demo
    plan.test_checks['B']['timing'] = 'deadline'
    with pytest.raises(ValueError, match='operator_disagrees'):
        submit()
    plan.test_checks['B'].pop('timing')
    facts = inspect()
    (tmp_path / 'chip/Bus.sv').write_text('assign data = rejected;\n')
    with pytest.raises(ValueError, match='Citation mismatch'):
        submit(facts)
    (tmp_path / 'chip/Unit.sv').write_text('module Unit; wire other; endmodule')
    with pytest.raises(ValueError, match='Companion DUT'):
        inspect()


def test_catalog_and_report_are_not_specifications(demo, tmp_path):
    plan, review, inspect, submit = demo
    plan.specifications.append('catalog.json')
    (tmp_path / 'catalog.json').write_text('{}')
    with pytest.raises(ValueError, match='catalog'):
        inspect()
    plan.specifications.pop()
    review.assessments['C'].checks['B'].producer = review.claims[0].sources[0]
    with pytest.raises(ValueError, match='Unexpected citation'):
        submit()


def test_refute_with_explicit_allowance(demo, tmp_path):
    plan, review, _, submit = demo
    (tmp_path / 'spec.adoc').write_text('Interface v1 also permits zero')
    claim = review.claims[0]
    claim.decision = 'refuted'
    claim.spec[0].quote = 'permits zero'
    claim.counterevidence = [claim.spec[0]]
    plan.bindings['C'].expected = '0'
    main = review.assessments['C'].clauses[0]
    main.source = claim.spec[0]
    review.assessments['C'].checks['B'].timing_source = claim.spec[0]
    main.effect = 'allows_observed'
    review.test_reviews['B'].validity = 'invalid'
    assert submit()['review']['claims'][0]['decision'] == 'refuted'
    main.effect = 'unspecified'
    with pytest.raises(ValueError, match='counterproof_not_established'):
        submit()
