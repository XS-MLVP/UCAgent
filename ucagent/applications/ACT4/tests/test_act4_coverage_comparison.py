"""Exercise target-specific bin transitions and the limits of suite-level evidence."""

import copy
import hashlib

import pytest

from ucagent_act4.checkers.act4_review_checker import ACT4ReviewChecker, complete_point_coverage
from ucagent_act4.coverage_closure import (closure_summary, coverage_closure, coverage_opportunities,
                                           opportunity_summary, probe_result, repair_targets, verify_native_bins)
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


def measurement(root, before, after, repairs=None):
    """Compare identical jobs on real hashed hierarchical report files."""
    records = []
    for label, bins in [('before', before), ('after', after)]:
        job = readback(root, label, bins)
        job['argv'].append('CONFIG_FILES=config/sail/rv32/test_config.yaml')
        records.append({'schema_version': 1, 'source_files': {}, 'environment': {'tools': {}}, 'jobs': [job],
                        'targets': ['rv32'], 'coverpoints': ['T_H_cg/cp'], 'review_tasks': {}})
    baseline, current = records
    previous, candidate = [coverage_readbacks(root, run['jobs']) for run in records]
    current['coverage_delta'] = compare_coverage(previous, candidate)
    current['coverage_closure'] = coverage_closure(baseline, current, previous, candidate, repairs or [])
    return baseline, current


def test_group_opportunities_without_combining_targets_or_losing_old_misses(tmp_path):
    """Prefer lost hits over added bins while keeping independent measured witnesses per configuration."""
    before, after = measurement(tmp_path, {'lost': 1, 'old': 0, 'removed': 0}, {'lost': 0, 'added': 0, 'old': 0, 'live': 1})
    after['jobs'].append(readback(tmp_path, 'other', {'old': 0, 'live64': 1}, 'rv64'))
    after['jobs'].append({'target': 'rv64', 'purpose': 'reference_model', 'id': 'model64', 'status': 'passed'})
    reports = coverage_readbacks(tmp_path, after['jobs'])
    assert not coverage_opportunities(after, reports)
    for evidence in (before, after):
        evidence['review_tasks']['point:T_H_cg/cp'] = {'path': 'T.svh', 'line': 8}
    choices = coverage_opportunities(after, reports)
    point, = choices
    first, second = point['observations']
    assert first['kind'] == 'lost' and first['coverage_probe']['bin'] == 'lost' and first['missing'] == 3
    assert second['target'] == 'rv64' and second['coverage_probe']['bin'] == 'old' and second['hit_example'] == 'live64'
    assert first['suggested_jobs'] == ['rv32-coverage'] and second['suggested_jobs'] == ['model64', 'rv64-coverage']
    assert opportunity_summary(choices) == {'points': 1, 'examples': [{'path': 'T.svh', 'line': 8, **first}]}
    initial, = coverage_opportunities(before, coverage_readbacks(tmp_path, before['jobs']))
    assert initial['observations'][0]['kind'] == 'miss'


@pytest.mark.parametrize('reason', ['removed', 'definition', 'command', 'failed'])
def test_probe_does_not_credit_disappearing_or_incomparable_bins(tmp_path, reason):
    """Changing the report or point contract cannot demonstrate successful supplemental stimulus."""
    before, trial = measurement(tmp_path, {'old': 0}, {'new': 1} if reason == 'removed' else {'old': 1})
    for evidence in (before, trial):
        evidence['review_tasks']['point:T_H_cg/cp'] = {'path': 'T.svh', 'line': 8}
    probe = coverage_opportunities(before, coverage_readbacks(tmp_path, before['jobs']))[0]['observations'][0]['coverage_probe']
    if reason == 'definition':
        trial['review_tasks']['point:T_H_cg/cp']['expression'] = 'other'
    if reason == 'command':
        trial['jobs'][0]['argv'].append('DIFFERENT=1')
        trial['coverage_delta'] = compare_coverage(coverage_readbacks(tmp_path, before['jobs']), coverage_readbacks(tmp_path, trial['jobs']))
    if reason == 'failed':
        trial['jobs'].append({'status': 'failed'})
    assert probe_result(probe, before, trial)['status'] == 'unverified'


def test_closure_keeps_repaired_targets_separate_from_unrelated_misses(tmp_path):
    """Count new, lost and removed bins individually, even when total hits improve."""
    before = {'stable': 0, 'lost': 1, 'gone': 0}
    after = {'stable': 0, 'lost': 0, 'new': 0, 'gained': 1, 'other': 1}
    _, current = measurement(tmp_path, before, after)
    closure = current['coverage_closure']
    assert closure['status'] == 'limited' and closure['historical_misses'] == 1
    assert {gap['kind']: gap['bins'] for gap in closure['gaps']} == {'lost': ['lost'], 'removed': ['gone'], 'added_miss': ['new']}
    audit = {'findings': [{'id': 'F1', 'topic': 'test_coverage'}], 'obligations': [
        {'targets': ['rv32'], 'findings': ['F1'], 'coverpoints': ['T_H_cg/cp']}]}
    review = {'changes': [{'paths': ['gen.py'], 'findings': ['F1']}], 'findings': [], 'obligations': []}
    assert not repair_targets(review, ['other.py'], audit)
    targets = repair_targets(review, ['gen.py'], audit)
    _, current = measurement(tmp_path, before, before, targets)
    gap, = current['coverage_closure']['gaps']
    assert gap['kind'] == 'target_miss' and gap['bins'] == ['gone', 'stable']
    _, current = measurement(tmp_path, before, before)
    assert current['coverage_closure']['status'] == 'closed' and current['coverage_closure']['historical_misses'] == 2


def test_closure_respects_configuration_and_uncertain_baselines(tmp_path):
    """Do not infer hits for unmeasured targets or let an RV64 hit mask an RV32 miss."""
    baseline, current = measurement(tmp_path, {'old': 1}, {'old': 1, 'new': 0})
    previous = coverage_readbacks(tmp_path, baseline['jobs'])
    current['jobs'].append(readback(tmp_path, 'other', {'old': 1, 'new': 1}, 'rv64'))
    candidate = coverage_readbacks(tmp_path, current['jobs'])
    current.update(coverage_delta=compare_coverage(previous, candidate), targets=['rv32', 'rv64'])
    result = coverage_closure(baseline, current, previous, candidate, [])
    gap, = result['gaps']
    assert gap['target'] == 'rv32' and result['unverified'][0]['target'] == 'rv64'
    current.update(coverage_delta=compare_coverage({}, candidate))
    assert coverage_closure(baseline, current, {}, candidate, [])['status'] == 'unverified'
    baseline['coverpoints'] = []
    result = coverage_closure(baseline, current, {}, candidate, [])
    assert result['status'] == 'limited' and result['gaps'][0]['bins'] == ['new']
    current['coverpoints'].append('T_H_cg/missing')
    result = coverage_closure(baseline, current, {}, candidate, [])
    assert result['gaps'][-1]['kind'] == 'unobserved'


@pytest.mark.parametrize('members, hit, refined', [(['mode', 'op', 'fault'], 1, True),
                                                     (['op', 'mode', 'fault'], 1, False),
                                                     (['mode', 'op', 'fault'], 0, False)])
def test_cross_refinement_preserves_each_original_tuple(tmp_path, members, hit, refined):
    """Accept only hit extensions of the exact previous dimensions, not renames or deletions."""
    before, after = measurement(tmp_path, {'<u,lw>': 1, '<u,sw>': 1}, {'<u,lw,fault>': hit})
    before['review_tasks']['point:T_H_cg/cp'] = {'cross_members': ['mode', 'op']}
    after['review_tasks']['point:T_H_cg/cp'] = {'cross_members': members}
    result = coverage_closure(before, after, coverage_readbacks(tmp_path, before['jobs']),
                              coverage_readbacks(tmp_path, after['jobs']), [])
    assert result['reports'][0]['refined'] == ({'T_H_cg/cp': 1} if refined else {})
    removed, = [gap for gap in result['gaps'] if gap['kind'] == 'removed']
    assert removed['bins'] == (['<u,sw>'] if refined else ['<u,lw>', '<u,sw>'])
    assert any(gap['kind'] == 'added_miss' for gap in result['gaps']) == (not hit)


def test_partial_hit_summary_preserves_all_bins_in_evidence(tmp_path):
    """A large uncovered set is advisory and only a few examples belong in checker output."""
    _, current = measurement(tmp_path, {'old': 1}, {'old': 1, **{f'new{index}': 0 for index in range(100)}})
    closure = current['coverage_closure']
    summary = closure_summary(closure)
    assert summary['status'] == 'limited' and len(closure['gaps'][0]['bins']) == 100
    example, = summary['examples']
    assert example['count'] == 100 and len(example['bins']) == 3
    assert (example['hit'], example['total']) == (1, 101)


def test_native_comparison_protects_standalone_pr_and_review_hash(tmp_path):
    """Warn on missing hits for this PR only, but still reject changes to accepted evidence."""
    targets = [{'target': 'rv32', 'point': 'T_H_cg/cp', 'findings': ['F1']}]
    _, current = measurement(tmp_path, {'base': 1, 'fixed': 0}, {'base': 1, 'fixed': 1}, targets)
    closure = current['coverage_closure']
    config = 'config/sail/rv32/test_config.yaml'
    path = tmp_path / 'native.log'
    path.write_text((tmp_path / 'before_report.txt').read_text().replace('T_H_cg', 'pkg::T_H_cg'))
    assert verify_native_bins(tmp_path, closure, config, 'T', path, ['F2'])['status'] == 'compared'
    for issues in (['F1'], None):
        result = verify_native_bins(tmp_path, closure, config, 'T', path, issues)
        assert result == {'status': 'limited', 'differences': 1, 'examples': ['T_H_cg.cp.fixed']}
    assert verify_native_bins(tmp_path, closure, 'other', 'T', path, ['F1'])['status'] == 'unverified'
    readback(tmp_path, 'pr', {'base': 0, 'fixed': 1})
    result = verify_native_bins(tmp_path, closure, config, 'T', tmp_path / 'pr_report.txt', ['F2'])
    assert result['status'] == 'limited' and result['examples'] == ['T_H_cg.cp.base']
    assert result['gained'] == 1 and result['gained_examples'] == ['T_H_cg.cp.fixed']
    readback(tmp_path, 'pr', {'base': 1, 'fixed': 1, 'extra': 1})
    assert verify_native_bins(tmp_path, closure, config, 'T', tmp_path / 'pr_report.txt', None)['status'] == 'compared'
    (tmp_path / 'before_report.txt').write_text('changed')
    with pytest.raises(ValueError, match='report changed'):
        verify_native_bins(tmp_path, closure, config, 'T', path, None)
