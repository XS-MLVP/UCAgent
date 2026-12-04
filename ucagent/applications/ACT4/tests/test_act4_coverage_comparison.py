"""Exercise target-specific bin transitions and the limits of suite-level evidence."""

import copy
import hashlib

import pytest

from ucagent_act4.checkers.act4_review_checker import ACT4ReviewChecker, complete_point_coverage
from ucagent_act4.native_coverage import compare_coverage, coverage_readbacks


def readback(root, label, bins, target='rv32', suffix=''):
    """Create a signed job artifact with the native instance, point and bin layout."""
    hit = sum(bins.values())
    header = f'T_H_cg : 50.0% ({hit}/{len(bins)})\nT_H_cg.cp : 50.0% ({hit}/{len(bins)})\n'
    path = root / f'{label}_report.txt'
    path.write_text(header + ''.join(f'T_H_cg.cp.{name} : {100 * value}.0% ({value}/1)\n' for name, value in bins.items()) + suffix)
    return {'target': target, 'purpose': 'coverage', 'id': target + '-coverage', 'status': 'passed', 'cwd': '.',
            'argv': ['make', 'coverage'], 'artifacts': [{'kind': 'coverage', 'source_path': 'T_report.txt',
            'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]}


def test_bin_transitions_and_comparability(tmp_path):
    """Never merge configurations or count a definition change as a hit transition."""
    before = readback(tmp_path, 'before', {'<hs,0>': 1, 'empty': 0, 'old': 1})
    after = readback(tmp_path, 'after', {'<hs,0>': 0, 'empty': 1, 'new': 1})
    base = coverage_readbacks(tmp_path, [before])
    row, = compare_coverage(base, coverage_readbacks(tmp_path, [after]))
    assert row['common'] == 2 and row['bins'] == {'lost': ['T_H_cg.cp.<hs,0>'], 'gained': ['T_H_cg.cp.empty'],
                                                  'removed': ['T_H_cg.cp.old'], 'added': ['T_H_cg.cp.new']}
    for change in ({'target': 'rv64'}, {'status': 'failed'}, {'artifacts': []}, {'argv': ['make', 'other']}):
        rows = compare_coverage(base, coverage_readbacks(tmp_path, [{**after, **change}]))
        assert rows and all(item['status'] == 'unverified' and 'counts' not in item for item in rows)
    incomplete = readback(tmp_path, 'partial', {'a': 1}, suffix='T_H_cg.cp.b : 0.0% (0/1)\n')
    duplicate = readback(tmp_path, 'duplicate', {'a': 1}, suffix='T_H_cg.cp.a : 0.0% (0/1)\n')
    for job in (incomplete, duplicate):
        assert compare_coverage(base, coverage_readbacks(tmp_path, [job]))[0]['status'] == 'unverified'
    (tmp_path / 'before_report.txt').write_text('modified')
    with pytest.raises(ValueError, match='evidence changed'):
        coverage_readbacks(tmp_path, [before])


def test_measured_points_and_case_links_have_distinct_scopes():
    """Accept a real point hit without inferring an individual testcase or complete coverage."""
    checker = ACT4ReviewChecker('audit', 'T', 'review', 'results')
    point = 'T_H_cg/cp'
    evidence = {'targets': ['rv32', 'rv64'], 'coverpoints': [point], 'coverage_points': {
        '32.txt': {'target': 'rv32', 'points': {point: [1, 2]}}, '64.txt': {'target': 'rv64', 'points': {point: [2, 2]}}},
        'testcase_links': {point: [{'testcase': 'T.S::first', 'path': 'T.S'}, {'testcase': 'U.S::second', 'path': 'U.S'}]}}
    trace = [{'coverpoint': point, 'coverage': 'measured', 'testcases': [], 'evidence': ['32.txt', '64.txt'], 'obligation': 'Test both widths'}]
    checker._traceability(trace, evidence)
    assert not complete_point_coverage(trace, evidence)
    evidence['coverage_points']['32.txt']['points'][point] = [2, 2]
    assert complete_point_coverage(trace, evidence)
    invalid = copy.deepcopy(trace)
    invalid[0]['testcases'] = ['T.S::first', 'U.S::second']
    with pytest.raises(ValueError, match='testcases:'):
        checker._traceability(invalid, evidence)
    invalid[0].update(coverage='static', evidence=['T.S'])
    with pytest.raises(ValueError, match='Static traceability'):
        checker._traceability(invalid, evidence)
