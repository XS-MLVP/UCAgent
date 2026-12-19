"""Report change-specific coverage gaps separately from validation success."""

from collections import Counter, defaultdict
from pathlib import Path

from .native_coverage import detailed_bins
from .xiangshan_bundle import safe_path, sha256


def coverage_opportunities(evidence, reports):
    """Rank measured misses at known source points, retaining separate observations per job."""
    models = defaultdict(list)
    for job in evidence['jobs']:
        if job['purpose'] == 'reference_model' and job['status'] == 'passed':
            models[job['target']].append(job['id'])
    priorities = {'lost': 0, 'added_miss': 1, 'target_miss': 1, 'miss': 2}
    kinds = {(gap['job'], gap['report'], gap['point'], leaf): gap['kind']
             for gap in evidence.get('coverage_closure', {}).get('gaps', []) if gap['kind'] in priorities
             for leaf in gap['bins']}
    groups = defaultdict(list)
    for (target, job, report), record in sorted(reports.items()):
        misses = defaultdict(list)
        witnesses = {}
        for name, hit in record.get('bins', {}).items():
            group, label, leaf = name.split('.', 2)
            point = f'{group}/{label}'
            if f'point:{point}' not in evidence['review_tasks']:
                continue
            if hit:
                witnesses.setdefault(point, leaf)
            else:
                kind = kinds.get((job, report, point, leaf), 'miss')
                misses[point].append((priorities[kind], leaf, kind))
        for point, leaves in misses.items():
            _, leaf, kind = min(leaves)
            groups[point].append({'target': target, 'kind': kind, 'missing': len(leaves), 'evidence': record['path'],
                                  'hit_example': witnesses.get(point), 'suggested_jobs': [*models[target], job],
                                  'coverage_probe': {'job': job, 'report': report, 'point': point, 'bin': leaf}})

    def priority(observation):
        """Prefer regressions, then targeted changes, then small gaps with a working example."""
        return priorities[observation['kind']], observation['hit_example'] is None, observation['missing']

    opportunities = []
    for point, observations in groups.items():
        definition = evidence['review_tasks'][f'point:{point}']
        observations.sort(key=priority)
        opportunities.append({'point': point, 'path': definition['path'], 'line': definition['line'],
                              'observations': observations})
    return sorted(opportunities, key=lambda item: (priority(item['observations'][0]), item['point']))


def opportunity_summary(opportunities):
    """Expose a small actionable shortlist without treating every missed bin as a defect."""
    return {'points': len(opportunities), 'examples': [
        {'path': item['path'], 'line': item['line'], **item['observations'][0]} for item in opportunities[:3]]}


def probe_result(probe, origin, trial):
    """Distinguish a measured gain on the same bin from disappearance or an incomparable run."""
    result = {**probe, 'status': 'unverified'}
    if any(job['status'] != 'passed' for job in trial['jobs']):
        return {**result, 'reason': 'Not all trial jobs passed; inspect the selected jobs and their prerequisites'}
    rows = [row for row in trial['coverage_delta'] if row['job'] == probe['job'] and row['report'] == probe['report']]
    if len(rows) != 1 or rows[0]['status'] != 'compared':
        return {**result, 'reason': 'No comparable detailed readback for the selected job and report'}
    row, = rows
    result.update(target=row['target'], lost=row['counts']['lost'], removed=row['counts']['removed'])
    result['model_tests'] = {job['id']: job['executed_tests'] for job in trial['jobs']
                             if job['purpose'] == 'reference_model' and job['target'] == row['target'] and job.get('executed_tests')}
    key = 'point:' + probe['point']
    fields = ('expression', 'kind', 'cross_members', 'conditions', 'bins')
    if key not in trial['review_tasks'] or any(origin['review_tasks'][key].get(field) != trial['review_tasks'][key].get(field) for field in fields):
        return {**result, 'reason': 'Point definition changed; review sampling semantics separately'}
    name = probe['point'].replace('/', '.') + '.' + probe['bin']
    if name in row['bins']['removed']:
        return {**result, 'reason': 'Selected bin disappeared'}
    result['status'] = 'hit' if name in row['bins']['gained'] else 'missed'
    return result


def repair_targets(review, changed, audit):
    """Bind repaired coverage findings to target/point mappings, including the frozen audit."""
    issues = {identity for change in review['changes'] if set(changed).intersection(change['paths'])
              for identity in change['findings']}
    targets = defaultdict(set)
    for document in (audit, review):
        relevant = issues.intersection(item['id'] for item in document['findings']
                                       if item['topic'] in {'test_coverage', 'coverpoint_quality', 'omissions'})
        for obligation in document['obligations']:
            linked = relevant.intersection(obligation['findings'])
            if linked:
                for target in obligation['targets']:
                    for point in obligation['coverpoints']:
                        targets[target, point].update(linked)
    return [{'target': target, 'point': point, 'findings': sorted(identities)}
            for (target, point), identities in sorted(targets.items())]


def coverage_closure(before, after, previous, current, repairs):
    """Group exact actionable leaf sets without combining targets or offsetting losses with gains."""
    fields = ('expression', 'kind', 'cross_members', 'conditions', 'bins')
    definitions = set(after['coverpoints']) - set(before['coverpoints'])
    extensions = {}
    for point in set(before['coverpoints']).intersection(after['coverpoints']):
        initial, revised = (run['review_tasks'].get(f'point:{point}', {}) for run in (before, after))
        if any(initial.get(field) != revised.get(field) for field in fields):
            definitions.add(point)
        original, updated = initial.get('cross_members', []), revised.get('cross_members', [])
        if original and len(updated) > len(original) and updated[:len(original)] == original:
            extensions[point] = len(original), len(updated)
    targeted = {(item['target'], item['point']) for item in repairs}
    observed, reports, gaps, unverified = set(), [], [], []
    historical = 0

    def add_gap(key, point, kind, bins, hit=0, total=0):
        """Retain exact leaf names and point counts for the affected job."""
        gap = dict(zip(('target', 'job', 'report'), key))
        gap.update(point=point, kind=kind, bins=sorted(bins), hit=hit, total=total)
        gaps.append(gap)

    for row in after['coverage_delta']:
        key = row['target'], row['job'], row['report']
        candidate = current.get(key, {})
        comparable = row['status'] == 'compared'
        if not comparable:
            unverified.append({field: row[field] for field in ('target', 'job', 'report', 'reason')})
        if 'bins' not in candidate:
            continue
        baseline = previous[key] if comparable else {}
        old, new = baseline.get('bins', {}), candidate['bins']
        grouped = defaultdict(list)
        hits, totals, refined, projected = Counter(), Counter(), Counter(), set()
        for name, hit in new.items():
            group, label, leaf = name.split('.', 2)
            point = f'{group}/{label}'
            observed.add((row['target'], point))
            hits[point] += hit
            totals[point] += 1
            if hit and point in extensions and leaf.startswith('<') and leaf.endswith('>'):
                width, extended = extensions[point]
                values = leaf[1:-1].split(',')
                if len(values) == extended:
                    projected.add(f"{group}.{label}.<{','.join(values[:width])}>")
        unchanged = 0
        for name in sorted(old.keys() | new.keys()):
            group, label, leaf = name.split('.', 2)
            point = f'{group}/{label}'
            if name not in new and name in projected:
                refined[point] += 1
                continue
            if name not in new:
                kind = 'removed'
            elif new[name]:
                continue
            elif old.get(name):
                kind = 'lost'
            elif comparable and name not in old:
                kind = 'added_miss'
            elif point in definitions or (row['target'], point) in targeted:
                kind = 'target_miss'
            else:
                unchanged += int(comparable)
                continue
            grouped[point, kind].append(leaf)
        for (point, kind), leaves in grouped.items():
            add_gap(key, point, kind, leaves, hits[point], totals[point])
        historical += unchanged
        configs = [arg.partition('=')[2] for arg in candidate['argv'] or [] if arg.startswith('CONFIG_FILES=')]
        reports.append({'target': row['target'], 'job': row['job'], 'report': row['report'],
                        'config': configs[0] if len(configs) == 1 else None,
                        'hit': sum(new.values()), 'total': len(new), 'historical_misses': unchanged, 'refined': dict(refined),
                        'before': {field: baseline[field] for field in ('path', 'sha256')} if comparable else None,
                        'after': {field: candidate[field] for field in ('path', 'sha256')}})
    if reports:
        absent = definitions - {point for _, point in observed}
        for point in sorted(absent):
            add_gap(('*', '', ''), point, 'unobserved', [])
        for target, point in sorted(targeted - observed):
            if point not in absent and point in after['coverpoints']:
                add_gap((target, '', ''), point, 'unobserved', [])
    for point in sorted(set(before['coverpoints']) - set(after['coverpoints'])):
        if not any(gap['point'] == point and gap['kind'] == 'removed' for gap in gaps):
            add_gap(('*', '', ''), point, 'removed', [])
    for target in sorted(set(after['targets']) - {key[0] for key in current}):
        unverified.append({'target': target, 'reason': 'No coverage job'})
    return {'status': 'limited' if gaps else 'unverified' if unverified or not reports else 'closed',
            'reports': reports, 'repair_targets': repairs, 'historical_misses': historical,
            'gaps': gaps, 'unverified': unverified}


def closure_summary(closure):
    """Keep large cross products in the bound evidence rather than checker responses."""
    return {'status': closure['status'], 'historical_misses': closure['historical_misses'],
            'unverified': len(closure['unverified']), 'gap_groups': len(closure['gaps']),
            'examples': [{**{field: gap[field] for field in ('target', 'point', 'kind', 'hit', 'total')},
                          'count': len(gap['bins']), 'bins': gap['bins'][:3]} for gap in closure['gaps'][:5]]}


def verify_native_bins(root, closure, config, suite, readback, issues):
    """Report differences without failing valid measurements or overlooking altered evidence."""
    raw = detailed_bins(readback)
    measured = {name.rsplit('::', 1)[-1]: hit for name, hit in raw.items()}
    if len(measured) != len(raw):
        return {'status': 'unverified', 'reason': f'Ambiguous covergroup instances in {readback.name}'}
    matches = [row for row in closure['reports'] if row['config'] == config
               and Path(row['report']).name == f'{suite}_report.txt']
    if len(matches) != 1:
        return {'status': 'unverified', 'reason': f'Found {len(matches)} matching reviewed reports'}
    row, = matches

    def load(artifact):
        """Only compare leaves from the exact native files bound by the accepted review."""
        path = safe_path(root, artifact['path'])
        if sha256(path) != artifact['sha256']:
            raise ValueError(f'Coverage report changed: {path}; return to review_repair')
        return detailed_bins(path)

    after = load(row['after'])
    before = load(row['before']) if row['before'] else {}
    required = {item['point'] for item in closure['repair_targets'] if item['target'] == row['target']
                and set(item['findings']).intersection(issues or [])}
    for point in row['refined']:
        prefix = point.replace('/', '.') + '.'
        if any(measured.get(name) != before.get(name) for name in measured.keys() | before.keys() if name.startswith(prefix)):
            required.add(point)
    differences = []
    for name in sorted(after.keys() | measured.keys()):
        if measured.get(name) or measured.get(name) == after.get(name):
            continue
        point = '/'.join(name.split('.', 2)[:2])
        if issues is not None and row['before'] and point not in required and measured.get(name) == before.get(name):
            continue
        differences.append(name)
    gains = sorted(name for name, hit in before.items() if not hit and after.get(name) and measured.get(name))
    evidence = {'gained': len(gains), 'gained_examples': gains[:3]} if gains else {}
    if differences:
        return {'status': 'limited', 'differences': len(differences), 'examples': differences[:5], **evidence}
    if not row['before']:
        return {'status': 'unverified', 'reason': 'No comparable baseline'}
    return {'status': 'compared', **evidence}
