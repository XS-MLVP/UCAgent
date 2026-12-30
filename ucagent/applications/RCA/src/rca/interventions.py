"""Attribute incremental outcomes to authenticated, isolated RTL interventions."""
from pathlib import Path

from toffee_ut.workspace.paths import direct_path, local_path
from .claim_review.rtl_trace import drivers
from .history import inspect_history
from .review_reporting import read
from .validation import fingerprint


def reconcile(workspace, publications):
    """Relate single-line cumulative edits to newly fixed cases within one frozen task."""
    workspace = Path(workspace).resolve()
    if not publications or len(set(publications)) != len(publications):
        raise ValueError('Select distinct ordered validation publications')
    scope = None
    previous_rows = previous_sources = None
    previous_attempt = 0
    results = []
    for name in publications:
        assurance = inspect_history(workspace, name)
        if assurance['grade'] not in ('verified_observations', 'current'):
            raise ValueError('Intervention requires verified raw observations and publication')
        record = read(workspace, direct_path(local_path(workspace, name)))
        attempt = int(record['start']['attempt'])
        if attempt <= previous_attempt:
            raise ValueError('Interventions must follow increasing attempt order')
        previous_attempt = attempt
        if scope is None:
            scope = record['scope']
        if record['scope'] != scope:
            raise ValueError('Interventions must share the exact frozen source task')
        sources = {}
        for side in ('clean', 'patched'):
            run = direct_path(local_path(workspace, record['runs']['full_' + side]['path']))
            work = run.parents[2]
            sources[side] = {path: direct_path(local_path(work, path)).read_text()
                             for path in scope['allowed_rtl']}
        before = previous_sources if previous_sources is not None else sources['clean']
        rows = record['runs']['full_patched']['rows']
        baseline = previous_rows if previous_rows is not None else record['runs']['full_clean']['rows']
        if baseline.keys() != rows.keys():
            raise ValueError('Intervention changed the collected suite')
        fixed = [node for node in rows if baseline[node]['status'] == 'failure' and rows[node]['status'] == 'passed']
        if not fixed or any(rows[node] != baseline[node] for node in rows if node not in fixed):
            raise ValueError('Intervention has unresolved, regressed or unrelated outcome changes')
        changes = []
        for path in before:
            left, right = before[path].splitlines(), sources['patched'][path].splitlines()
            if len(left) != len(right):
                raise ValueError('Single-assignment intervention requires stable source line positions')
            changes.extend((path, line) for line, (old, new) in enumerate(zip(left, right), 1) if old != new)
        if len(changes) != 1:
            raise ValueError('Require exactly one changed RTL line per intervention')
        path, line = changes[0]
        graphs = [drivers(scope['dut'], source) for source in (before, sources['patched'])]
        anchors = [[edge for edges in graph.values() for edge in edges
                    if edge['kind'] == 'assignment' and edge['path'] == path and edge['line'] == line]
                   for graph in graphs]
        if (any(len(items) != 1 for items in anchors)
                or anchors[0][0]['target'] != anchors[1][0]['target']
                or anchors[0][0]['expression'] == anchors[1][0]['expression']):
            raise ValueError('Edit must change exactly one identifiable assignment with the same destination')
        results.append(dict(evidence=assurance['evidence'], attempt=record['start']['attempt'],
                            assignment=anchors[0][0], fixed=fixed,
                            previous_sources=fingerprint(before), patched_sources=fingerprint(sources['patched']),
                            conclusion='isolated_intervention_support'))
        previous_rows, previous_sources = rows, sources['patched']
    return dict(scope=fingerprint(scope), original=scope['original'], dut=scope['dut'], interventions=results)
