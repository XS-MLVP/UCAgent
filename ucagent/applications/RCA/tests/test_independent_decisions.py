"""The same evidence must survive renaming, ablation and re-verification."""

import hashlib
import json

import pytest

from rca import claim_review as cr
from rca.claim_review.independent import freeze
from rca.decisions import run_audit
from rca.evidence_workflows import checked_audit, root_selectors
from rca.validation import fingerprint


@pytest.fixture
def experiment(tmp_path, monkeypatch):
    base = tmp_path / 'ut'
    (base / 'tests').mkdir(parents=True)
    test = 'tests/test_bus.py'
    (base / test).write_text('def test_guard():\n    assert ready == 1\n')
    (tmp_path / 'design.adoc').write_text('Unit v1 expects 1 on a transfer\n')
    (tmp_path / 'bug.md').write_text('BUG1 no response\n')
    (tmp_path / 'Unit.sv').write_text('assign ready = valid;\n')

    def sig(f):
        return hashlib.sha256(f.read_bytes()).hexdigest()

    rec = dict(
        source_after={test: sig(base / test), 'workspace:Unit.sv': sig(tmp_path / 'Unit.sv')},
        files=['junit.xml'],
    )
    node = test + '::test_guard'
    data = dict(
        record=rec,
        cases={
            'cases': {node: {'phases': {'call': {'failure': f'E   assert 0 == 1\n{test}:2: AssertionError'}}}}
        },
    )
    original = dict(
        nodeid=node,
        original_signature='original',
        replay_signature='replay',
        first_failure='hash',
        run='results/original',
        report='bug.md',
        waveforms=[],
        native_classes=['DUTUnit'],
        seed=37,
        same_native_failure=False,
        verdict={'verdict': 'inconclusive'},
        reproduced_failure=True,
        source_context=dict(definition=dict(path='ut/' + test, start=1, end=2), helper_refs=[]),
    )
    monkeypatch.setattr(cr, 'case_facts', lambda *args, **kw: {'s': dict(original)})
    monkeypatch.setattr(cr, 'archived_run', lambda *args, **kwargs: data)
    rule = dict(path='design.adoc', line=1, quote='expects 1 on a transfer')
    clause = dict(source=rule, version='v1', effect='requires_expected', applicability='transfer')
    plan = cr.AuditPlan(
        review_id='test',
        cases=['s'],
        documents=['bug.md'],
        specifications=['design.adoc'],
        rtl=['Unit.sv'],
        operator=dict(reviewer='operator', clauses={'c': [clause]}),
        bindings={
            'c': dict(
                sources=['bug.md#1'],
                cases=['s'],
                expected='1',
                observed='0',
                stimulus='transfer',
                spec_path='design.adoc',
                spec_line=1,
                version='v1',
                adopted=True,
                applicability='one port',
                derivation='bus rule',
            )
        },
        test_checks={
            's': dict(
                validity='valid',
                test_expected='1',
                model='bus',
                reset='clear',
                sampling='stable',
                environment='seed 37',
                rationale='Only responses to transfers are observed.',
            )
        },
    )
    review = cr.Review(
        reviewer='audit-team',
        claims=[
            dict(
                claim_id='c',
                sources=[dict(path='bug.md', line=1, quote='no response')],
                spec=[rule],
                case_refs=['s'],
                expected='1',
                observed='0',
                stimulus='transfer',
                fixture='DUT',
                oracle='ready',
                sampling='after settle',
                rationale='Ready stays low',
                next_action='inspect the select',
            )
        ],
        assessments={
            'c': dict(
                clauses=[clause],
                checks={
                    's': dict(
                        stimulus='reachable',
                        producer=rule,
                        consumer=rule,
                        timing_source=rule,
                        observation='required_output',
                        timing='sampled',
                        reasoning='The transfer is held at the pins',
                    )
                },
            )
        },
        test_reviews={
            's': dict(
                source=dict(path='ut/' + test, line=2, quote='assert ready == 1'),
                validity='valid',
                test_expected='1',
                rationale='Public response pin, sampled at the specified time',
            )
        },
    )
    return (tmp_path, 'ut', 'Unit'), plan, review, original


def evaluate(args, plan, review):
    if plan.operator:
        freeze(*args, plan)
    facts = cr.inventory(*args, plan)
    return cr.adjudicate(args[0], facts, review)


@pytest.mark.parametrize('label', ['c', 'X317', 'A4', 'L2', 'P9'])
def test_renaming_and_absent_driver_do_not_gate_violation(experiment, label):
    args, p, r, _ = experiment
    p.bindings[label] = p.bindings.pop('c')
    p.operator.clauses[label] = p.operator.clauses.pop('c')
    r.assessments[label] = r.assessments.pop('c')
    r.claims[0].claim_id = label
    result = evaluate(args, p, r)
    x = result['decisions'][label]
    assert x['violation'] == 'confirmed' and x['mechanism']['status'] == 'unknown'
    assert x['observation']['status'] == 'reproduced' and x['repair']['status'] == 'not_evaluated'
    assert r.claims[0].decision == 'assess' and r.test_reviews['s'].validity == 'valid'
    assert not result['attribution']


def test_no_circular_test_approval(experiment):
    args, p, r, _ = experiment
    p.test_checks['s']['rationale'] = '   ' + r.test_reviews['s'].rationale.upper()
    rec = evaluate(args, p, r)
    assert 'copied_test_review' in rec['assessment']['c']['case_confirmation_gaps']['s']
    assert rec['decisions']['c']['violation'] == 'inconclusive'
    r.claims[0].decision = 'confirmed'
    with pytest.raises(ValueError, match='disagrees'):
        evaluate(args, p, r)


def test_two_independent_channels_required(experiment):
    args, p, r, _ = experiment
    r.reviewer = 'Operator'
    rec = evaluate(args, p, r)
    assert 'missing_distinct_reviewer' in rec['assessment']['c']['clause_gaps']
    p.operator = None
    r.reviewer = 'different'
    rec = evaluate(args, p, r)
    assert 'no_frozen_independent_review' in rec['assessment']['c']['clause_gaps']


def test_immutable_basis_and_counterfactual_downgrade(experiment):
    args, p, r, _ = experiment
    with pytest.raises(ValueError, match='Freeze'):
        cr.inventory(*args, p)
    freeze(*args, p)
    r.claims[0].decision = 'inconclusive'
    r.claims[0].gaps = ['arbitrary downgrade']
    with pytest.raises(ValueError, match='disagrees'):
        evaluate(args, p, r)
    p.test_checks['s']['validity'] = 'invalid'
    with pytest.raises(ValueError, match='changed'):
        cr.inventory(*args, p)
    with pytest.raises(ValueError, match='changed'):
        freeze(*args, p)


def test_claim_contract_does_not_hide_mechanism_or_force_probe(experiment):
    args, p, r, _ = experiment
    p.bindings['c'].adopted = False
    r.claims[0].root_id = 'R'
    r.roots = [
        cr.Root(
            root_id='R',
            rtl={'path': 'Unit.sv', 'line': 1, 'quote': 'ready = valid;'},
            mechanism='output follows request',
            alternatives=['check protocol'],
        )
    ]
    result = evaluate(args, p, r)
    assert result['decisions']['c']['violation'] == 'inconclusive'
    assert result['decisions']['c']['mechanism']['status'] == 'localized'
    assert root_selectors(result, 'R', 'original') == {'s'}
    assert root_selectors(result, 'R', 'other') == set()
    assert 'probe_only' not in result['plan']


def test_timeout_needs_actual_proof_and_signed_obligation(experiment):
    args, p, r, _ = experiment
    p.test_checks['s'].update(timing='nonprogress', obligation='eventual', validity='uncertain')
    r.test_reviews['s'].validity = 'uncertain'
    r.assessments['c'].checks['s'].timing = 'nonprogress'
    rec = evaluate(args, p, r)
    assert rec['decisions']['c']['violation'] == 'inconclusive'
    assert 'missing_nonprogress_proof_or_obligation' in rec['assessment']['c']['case_confirmation_gaps']['s']


def test_no_prior_confirmation_substitutes_for_a_replay(experiment):
    args, p, r, case = experiment
    case.update(reproduced_failure=False, same_native_failure=True)
    row = evaluate(args, p, r)['decisions']['c']
    assert row['observation']['status'] == 'unverified'
    assert row['violation'] == 'inconclusive'


def test_cached_claim_requires_exact_review_new_request_and_reference(experiment):
    args, p, r, _ = experiment
    origin = args[0]
    freeze(*args, p)
    request = json.dumps(
        {'model': 'reviewer', 'messages': [{'role': 'user', 'content': 'Review the design'}]}
    ).encode()
    body = dict(claim=r.claims[0].model_dump(), assessment=r.assessments['c'].model_dump())
    response = json.dumps(
        dict(
            id='req-1', model='reviewer', finish='stop', input=hashlib.sha256(request).hexdigest(), review=body
        )
    ).encode()
    (origin / 'request').write_bytes(request)
    (origin / 'reply').write_bytes(response)
    p.model_inputs = {
        'c': cr.ModelInput(
            request='request', receipt='reply', receipt_sha256=hashlib.sha256(response).hexdigest()
        )
    }
    (origin / 'audit.json').write_text(p.model_dump_json())
    rec = run_audit(*args, 'audit.json', r, commit=True)
    assert rec['decisions']['c']['violation'] == 'confirmed'
    folder = origin / 'ut/results/bug-review/test'
    assert fingerprint(checked_audit(*args, folder)) == rec['evidence']
    r.claims[0].rationale = 'posthoc alteration'
    with pytest.raises(ValueError, match='cached model review'):
        evaluate(args, p, r)
    (origin / 'request').write_bytes(request + b' ')
    with pytest.raises(ValueError, match='request_hash_mismatch'):
        checked_audit(*args, folder)


def test_wrong_adoc_line_never_becomes_a_local_clause(experiment):
    args, p, _, _ = experiment
    p.operator.clauses['c'][0].source.line = 99
    with pytest.raises(ValueError, match='operator clause'):
        freeze(*args, p)


def test_inspect_does_not_disclose_frozen_answers(experiment):
    from rca.evidence_workflows import reviewer_inputs

    args, p, _, _ = experiment
    freeze(*args, p)
    facts = cr.inventory(*args, p)
    public = reviewer_inputs(facts)
    assert public['assignments'] == {'c': {'cases': ['s'], 'sources': ['bug.md#1']}}
    assert 'test_checks' not in public['plan'] and 'bindings' not in public['plan']
    assert 'operator' not in public['plan'] and 'verdict' not in public['cases']['s']
    assert 'operator' in facts['plan'] and 'verdict' in facts['cases']['s']


def test_patch_results_cannot_silently_change_claim(experiment):
    args, p, r, _ = experiment
    result = evaluate(args, p, r)
    assert result['decisions']['c']['repair'] == {'status': 'not_evaluated'}
    assert result['decisions']['c']['violation'] == 'confirmed'
    r.claims[0].decision = 'inconclusive'
    with pytest.raises(ValueError, match='disagrees'):
        evaluate(args, p, r)


@pytest.fixture
def supplement(experiment):
    args, plan, review, observation = experiment
    w = args[0]
    # A synthetic, already verified mechanism. The actual verifier is tested separately.
    observation['isolation'] = dict(status='interference', original_offset=-1, observed=0)
    plan.operator.clauses['c'][0].effect = 'unspecified'
    review.assessments['c'].clauses[0].effect = 'unspecified'
    review.assessments['c'].checks['s'].observation = 'consumed'
    plan.test_checks['s']['validity'] = 'uncertain'
    review.test_reviews['s'].validity = 'uncertain'
    (w / 'initial.json').write_text(plan.model_dump_json())
    freeze(*args, plan)
    original = run_audit(*args, 'initial.json', review, commit=True)
    assert original['decisions']['c']['violation'] == 'inconclusive'
    assert original['followups']['c']['status'] == 'needs_contract'
    cfg = dict(previous_review_id=plan.review_id, previous_evidence=original['evidence'], claim_id='c')
    plan.review_id = 'supplement'
    for role, filename, rev, statement in [
        ('design', 'Unit.scala', 'a', '// Accept the held transfer at the next edge.'),
        ('clarification', 'response.txt', 'b', 'The request must be accepted after one edge.'),
    ]:
        (w / filename).write_text(statement)
        digest = hashlib.sha256(statement.encode()).hexdigest()
        cfg[role] = dict(path=filename, revision=rev * 40, lines=[1], sha256=digest,
                         url='https://example.org/changes/' + rev * 40)
        plan.specifications.append(filename)
        ref = cr.Citation(path=filename, line=1, quote=statement)
        rule = cr.ClauseReview(source=ref, version='sha256:' + digest,
                               applicability='held request', effect='requires_expected')
        plan.operator.clauses['c'].append(rule.model_copy(deep=True))
        review.assessments['c'].clauses.append(rule)
        review.claims[0].spec.append(ref)
    plan.intent_supplement = cr.IntentSupplement(**cfg)
    plan.bindings['c'].spec_path = 'Unit.scala'
    plan.bindings['c'].version = plan.operator.clauses['c'][1].version
    plan.test_checks['s']['validity'] = review.test_reviews['s'].validity = 'valid'
    interface = review.assessments['c'].checks['s']
    interface.producer = interface.consumer = interface.timing_source = review.claims[0].spec[1]
    return args, plan, review, original


def test_signed_supplement_preserves_historical_result(supplement):
    from rca.evidence_workflows import reviewer_inputs

    args, p, r, old = supplement
    r.assessments['c'].clauses[0].effect = 'inapplicable'
    frozen = evaluate(args, p, r)
    assert frozen['decisions']['c']['violation'] == 'confirmed'
    assert frozen['decisions']['c']['basis'] == 'supplemental_design_intent'
    assert frozen['assessment']['c']['context_differences'][0]['excluded_from_support']
    visible = reviewer_inputs(cr.inventory(*args, p))
    assert 'intent_evidence' not in visible and 'intent_supplement' not in visible['plan']
    assert visible['design_sources']['design']['lines'] == [1]
    original = checked_audit(*args, args[0] / 'ut/results/bug-review/test')
    assert old['evidence'] == fingerprint(original)
    assert original['decisions']['c']['violation'] == 'inconclusive'


@pytest.mark.parametrize('change', ['disagree', 'allows', 'unresolved', 'invalid', 'uncertain',
                                    'unreachable', 'operator', 'timing', 'test-expected', 'context_used', 'clipped'])
def test_supplement_does_not_override_a_live_objection(supplement, change):
    args, p, r, _ = supplement
    rules = r.assessments['c'].clauses
    checks = r.assessments['c'].checks['s']
    if change == 'disagree':
        rules[-1].effect = 'unspecified'
    if change == 'allows':
        rules[0].effect = 'allows_observed'
    if change == 'unresolved':
        rules[0].effect = 'unresolved'
    if change in ('invalid', 'uncertain'):
        p.test_checks['s']['validity'] = r.test_reviews['s'].validity = change
    if change == 'unreachable':
        checks.stimulus = 'invalid'
    if change == 'operator':
        p.operator.clauses['c'][-1].effect = 'unspecified'
    if change == 'timing':
        checks.timing = 'unknown'
    if change == 'test-expected':
        r.test_reviews['s'].test_expected = '0'
    if change == 'context_used':
        checks.timing_source = rules[0].source
        rules[0].effect = 'requires_expected'
    if change == 'clipped':
        rules[-1].source.quote = r.claims[0].spec[-1].quote = 'request'
    rec = evaluate(args, p, r)
    assert rec['decisions']['c']['violation'] == 'inconclusive'
    assert rec['decisions']['c']['repair'] == {'status': 'not_evaluated'}


@pytest.mark.parametrize('change', ['revision', 'url', 'line', 'new_expectation', 'reuse_id',
                                    'previous_digest', 'drop_original_clause', 'substitute', 'assignment'])
def test_mismatched_or_circular_intent_fails_closed(supplement, change):
    args, p, r, _ = supplement
    spec = p.intent_supplement
    if change == 'revision':
        spec.design.revision = 'c' * 40
    if change == 'url':
        spec.design.url = 'https://example.org/main/Unit.scala'
    if change == 'line':
        spec.design.lines = [5]
    if change == 'new_expectation':
        p.bindings['c'].expected = 'x'
    if change == 'reuse_id':
        p.review_id = 'test'
    if change == 'previous_digest':
        spec.previous_evidence = '2' * 64
    if change == 'drop_original_clause':
        p.operator.clauses['c'].pop(0)
    if change == 'substitute':
        spec.clarification.sha256 = spec.design.sha256
    if change == 'assignment':
        text = 'ready := valid'
        (args[0] / 'Unit.scala').write_text(text)
        spec.design.sha256 = hashlib.sha256(text.encode()).hexdigest()
        p.operator.clauses['c'][1].source.quote = text
        p.operator.clauses['c'][1].version = 'sha256:' + spec.design.sha256
        p.bindings['c'].version = 'sha256:' + spec.design.sha256
    with pytest.raises(ValueError):
        freeze(*args, p)


def test_unanimous_deferral_prompts_evidence_not_reclassification(tmp_path):
    from rca.claim_review.intent import blind_followups

    row = dict(dut='different', item='ref', packet='packet', nodes=['test'],
               verdict='open', votes={'open': 2}, mechanism='established', contract='unspecified',
               panels=[dict(opinion=dict(challenge='check allocation timing'))])
    records = [row, dict(row, item='q', verdict='test'), dict(row, item='x', mechanism='localized')]
    src = tmp_path / 'blind-findings.json'
    src.write_text(json.dumps(records))
    seal = {'blind-findings.json': hashlib.sha256(src.read_bytes()).hexdigest()}
    (tmp_path / 'sealed.json').write_text(json.dumps({**seal, 'seal': fingerprint(seal)}))
    queue = blind_followups(tmp_path)
    assert queue['examined'] == 3
    assert [(r['item'], r['status']) for r in queue['followups']] == [('ref', 'needs_contract')]
    assert json.loads(src.read_bytes()) == records
    src.write_text('[]')
    with pytest.raises(ValueError, match='digest'):
        blind_followups(tmp_path)


def test_background_difference_not_relaxed_without_new_duty(experiment):
    args, p, r, _ = experiment
    r.assessments['c'].clauses[0].effect = 'inapplicable'
    result = evaluate(args, p, r)
    assert result['decisions']['c']['violation'] == 'inconclusive'
    assert 'different_clause_assessments' in result['assessment']['c']['clause_gaps']


@pytest.mark.parametrize('problem', ['no_operator', 'no_binding', 'old_conflict', 'unresolved', 'missing_peer',
                                     'invalid_operator_test', 'invalid_peer_test', 'inactive', 'bad_stimulus'])
def test_do_not_discard_prior_counterevidence(supplement, problem):
    from rca.claim_review.intent import _prior_clauses

    args, _, _, _ = supplement
    parent = checked_audit(*args, args[0] / 'ut/results/bug-review/test')
    if problem == 'no_operator':
        parent['plan'].pop('operator')
    elif problem == 'no_binding':
        parent['plan'].pop('bindings')
    elif problem == 'missing_peer':
        parent['review'].pop('assessments')
    elif problem == 'old_conflict':
        parent['plan']['operator']['clauses']['c'][0]['effect'] = 'allows_observed'
    elif problem == 'invalid_operator_test':
        parent['plan']['test_checks']['s']['validity'] = 'invalid'
    elif problem == 'invalid_peer_test':
        parent['review']['test_reviews']['s']['validity'] = 'invalid'
    elif problem in ('inactive', 'bad_stimulus'):
        parent['assessment']['c']['case_confirmation_gaps']['s'].append(
            'observation_inactive' if problem == 'inactive' else 'stimulus_invalid')
    else:
        for rules in [parent['plan']['operator']['clauses']['c'], parent['review']['assessments']['c']['clauses']]:
            rules[0]['effect'] = 'unresolved'
    with pytest.raises(ValueError):
        _prior_clauses(parent, 'c')
