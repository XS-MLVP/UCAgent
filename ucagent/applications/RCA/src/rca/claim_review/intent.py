"""Identify missing contracts and bind a separate, evidence-preserving intent review."""
import hashlib
from pathlib import Path
from urllib.parse import urlsplit
import json

from toffee_ut.workspace.paths import digest, direct_path, local_path

from ..validation import fingerprint


def blind_followups(folder):
    """Read a sealed blind batch without importing any vote as a signed CASE decision."""
    folder = Path(folder).resolve()
    ledger = json.loads((folder / 'sealed.json').read_bytes())
    if isinstance(ledger, list):
        from .panel_queue import panel_followups
        return panel_followups(folder, ledger)
    seal = ledger.pop('seal')
    if fingerprint(ledger) != seal:
        raise ValueError('Blind ledger digest mismatch')
    data = (folder / 'blind-findings.json').read_bytes()
    if hashlib.sha256(data).hexdigest() != ledger['blind-findings.json']:
        raise ValueError('Blind findings do not match their frozen digest')
    findings = json.loads(data)
    todo = []
    for x in findings:
        partial = x['verdict'] == 'test' and 'open' in x.get('parts', [])
        if (x['verdict'] != 'open' and not partial) or x['mechanism'] != 'established' or x['contract'] != 'unspecified':
            continue
        todo.append(dict(dut=x['dut'], item=x['item'], packet=x['packet'], nodes=x['nodes'],
                         status='needs_contract', prior_votes=x['votes'],
                         questions=[p['opinion']['challenge'] for p in x['panels']]))
    return dict(seal=seal, examined=len(findings), followups=todo)


def pending(record):
    """Expose unresolved obligations in the read-only view, including unanimous deferrals."""
    rows = {}
    for key, decision in (record.get('decisions') or {}).items():
        if (decision['mechanism']['status'] == 'established'
                and decision['violation'] == 'inconclusive'
                and decision['observation']['status'] == 'reproduced'):
            gaps = record['assessment'][key]
            if 'expected_behavior_not_required' in gaps['clause_gaps']:
                rows[key] = dict(status='needs_contract', review_id=record['plan']['review_id'],
                                 evidence=fingerprint(record), gaps=gaps)
    pending_items = {'followups': rows} if rows else {}
    if record.get('schema', 0) >= 8:
        pending_items['investigations'] = {
            key: dict(actions=row['assurance']['actions'], stop=row['assurance']['stop'])
            for key, row in record['decisions'].items() if row['assurance']['actions']
        }
    return pending_items


def _source(workspace, facts, source, clauses, *, design):
    url = urlsplit(source.url)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password or url.query
            or source.revision not in url.path.split('/')):
        raise ValueError('Use a revision-pinned upstream URL')
    path = direct_path(local_path(workspace, source.path))
    if (source.path not in facts['plan']['specifications'] or not path.is_file()
            or path.stat().st_nlink != 1 or digest(path) != source.sha256
            or facts['files'][source.path]['sha256'] != source.sha256):
        raise ValueError('Design evidence differs from its archived revision')
    lines = path.read_text(encoding='utf-8').splitlines()
    if len(set(source.lines)) != len(source.lines):
        raise ValueError('Duplicate intent citation')
    for number in source.lines:
        clause = clauses.get((source.path, number))
        if (number > len(lines) or not clause or not lines[number - 1].strip()
                or clause.source.quote != lines[number - 1].strip()
                or clause.version != 'sha256:' + source.sha256):
            raise ValueError('Pin each complete design statement with its exact revision and line')
        if design and path.suffix.lower() in {'.scala', '.sv', '.v', '.vhd', '.vhdl', '.bsv', '.svh', '.vh'}:
            if not clause.source.quote.startswith(('//', '--', '/*', '*')):
                raise ValueError('An implementation assignment cannot stand in for a design obligation')
    if not design and path.suffix.lower() not in {'.txt', '.md', '.rst', '.adoc'}:
        raise ValueError('Use a separate written contract clarification')


def independent_statements(design, clarification):
    """Reject the same quotation repackaged with changed metadata or comment delimiters."""

    def normalize(lines):
        return ''.join(''.join(x.strip().strip('/*- ').split()).casefold() for x in lines)

    first, second = normalize(design), normalize(clarification)
    return bool(first and second and first != second)


def _prior_clauses(parent, key):
    """A clarification may not erase either side of a previously contested obligation."""
    prior = parent['plan']
    operator = prior.get('operator', {}).get('clauses', {}).get(key)
    peer = parent['review'].get('assessments', {}).get(key, {}).get('clauses')
    if not operator or not peer or not prior.get('bindings', {}).get(key, {}).get('adopted'):
        raise ValueError('Both original assessments and an adopted claim binding are required')

    def index(rules):
        return {(s['source']['path'], s['source']['line']): s for s in rules}

    original, reviewed = index(operator), index(peer)
    if original.keys() != reviewed.keys() or any(
            original[k][field] != reviewed[k][field] for k in original
            for field in ('source', 'version', 'effect')):
        raise ValueError('Resolve prior clause disagreements before supplementing intent')
    if any(c['effect'] in ('allows_observed', 'unresolved') for c in operator + peer):
        raise ValueError('Resolve existing counterevidence separately')
    gaps = parent['assessment'][key]
    if set(gaps['clause_gaps']) - {'primary_clause_does_not_support_decision', 'expected_behavior_not_required'}:
        raise ValueError('The prior audit has objections beyond the missing obligation')
    for selector in prior['bindings'][key]['cases']:
        issues = gaps['case_confirmation_gaps'].get(selector)
        if issues is None or set(issues) - {'test_not_validated', 'operator_test_not_valid'}:
            raise ValueError('Resolve previous stimulus, timing or observation objections separately')
        for test in (prior.get('test_checks', {}).get(selector),
                     parent['review'].get('test_reviews', {}).get(selector)):
            if (not test or test.get('validity') not in ('valid', 'uncertain')
                    or test.get('test_expected') != prior['bindings'][key]['expected']):
                raise ValueError('Do not use clarification to replace an invalid test or its expectation')
    return reviewed


def bind_supplement(workspace, facts, plan):
    """Recheck parent signature and identity; a new review can add obligations, not swap facts."""
    from ..evidence_workflows import checked_audit
    from ..review_reporting import read

    pin = plan.intent_supplement
    key = pin.claim_id
    if (not plan.operator or set(plan.bindings) != {key} or plan.review_id == pin.previous_review_id
            or plan.triage):
        raise ValueError('Freeze a new, single-claim operator review for an intent supplement')
    folder = direct_path(workspace / facts['project'] / 'results/bug-review' / pin.previous_review_id)
    archived = read(workspace, folder / 'evidence.json')
    if archived['schema'] not in (5, 6, 7, 8, 9) or archived['plan'].get('intent_supplement'):
        raise ValueError('Select the original independent audit, not a chain of supplements')
    parent = checked_audit(workspace, facts['project'], facts['dut'], folder)
    if (parent['status'] != 'reviewed' or fingerprint(parent) != pin.previous_evidence
            or key not in pending(parent).get('followups', {})):
        raise ValueError('No matching signed unresolved obligation in the original audit')

    prior = parent['plan']
    if facts['schema'] >= 8:
        if prior.get('claim_scopes', {}).get(key, 'unit') != plan.claim_scopes.get(key, 'unit'):
            raise ValueError('Supplement cannot change claim scope')
        for name, role in prior.get('source_roles', {}).items():
            if plan.source_roles.get(name) != role:
                raise ValueError('Supplement cannot change a source role')
        for field in ('path_checks', 'premise_checks', 'scope_checks', 'clause_dependencies', 'interface_contracts'):
            if prior.get(field) != facts['plan'].get(field):
                raise ValueError('Supplement cannot change original premise or contract checks')
    binding = plan.bindings[key]
    old = _prior_clauses(parent, key)
    frozen = prior['bindings'][key]
    if not binding.adopted or not binding.cases or set(binding.cases) != set(facts['cases']) or any(
            getattr(binding, k) != frozen.get(k) for k in
            ('sources', 'cases', 'stimulus', 'expected', 'observed', 'signal', 'failure_mode')):
        raise ValueError('Supplement changed the original claim or physical scope')
    for selector in binding.cases:
        original = parent['cases'][selector]
        current = facts['cases'][selector]
        if any(original.get(k) != current.get(k) for k in (
                'original_signature', 'replay_signature', 'nodeid', 'seed', 'first_failure', 'publication',
                'source_scope_id', 'report_sha256', 'isolation', 'progress_proof', 'oracle_diagnostic', 'transactions')):
            raise ValueError('Supplement changed a signed observation or its causal proof')
    claim, = [c for c in parent['review']['claims'] if c['claim_id'] == key]
    if (claim['expected'] != binding.expected or claim['observed'] != binding.observed
            or claim['case_refs'] != binding.cases):
        raise ValueError('The original reviewers did not agree on the underlying observation')
    anchor = next((r['rtl'] for r in parent['review']['roots'] if r['root_id'] == claim['root_id']), None)
    if claim['counterevidence']:
        raise ValueError('Resolve existing counterevidence separately')
    for path in prior['specifications']:
        if path not in plan.specifications or parent['files'][path] != facts['files'][path]:
            raise ValueError('Keep the original specifications in the new review')
    refs = {(s.source.path, s.source.line): s for s in plan.operator.clauses.get(key, [])}
    for ref, old_clause in old.items():
        rule = refs.get(ref)
        if (not rule or rule.source.model_dump() != old_clause['source']
                or rule.version != old_clause['version'] or rule.effect != old_clause['effect']):
            raise ValueError('Do not remove or reinterpret the original clauses')
    design, clarification = pin.design, pin.clarification
    extra = {design.path, clarification.path}
    if (len(extra) != 2 or set(plan.specifications) != set(prior['specifications']) | extra
            or extra.intersection(prior['specifications'])
            or design.sha256 == clarification.sha256 or design.revision == clarification.revision
            or binding.spec_path != design.path or binding.spec_line not in design.lines):
        raise ValueError('Require distinct primary design intent and independent clarification revisions')
    if any(facts['files'][s]['sha256'] == facts['files'][p]['sha256']
           for s in extra for p in facts['files'].keys() - extra):
        raise ValueError('Duplicate report, test, implementation, or specification as design evidence')
    _source(workspace, facts, design, refs, design=True)
    _source(workspace, facts, clarification, refs, design=False)
    if facts['schema'] >= 9 and not independent_statements(
            [refs[design.path, n].source.quote for n in sorted(design.lines)],
            [refs[clarification.path, n].source.quote for n in sorted(clarification.lines)]):
        raise ValueError('A copied statement is not an independent clarification')
    return dict(previous_review_id=pin.previous_review_id, previous_evidence=pin.previous_evidence,
                claim_id=key, previous_gaps=parent['assessment'][key],
                root_id=claim['root_id'], anchor=anchor, design=design.model_dump(),
                clarification=clarification.model_dump())


def supplement_gaps(facts, plan, claim, assessment, mechanism, roots):
    """Complementary evidence is additive. It cannot excuse a bad test, disagreement or conflict."""
    pin = plan.intent_supplement
    before = facts['intent_evidence']
    anchor = next((r.rtl.model_dump() for r in roots if r.root_id == claim.root_id), None)
    if (claim.claim_id != pin.claim_id or claim.root_id != before['root_id'] or anchor != before['anchor']
            or claim.expected != plan.bindings[claim.claim_id].expected
            or claim.observed != plan.bindings[claim.claim_id].observed):
        raise ValueError('A supplemental review may not replace the original expectation or root')
    if mechanism['status'] != 'established':
        return ['mechanism_not_reverified']
    gaps = []
    clauses = {(c.source.path, c.source.line): c for c in assessment.clauses} if assessment else {}
    frozen = {(c.source.path, c.source.line): c for c in plan.operator.clauses[pin.claim_id]}
    for origin in (pin.design, pin.clarification):
        for line in origin.lines:
            item = clauses.get((origin.path, line))
            if (not item or item.effect != 'requires_expected'
                    or frozen[origin.path, line].source != item.source):
                gaps.append('design_intent_not_corroborated')
                break
    return gaps


def context_differences(plan, assessment):
    """A redundant background citation can be set aside only if the direct duty stands alone."""
    pin = plan.intent_supplement
    if not pin or not assessment:
        return []
    refs = {(r.source.path, r.source.line): r for r in assessment.clauses}
    operator = {(r.source.path, r.source.line): r for r in plan.operator.clauses[pin.claim_id]}
    if refs.keys() != operator.keys():
        return []
    direct = {(s.path, n) for s in (pin.design, pin.clarification) for n in s.lines}
    for ref in direct:
        if (ref not in refs or refs[ref].effect != 'requires_expected'
                or operator[ref].effect != 'requires_expected'
                or operator[ref].source != refs[ref].source or operator[ref].version != refs[ref].version):
            return []
    used = {(s.path, s.line) for check in assessment.checks.values()
            for s in (check.producer, check.consumer, check.timing_source)}
    differences = []
    for ref in sorted(refs.keys() - direct - used):
        a, b = operator[ref], refs[ref]
        if (a.source.path not in {pin.design.path, pin.clarification.path}
                and a.source == b.source and a.version == b.version and a.effect == 'unspecified'
                and b.effect in ('inapplicable', 'requires_expected')):
            differences.append(dict(path=ref[0], line=ref[1], operator=a.effect, reviewer=b.effect,
                                    excluded_from_support=True))
    return differences
