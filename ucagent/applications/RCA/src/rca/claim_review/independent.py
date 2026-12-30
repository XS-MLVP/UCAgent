"""Freeze operator checks outside the review tool; compute independent findings for each claim."""
from pathlib import Path
import unicodedata

from toffee_ut.workspace.paths import direct_path, local_path
from ..review_reporting import read, seal
from ..validation import fingerprint
from . import inventory
from .assessment import _case_gaps, _rules, replaces_deadline
from .attribution import equality_operands
from .intake import check_citation, inspect_receipt
from .intent import context_differences, supplement_gaps


def _basis_path(workspace, project, plan):
    return direct_path(local_path(workspace, project)) / 'results' / 'rca-basis' / (plan.review_id + '.json')


def _norm(text):
    return ''.join(unicodedata.normalize('NFKC', text).casefold().split())


def bind_operator(workspace, facts, plan, *, preparing=False):
    """The operator's checks and the measured sources are bound before accepting a draft."""
    if not plan.bindings or set(plan.operator.clauses) != set(plan.bindings):
        raise ValueError('Require an operator clause review for every binding')
    if {s for b in plan.bindings.values() for s in b.cases} != set(plan.cases):
        raise ValueError('Operator bindings must cover all and only the selected CASEs')
    if set(plan.test_checks) != set(plan.cases):
        raise ValueError('Pin a separate test assessment for each selected CASE')
    for key, clauses in plan.operator.clauses.items():
        binding = plan.bindings[key]
        for rule in clauses:
            if not check_citation(workspace, facts, dict(**rule.source.model_dump(), version=rule.version))['ok']:
                raise ValueError(f'{key}: unverified operator clause')
        refs = {(r.source.path, r.source.line): r for r in clauses}
        primary = refs.get((binding.spec_path, binding.spec_line))
        if len(refs) != len(clauses) or not primary or primary.version != binding.version:
            raise ValueError(f'{key}: pin the exact primary clause and version')
    for selector, test in plan.test_checks.items():
        if (not all(test.get(k) for k in ('reset', 'sampling', 'model', 'environment', 'rationale', 'test_expected'))
                or test.get('validity') not in ('valid', 'invalid', 'uncertain')):
            raise ValueError(f'{selector}: missing independent test basis')
        case = facts['cases'][selector]
        if not case.get('original_signature') or not case.get('first_failure'):
            raise ValueError(f'{selector}: missing original test identity')
    # Do not include a later fix link in the identity of an earlier review.
    fields = ('nodeid', 'original_signature', 'first_failure', 'replay_signature', 'publication',
              'progress_proof', 'isolation', 'transactions')
    if facts['schema'] >= 9:
        fields += ('path_check',)
    if facts['schema'] >= 8:
        fields += ('premise_check',)
    if facts['schema'] >= 6:
        fields += ('evidence_context', 'scope_check')
    payload = dict(kind='operator_basis', schema=1, project=facts['project'], dut=facts['dut'],
                   review_id=plan.review_id, reviewer=plan.operator.reviewer,
                   plan=fingerprint({k: v for k, v in facts['plan'].items() if k != 'model_inputs'}),
                   files=fingerprint(facts['files']),
                   cases=fingerprint({k: {s: v.get(s) for s in fields} for k, v in facts['cases'].items()}))
    if facts['schema'] >= 7:
        payload['contract_evidence'] = fingerprint(facts['contracts'])
    if facts['schema'] >= 8:
        payload['premises'] = fingerprint({key: v.get('premise_check') for key, v in facts['cases'].items()})
    if preparing:
        return payload
    path = _basis_path(workspace, facts['project'], plan)
    if not path.is_file() or read(workspace, path) != payload:
        raise ValueError('Missing or changed operator basis. Freeze a new review before submission.')
    return dict(reviewer=plan.operator.reviewer, basis=fingerprint(payload), file=str(path.relative_to(workspace)))


def freeze(workspace, project, dut, plan):
    """Operator only. No MCP tool accepts this action or replaces a frozen basis."""
    if not plan.operator:
        raise ValueError('An independent operator is required for freezing')
    workspace = Path(workspace).resolve()
    facts = inventory(workspace, project, dut, plan, preparing=True)
    path = _basis_path(workspace, project, plan)
    if path.exists():
        if read(workspace, path) != facts['independent']:
            raise ValueError('Operator assessment changed. Choose a new review identifier.')
    else:
        if (path.parent.parent / 'bug-review' / plan.review_id).exists():
            raise ValueError('Cannot add a basis to a published review')
        direct_path(path.parent).mkdir(exist_ok=True, parents=True)
        seal(workspace, path, facts['independent'])
    return bind_operator(workspace, facts, plan)


def bind_models(workspace, facts, plan):
    """Validate cached material without copying prompts or secrets into the publication."""
    def raw(name):
        p = direct_path(local_path(workspace, name))
        if '.ucagent' in p.parts or p.stat().st_nlink != 1 or not p.is_file():
            raise ValueError('Model inputs must be regular workspace files')
        return p.read_bytes()

    results = {}
    for key, pair in plan.model_inputs.items():
        entry = inspect_receipt(workspace, facts, raw(pair.receipt), current_request=raw(pair.request),
                                origin=pair.receipt, receipt_sha256=pair.receipt_sha256)
        if not entry['reusable']:
            raise ValueError(f'{key}: ' + ', '.join(entry['gaps']))
        results[key] = entry['provenance']
    return results


def _independent_gaps(plan, facts, claim, assessment, review, direction, *, context=()):
    key = claim.claim_id
    if not plan.operator or not facts.get('independent', {}).get('basis'):
        return ['no_frozen_independent_review']
    if not review.reviewer or _norm(review.reviewer) == _norm(plan.operator.reviewer):
        return ['missing_distinct_reviewer']
    binding = plan.bindings.get(key)
    if not binding or not binding.adopted:
        return ['missing_adopted_binding']
    gaps = []
    proposed = {(r.source.path, r.source.line): r for r in assessment.clauses} if assessment else {}
    frozen = {(r.source.path, r.source.line): r for r in plan.operator.clauses[key]}
    if set(frozen) != set(proposed):
        gaps.append('different_clause_sets')
    for ref in sorted(frozen.keys() & proposed.keys()):
        a, b = frozen[ref], proposed[ref]
        if ref not in context and (a.version != b.version or a.effect != b.effect):
            gaps.append('different_clause_assessments')
    # Two independent prose descriptions are not identity tokens. CASE selection,
    # source spans, and the signed observation are checked separately.
    if binding.observed != claim.observed:
        gaps.append('different_observation')
    if not claim.case_refs and binding.stimulus != claim.stimulus:
        gaps.append('different_historical_stimulus')
    progress = bool(claim.case_refs) and all(
        replaces_deadline(facts['cases'][k], plan.test_checks[k], assessment.checks.get(k) if assessment else None)
        for k in claim.case_refs)
    if direction == 'confirmed':
        if (not progress and binding.expected != claim.expected) or claim.expected == claim.observed:
            gaps.append('expectation_conflict')
    else:
        if (binding.expected == claim.expected or binding.expected != claim.observed
                or not any((r.path, r.line) == (binding.spec_path, binding.spec_line) for r in claim.counterevidence)):
            gaps.append('missing_counterproof')
    return gaps


def _test_gaps(facts, plan, review, claim, selector, assessment):
    row = facts['cases'][selector]
    model = review.test_reviews.get(selector)
    operator = plan.test_checks.get(selector)
    gaps = []
    if not row['signed_xml']:
        gaps.append('unsigned_collection')
    if not operator or not model:
        return gaps + ['missing_test_review']
    evidence = assessment.checks.get(selector) if assessment else None
    if operator.get('validity') != 'valid' and not (
            operator.get('validity') == 'uncertain' and replaces_deadline(row, operator, evidence)):
        gaps.append('operator_test_not_valid')
    if operator.get('validity') != model.validity:
        gaps.append('different_test_assessments')
    if not replaces_deadline(row, operator, evidence) and operator.get('test_expected') != model.test_expected:
        gaps.append('operator_test_expectation_disagrees')
    independent = _norm(operator['rationale'])
    if independent in {_norm(x) for x in (model.rationale, claim.rationale, evidence.reasoning if evidence else '')}:
        gaps.append('copied_test_review')
    if any(pair != (claim.observed, claim.expected)
           for line in row['assertion'] if (pair := equality_operands(line, facts['schema']))):
        gaps.append('native_equality_conflict')
    return gaps


def _mechanism(claim, cases, plan):
    """Report evidence for a mechanism, never the correctness of a patch."""
    evidence = {}
    for k, row in cases.items():
        if not row['reproduced_failure']:
            continue
        proof = row.get('progress_proof', {})
        pair = row.get('isolation', {})
        if proof.get('status') == 'proved':
            evidence[k] = 'proved_nonprogress'
        elif pair.get('status') == 'interference':
            evidence[k] = 'verified_key_interference'
    if cases and set(evidence) == set(cases) and len(set(evidence.values())) == 1:
        status = 'established'
    elif claim.root_id in plan.intervention_evidence:
        status = 'intervention_supported'
    elif evidence:
        status = 'partial'
    elif claim.root_id:
        status = 'localized'
    else:
        status = 'unknown'
    return dict(status=status, root_id=claim.root_id, evidence=evidence)


def evaluate(workspace, facts, plan, review, check):
    """Compute the contract decision. The reviewer cannot choose validity via a verdict."""
    review = review.model_copy(deep=True)
    if plan.operator and bind_operator(workspace, facts, plan) != facts.get('independent'):
        raise ValueError('Operator binding changed between inspection and review')
    ids = {c.claim_id for c in review.claims}
    if (review.assessments.keys() - ids or plan.model_inputs.keys() - ids or plan.bindings.keys() - ids):
        raise ValueError('Unknown or omitted registered claim')
    assessments, decisions = {}, {}
    proofs = plan.progress_proofs.keys() | plan.isolation_checks.keys() | plan.scope_checks.keys() | plan.premise_checks.keys()
    for k in proofs:
        if sum(k in c.case_refs for c in review.claims) != 1:
            raise ValueError('Each CASE proof must identify a single claim')
    for c in review.claims:
        key = c.claim_id
        a = review.assessments.get(key)
        if set(c.case_refs) - facts['cases'].keys() or (a and a.checks.keys() - set(c.case_refs)):
            raise ValueError('Unrelated CASE in assessment')
        if key in plan.model_inputs:
            # Compare the complete proposal with its original, undecided input on every replay.
            proposal = dict(claim=c.model_dump() | {'decision': 'assess'}, assessment=a.model_dump() if a else None)
            if fingerprint(proposal) != facts['model_inputs'][key]['review_sha256']:
                raise ValueError(f'{key}: cached model review has changed')
        binding = plan.bindings.get(key)
        primary = (binding.spec_path, binding.spec_line) if binding else None
        allow = a and any((r.source.path, r.source.line) == primary and r.effect == 'allows_observed'
                          for r in a.clauses)
        goal = 'refuted' if allow else 'confirmed'
        candidate = c.model_copy(update={'decision': goal})
        background = context_differences(plan, a) if plan.intent_supplement and plan.operator else []
        scope_selected = bool(plan.scope_checks.keys() & set(c.case_refs))
        if scope_selected and goal == 'refuted':
            from .selector_scope import scope_context
            background = scope_context(plan, c, a)
        excluded = {(d['path'], d['line']) for d in background}
        effective = a
        if excluded:
            # Keep the submitted record intact. Neither party's contested reading
            # may supply the missing obligation, timing or observation guarantee.
            effective = a.model_copy(update={'clauses': [
                r.model_copy(update={'effect': 'unspecified'}) if (r.source.path, r.source.line) in excluded
                else r for r in a.clauses]})
        gaps = _rules(workspace, facts, plan, candidate, effective, check)
        gaps += _independent_gaps(plan, facts, c, a, review, goal, context=excluded)
        gaps.extend(facts['semantics']['claims'].get(key, {}).get('conflicts', []))
        cases = {k: facts['cases'][k] for k in c.case_refs}
        issues = {k: _case_gaps(c, k, facts, plan, effective, review, check) +
                  _test_gaps(facts, plan, review, c, k, a) for k in cases}
        if facts['schema'] >= 7:
            from .findings import dependency_gaps, interface_gaps
            gaps.extend(dependency_gaps(facts, key, effective))
            for selector in cases:
                missing = interface_gaps(facts, selector, effective.checks.get(selector) if effective else None)
                issues[selector].extend(missing)
                if missing:
                    gaps.append('interface_contract_incomplete')
            if goal == 'refuted':
                # An invalid assertion alone is not an independently established counterexample.
                blockers = {'interface_review_missing', 'unsigned_collection', 'native_equality_conflict',
                            'different_test_assessments', 'operator_test_expectation_disagrees'}
                gaps.extend(sorted(blockers.intersection(x for seq in issues.values() for x in seq)))
        if facts['schema'] >= 8:
            from .assurance import check_conditions
            check_conditions(plan, key, cases, gaps, issues, goal, effective)
        reproduced = [k for k, row in cases.items() if row['reproduced_failure']]
        observation = 'unverified' if not reproduced else 'reproduced' if len(reproduced) == len(cases) else 'partial'
        mechanism = _mechanism(c, cases, plan)
        if facts['schema'] >= 9 and plan.claim_scopes.get(key, 'unit') == 'integration':
            # Interpreting a unit output alone cannot prove reachability through the named producer.
            if any(row.get('path_check', {}).get('status') != 'observed' for row in cases.values()) or not cases:
                gaps.append('integration_path_not_correlated')
            else:
                # Necessary predicates at a unit interface do not witness production
                # and consumption in an integrated run.
                gaps.append('integration_path_compatible_only')
        if scope_selected:
            from .selector_scope import scope_gaps
            gaps += scope_gaps(facts, plan, review, c, a, issues, goal)
        if plan.intent_supplement:
            gaps += supplement_gaps(facts, plan, c, a, mechanism, review.roots)
        if goal == 'confirmed':
            if not cases:
                gaps.append('no_signed_case')
            if c.counterevidence:
                gaps.append('unresolved_counterevidence')
        elif cases and observation != 'reproduced':
            gaps.append('unverified_observation')
        if goal == 'refuted' and any('copied_test_review' in seq for seq in issues.values()):
            gaps.append('copied_test_review')
        if facts['schema'] >= 7:
            gaps = list(dict.fromkeys(gaps))
            issues = {k: list(dict.fromkeys(v)) for k, v in issues.items()}
        blocked = bool(gaps or (goal == 'confirmed' and any(issues.values())))
        verdict = 'inconclusive' if blocked else goal
        if verdict == 'inconclusive' and not c.case_refs and not c.gaps:
            raise ValueError('Record the evidence gap for this historical claim')
        if c.decision not in ('assess', verdict):
            raise ValueError(f'{key}: proposed decision disagrees with evidence ({verdict}): {gaps} {issues}')
        c.decision = verdict
        assessments[key] = dict(clause_gaps=gaps, case_confirmation_gaps=issues)
        if background:
            assessments[key]['context_differences'] = background
        decisions[key] = dict(observation=dict(status=observation, reproduced=reproduced),
                              mechanism=mechanism, violation=verdict,
                              repair=dict(status='not_evaluated'))
        if facts['schema'] >= 7:
            from .findings import summarize
            decisions[key].update(summarize(facts, plan, review, c, a, cases, issues, gaps))
        if plan.intent_supplement:
            decisions[key]['basis'] = 'supplemental_design_intent'
        if scope_selected:
            if facts['schema'] >= 7:
                case = next(iter(cases.values())) if len(cases) == 1 else {}
                scope = case.get('scope_check', {}).get('status')
                decisions[key]['test_oracle'] = (scope if scope and
                    decisions[key]['test_assessment']['status'] == 'invalid' else 'unresolved')
            else:
                decisions[key]['test_oracle'] = 'outside_required_scope' if verdict == 'refuted' else 'unresolved'
            if verdict == 'refuted':
                decisions[key]['basis'] = 'selector_scope_counterexample'
        if facts['schema'] >= 8:
            from .assurance import evaluate_support
            decisions[key]['assurance'] = evaluate_support(facts, plan, c, a, decisions[key], assessments[key])
        if facts['schema'] >= 9:
            from .domains import domains
            decisions[key]['domains'] = domains(facts, plan, c, cases, decisions[key])
    return review, assessments, decisions
