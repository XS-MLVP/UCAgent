"""Verify scoped lemma requirements against actual matrix comparisons and recorded waveforms."""

from copy import deepcopy

import pytest

from toffee_ut.checkers.project_audit import StageCheckContext
from toffee_ut.checkers.rules.execution import rtl_failure_problem
from toffee_ut.failure_review.report_index import validate_rtl_issue
from toffee_ut.lemmas import lemma_catalog
from toffee_ut.simulation.pytest_runner import current_run, run_tests
from toffee_ut.verification_report.rendering import render_summary
from toffee_ut.verification_report.summary import delivery_data
from toffee_ut.workspace.paths import digest, write_json
from toffee_ut.workspace.specifications import read_spec


LEMMA = 'L-HS-EXACT-01'


@pytest.fixture
def scoped(project, contract_writer):
    """One mixed CK and one independent CK for separate channels of the same DUT."""
    root = project / 'ut_project/docs/spec'
    design = read_spec(root / 'design/Block.md', 'design')
    plan = read_spec(root / 'verification/Block.md', 'verification')
    design['channels'] = [{'id': f'CH-{name}', 'signals': f'{name}_valid, {name}_ready'} for name in 'AB']
    design['lemma_dispositions'] = [{'id': LEMMA, 'status': 'APPLIES', 'targets': ['CH-A', 'CH-B'],
                                     'evidence': 'Both interfaces accept identified transactions without cancellation'}]
    plan['checkpoints'] = design.pop('checkpoints')
    plan['checkpoints'][0].update(lemma=LEMMA, target='CH-A')
    plan['checkpoints'].append({'id': 'C2', 'lemma': LEMMA, 'target': 'CH-B', 'stimulus': 'Stall B after accept',
                                'observation': 'B response IDs', 'comparison': 'Compare each ID exactly once'})
    plan['scenarios'].append({**plan['scenarios'][0], 'id': 'S2', 'checkpoint': 'C2'})
    del plan['scenarios'][1]['requirement']
    plan['behavior_matrix'].append({'id': 'M2', 'scenario': 'S2', 'checkpoint': 'C2', 'status': 'planned',
                                    'outcome': 'B delivers once after being stalled'})

    def save(phase='refine'):
        """Run the real stage validation with a fresh view after each specification edit."""
        contract_writer(root / 'design/Block.md', design)
        contract_writer(root / 'verification/Block.md', plan)
        return StageCheckContext(str(project), 'ut_project', 'Block', phase).check()

    return design, plan, save


def test_run_receipt_pins_only_declared_rules(project, scoped):
    """Run a real pytest adapter and check the rule version and assertion without claiming native credit."""
    _, _, save = scoped
    assert save()['ok']
    test = project / 'ut_project/testbenches/block/tests/test_contract.py'
    test.write_text('import pytest\n@pytest.mark.scenario("S2")\ndef test_b(ut_check):\n'
                    '    received = int("2")\n    ut_check("M2", expected=1, actual=received)\n')
    result = run_tests(project, 'Block', seed=17, line_coverage_required=False)
    assert result['ok'] and result['tests'] == {'FAIL': 1}
    checked = current_run(project, 'ut_project', 'Block', full=True)
    assert checked['record']['lemma_cards'] == {LEMMA: lemma_catalog()[LEMMA]}
    case, = checked['cases']['cases'].values()
    assert case['phases']['call']['comparisons'] == {'M2': 'FAIL'}
    assert delivery_data(project, 'Block', 'ut_project')['lemma_results'][LEMMA]['status'] == 'MISSING'


@pytest.mark.parametrize('change', ['unknown', 'no_evidence', 'no_targets', 'wrong_anchor', 'wrong_target',
                                    'waived', 'not_applicable', 'orphan', 'no_source', 'gap', 'cross', 'fake_pass',
                                    'undeclared_fc', 'missing_method', 'deferred_with_fc', 'bad_layer'])
def test_invalid_scopes_cannot_claim_verification(scoped, change):
    """Neither a label nor a different channel's successful check discharges a property."""
    design, plan, save = scoped
    disposition, = design['lemma_dispositions']
    first, second = plan['checkpoints']
    if change == 'unknown':
        disposition['id'] = first['lemma'] = second['lemma'] = 'L-NOT-LOADED-01'
    elif change == 'no_evidence':
        disposition['evidence'] = ' '
    elif change == 'no_targets':
        del disposition['targets']
    elif change == 'wrong_anchor':
        disposition['targets'][1] = second['target'] = 'CH-UNDECLARED'
    elif change == 'wrong_target':
        second['target'] = 'Block'
    elif change in ('waived', 'not_applicable'):
        disposition.update(status=change.upper(), evidence='Upstream only sends cancelled transactions')
    elif change == 'orphan':
        second['target'] = 'CH-A'
    elif change == 'no_source':
        del second['lemma'], second['target']
    elif change == 'gap':
        plan['behavior_matrix'][1].update(status='gap', reason='needs an experiment')
    elif change == 'cross':
        plan['behavior_matrix'][1]['checkpoint'] = 'C1'
    elif change == 'fake_pass':
        second['status'] = 'PASS'
    elif change == 'undeclared_fc':
        first['requirement'] = 'R2'
    elif change == 'missing_method':
        del second['comparison']
    elif change == 'deferred_with_fc':
        first.update(status='deferred', layer='formal', reason='proof')
    else:
        plan['checkpoints'][1] = dict(id='C2', lemma=LEMMA, target='CH-B', status='deferred', layer='ut', reason='TODO')
    result = save('refine' if change in ('gap', 'cross') else 'checkpoints')
    assert not result['ok'] and result['error_code'] != 'UT_INTERNAL_ERROR', result


@pytest.fixture
def observed(project, checked_evidence, scoped, functional_report):
    """Exercise the delivery pipeline with controlled current-run metadata, not a simulated DUT."""
    from toffee import Bin, CoverGroupDef, CoverPointDef

    _, _, save = scoped
    result = save()
    assert result['ok'], result
    checked_evidence['record']['lemma_cards'] = {LEMMA: lemma_catalog()[LEMMA]}
    node, case = next(iter(checked_evidence['cases']['cases'].items()))
    case['scenarios'].append('S2')
    group = CoverGroupDef('checks', (CoverPointDef('result', {'matched': Bin.values(1)},
                                                   description='[C1, C2]'),)).instantiate('channels', capture=False)
    group.sample({'result': 1})
    artifact = checked_evidence['manifest']['artifacts'][1]
    write_json(artifact['path'], functional_report([group], node))
    artifact['sha256'] = digest(artifact['path'])
    return node, case, case['phases']['call']


def test_independent_targets_and_current_evidence(project, checked_evidence, observed):
    """A missing, unregistered or uncertain comparison can never be promoted by the other channel."""
    node, case, call = observed
    missing = delivery_data(project, 'Block', 'ut_project')
    assert missing['status'] == 'INCOMPLETE'
    assert missing['lemma_results'][LEMMA]['checkpoints'] == {'C1': 'PASS', 'C2': 'MISSING'}
    assert missing['lemma_results'][LEMMA]['status'] == 'MISSING'
    call['comparisons']['M2'] = 'PASS'
    passed = delivery_data(project, 'Block', 'ut_project')
    assert passed['status'] == 'PASS' and passed['progress']['functions'] == 1
    assert passed['lemma_results'][LEMMA]['nodeids'] == [node]
    assert passed['lemma_results'][LEMMA]['status'] == 'PASS'
    assert f'{LEMMA} @ CH-B' in render_summary(passed)
    case['selftest'] = True
    assert delivery_data(project, 'Block', 'ut_project')['lemma_results'][LEMMA]['status'] == 'MISSING'
    case.update(selftest=False, status='UNCERTAIN')
    assert delivery_data(project, 'Block', 'ut_project')['lemma_results'][LEMMA]['status'] == 'UNCERTAIN'
    case.update(status='PASS', native_duts=[])
    assert delivery_data(project, 'Block', 'ut_project')['lemma_results'][LEMMA]['status'] == 'MISSING'
    checked_evidence['record']['lemma_cards'][LEMMA]['version'] = 'changed'
    with pytest.raises(ValueError, match=LEMMA):
        delivery_data(project, 'Block', 'ut_project', lemma_catalog=lemma_catalog())
    with pytest.raises(ValueError, match=LEMMA):
        delivery_data(project, 'Block', 'ut_project', lemma_catalog={})


def test_deferred_target_is_visible_but_not_credited(project, scoped, checked_evidence):
    """A handoff has no UT matrix cell, no coverage credit and an explicit owner and reason."""
    _, plan, save = scoped
    plan['checkpoints'][1] = dict(id='C2', lemma=LEMMA, target='CH-B', status='deferred', layer='formal',
                                  reason='Proof of unbounded traffic')
    plan['behavior_matrix'].pop()
    plan['scenarios'].pop()
    assert save()['ok']
    checked_evidence['record']['lemma_cards'] = {LEMMA: lemma_catalog()[LEMMA]}
    data = delivery_data(project, 'Block', 'ut_project')
    assert data['status'] == 'INCOMPLETE' and data['progress']['planned'] == 1
    assert data['lemma_results'][LEMMA]['status'] == 'DEFERRED'
    assert 'Proof of unbounded traffic' in render_summary(data)


def test_independent_coverage_and_static_refutation(project, scoped, checked_evidence, contract_writer, monkeypatch):
    """A PASS for another channel cannot refute a candidate or count as the missing CK's coverage."""
    design, _, save = scoped
    design['requirements'][0].update(basis='open', next_action='Clarify the payload')
    assert save()['ok']
    node, case = next(iter(checked_evidence['cases']['cases'].items()))
    case['scenarios'].append('S2')
    checked_evidence['record']['lemma_cards'] = {LEMMA: lemma_catalog()[LEMMA]}
    monkeypatch.setattr('toffee_ut.verification_report.summary.archived_run', lambda *a: checked_evidence)
    static = project / 'ut_project/docs/reviews/Block-static-review.md'
    review = read_spec(static, 'static_review')
    review['candidates'] = [{'id': 'B', 'source': 'inputs/Block.sv', 'line': 1, 'status': 'ruled-out',
                             'hypothesis': 'Duplicate on channel B', 'scenario': 'S2', 'checkpoint': 'C2',
                             'evidence': 'Exactly one output per accepted identity after release',
                             'run': checked_evidence['record']['run'], 'nodeids': [node]}]
    contract_writer(static, review)
    ctx = StageCheckContext(str(project), 'ut_project', 'Block', 'static_validation')
    assert ctx.check()['error_code'] == 'UT_STATIC_REFUTATION_MISSING'
    case['phases']['call']['comparisons']['M2'] = 'PASS'
    assert ctx.check()['ok']
    data = delivery_data(project, 'Block', 'ut_project')
    assert data['functional_coverage']['missing_checkpoints'] == ['C2']
    assert data['lemma_results'][LEMMA]['status'] == 'INCOMPLETE'


def test_lemma_alone_can_support_an_rtl_case(project, scoped, observed, checked_evidence, monkeypatch, attach_wave):
    """No confirmed FC: require the failing CK's own comparison, matching node and verified signals."""
    import yaml
    from toffee_ut.failure_review.report_documents import export_case
    from toffee_ut.failure_review.publication_records import read_origin

    design, _, save = scoped
    design['requirements'][0].update(basis='open', next_action='Ask about the functional payload')
    assert save()['ok']
    node, case, call = observed
    case.update(status='FAIL', declared_native_seed=17)
    call.update(outcome='failed', failure='B delivered ID twice', comparisons={'M1': 'PASS', 'M2': 'FAIL'})
    issue = {'kind': 'issue', 'run': checked_evidence['record']['run'], 'nodeids': [node], 'checkpoint': 'C2',
             'classification': 'rtl', 'evidence': 'B returned a duplicate ID without a cancellation',
             'next_action': 'Keep the assertion', 'waveform_evidence': [attach_wave(node)]}
    path = project / 'ut_project/docs/bugs/open/BUG-001-CASE-001-identity/report.md'
    monkeypatch.setattr('toffee_ut.failure_review.report_documents.archived_run', lambda *a: checked_evidence)
    reader = (project / 'ut_project/docs/bugs/issue_template.md').read_text().split('\n## 机器关联', 1)[0]
    markdown = reader + '\n```yaml\n' + yaml.safe_dump(issue) + '```\n'
    assert export_case(project, 'ut_project', 'Block', path.relative_to(project / 'ut_project').as_posix(), markdown)['ok']
    basis = read_origin(project, 'ut_project', path)['issue']['rtl_lemma']
    assert basis['target'] == 'CH-B' and basis['cells'] == ['M2'] and basis['card_sha256'] == lemma_catalog()[LEMMA]['sha256']
    assert 'CH-B' in path.read_text()
    ctx = StageCheckContext(str(project), 'ut_project', 'Block', 'api_tests')
    assert rtl_failure_problem(ctx, checked_evidence, checked_evidence['cases']['cases']) is None
    data = delivery_data(project, 'Block', 'ut_project')
    assert data['status'] == 'FAIL' and data['unconfirmed_requirements'] == ['R1']
    assert data['checkpoints']['C1']['status'] == 'PASS'
    assert data['checkpoints']['C1']['cases'] == [] and data['checkpoints']['C2']['cases'] == ['BUG-001-CASE-001']
    assert data['lemma_results'][LEMMA]['status'] == 'FAIL'
    assert data['lemma_results'][LEMMA]['cases'] == ['BUG-001-CASE-001']
    assert 'BUG-001-CASE-001' in render_summary(data)
    for edit in ({'checkpoint': 'C1'}, {'requirement': 'R1'}, {'waveform_evidence': []}, {'checkpoint': 'unknown'}):
        with pytest.raises(ValueError):
            validate_rtl_issue(project, 'Block', 'ut_project', checked_evidence, ctx.requirements, {**issue, **edit}, path)
    bad = deepcopy(issue)
    bad['waveform_evidence'][0]['values']['TOP.clk'] = '0' if bad['waveform_evidence'][0]['values']['TOP.clk'] == '1' else '1'
    with pytest.raises(ValueError):
        validate_rtl_issue(project, 'Block', 'ut_project', checked_evidence, ctx.requirements, bad, path)
    case['scenarios'].remove('S2')
    with pytest.raises(ValueError, match='scenario'):
        validate_rtl_issue(project, 'Block', 'ut_project', checked_evidence, ctx.requirements, issue, path)
