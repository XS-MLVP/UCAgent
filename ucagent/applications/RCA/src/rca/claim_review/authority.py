"""Admit versioned design intent only for its own reverified proposition.

Inputs to this module come from checked_audit. Primary model votes and repair
statistics are deliberately absent from the rule.
"""

from collections import defaultdict
from ..validation import fingerprint
from .intent import independent_statements


def _claims_for(record, case):
    return [x for x in record['review']['claims'] if case in x['case_refs']]


def _rules(record, key):
    def by_site(items):
        return {(x['source']['path'], x['source']['line']): x for x in items}

    frozen = record['plan']['operator']['clauses'][key]
    reviewed = record['review']['assessments'][key]['clauses']
    return by_site(frozen), by_site(reviewed)


def _timeline(proof):
    """Separate the measured offset from the effect of changing an unrelated event."""
    return dict(
        offset=proof['original_offset'],
        observed=proof['observed'],
        output=proof['output'],
        inputs_checked=proof['inputs_checked'],
        pairs=[
            dict(
                event_offset=p['target'][0] - p['requests'][0][0],
                other_offset=p['added'][0] - p['requests'][0][0],
                original=p['original'],
                with_other=p['changed'],
                changed=p['interference'],
                evidence=fingerprint(p),
            )
            for p in proof['pairs']
        ],
    )


def evaluate_authority(current, key, origin, old_key, claim, finding):
    """Check the effective duty and positive/negative evidence on an already authenticated pair."""
    anchor = origin['intent_evidence']
    cid = claim['claim_id']
    binding = origin['plan']['bindings'][cid]
    op, peer = _rules(origin, cid)
    objections = []
    citations = []
    registration = origin['plan'].get('intent_supplement') or {}
    if (
        not registration
        or any(
            registration.get(k) != anchor.get(k)
            for k in ('previous_review_id', 'previous_evidence', 'claim_id', 'design', 'clarification')
        )
        or not origin.get('independent')
        or origin['plan']['operator']['reviewer'] == origin['review']['reviewer']
        or not anchor.get('previous_evidence')
        or anchor.get('root_id') != claim.get('root_id')
        or claim['case_refs'] != [old_key]
        or claim.get('counterevidence')
    ):
        objections.append('unverified_intent_parent')
    design, clarification = (anchor[name] for name in ('design', 'clarification'))
    if (
        design['revision'] == clarification['revision']
        or design['sha256'] == clarification['sha256']
        or design['path'] == clarification['path']
    ):
        objections.append('non_independent_sources')
    if (
        binding['spec_path'] != design['path']
        or binding['spec_line'] not in design['lines']
        or anchor['claim_id'] != cid
        or not binding['adopted']
    ):
        objections.append('design_not_bound_to_primary')
    for role, src in [('design', design), ('clarification', clarification)]:
        if origin['files'][src['path']]['sha256'] != src['sha256']:
            objections.append('changed_source')
        for n in src['lines']:
            site = src['path'], n
            a, b = op.get(site), peer.get(site)
            if (
                not a
                or not b
                or a['source'] != b['source']
                or not a['source']['quote'].strip()
                or a['version'] != b['version']
                or a['version'] != 'sha256:' + src['sha256']
                or a['effect'] != 'requires_expected'
                or b['effect'] != 'requires_expected'
            ):
                objections.append('uncorroborated_statement')
                continue
            citations.append(
                dict(role=role, revision=src['revision'], sha256=src['sha256'], url=src['url'], **a['source'])
            )
    if not design['lines'] or not clarification['lines']:
        objections.append('no_intent_clauses')
    if not independent_statements(
        *(
            [r['quote'] for r in sorted(citations, key=lambda x: x['line']) if r['role'] == role]
            for role in ('design', 'clarification')
        )
    ):
        objections.append('non_independent_statements')
    target, source = current['cases'][key], origin['cases'][old_key]
    if (
        not target['reproduced_failure']
        or not source['reproduced_failure']
        or any(target[k] != source[k] for k in ('nodeid', 'first_failure', 'source_scope_id', 'seed'))
        or not all(x.get('signed_xml') for x in (source, target))
        or not source.get('first_failure')
        or len(
            {
                source['original_signature'],
                target['original_signature'],
                source['replay_signature'],
                target['replay_signature'],
            }
        )
        != 4
    ):
        objections.append('incomparable_observation')
    identity = origin['attribution'].get(claim['root_id'], {})
    site = identity.get('anchor', {})
    if (
        not identity.get('signature')
        or identity.get('signature') != finding.get('physical_anchor')
        or identity['signature'] != fingerprint(site)
        or cid not in identity.get('claims', [])
        or not site.get('signal')
        or not site.get('failure_mode')
        or site.get('path') not in target['signed_rtl']
        or current['files'].get(site.get('path'), {}).get('sha256') != site.get('revision')
        or site.get('signal') != binding.get('signal')
        or site.get('failure_mode') != binding.get('failure_mode')
        or (site.get('path'), site.get('line'))
        != ((anchor.get('anchor') or {}).get('path'), (anchor.get('anchor') or {}).get('line'))
    ):
        objections.append('changed_physical_anchor')
    if finding['status'] != 'supported' or finding['kind'] != 'verified_key_interference':
        objections.append('unverified_independent_mechanism')
    matches = _claims_for(current, key)
    if len(matches) != 1:
        objections.append('ambiguous_claim')
    else:
        orig = matches[0]
        name = orig['claim_id']
        primary = current['plan'].get('bindings', {}).get(name, {})
        if (
            orig['case_refs'] != [key]
            or not primary.get('adopted')
            or current['plan'].get('claim_scopes', {}).get(name, 'unit') != 'unit'
            or any(
                orig[field] != claim[field] or primary.get(field) != claim[field]
                for field in ('expected', 'observed')
            )
        ):
            objections.append('different_claim_values_or_scope')
        if any(primary.get(k) and primary[k] != binding.get(k) for k in ('signal', 'failure_mode')):
            objections.append('different_driver_or_failure')
        if not current.get('independent') or not current['plan'].get('operator'):
            objections.append('missing_target_review')
        else:
            a, b = _rules(current, name)
            if (
                any(rule['effect'] == 'allows_observed' for rule in (*a.values(), *b.values()))
                or orig['counterevidence']
            ):
                objections.append('explicit_permission_or_counterevidence')
            current_gaps = current['assessment'][name]
            # The direct duty may be absent. Do not inherit clearance of unrelated objections.
            if set(current_gaps['clause_gaps']) - {
                'primary_clause_does_not_support_decision',
                'expected_behavior_not_required',
                'different_clause_assessments',
                'applicability_unresolved',
            }:
                objections.append('unresolved_contract_conflict')
            if set(current_gaps['case_confirmation_gaps'][key]) - {
                'test_not_validated',
                'operator_test_not_valid',
            }:
                objections.append('unresolved_test_or_interface_objection')
            for test in [current['plan']['test_checks'].get(key), current['review']['test_reviews'].get(key)]:
                if (
                    not test
                    or test.get('validity') not in ('valid', 'uncertain')
                    or test.get('test_expected') != claim['expected']
                ):
                    objections.append('invalid_or_different_oracle')
        mechanism = current['decisions'][name]['mechanism']
        if (
            mechanism.get('status') != 'established'
            or mechanism.get('evidence', {}).get(key) != finding['kind']
            or orig.get('root_id')
            and current.get('attribution', {}).get(orig['root_id'], {}).get('signature')
            != identity.get('signature')
        ):
            objections.append('target_mechanism_not_bound')
        for test in (
            current['plan']['test_checks'].get(key),
            current['review']['assessments'][name]['checks'].get(key),
        ):
            if not test or test.get('stimulus') != 'reachable' or test.get('observation') != 'consumed':
                objections.append('unverified_interface')
        if current['decisions'][name]['violation'] == 'refuted':
            objections.append('existing_counterproof')
    if finding.get('changed_specifications'):
        objections.append('conflicting_revisions')
    # _witness has already verified both physical experiments, including their
    # configuration. Check the alignment and the observed effect again here.
    now = target.get('isolation', {})
    old = source.get('isolation', {})
    trace = {}
    if (
        not now
        or not old
        or now['diagnostic'] == old['diagnostic']
        or now.get('original') != target['original_signature']
        or old.get('original') != source['original_signature']
        or finding.get('proof') != {'current': now, 'source': old}
    ):
        objections.append('no_independent_diagnostic')
    else:
        trace = _timeline(now)
        if (
            now['status'] != 'interference'
            or old['status'] != 'interference'
            or any(now[k] != old[k] for k in ('original_offset', 'output', 'observed', 'inputs_checked'))
            or str(now['observed']) != claim['observed']
            or claim['expected'] == claim['observed']
            or not any(
                p['event_offset'] == trace['offset']
                and p['original'] == trace['observed']
                and p['changed']
                and p['original'] != p['with_other']
                for p in trace['pairs']
            )
        ):
            objections.append('effect_not_at_original_offset')
    return dict(
        status='corroborated_deviation' if not objections else 'withheld',
        objections=sorted(set(objections)),
        source_review=finding['source_review'],
        source_evidence=finding['source_evidence'],
        primary_document=binding['spec_path'],
        subject=key,
        anchor=site,
        required=binding['expected'],
        observed=binding['observed'],
        duty=binding['derivation'],
        citations=citations,
        measured_effect=trace,
        scope='unit',
        manual_verdict_unchanged=True,
    )


def contrary_clauses(target, key, other, selector, claim):
    """Only an opposing interpretation of the identical measured proposition can block a join.

    Called after the independent physical witness and signed identities have matched.
    The opposing clause is reported as an objection, never a vote to refute.
    """
    cid = claim['claim_id']
    binding = other['plan'].get('bindings', {}).get(cid, {})
    candidates = _claims_for(target, key)
    if (
        not binding.get('adopted')
        or not other.get('independent')
        or claim['case_refs'] != [selector]
        or len(candidates) != 1
        or other['plan'].get('claim_scopes', {}).get(cid, 'unit') != 'unit'
        or any(
            candidates[0][field] != claim[field] or binding.get(field) != claim[field]
            for field in ('expected', 'observed')
        )
    ):
        return []
    primary = binding.get('spec_path'), binding.get('spec_line')
    if not other['plan'].get('operator') or cid not in other['review'].get('assessments', {}):
        return []
    objections = []
    for side, rows in zip(('operator', 'reviewer'), _rules(other, cid)):
        clause = rows.get(primary)
        if clause and clause['effect'] == 'allows_observed':
            objections.append(dict(side=side, version=clause['version'], source=clause['source']))
    return objections


def join_authority(target, findings):
    """Present all independent candidates and never use the number of sources as a vote."""
    by_case = defaultdict(list)
    contrary = defaultdict(list)
    for item in findings:
        if item.get('contrary_clauses'):
            contrary[item['case']].append(
                dict(
                    source_review=item['source_review'],
                    evidence=item['source_evidence'],
                    clauses=item['contrary_clauses'],
                )
            )
        if 'intent_check' in item:
            by_case[item['case']].append(item['intent_check'])
    out = {}
    for selector, items in sorted(by_case.items()):
        identities = {
            fingerprint([e['anchor'], e['required'], e['observed'], e['measured_effect'].get('offset')])
            for e in items
        }
        if (
            contrary[selector]
            or any(e['status'] != 'corroborated_deviation' for e in items)
            or len(identities) != 1
        ):
            status = 'withheld'
        else:
            status = 'corroborated_deviation'
        out[selector] = dict(
            status=status,
            scope='unit',
            case=selector,
            node=target['cases'][selector]['nodeid'],
            evidence=sorted(items, key=fingerprint),
            **(
                {'contrary_sources': sorted(contrary[selector], key=fingerprint)}
                if contrary[selector]
                else {}
            ),
        )
    return out
