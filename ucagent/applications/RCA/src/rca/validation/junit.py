"""Read-only comparison of historical JUnit pairs with an explicit case selection."""
from rca.case_review import first_failure

from . import compare_runs, failure_outcome, fingerprint, junit_id, load_cases


def compare_junit(clean_path, patched_path, *, triggers, controls, suite=None):
    """Recompute the suite delta. External XML cannot establish a signed native replay."""
    if clean_path.samefile(patched_path):
        raise ValueError('Independent JUnit files required')
    original, candidate = load_cases(clean_path), load_cases(patched_path)
    for rows in (original, candidate):
        for row in rows.values():
            if row['status'] == 'failure':
                failure = first_failure(row['detail'])
                row.update(failure_outcome(failure, row['detail']))
    projections = {}
    for node in [*(suite or []), *triggers, *controls]:
        if projections.setdefault(junit_id(node), node) != node:
            raise ValueError('Ambiguous JUnit mapping across frozen selectors')
    targets = [junit_id(node) for node in triggers]
    checks = [junit_id(node) for node in controls]
    expected = list(original) if suite is None else [junit_id(node) for node in suite]
    result = compare_runs(original, candidate, targets, checks, expected)
    changes = {node: [original[node]['status'], candidate[node]['status']]
               for node in sorted(original.keys() & candidate.keys())
               if original[node]['status'] != candidate[node]['status']}
    return dict(grade='external', suite_size=len(original), suite_sha256=fingerprint(sorted(expected)),
                triggers=targets, controls=checks, changes=changes, comparison=result)
