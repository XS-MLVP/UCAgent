"""Separate a reproduced failure from the contract necessary to call it an RTL bug.

Adapt the execution, clause, timing and test review gates from UCAgent
plugins/bug_review/core/validation.py to signed ToffeeUT CASEs.
"""
from pathlib import Path
import re
from types import SimpleNamespace

from toffee_ut.simulation.waveform import _selected_waveform, waveform_revision
from .transactions import analyze


def transaction_facts(workspace, project, dut, run, case, request):
    """Only sample a waveform registered to this native DUT and this CASE."""
    if request.waveform not in case['waveforms']:
        raise ValueError('Transaction waveform is not bound to the selected CASE')
    args = SimpleNamespace(test_case_name=case['nodeid'],
                           waveform=Path(request.waveform).relative_to(project).as_posix())
    relative = _selected_waveform(workspace, project, dut, run, args)
    path, revision = waveform_revision(workspace / project, run['record'], relative)
    result = analyze(path, request, workspace=workspace, dut=dut, run=run, case=case)
    if waveform_revision(workspace / project, run['record'], relative) != (path, revision):
        raise ValueError('Transaction recording changed during review')
    return result


def version_matches(workspace, files, path, version):
    """An unversioned local specification can be selected by its exact revision."""
    if version.startswith('sha256:'):
        return version == 'sha256:' + files[path]['sha256']
    text = (workspace / path).read_text(encoding='utf-8')
    return bool(re.search(r'(?<![\w.])' + re.escape(version) + r'(?!\w|\.\d)', text))


def _rules(workspace, facts, plan, claim, assessment, check):
    """Classify the effect of each cited requirement, preserving disagreements."""
    refs = {(r.path, r.line): r for r in claim.spec}
    rules = assessment.clauses if assessment else []
    if not rules:
        return ['missing_clause_review']
    if len(rules) != len(refs) or len(refs) != len(claim.spec):
        raise ValueError('Review each cited clause exactly once')
    binding = plan.bindings.get(claim.claim_id)
    effects = set()
    gaps = []
    for rule in rules:
        ref = rule.source
        check(ref, plan.specifications)
        where = (ref.path, ref.line)
        if refs.pop(where, None) != ref:
            raise ValueError('Clause review differs from the claim citation')
        if not version_matches(workspace, facts['files'], ref.path, rule.version):
            raise ValueError('Clause version is absent from the frozen source')
        if binding and where == (binding.spec_path, binding.spec_line):
            if rule.version != binding.version:
                raise ValueError('Clause review differs from the adopted version')
            expected = 'allows_observed' if claim.decision == 'refuted' else 'requires_expected'
            if rule.effect != expected:
                gaps.append('primary_clause_does_not_support_decision')
        if rule.effect != 'inapplicable':
            effects.add(rule.effect)
    if 'unresolved' in effects or not effects:
        gaps.append('applicability_unresolved')
    if 'requires_expected' in effects and 'allows_observed' in effects:
        gaps.append('conflicting_requirements')
    if claim.decision == 'refuted':
        if 'allows_observed' not in effects:
            gaps.append('counterproof_not_established')
    elif 'requires_expected' not in effects:
        gaps.append('expected_behavior_not_required')
    return gaps


def replaces_deadline(row, operator, evidence):
    """Only an independently selected eventuality can supersede an uncalibrated wait."""
    return bool(evidence and evidence.timing == 'nonprogress' and operator.get('obligation') == 'eventual'
                and operator.get('timing') == 'nonprogress' and row.get('progress_proof', {}).get('status') == 'proved')


def _case_gaps(claim, key, facts, plan, assessment, review, check):
    row = facts['cases'][key]
    issues = []
    if not row['reproduced_failure']:
        issues.append('native_failure_not_reproduced')
    elif facts['schema'] < 5 and not row['same_native_failure']:
        issues.append('prior_verdict_not_rtl')
    if row.get('oracle_diagnostic'):
        issues.append('oracle_sensitive')
    context = facts['semantics']['tests'][key]
    test = review.test_reviews.get(key)
    evidence = assessment.checks.get(key) if assessment else None
    eventual = facts['schema'] >= 5 and replaces_deadline(row, plan.test_checks.get(key, {}), evidence)
    if not test or (test.validity != 'valid' and not (eventual and test.validity == 'uncertain')):
        issues.append('test_not_validated')
    elif not eventual and test.test_expected != claim.expected:
        issues.append('test_expectation_mismatch')
    elif (not row['location'] or test.source.path != (Path(facts['project']) / row['location'][0]).as_posix()
          or test.source.line not in context.get('lines', [])):
        issues.append('test_citation_not_at_failure')
    if context.get('gap'):
        issues.append(context['gap'])
    if 'literal_expected' in context:
        try:
            expected = int(claim.expected, 0)
        except ValueError:
            # A symbolic expectation still needs the independent derivation in bindings.
            pass
        else:
            if expected != context['literal_expected']:
                issues.append('assertion_literal_mismatch')
    if not evidence:
        return issues + ['interface_review_missing']
    # A test/mock and an inactive bundle cannot establish their own contracts.
    contracts = plan.specifications + row['signed_rtl'] + plan.interface_rtl
    check(evidence.producer, contracts)
    check(evidence.consumer, contracts)
    check(evidence.timing_source, contracts)
    applicable = [r.source for r in assessment.clauses if r.effect not in ('unresolved', 'inapplicable')]
    for ref in (evidence.producer, evidence.consumer, evidence.timing_source):
        if ref.path in plan.specifications and not any(
                (r.path, r.line) == (ref.path, ref.line) for r in applicable):
            issues.append('interface_clause_not_reviewed')
            break
    if evidence.stimulus != 'reachable':
        issues.append('stimulus_' + evidence.stimulus)
    if evidence.observation not in ('consumed', 'required_output'):
        issues.append('observation_' + evidence.observation)
    required = [r.source for r in assessment.clauses if r.effect == 'requires_expected']
    if evidence.observation == 'required_output' and evidence.consumer not in required:
        issues.append('output_guarantee_not_cited')
    if evidence.timing in ('invalid', 'unknown'):
        issues.append('timing_' + evidence.timing)
    if evidence.timing == 'deadline' and evidence.timing_source not in required:
        issues.append('missing_independent_deadline')
    if evidence.timing == 'nonprogress' and (facts['schema'] < 5 or
            row.get('progress_proof', {}).get('status') != 'proved' or evidence.timing_source not in required):
        issues.append('missing_nonprogress_proof_or_obligation')
    if evidence.timing == 'nonprogress' and not (eventual and context.get('timeout')):
        issues.append('not_an_independent_eventuality')
    if (context.get('timeout') or any('TimeoutError' in s for s in row['assertion'])) and evidence.timing not in ('deadline', 'nonprogress'):
        issues.append('timeout_is_not_a_deadline')
    if evidence.timing == 'extra_response':
        if row.get('transactions', {}).get('status') != 'unmatched_response':
            issues.append('unmatched_response_not_proven')
    for field in ('stimulus', 'observation', 'timing'):
        pinned = plan.test_checks.get(key, {}).get(field)
        if pinned and pinned != getattr(evidence, field):
            issues.append('operator_disagrees_on_' + field)
    return issues


def assess_claims(workspace, facts, plan, review, check):
    """Expose missing evidence in triage. Enforce closure for formal decisions."""
    if review.assessments.keys() - {c.claim_id for c in review.claims}:
        raise ValueError('Assessment references an unknown claim')
    result = {}
    blockers = []
    for claim in review.claims:
        key = claim.claim_id
        assessment = review.assessments.get(key)
        if assessment and assessment.checks.keys() - set(claim.case_refs):
            raise ValueError('Interface review references an unrelated CASE')
        gaps = _rules(workspace, facts, plan, claim, assessment, check)
        binding = plan.bindings.get(key)
        if not binding or not binding.adopted:
            gaps.append('missing_independent_binding')
        gaps.extend(facts['semantics']['claims'].get(key, {}).get('conflicts', []))
        if not claim.case_refs and claim.decision != 'refuted':
            gaps.append('no_signed_case')
        cases = {k: _case_gaps(claim, k, facts, plan, assessment, review, check)
                 for k in claim.case_refs}
        if claim.decision != 'inconclusive' and gaps:
            blockers.append(f'{key}: ' + ', '.join(gaps))
        if claim.decision == 'confirmed':
            for k, issues in cases.items():
                if issues:
                    blockers.append(f'{key} / {k}: ' + ', '.join(issues))
        result[key] = dict(clause_gaps=gaps, case_confirmation_gaps=cases)
    if blockers:
        raise ValueError(f'{len(blockers)} blocked assessments\n' + '\n'.join(blockers[:20]))
    return result
