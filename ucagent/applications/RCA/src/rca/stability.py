"""Compare frozen RCA panels or re-adjudicated CASEs on a declared population.

This is a read-only measurement layer. Verify source receipts before creating
a manifest. A stable answer, a regression pass and an independent label have
different meanings. No estimate of truth is produced without reference data.
"""

from collections import Counter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Digest = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
POSITIVE = frozenset(('rtl', 'confirmed'))
UNRESOLVED = frozenset(('open', 'inconclusive'))


class _Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Subject(_Record):
    key: Text
    root: Text  # fixed mechanism group; use a singleton key if ungrouped


class Vote(_Record):
    role: Literal['a', 'b', 'c']
    backend: Text
    model: Text
    effort: Text
    session: Text
    response: Text
    template: Digest  # normalized request with just the packet replaced by a marker
    request: Digest  # normalized request including the packet
    verdict: Literal['rtl', 'test', 'refuted', 'open']
    mechanism: Literal['established', 'localized', 'unknown']
    contract: Literal['violated', 'allowed', 'unspecified', 'inapplicable']
    gaps: list[Text]


class _Observation(_Record):
    key: Text
    subject: Digest  # original allegation / first failure and exact node identity
    packet: Digest


class Panel(_Observation):
    votes: list[Vote]


class Audit(_Observation):
    version: int = Field(ge=1)
    operator: Digest
    reviewer: Digest
    verdict: Literal['confirmed', 'refuted', 'inconclusive']
    mechanism: Text
    gaps: list[Text]
    assurance: Text | None = None


class Reference(_Record):
    root: Text
    positive: bool
    source: Text
    digest: Digest
    independent: bool


class _Study(_Record):
    cohort: list[Subject] = Field(min_length=1)
    references: list[Reference] = Field(default_factory=list)


class PanelStudy(_Study):
    kind: Literal['panel']
    # Untagged manifests predate the fixed panel and use conditional arbitration.
    panel_policy: Literal['conditional', 'fixed_abc'] = 'conditional'
    design: Literal['repeat', 'context']
    before: list[Panel]
    after: list[Panel]


class AuditStudy(_Study):
    kind: Literal['audit']
    design: Literal['policy', 'repeat']
    before: list[Audit]
    after: list[Audit]


def _unique(rows, field):
    index = {getattr(row, field): row for row in rows}
    if len(index) != len(rows):
        raise ValueError(f'Duplicate {field} in comparison')
    return index


def _resolve(row, fixed=False):
    """Require the declared reviewers before applying the two-qualified-vote rule."""
    if isinstance(row, Audit):
        if row.operator == row.reviewer:
            raise ValueError(f'{row.key}: identical operator and reviewer records')
        return dict(
            label=row.verdict,
            mechanism=row.mechanism,
            version=row.version,
            assurance=row.assurance,
            gaps=row.gaps,
            missing=[],
        )
    votes = _unique(row.votes, 'role')
    if len({v.template for v in votes.values()}) != len(votes):
        raise ValueError(f'{row.key}: distinct reviewer roles require distinct templates')
    missing = sorted(set('abc' if fixed else 'ab') - votes.keys())
    required = fixed
    if not fixed and not missing:
        a, b = votes['a'], votes['b']
        required = bool(
            a.gaps or b.gaps or (a.verdict, a.contract, a.mechanism) != (b.verdict, b.contract, b.mechanism)
        )
        if required and 'c' not in votes:
            missing.append('c')
        if not required and 'c' in votes:
            raise ValueError(f'{row.key}: unsolicited tie-breaker')
    for v in votes.values():
        if v.verdict == 'rtl' and not v.gaps and (v.contract != 'violated' or v.mechanism != 'established'):
            raise ValueError(f'{row.key}: unsupported RTL vote marked eligible')
    counts = Counter(v.verdict for v in votes.values() if not v.gaps)
    choice = next((name for name, n in counts.items() if n >= 2), None)
    return dict(
        label=None if missing else choice or 'open',
        missing=missing,
        consensus=not missing and choice is not None,
        qualified=dict(counts),
        third_required=required,
        gaps={a: v.gaps for a, v in votes.items() if v.gaps},
    )


def _delta(a, b):
    if a is None or b is None:
        return dict(label_changed=None, support_changed=None)
    return dict(label_changed=a != b, support_changed=(a in POSITIVE) != (b in POSITIVE))


def _comparison(key, root, x, y, study):
    fixed = study.kind == 'panel' and study.panel_policy == 'fixed_abc'
    left = _resolve(x, fixed) if x else dict(label=None, missing=['record'])
    right = _resolve(y, fixed) if y else dict(label=None, missing=['record'])
    issues, roles = [], {}
    if x and y:
        if x.subject != y.subject:
            issues.append('subject_changed')
        if (x.packet != y.packet) != (study.design == 'context'):
            issues.append('unexpected_material_relation')
        if isinstance(x, Audit):
            if x.operator != y.operator or x.reviewer != y.reviewer:
                issues.append('review_inputs_changed')
            if (x.version != y.version) != (study.design == 'policy'):
                issues.append('unexpected_schema_relation')
            if study.design == 'policy' and y.version <= x.version:
                issues.append('schema_not_advanced')
    if study.kind == 'panel':
        a, b = (_unique(r.votes, 'role') if r else {} for r in (x, y))
        for role in sorted(set('abc' if fixed else 'ab') | a.keys() | b.keys()):
            old, new = a.get(role), b.get(role)
            if old and new:
                for field in ['model', 'effort', 'backend', 'template']:
                    if getattr(old, field) != getattr(new, field):
                        issues.append(f'{role}:{field}_changed')
                if (old.request != new.request) != (study.design == 'context'):
                    issues.append(f'{role}:unexpected_request_relation')
            labels = (old.verdict if old else None, new.verdict if new else None)
            roles[role] = dict(
                before=labels[0],
                after=labels[1],
                eligible_pair=bool(old and new and not old.gaps and not new.gaps),
                **_delta(*labels),
            )
    result = dict(
        key=key,
        root=root,
        before=left,
        after=right,
        roles=roles,
        mismatches=issues,
        **_delta(left['label'], right['label']),
    )
    if study.kind == 'audit' and x and y:
        result['mechanism_changed'] = x.mechanism != y.mechanism
        result['assurance_changed'] = (
            None if None in (x.assurance, y.assurance) else x.assurance != y.assurance
        )
        result['gaps_added'] = sorted(set(y.gaps) - set(x.gaps))
        result['gaps_resolved'] = sorted(set(x.gaps) - set(y.gaps))
    return result


def _summary(pairs):
    # An absent observation is never counted as an unchanged or negative decision.
    total = len(pairs)
    paired = sum(p['label_changed'] is not None for p in pairs)
    return dict(
        expected=total,
        paired=paired,
        missing=total - paired,
        label_changes=sum(p['label_changed'] is True for p in pairs),
        support_changes=sum(p['support_changed'] is True for p in pairs),
    )


def _summary_flags(items, field):
    return dict(
        paired=sum(x.get(field) is not None for x in items), changed=sum(x.get(field) is True for x in items)
    )


def _group(labels):
    if None in labels:
        return None
    if POSITIVE.intersection(labels):
        return 'rtl'
    if UNRESOLVED.intersection(labels):
        return 'open'
    # An invalid test is not a technical refutation of the mechanism.
    return 'test_only' if 'test' in labels else 'not_supported'


def _reference_scores(groups, references, side):
    scores = Counter()
    categories = {}
    for ref in references:
        if not ref.independent:
            raise ValueError('Accuracy comparisons require explicitly independent references')
        observed = groups[ref.root][side]
        if observed is None:
            category = 'missing'
        elif observed in ('open', 'test_only'):
            category = 'abstained'
        elif observed == 'rtl':
            category = 'true_positive' if ref.positive else 'false_positive'
        else:
            category = 'false_negative' if ref.positive else 'true_negative'
        scores[category] += 1
        categories[ref.root] = category
    positives = sum(r.positive for r in references)
    predicted = scores['true_positive'] + scores['false_positive']
    return dict(
        annotated=len(references),
        unannotated=len(groups) - len(references),
        positives=positives,
        not_recovered=positives - scores['true_positive'],
        counts=dict(scores),
        outcomes=categories,
        precision=scores['true_positive'] / predicted if predicted else None,
        recall=scores['true_positive'] / positives if positives else None,
    )


def compare_stability(manifest: dict) -> dict:
    """Keep all declared subjects. Mismatched designs or missing evidence invalidate the paired aggregate.

    A panel repeat requires identical content, prompts, model, effort and backend.
    A context study permits only packet changes. An audit policy comparison requires
    unchanged signed observations and independent opinions, with an advanced schema.
    """
    if not isinstance(manifest, dict):
        raise ValueError('Expected a stability manifest object')
    cls = AuditStudy if manifest.get('kind') == 'audit' else PanelStudy
    study = cls.model_validate(manifest)
    expected = _unique(study.cohort, 'key')
    before, after = (_unique(rows, 'key') for rows in (study.before, study.after))
    for snapshot in (study.before, study.after):
        _unique(snapshot, 'subject')
    if (before.keys() | after.keys()) - expected.keys():
        raise ValueError('Unexpected subject outside the declared cohort')
    if study.kind == 'panel':
        votes = [v for row in (*study.before, *study.after) for v in row.votes]
        for k in ('session', 'response'):
            _unique(votes, k)
    items = [_comparison(k, expected[k].root, before.get(k), after.get(k), study) for k in sorted(expected)]
    groups = {}
    for row in items:
        groups.setdefault(row['root'], dict(keys=[]))['keys'].append(row['key'])
    index = {r['key']: r for r in items}
    for g in groups.values():
        for side in ('before', 'after'):
            g[side] = _group({index[k][side]['label'] for k in g['keys']})
        g.update(_delta(g['before'], g['after']))
    if _unique(study.references, 'root').keys() - groups.keys():
        raise ValueError('Reference outside the declared cohort')
    missing = {side: [r['key'] for r in items if r[side]['missing']] for side in ('before', 'after')}
    mismatched = [r['key'] for r in items if r['mismatches']]
    complete = not any(missing.values())
    profiles = set()
    if study.kind == 'panel':
        profiles = {(v.model, v.effort, v.backend) for v in votes}
    # Even a one-sided tie-break must use the same model profile.
    valid = complete and not mismatched and len(profiles) <= 1
    summary = dict(
        kind=study.kind,
        design=study.design,
        complete=complete,
        comparable=valid,
        missing=missing,
        mismatched=mismatched,
        items=items,
        groups=groups,
        claims=_summary(items),
        roots=_summary(list(groups.values())),
    )
    if study.kind == 'panel':
        arms = 'abc' if study.panel_policy == 'fixed_abc' else 'ab'
        primary = [r['roles'][a] for r in items for a in arms]
        qualified = [v for v in primary if v['eligible_pair']]
        third = [r['roles']['c'] for r in items if 'c' in r['roles']]
        eligibility = {side: sum(len(r[side].get('gaps', {})) for r in items) for side in ('before', 'after')}
        requests = {
            side: sum(r[side].get('third_required', False) for r in items) for side in ('before', 'after')
        }
        primary_roles = {role: _summary([r['roles'][role] for r in items]) for role in arms}
        summary.update(
            panel_policy=study.panel_policy,
            primary=_summary(primary),
            qualified_primary=_summary(qualified),
            primary_by_role=primary_roles,
            model_profiles=[dict(model=m, effort=e, backend=b) for m, e, b in sorted(profiles)],
            no_consensus={
                side: [r['key'] for r in items if not r[side]['missing'] and not r[side]['consensus']]
                for side in ('before', 'after')
            },
            ineligible_votes=eligibility,
            third_requested=requests,
            third_pairs=_summary([v for v in third if v['label_changed'] is not None]),
        )
    else:
        summary.update(
            assurance_pairs=_summary_flags(items, 'assurance_changed'),
            mechanism_pairs=_summary_flags(items, 'mechanism_changed'),
        )
    for side in ('before', 'after'):
        summary['claims'][side] = dict(
            Counter(r[side]['label'] for r in items if r[side]['label'] is not None)
        )
        summary['roots'][side] = dict(Counter(g[side] for g in groups.values() if g[side] is not None))
    summary['roots']['gained'] = [
        g for g, v in groups.items() if v['support_changed'] and v['after'] == 'rtl'
    ]
    summary['roots']['lost'] = [g for g, v in groups.items() if v['support_changed'] and v['before'] == 'rtl']
    if study.references:
        if any('subject_changed' in r['mismatches'] for r in items):
            raise ValueError('Changed subjects cannot share a reference label')
        trial_hashes = {r.packet for r in (*study.before, *study.after)}
        if study.kind == 'audit':
            trial_hashes.update(h for r in (*study.before, *study.after) for h in (r.operator, r.reviewer))
        else:
            trial_hashes.update(v.request for v in votes)
        if any(r.digest in trial_hashes for r in study.references):
            raise ValueError('A trial artifact cannot serve as its own reference')
        summary['reference_scores'] = {
            side: _reference_scores(groups, study.references, side) for side in ('before', 'after')
        }
    return summary
