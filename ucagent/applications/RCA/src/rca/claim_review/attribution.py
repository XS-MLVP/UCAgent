"""Single-design attribution. Never compare labels across DUTs or revisions."""
import re

from ..validation import fingerprint
from .rtl_trace import trace
from .semantics import check_decision, span_key


def equality_operands(line, schema):
    """A pytest message may parenthesize the whole numeric comparison."""
    if schema >= 4:
        numeric = re.fullmatch(r'assert \((-?[0-9]+) == (-?[0-9]+)\)', line)
        if numeric:
            return numeric.groups()
    match = re.fullmatch(r'assert (\S+) == (\S+)', line)
    return match.groups() if match else None


def assess(workspace, facts, plan, review):
    roots = {root.root_id: root for root in review.roots}
    groups = {}
    owners = {}
    spans = set()
    if plan.bindings and set(plan.bindings) != {claim.claim_id for claim in review.claims}:
        raise ValueError('Review each registered claim exactly once')
    for claim in review.claims:
        refs = [span_key(ref, facts) for ref in claim.sources]
        if len(set(refs)) != len(refs) or spans.intersection(refs):
            raise ValueError('Duplicate source span. Consolidate repeated evidence.')
        spans.update(refs)
        binding = plan.bindings.get(claim.claim_id)
        if binding and (binding.sources != refs or claim.case_refs != binding.cases
                        or (facts['schema'] < 5 and (
                            claim.stimulus != binding.stimulus or claim.observed != binding.observed))):
            raise ValueError('Claim differs from the original source and CASE selection')
        if facts['schema'] >= 5:
            # Localizing the cause does not implicitly establish a specification
            # violation. A reproduced phenomenon can have a physical explanation
            # even if the test's interpretation of it is still in dispute.
            if claim.root_id and (not claim.case_refs or not all(
                    facts['cases'][k]['reproduced_failure'] for k in claim.case_refs)):
                raise ValueError('Physical attribution requires a reproduced observation')
            continue
        if claim.decision == 'inconclusive':
            if claim.root_id:
                raise ValueError('Unresolved claims cannot establish a physical root')
            continue
        if not binding or not binding.adopted or not claim.spec:
            raise ValueError('An independent adopted specification assessment is required')
        if plan.semantic_review and facts['schema'] < 4:
            check_decision(facts, claim, review)
        clause = (binding.spec_path, binding.spec_line)
        cited = {(ref.path, ref.line) for ref in claim.spec}
        if clause not in cited or (facts['schema'] < 4 and cited != {clause}):
            raise ValueError('Specification differs from the independently reviewed clause')
        if facts['schema'] < 4 and binding.version not in (workspace / binding.spec_path).read_text():
            raise ValueError('Specification version is absent from the cited source')
        if claim.decision == 'refuted':
            if (binding.expected == claim.expected or (binding.expected != claim.observed and not claim.case_refs)
                    or not any((ref.path, ref.line) == clause for ref in claim.counterevidence)):
                raise ValueError('Counterevidence must contradict the claimed expectation and explain the observation')
            if binding.expected != claim.observed:
                for selector in claim.case_refs:
                    case = facts['cases'][selector]
                    if (not case['same_native_failure'] or not case['signed_xml']
                            or f'assert {claim.observed} == {binding.expected}' not in case['assertion']):
                        raise ValueError('Counterproof requires an independently verified actual expectation')
            continue
        if binding.expected != claim.expected or claim.expected == claim.observed or claim.counterevidence:
            raise ValueError('Unresolved contradiction in expected or observed behavior')
        for selector in claim.case_refs:
            case = facts['cases'][selector]
            assessment = review.test_reviews[selector]
            checks = plan.test_checks.get(selector, {})
            if (not all(checks.get(k) for k in ('reset', 'sampling', 'model', 'environment'))
                    or checks.get('rationale') != assessment.rationale or not case['signed_xml']):
                raise ValueError('Missing or conflicting independent test assessment')
            pairs = [equality_operands(line, facts['schema']) for line in case['assertion']]
            if any(pair and (claim.observed, claim.expected) != pair for pair in pairs):
                raise ValueError('Claim conflicts with native equality failure')
    for claim in review.claims:
        if not claim.root_id or (facts['schema'] < 5 and claim.decision != 'confirmed'):
            continue
        binding = plan.bindings.get(claim.claim_id)
        root = roots[claim.root_id]
        signal = binding.signal if binding else None
        mode = binding.failure_mode if binding else None
        if facts['schema'] >= 5 and (not signal or not mode):
            targets = re.findall(r'\b([a-zA-Z_]\w*)\s*(?:\[[^]]+\]\s*)?(?:<=|=(?!=))\s*\S', root.rtl.quote.split('//')[0])
            if len(targets) != 1:
                raise ValueError('Cite a unique driver or omit the optional physical root')
            signal = signal or targets[0]
            mode = mode or 'driver_observation'
        if not signal or not mode or mode.lower() in {'unknown', 'generic', 'undetermined'}:
            raise ValueError('Missing driver or concrete failure mechanism')
        code = root.rtl.quote.split('//')[0]
        match = re.search(r'\b' + re.escape(signal) + r'\b\s*(?:\[[^]]+\]\s*)?(?:<=|=(?!=))\s*(.+)', code)
        sink = plan.trace_signals.get(claim.claim_id)
        if not match and not sink:
            raise ValueError('Anchor must cite the assignment driving the registered signal')
        if sink:
            route = trace(facts['drivers'], sink, signal, root.rtl.path, root.rtl.line)
            driver = route['path'][0]
            drivers = sorted(set(driver['control'] + driver['data']))
        else:
            drivers = sorted(set(re.findall(r'[A-Za-z_]\w*', match[1])))
        anchor = dict(path=root.rtl.path, line=root.rtl.line, revision=facts['files'][root.rtl.path]['sha256'],
                      signal=signal, drivers=drivers, failure_mode=mode)
        if sink:
            anchor.update(instance_signal=driver['target'], expression=driver['expression'], guards=driver['guards'])
        identity = fingerprint(anchor)
        if owners.setdefault(identity, claim.root_id) != claim.root_id:
            raise ValueError('One physical signature has multiple root IDs')
        group = groups.setdefault(claim.root_id, dict(anchor=anchor, signature=identity, claims=[], tasks={}))
        if group['signature'] != identity:
            raise ValueError('Conflicting physical evidence within a shared root')
        group['claims'].append(claim.claim_id)
        if sink:
            group.setdefault('traces', {})[claim.claim_id] = route
        if claim.root_id in plan.intervention_evidence:
            proof = facts['interventions'][claim.root_id]
            for selector in claim.case_refs:
                case = facts['cases'][selector]
                matches = [item for item in proof['interventions']
                           if case['nodeid'] in item['fixed']
                           and item['assignment']['path'] == root.rtl.path
                           and item['assignment']['line'] == root.rtl.line
                           and signal in (item['assignment']['target'], item['assignment']['target'].rsplit('.', 1)[-1])]
                if proof['original'] != case['original_signature'] or proof['dut'] != facts['dut'] or len(matches) != 1:
                    raise ValueError('Intervention does not support this CASE, source revision and root assignment')
                group.setdefault('interventions', {})[selector] = matches[0]
        for selector in claim.case_refs:
            source = facts['cases'][selector]['original_signature']
            selected = group['tasks'].setdefault(source, [])
            if selector not in selected:
                selected.append(selector)
    if not plan.intervention_evidence.keys() <= groups.keys():
        raise ValueError('Intervention evidence references an unconfirmed or unknown root')
    return groups
