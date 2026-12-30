"""Operator-only, bounded rechecks of missing evidence. No edits, model or shell execution."""

from rca.run_records import reference as run_reference
from pathlib import Path
from collections import defaultdict
from toffee_ut.workspace.paths import direct_path, local_path
from rca.run_records import archived_run
from .claim_review import Contract, Id, Text, ScopeCheck, IsolationCheck, TransactionCheck, PremiseCheck
from .claim_review.assessment import transaction_facts
from .claim_review.isolation import verify_isolation
from .claim_review.premise import verify_premise
from .claim_review.progress_proof import ProgressProof, recheck_progress
from .claim_review.selector_scope import verify_scope
from .evidence_workflows import checked_audit
from .validation import fingerprint


class Checks(Contract):
    """Additional registered diagnostic runs or window checks for an unchanged original."""

    premise_checks: dict[Text, PremiseCheck] = {}
    scope_checks: dict[Text, ScopeCheck] = {}
    isolation_checks: dict[Text, IsolationCheck] = {}
    transactions: dict[Text, TransactionCheck] = {}


class Selection(Contract):
    review_id: Id


def _read(work, project, dut, review_id):
    rid = Selection(review_id=review_id).review_id
    folder = direct_path(local_path(work, f'{project}/results/bug-review/{rid}'))
    audit = checked_audit(work, project, dut, folder)
    if audit['schema'] < 5 or audit['status'] != 'reviewed' or audit['dut'] != dut:
        raise ValueError('Only complete native audits with distinct findings are admissible')
    return audit


def _identity(case):
    fields = ['nodeid', 'source_scope_id', 'first_failure', 'seed', 'native_classes']
    if (
        not case.get('reproduced_failure')
        or not case.get('replay_signature')
        or not case.get('first_failure')
    ):
        return None
    return fingerprint({k: case[k] for k in fields})


def _diagnose(work, project, dut, audit, checks):
    """Exercise the same validators as fresh audits; never grant a new signed verdict here."""
    result = {}
    for field, verify in [
        ('premise_checks', verify_premise),
        ('scope_checks', verify_scope),
        ('isolation_checks', verify_isolation),
        ('transactions', transaction_facts),
    ]:
        for selector, cfg in getattr(checks, field).items():
            case = audit['cases'].get(selector)
            if not case or not _identity(case):
                raise ValueError('No matching signed and reproduced original CASE')
            run = archived_run(work, project, case['run'], current=False, historical=True)
            if run_reference(run['record']) != case['original_signature']:
                raise ValueError('Original changed during recheck')
            if field in ('premise_checks', 'scope_checks') and not case.get('evidence_context', {}).get(
                'clock_data'
            ):
                raise ValueError('Select an audit with a bound native waveform')
            outcome = verify(work, project, dut, run, case, cfg)
            result.setdefault(selector, {})[field] = dict(
                result=outcome,
                configuration=cfg.model_dump(),
                input=case['original_signature'],
                replay=case['replay_signature'],
            )
    return result


def _isolation_pair(x, y, key, old_key):
    """Compare independent diagnostics by event alignment and controlled effects, not by log text."""
    current, prior = x['cases'][key], y['cases'][old_key]
    a, b = current.get('isolation', {}), prior.get('isolation', {})
    if a.get('status') != 'interference' or b.get('status') != 'interference':
        return False
    if (
        a['original'] == b['original']
        or a['diagnostic'] == b['diagnostic']
        or a['original'] != current['original_signature']
        or b['original'] != prior['original_signature']
    ):
        return False

    def config(v, k):
        return {
            f: r
            for f, r in v['plan']['isolation_checks'][k].items()
            if f not in ('workspace', 'run', 'pairs')
        }

    def effects(v):
        return sorted(
            fingerprint(
                {
                    k: p[k]
                    for k in (
                        'target',
                        'added',
                        'requests',
                        'original',
                        'changed',
                        'response_cycle',
                        'interference',
                    )
                }
            )
            for p in v['pairs']
        )

    return (
        all(a[n] == b[n] for n in ('inputs_checked', 'observed', 'original_offset', 'output'))
        and config(x, key) == config(y, old_key)
        and effects(a) == effects(b)
    )


def _witness(work, project, dut, target, key, origin, other, selector):
    row, prior = target['cases'][key], other['cases'][selector]
    if not _identity(row) or _identity(row) != _identity(prior):
        return None
    if (
        row['original_signature'] == prior['original_signature']
        or row['replay_signature'] == prior['replay_signature']
    ):
        return None
    spec = other['plan'].get('progress_proofs', {}).get(selector)
    if spec:
        proof = recheck_progress(work, project, dut, row, origin, prior, ProgressProof.model_validate(spec))
        return dict(kind='proved_nonprogress', proof=proof)
    if _isolation_pair(target, other, key, selector):
        return dict(
            kind='verified_key_interference', proof=dict(current=row['isolation'], source=prior['isolation'])
        )
    return None


def _eligible(record, claim, selector, kind):
    """An independently witnessed mechanism and an applicable, separately reviewed duty are both required."""
    key = claim['claim_id']
    d = record['decisions'][key]
    op = record['plan'].get('operator') or {}
    rules = op.get('clauses', {}).get(key, [])
    binding = record['plan'].get('bindings', {}).get(key)
    if (
        not binding
        or not binding['adopted']
        or not record.get('independent')
        or not claim.get('root_id')
        or claim['case_refs'] != [selector]
        or record['plan'].get('claim_scopes', {}).get(key, 'unit') != 'unit'
        or d['observation']['status'] != 'reproduced'
        or d['violation'] != 'confirmed'
        or d['mechanism']['status'] != 'established'
        or d['mechanism']['evidence'].get(selector) != kind
        or record['assessment'][key]['clause_gaps']
        or record['assessment'][key]['case_confirmation_gaps'][selector]
        or record['schema'] >= 8
        and d['assurance']['status'] != 'supported'
    ):
        return False
    if not any(
        t['source']['path'] == binding['spec_path']
        and t['source']['line'] == binding['spec_line']
        and t['effect'] == 'requires_expected'
        for t in rules
    ):
        return False
    if kind == 'proved_nonprogress':
        return (
            record['review']['assessments'][key]['checks'][selector]['timing'] == 'nonprogress'
            and record['plan']['test_checks'][selector].get('obligation') == 'eventual'
        )
    return kind == 'verified_key_interference' and (
        d.get('basis') != 'supplemental_design_intent' or bool(record.get('intent_evidence'))
    )


def _related_case(work, project, dut, target, key, origin, other, selector):
    """A separate trigger can establish its own duty, never the validity of this test."""
    row, prior = target['cases'][key], other['cases'][selector]
    if (
        row['nodeid'] == prior['nodeid']
        or not _identity(row)
        or not _identity(prior)
        or row['replay_signature'] == prior['replay_signature']
        or other['schema'] < 8
    ):
        return []

    def properties(record, k):
        for claim in record['review']['claims']:
            root = record['attribution'].get(claim.get('root_id'))
            if root and k in claim['case_refs']:
                yield claim, root

    def hardware(w, case):
        fresh = archived_run(w, project, case['run'], current=False, historical=True)['record']
        if run_reference(fresh) != case['original_signature'] or fresh['dut'] != dut:
            raise ValueError('Changed witness run')
        assets = {
            p: h
            for p, h in fresh['source_after'].items()
            if p.startswith('dut/')
            or p.startswith('workspace:')
            and Path(p).suffix in ('.v', '.sv', '.svh', '.vh')
        }
        if not any(p.endswith('.so') for p in assets) or not any(p.startswith('workspace:') for p in assets):
            raise ValueError('Missing native build identity')
        return fingerprint([assets, fresh['runtime']])

    evidence = []
    for current, base in properties(target, key):
        for claim, root in properties(other, selector):
            cid = claim['claim_id']
            d = other['decisions'][cid]
            if (
                run_reference(base) != run_reference(root)
                or d['assurance']['status'] != 'supported'
                or d['assurance']['scope'] != 'unit'
                or claim['case_refs'] != [selector]
            ):
                continue
            if hardware(work, row) != hardware(origin, prior):
                continue
            evidence.append(
                dict(
                    case=key,
                    node=row['nodeid'],
                    source_case=selector,
                    witness_node=prior['nodeid'],
                    source_review=other['plan']['review_id'],
                    source_claim=cid,
                    source_evidence=fingerprint(other),
                    target_claim=current['claim_id'],
                    root=claim['root_id'],
                    physical_anchor=run_reference(root),
                    current_signature=row['original_signature'],
                    source_signature=prior['original_signature'],
                    status='supported',
                    kind='separate_signed_counterexample',
                    obligation=claim['expected'],
                    authority=d['assurance']['authority'],
                    proof=d['assurance']['counterchecks'],
                )
            )
    return evidence


def _independent(work, project, dut, target, origin, other):
    """A separate finding retains its own obligation and counterexample; it never replaces a failed oracle."""
    matches = []
    for selector, prior in other['cases'].items():
        for key, row in target['cases'].items():
            if row['nodeid'] != prior['nodeid']:
                matches.extend(_related_case(work, project, dut, target, key, origin, other, selector))
                continue
            proof = _witness(work, project, dut, target, key, origin, other, selector)
            if not proof:
                continue
            for claim in other['review']['claims']:
                if selector not in claim['case_refs']:
                    continue
                cid = claim['claim_id']
                good = _eligible(other, claim, selector, proof['kind'])
                # An existing shared specification must never silently change its revision.
                mismatches = [
                    p
                    for p in set(other['plan']['specifications']) & set(target['plan']['specifications'])
                    if target['files'][p]['sha256'] != other['files'][p]['sha256']
                ]
                disputed = bool(mismatches)
                for current in target['review']['claims']:
                    if key not in current['case_refs']:
                        continue
                    if (
                        target['decisions'][current['claim_id']]['violation'] == 'refuted'
                        and current['expected'] == claim['expected']
                    ):
                        disputed = True
                    condition = row.get('premise_check', {})
                    if condition.get('scope') == 'unit' and condition.get('status') != 'observed':
                        disputed = True
                matches.append(
                    dict(
                        case=key,
                        node=row['nodeid'],
                        source_case=selector,
                        source_claim=cid,
                        source_review=other['plan']['review_id'],
                        source_evidence=fingerprint(other),
                        source_signature=prior['original_signature'],
                        current_signature=row['original_signature'],
                        root=claim.get('root_id'),
                        obligation=claim['expected'],
                        physical_anchor=other.get('attribution', {})
                        .get(claim.get('root_id'), {})
                        .get('signature'),
                        primary=other['plan'].get('bindings', {}).get(cid, {}).get('spec_path'),
                        authority=other['decisions'][cid].get('basis', 'independently_reviewed_contract'),
                        status='contested' if disputed else 'supported' if good else 'mechanism_only',
                        changed_specifications=sorted(mismatches),
                        **proof,
                    )
                )
                if proof['kind'] == 'verified_key_interference':
                    from .claim_review.authority import contrary_clauses
                    contrary = contrary_clauses(target, key, other, selector, claim)
                    if contrary:
                        matches[-1].update(contrary_clauses=contrary, status='contested')
                if (other.get('intent_evidence') and proof['kind']=='verified_key_interference'
                        and other['intent_evidence']['claim_id']==cid):
                    from .claim_review.authority import evaluate_authority
                    check=evaluate_authority(target,key,other,selector,claim,matches[-1])
                    matches[-1]['intent_check']=check
                    if check['status']!='corroborated_deviation':
                        matches[-1]['status']='contested'
    return matches


def _resolve_actions(target, trials, findings):
    """Only an evidence task can be discharged. A causal proof cannot fill a missing contract."""
    transitions = []
    remaining = defaultdict(list)
    lookup = {
        'transaction': ('transactions', {'balanced', 'unmatched_response', 'latency_mismatch'}),
        'premise': ('premise_checks', {'observed', 'contradicted'}),
    }
    for cid, d in sorted(target['decisions'].items()):
        for task in d.get('assurance', {}).get('actions', []):
            selector = task['case']
            action = task['action']
            matched = []
            if action in lookup:
                field, valid = lookup[action]
                x = trials.get(selector, {}).get(field)
                if x and x['result']['status'] in valid:
                    matched.append(dict(kind=field, status=x['result']['status'], digest=fingerprint(x)))
            for src in findings:
                if src['case'] != selector or src['status'] == 'contested':
                    continue
                if (action == 'nonprogress' and src['kind'] == 'proved_nonprogress') or (
                    action == 'independent_case'
                    and src['kind'] == 'separate_signed_counterexample'
                    and src['target_claim'] == cid
                ):
                    matched.append(
                        dict(kind=src['kind'], status=src['status'], digest=src['source_evidence'])
                    )
            if not matched:
                remaining[cid].append(task)
            else:
                transitions.append(
                    dict(claim=cid, task=task, evidence=matched, result='rechecked_separately')
                )
    return dict(remaining), transitions


def investigate(workspace, project, dut, review_id, *, sources=(), checks=None, controls=()):
    """One pass over a finite registry, followed by revalidation. No voting until convergence."""
    work = Path(workspace).resolve()
    target = _read(work, project, dut, review_id)
    checks = Checks.model_validate({} if checks is None else checks)
    trials = _diagnose(work, project, dut, target, checks)
    from .claim_review.path_controls import PathControl, correlate_path_control
    requested=[(Path(folder).resolve(),PathControl.model_validate(data)) for folder,data in controls]
    if len({cfg.case for _,cfg in requested})!=len(requested):
        raise ValueError('Combine variants for a CASE in one control plan')

    def verify_controls():
        return {cfg.case:correlate_path_control(work,project,dut,target,folder,cfg) for folder,cfg in requested}

    path_results=verify_controls()
    seen = {fingerprint(target)}
    imported = []
    log = []
    for directory, rid in sources:
        origin = Path(directory).resolve()
        other = _read(origin, project, dut, rid)
        token = fingerprint(other)
        if token in seen:
            raise ValueError('Duplicate or recursive evidence source')
        seen.add(token)
        evidence = _independent(work, project, dut, target, origin, other)
        if fingerprint(_read(origin, project, dut, rid)) != token:
            raise ValueError('Source audit changed during investigation')
        log.append(dict(source=rid, fingerprint=token, matched=len(evidence)))
        imported.extend(evidence)
    if fingerprint(_read(work, project, dut, review_id)) != fingerprint(target):
        raise ValueError('Base audit changed during investigation')
    if trials != _diagnose(work, project, dut, target, checks) or path_results != verify_controls():
        raise ValueError('Evidence changed during independent recheck')
    imported.sort(key=fingerprint)
    log.sort(key=fingerprint)
    from .claim_review.authority import join_authority
    design = join_authority(target, imported)
    actions, completed = _resolve_actions(target, trials, imported)
    return dict(
        audit=fingerprint(target),
        original=target['decisions'],
        diagnostics=trials,
        **(dict(path_controls=path_results) if path_results else {}),
        independent_findings=imported,
        design_intent=design,
        sources=log,
        open_actions=actions,
        rechecked=completed,
        stop='registered_checks_exhausted' if trials or imported or path_results else 'no_new_matching_evidence',
    )
