"""Regression gates for multi-claim review, immutable receipts and counterfactual comparison."""
import json

import pytest

from rca.claim_review import AuditPlan, Review, adjudicate, inventory
from rca.evidence_workflows import checked_audit
from rca.review_reporting import publish
from rca.validation import compare_runs, junit_id, load_cases, subject_fields
from rca.validation.native import interface
from rca.validation.oracle import aggregate, verify_diagnostic


def test_parameter_identity():
    assert junit_id('tests/test_a.py::T::test_a[x::y/z]') == 'tests.test_a.T::test_a[x::y/z]'


@pytest.mark.parametrize('body', [
    '<testcase classname="x" name="a"/><testcase classname="x" name="a"><failure/></testcase>',
    '<testcase classname="x" name="a"><failure/><skipped/></testcase>',
    '<testcase classname="x"/>', '', '<bad>'])
def test_invalid_collections(tmp_path, body):
    path = tmp_path / 'junit.xml'
    path.write_text('<testsuite>' + body + '</testsuite>')
    with pytest.raises(ValueError):
        load_cases(path)


@pytest.mark.parametrize('item', [
    {'identity_kind': 'other', 'repair_subject_id': 'R001'},
    {'identity_kind': 'review_root', 'gt_id': 'G1'},
    {'gt_id': 'R001'}, {'gt_id': 'PGT-123'},
    {'identity_kind': 'provisional_gt', 'repair_subject_id': 'R001'}])
def test_no_implicit_gt(item):
    with pytest.raises(ValueError):
        subject_fields(item)


@pytest.mark.parametrize('node,after,expected', [
    ('a', 'failure', 'regression_requires_adjudication'),
    ('b', 'skipped', 'regression_requires_adjudication'),
    ('b', 'failure', 'repair_retry'),
    ('c', 'failure', 'repair_retry'),
    ('c', 'error', 'inconclusive_environment'),
    ('d', 'failure', 'regression_requires_adjudication'),
    ('extra', 'passed', 'inconclusive_environment')])
def test_compare_closes_false_confirmations(node, after, expected):
    clean = {key: dict(status='failure' if key in 'ad' else 'passed', detail=key) for key in 'abcd'}
    right = {**clean, 'a': dict(status='passed')}
    result = compare_runs(clean, right, ['a'], ['b'], list(clean), expected_failures={'a': 'a'})
    assert result['confirmation_eligible'] and result['retained_failures'] == ['d']
    right[node] = dict(status=after, detail='different failure')
    result = compare_runs(clean, right, ['a'], ['b'], list(clean))
    assert result['status'] == expected and not result['confirmation_eligible']


def test_cannot_replace_frozen_plan():
    rows = {'a': dict(status='failure', detail='new'), 'b': dict(status='passed')}
    right = {'a': dict(status='passed'), 'b': rows['b']}
    for triggers, controls, suite in [(['a'], [], list(rows)), (['a'], ['a'], list(rows)),
                                      (['a'], ['b'], ['a', 'b', 'c']), (['a'], ['b'], list(rows))]:
        assert not compare_runs(rows, right, triggers, controls, suite,
                                expected_failures={'a': 'old'})['confirmation_eligible']


def test_legacy_sources_and_report_integrity(tmp_path):
    paths = ['free.txt', 'other.md']
    for path in paths:
        (tmp_path / path).write_text('historical <script>\n')
    plan = AuditPlan(review_id='archive', documents=paths, specifications=[])
    facts = inventory(tmp_path, 'ut_project', 'Demo', plan)
    claim = dict(claim_id='A', sources=[dict(path=p, line=1, quote='<script>') for p in paths], spec=[],
                 expected='one', observed='zero', stimulus='reset', fixture='unavailable', oracle='unavailable',
                 sampling='unknown', case_refs=[], decision='inconclusive', rationale='unverified',
                 gaps=['missing signed run'], next_action='obtain a CASE')
    def evaluate(**changes):
        return adjudicate(tmp_path, facts, Review(claims=[{**claim, **changes}]))
    for changes in [dict(sources=claim['sources'][:1]), dict(decision='confirmed'), dict(decision='refuted'),
                    dict(case_refs=['not-a-case']), dict(gaps=[]), dict(root_id='R001')]:
        with pytest.raises(ValueError):
            evaluate(**changes)
    with pytest.raises(ValueError, match='disabled'):
        adjudicate(tmp_path, facts, Review(claims=[claim], waveforms={'missing': {}}))
    record = evaluate()
    assert record['status'] == 'historical_only'
    folder = tmp_path / 'archive'
    publish(tmp_path, folder, record)
    assert '<script>' not in (folder / 'index.html').read_text()
    assert checked_audit(tmp_path, 'ut_project', 'Demo', folder) == record
    with pytest.raises(ValueError):
        publish(tmp_path, folder, record)
    (tmp_path / paths[0]).write_text('new revision <script>\n')
    with pytest.raises(ValueError):
        checked_audit(tmp_path, 'ut_project', 'Demo', folder)
    data = json.loads((folder / 'evidence.json').read_text())
    data['review']['claims'][0]['decision'] = 'confirmed'
    (folder / 'evidence.json').write_text(json.dumps(data))
    with pytest.raises(ValueError, match='signature'):
        checked_audit(tmp_path, 'ut_project', 'Demo', folder)


def test_incomplete_sources_have_a_separate_disposition(tmp_path):
    (tmp_path / 'empty.txt').write_text('No reported failures')
    (tmp_path / 'bad.txt').write_bytes(b'\xff')
    plan = AuditPlan(review_id='mixed', documents=['empty.txt', 'bad.txt', 'missing.md'], specifications=[])
    facts = inventory(tmp_path, 'ut_project', 'Demo', plan)
    assert facts['files']['bad.txt']['error'] == 'UnicodeDecodeError'
    assert facts['files']['missing.md']['error'] == 'FileNotFoundError'
    review = Review(claims=[], excluded={'empty.txt': 'Explicitly no claims'})
    record = adjudicate(tmp_path, facts, review)
    assert record['status'] == 'incomplete_sources'
    folder = tmp_path / 'mixed'
    publish(tmp_path, folder, record)
    assert (folder / 'index.html').read_text().count('来源待补') == 2
    assert checked_audit(tmp_path, 'ut_project', 'Demo', folder) == record
    with pytest.raises(ValueError):
        adjudicate(tmp_path, facts, Review(claims=[], excluded={p: 'No claims' for p in plan.documents}))
    (tmp_path / 'missing.md').write_text('Bug 1')
    with pytest.raises(ValueError):
        checked_audit(tmp_path, 'ut_project', 'Demo', folder)


def test_oracle_reopens_observations_and_rtl(tmp_path):
    roots = [tmp_path / side for side in ('control', 'diagnostic')]
    observations = []
    receipts = {}
    for i, root in enumerate(roots):
        root.mkdir()
        (root / 'dut.sv').write_text('module demo(input logic data); endmodule')
        (root / 'test.py').write_text(f'assert result == {i}')
        (root / "spec.md").write_text("The result must be 1 for the selected vector.")
        observation = dict(seed=17, environment="native-test", target=dict(case_id='case[1]', status=['failed', 'passed'][i]),
                           controls=[dict(case_id='case[0]', status='passed')])
        observations.append(observation)
        path = tmp_path / (root.name + '.json')
        path.write_text(json.dumps(observation))
        receipts[root.name] = str(path)
    result = aggregate(*observations, *(root / 'dut.sv' for root in roots),
                       *(root / 'test.py' for root in roots), *roots, ['test.py'])
    result['observations'] = receipts
    assert verify_diagnostic(result, tmp_path)['status'] == 'test_oracle_invalid'
    assert interface(roots[0], ['dut.sv'], 'demo') == interface(roots[1], ['dut.sv'], 'demo')
    (roots[1] / 'dut.sv').write_text('module demo(input logic [1:0] data); endmodule')
    assert interface(roots[0], ['dut.sv'], 'demo') != interface(roots[1], ['dut.sv'], 'demo')
    with pytest.raises(ValueError):
        verify_diagnostic(result, tmp_path)
