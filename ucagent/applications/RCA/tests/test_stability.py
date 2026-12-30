"""Guard population, comparison identity, qualification and external reference semantics."""

from copy import deepcopy
import hashlib
import json

import pytest

from rca.stability import compare_stability


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def vote(key, run, role, label='rtl', gaps=()):
    return dict(
        role=role,
        model='fixture',
        effort='high',
        backend='offline',
        session=f's{key}{run}{role}',
        response=f'r{key}{run}{role}',
        template=digest('role' + role),
        request=digest('prompt' + role + key),
        verdict=label,
        mechanism='established',
        contract='violated',
        gaps=list(gaps),
    )


def claim(key, run, label):
    return dict(
        key=key,
        subject=digest('case' + key),
        packet=digest('material' + key),
        votes=[vote(key, run, r, label) for r in ('a', 'b')],
    )


def study(*cases):
    return dict(
        kind='panel',
        design='repeat',
        cohort=[dict(key=k, root=g) for k, g, _, _ in cases],
        before=[claim(k, '1', a) for k, _, a, _ in cases],
        after=[claim(k, '2', b) for k, _, _, b in cases],
    )


def test_fixed_abc_requires_c_even_when_ab_agree():
    manifest = study(('x', 'g', 'rtl', 'rtl'))
    manifest['panel_policy'] = 'fixed_abc'
    result = compare_stability(manifest)
    assert not result['comparable']
    assert result['items'][0]['before']['missing'] == ['c']
    assert result['items'][0]['before']['label'] is None
    for side, run in [('before', '1'), ('after', '2')]:
        manifest[side][0]['votes'].append(vote('x', run, 'c', 'test'))
    result = compare_stability(manifest)
    assert result['comparable']
    assert set(result['primary_by_role']) == set('abc')
    assert result['items'][0]['before']['label'] == 'rtl'
    manifest['after'][0]['votes'][1]['gaps'] = ['bad_ref']
    assert compare_stability(manifest)['items'][0]['after']['label'] == 'open'


def audit(label='confirmed'):
    row = dict(
        key='x',
        subject=digest('same-node'),
        packet=digest('same-evidence'),
        version=7,
        operator=digest('first'),
        reviewer=digest('peer'),
        verdict='inconclusive',
        mechanism='unknown',
        gaps=['missing_pin'],
    )
    return dict(
        kind='audit',
        design='policy',
        cohort=[dict(key='x', root='R')],
        before=[row],
        after=[dict(row, version=8, mechanism='established', assurance='qualified', verdict=label, gaps=[])],
    )


def reference(root, positive):
    return dict(
        root=root, positive=positive, source='held-out document', digest=digest(root), independent=True
    )


def test_dedup_fixed_group_and_order_does_not_affect_changes():
    raw = study(('a', 'X', 'rtl', 'open'), ('b', 'X', 'test', 'rtl'), ('c', 'Y', 'refuted', 'test'))
    saved = deepcopy(raw)
    result = compare_stability(raw)
    assert saved == raw and result['comparable']
    assert result['primary']['label_changes'] == 6 and result['primary']['support_changes'] == 4
    assert result['claims']['label_changes'] == 3 and result['claims']['support_changes'] == 2
    assert result['roots']['support_changes'] == 0 and result['roots']['expected'] == 2
    assert 'reference_scores' not in result
    raw['before'].reverse()
    raw['after'][0]['votes'].reverse()
    assert compare_stability(raw) == result
    assert json.loads(json.dumps(result)) == result


def test_equal_counts_do_not_mask_changed_root_membership():
    result = compare_stability(study(('a', 'X', 'rtl', 'test'), ('b', 'Y', 'open', 'rtl')))
    assert result['roots']['gained'] == ['Y'] and result['roots']['lost'] == ['X']
    assert result['roots']['support_changes'] == 2


@pytest.mark.parametrize('field', ['subject', 'packet', 'template', 'request', 'model', 'effort', 'backend'])
def test_changed_input_cannot_establish_repeatability(field):
    raw = study(('x', 'root', 'rtl', 'rtl'))
    row = raw['after'][0]
    (row if field in ('subject', 'packet') else row['votes'][0])[field] = digest('new')
    result = compare_stability(raw)
    assert result['complete'] and not result['comparable'] and result['mismatched'] == ['x']


@pytest.mark.parametrize('field', ['session', 'response'])
def test_reused_receipts_do_not_count_as_replicates(field):
    raw = study(('x', 'root', 'rtl', 'test'))
    raw['after'][0]['votes'][0][field] = raw['before'][0]['votes'][1][field]
    with pytest.raises(ValueError, match=field):
        compare_stability(raw)


def test_context_experiment_requires_different_packet_but_same_prompt_template():
    raw = study(('x', 'root', 'rtl', 'test'))
    raw['design'] = 'context'
    assert not compare_stability(raw)['comparable']
    raw['after'][0]['packet'] = digest('new material')
    assert not compare_stability(raw)['comparable']
    for v in raw['after'][0]['votes']:
        v['request'] = digest('changed' + v['role'])
    assert compare_stability(raw)['comparable']
    v['template'] = digest('also changed instruction')
    assert not compare_stability(raw)['comparable']


@pytest.mark.parametrize(
    'problem',
    [
        'duplicate_cohort',
        'duplicate_case',
        'duplicate_subject',
        'duplicate_vote',
        'extra_vote',
        'template',
        'unregistered',
        'invalid_digest',
        'missing_gaps',
        'unqualified_rtl',
        'empty_key',
    ],
)
def test_malformed_input_rejected(problem):
    raw = study(('x', 'root', 'rtl', 'test'), ('z', 'root2', 'open', 'test'))
    old = raw['before'][0]
    v = old['votes'][0]
    if problem == 'duplicate_cohort':
        raw['cohort'].append(raw['cohort'][0])
    if problem == 'duplicate_case':
        raw['after'].append(raw['after'][1])
    if problem == 'duplicate_subject':
        raw['before'][1]['subject'] = old['subject']
    if problem == 'duplicate_vote':
        v['role'] = 'b'
    if problem == 'extra_vote':
        old['votes'].append(vote('x', '1', 'c'))
    if problem == 'template':
        v['template'] = old['votes'][1]['template']
    if problem == 'unregistered':
        raw['cohort'].pop()
    if problem == 'invalid_digest':
        v['request'] = ''
    if problem == 'missing_gaps':
        del v['gaps']
    if problem == 'unqualified_rtl':
        v['mechanism'] = 'localized'
    if problem == 'empty_key':
        raw['cohort'][0]['root'] = ' '
    with pytest.raises(ValueError):
        compare_stability(raw)


@pytest.mark.parametrize(
    'problem',
    [
        'missing_item',
        'missing_both',
        'missing_role',
        'missing_third',
        'contract_dispute',
        'mechanism_dispute',
    ],
)
def test_missing_data_keeps_population_and_cannot_be_a_negative(problem):
    raw = study(('x', 'A', 'rtl', 'open'), ('z', 'B', 'rtl', 'rtl'))
    raw['references'] = [reference('A', True)]
    votes = raw['after'][0]['votes']
    if problem in ('missing_item', 'missing_both'):
        raw['after'].pop(0)
    if problem == 'missing_both':
        raw['before'].pop(0)
    if problem == 'missing_role':
        votes.pop()
    if problem == 'missing_third':
        votes[0]['gaps'] = ['invalid_ref']
    if problem == 'contract_dispute':
        votes[1]['contract'] = 'allowed'
    if problem == 'mechanism_dispute':
        votes[1]['mechanism'] = 'unknown'
    out = compare_stability(raw)
    assert not out['complete'] and not out['comparable']
    assert out['missing']['after'] == ['x'] and out['claims']['expected'] == 2
    assert out['claims']['paired'] == 1 and out['claims']['missing'] == 1
    assert out['roots']['lost'] == [] and out['groups']['A']['after'] is None
    assert out['reference_scores']['after']['outcomes'] == {'A': 'missing'}


def test_unqualified_agreement_is_no_consensus():
    raw = study(('x', 'R', 'open', 'rtl'))
    votes = raw['after'][0]['votes']
    votes[0]['gaps'] = ['bad_ref:S1L3']
    votes[1]['gaps'] = ['bad_ref:S1L4']
    votes.append(vote('x', '2', 'c'))
    result = compare_stability(raw)
    assert result['comparable']
    assert result['primary']['paired'] == 2 and result['qualified_primary']['paired'] == 0
    assert result['third_requested'] == {'before': 0, 'after': 1}
    assert result['claims']['label_changes'] == 0
    assert result['items'][0]['before']['consensus'] and not result['items'][0]['after']['consensus']
    assert result['items'][0]['after']['label'] == 'open' and result['groups']['R']['after'] == 'open'


@pytest.mark.parametrize('field', ['subject', 'packet', 'operator', 'reviewer', 'version'])
def test_policy_replay_requires_same_signed_inputs_and_reviews(field):
    raw = audit()
    raw['after'][0][field] = 6 if field == 'version' else digest('other')
    assert not compare_stability(raw)['comparable']


def test_policy_reports_separate_status_axes():
    raw = audit(label='inconclusive')
    result = compare_stability(raw)
    assert result['comparable'] and result['claims']['support_changes'] == 0
    assert result['mechanism_pairs'] == {'paired': 1, 'changed': 1}
    assert result['assurance_pairs'] == {'paired': 0, 'changed': 0}
    assert result['items'][0]['gaps_resolved'] == ['missing_pin']
    raw['before'][0]['assurance'] = 'pending'
    assert compare_stability(raw)['assurance_pairs'] == {'paired': 1, 'changed': 1}
    raw['after'][0]['operator'] = raw['after'][0]['reviewer']
    with pytest.raises(ValueError, match='identical operator'):
        compare_stability(raw)


def test_no_assumed_truth_or_hidden_abstentions():
    raw = study(
        ('p', 'TP', 'rtl', 'rtl'),
        ('q', 'FP', 'rtl', 'rtl'),
        ('r', 'FN', 'refuted', 'refuted'),
        ('s', 'TN', 'refuted', 'refuted'),
        ('t', 'open', 'open', 'open'),
        ('u', 'test', 'test', 'test'),
        ('x', 'unspecified', 'rtl', 'rtl'),
    )
    raw['references'] = [
        reference(k, k in {'TP', 'FN', 'open', 'test'}) for k in ('TP', 'FP', 'TN', 'FN', 'open', 'test')
    ]
    out = compare_stability(raw)
    assert out['claims']['label_changes'] == 0
    scores = out['reference_scores']['after']
    assert scores['counts'] == dict(
        true_positive=1, false_positive=1, true_negative=1, false_negative=1, abstained=2
    )
    assert scores['not_recovered'] == 3 and scores['precision'] == 0.5 and scores['recall'] == 0.25
    assert scores['annotated'] == 6 and scores['unannotated'] == 1
    raw['references'] = [reference('test', False)]
    results = compare_stability(raw)['reference_scores']['before']
    assert results['precision'] is results['recall'] is None


@pytest.mark.parametrize(
    'problem', ['duplicate', 'unscoped', 'not_independent', 'self_reference', 'mismatched_subject']
)
def test_truth_provenance_mandatory(problem):
    raw = audit()
    sources = raw['references'] = [reference('R', True)]
    if problem == 'duplicate':
        sources.append(reference('R', False))
    if problem == 'unscoped':
        sources[0]['root'] = 'extra'
    if problem == 'not_independent':
        sources[0]['independent'] = False
    if problem == 'self_reference':
        sources[0]['digest'] = raw['before'][0]['reviewer']
    if problem == 'mismatched_subject':
        raw['after'][0]['subject'] = digest('changed')
    with pytest.raises(ValueError):
        compare_stability(raw)


def test_unpaired_third_vote_cannot_switch_models():
    raw = study(('x', 'R', 'test', 'rtl'))
    votes = raw['after'][0]['votes']
    votes[0]['verdict'] = 'test'
    votes.append(dict(vote('x', '2', 'c'), model='different-backend-model'))
    out = compare_stability(raw)
    assert out['complete'] and not out['comparable'] and len(out['model_profiles']) == 2


def test_stable_undecided_votes_never_imply_support():
    raw = study(('x', 'R', 'open', 'open'))
    for run, side in enumerate(('before', 'after'), 1):
        votes = raw[side][0]['votes']
        votes[0]['verdict'] = 'test'
        votes.append(vote('x', str(run), 'c'))
    out = compare_stability(raw)
    assert out['comparable'] and out['claims']['support_changes'] == 0
    assert out['no_consensus'] == {'before': ['x'], 'after': ['x']}
    assert out['groups']['R']['before'] == 'open' and out['groups']['R']['after'] == 'open'
    assert 'reference_scores' not in out
