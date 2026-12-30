"""Schema 7. Keep test fitness, causal evidence, contractual duty and repair independent."""

from pathlib import Path


def interface_gaps(facts, key, evidence):
    """Required interface roles must be reviewed at an exact, registered source site."""
    item = facts['contracts']['cases'][key]
    reasons = [r['reason'] for r in item['gaps']]
    for role, choices in item['roles'].items():
        cited = getattr(evidence, role, None)
        if not cited or not any(
            (ref['path'], ref['line']) == (cited.path, cited.line) and ref['quote'] in cited.quote
            for ref in choices
        ):
            reasons.append('unreviewed_' + role)
    return sorted(set(reasons))


def dependency_gaps(facts, key, assessment):
    """Separate linked context from a decision-bearing clause explicitly required in the plan."""
    item = facts['contracts']['claims'].get(key)
    if not item:
        return []
    covered = (
        {
            (r.source.path, r.source.line)
            for r in assessment.clauses
            if r.effect not in ('unresolved', 'inapplicable')
        }
        if assessment
        else set()
    )
    gaps = []
    for edge in item['edges']:
        if edge['kind'] == 'declared':
            target = edge['target']
            if not any((target['path'], i) in covered for i in range(target['line'], target['end'] + 1)):
                gaps.append('unreviewed_clause_dependency')
    # A bare instruction mention is a search hint. It does not create a new
    # mandatory dependency in the absence of a document reference.
    if any(not gap.get('navigation_only') for gap in item['gaps']):
        gaps.append('incomplete_contract_references')
    return sorted(set(gaps))


def _test(plan, review, facts, key, row, issues):
    """An invalid oracle is not evidence that the RTL either satisfies or violates a duty."""
    op = plan.test_checks.get(key, {})
    peer = review.test_reviews.get(key)
    a, b = op.get('validity'), peer.validity if peer else None
    loc = row.get('location')
    test = facts['semantics']['tests'][key]
    defects = []
    if not facts.get('independent') or not plan.operator or not a or not b:
        defects.append('missing_independent_test_review')
    if (
        not peer
        or not loc
        or (
            peer.source.path != str(Path(facts['project']) / loc[0])
            or peer.source.line not in test.get('lines', [])
        )
    ):
        defects.append('test_citation_not_at_failure')
    if peer and op.get('test_expected') != peer.test_expected:
        defects.append('different_test_expectations')
    for reason in (
        'copied_test_review',
        'unsigned_collection',
        'native_equality_conflict',
        'assertion_literal_mismatch',
        'test_expectation_mismatch',
        'oracle_sensitive',
    ):
        if reason in issues:
            defects.append(reason)
    if not row.get('reproduced_failure'):
        defects.append('native_failure_not_reproduced')
    if a and b and a != b:
        defects.append('different_test_assessments')
    status = 'disputed' if 'different_test_assessments' in defects else 'uncertain' if defects else a
    return dict(status=status, operator=a, reviewer=b, gaps=defects)


def summarize(facts, plan, review, claim, assessment, cases, issues, gaps):
    key = claim.claim_id
    tests, checks = {}, {}
    for selector, case in cases.items():
        tests[selector] = _test(plan, review, facts, selector, case, issues[selector])
        if 'missing_distinct_reviewer' in gaps:
            tests[selector]['gaps'].append('missing_distinct_reviewer')
            tests[selector]['status'] = 'uncertain'
        proof = {}
        for name in ('progress_proof', 'isolation', 'scope_check', 'transactions'):
            if name in case:
                proof[name] = case[name]['status']
        if proof:
            checks[selector] = proof
    binding = plan.bindings.get(key)
    primary = (binding.spec_path, binding.spec_line) if binding else None

    def effect(rows):
        return next((r.effect for r in rows if (r.source.path, r.source.line) == primary), None)

    a = effect(plan.operator.clauses.get(key, [])) if plan.operator else None
    b = effect(assessment.clauses) if assessment else None
    status = 'unresolved'
    if a and b and facts.get('independent') and 'missing_distinct_reviewer' not in gaps:
        if a != b:
            status = 'disputed'
        elif not gaps:
            status = a
    context = facts['contracts']['claims'].get(key)
    contract = dict(
        status=status,
        primary=primary and dict(path=primary[0], line=primary[1]),
        operator=a,
        reviewer=b,
        references=context['status'] if context else 'not_selected',
    )
    oracle_states = {t['status'] for t in tests.values()}
    test_status = (
        next(iter(oracle_states))
        if len(oracle_states) == 1
        else 'mixed'
        if oracle_states
        else 'not_evaluated'
    )
    return dict(
        test_assessment=dict(status=test_status, cases=tests), contract=contract, independent_checks=checks
    )
