"""Per-stage boundaries for the four auxiliary ToffeeUT workflows and the UT tail."""

import pytest
import yaml
from toffee_ut.checkers.rules import bug_review, case_publication
from toffee_ut.checkers import (ToffeeUTAdoptionAssetChecker, ToffeeUTAdoptionChecker,
                                ToffeeUTAdoptionHandoffChecker, ToffeeUTAdoptionTaskChecker,
                                ToffeeUTCandidateFixChecker, ToffeeUTCaseReproductionChecker,
                                ToffeeUTFollowupChecker, ToffeeUTReviewFixChecker,
                                ToffeeUTReviewIntakeChecker, ToffeeUTReviewPublishChecker,
                                ToffeeUTReviewReproduceChecker)
from toffee_ut.simulation.build_receipts import native_build_records
from toffee_ut.failure_review.review_workspace import native_binding
from ucagent.util.config import Config


NODE = 'testbenches/block/tests/test_echo.py::test_echo_one'
CASE = 'BUG-001-CASE-001-wrong-value'


def write_handoff(workspace, **overrides):
    """Write one typed adoption handoff and return its workspace-relative path."""
    root = workspace / 'ut_project'
    root.mkdir(parents=True, exist_ok=True)
    (root / 'monitor.py').write_text('# Existing code under investigation.\n')
    data = {
        'kind': 'task_adoption', 'dut': 'Block', 'project': 'ut_project',
        'task': 'Repair monitor sampling',
        'acceptance': ['Relevant controls detect a dropped event'],
        'out_of_scope': ['Full DUT acceptance'],
        'assets': [{'path': 'ut_project/monitor.py', 'use': 'repair', 'note': 'No execution claim'}],
        'dependencies': [],
        'selected_stages': ['env_fixture_implementation'],
        'revalidation': ['Rerun the affected envcheck after the change'],
    }
    data.update(overrides)
    path = root / 'docs/reviews/Block-adoption.md'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n# Block\n\n```yaml\n' + yaml.safe_dump(data) + '```\n')
    return path.relative_to(workspace).as_posix()


def adoption_checker(workspace, checker):
    """Bind one adoption checker to the temporary workspace."""
    return checker.set_workspace(str(workspace))


def test_adoption_stages_own_only_their_scope(tmp_path):
    """Task scope, inventory and handoff are independent gates over the same document."""
    # Task scope alone is a complete task-stage record; inventory still needs assets.
    write_handoff(tmp_path, assets=[], dependencies=[])
    passed, result = adoption_checker(tmp_path, ToffeeUTAdoptionTaskChecker(dut='Block')).do_check()
    assert passed and result['phase'] == 'task' and result['ok'] is True
    passed, result = adoption_checker(tmp_path, ToffeeUTAdoptionAssetChecker(dut='Block')).do_check()
    assert not passed and result['phase'] == 'inventory'
    assert result['error_code'] == 'UT_ADOPTION_INVALID' and result['next_action']
    assert result['artifact'] == 'ut_project/docs/reviews/Block-adoption.md'

    # Each dedicated checker accepts the original YAML phase injection unchanged.
    write_handoff(tmp_path)
    for checker, phase in ((ToffeeUTAdoptionTaskChecker(phase='task', dut='Block'), 'task'),
                           (ToffeeUTAdoptionAssetChecker(phase='inventory', dut='Block'), 'inventory'),
                           (ToffeeUTAdoptionHandoffChecker(phase='handoff', dut='Block'), 'handoff')):
        passed, result = adoption_checker(tmp_path, checker).do_check()
        assert passed and result['phase'] == phase and result['ok'] is True

    # The shared public constructor still serves existing callers and phases.
    passed, result = adoption_checker(tmp_path, ToffeeUTAdoptionChecker('handoff', dut='Block')).do_check()
    assert passed and result['phase'] == 'handoff'

    with pytest.raises(ValueError):
        ToffeeUTAdoptionTaskChecker(phase='handoff', dut='Block')


def test_adoption_handoff_rejects_out_of_scope_asset(tmp_path):
    """An asset outside the workspace can never complete the handoff stage."""
    write_handoff(tmp_path, assets=[{'path': '../outside.py', 'use': 'reuse', 'note': 'Unsafe'}])
    passed, result = adoption_checker(tmp_path, ToffeeUTAdoptionHandoffChecker(dut='Block')).do_check()
    assert not passed and result['phase'] == 'handoff'
    assert result['error_code'] == 'UT_ADOPTION_INVALID' and '工作区内' in result['error']
    assert result['impact'] and result['next_action']


def test_review_stages_have_distinct_responsibilities_and_failures(tmp_path, monkeypatch):
    """Intake, reproduction, fix and publish gates expose only their own evidence."""
    plan = {'mode': 'reproduce', 'original_run': 'results/run', 'project': 'ut_project', 'dut': 'Block',
            'nodes': {NODE: {'case': CASE}}}

    monkeypatch.setattr(bug_review, 'load_review', lambda _: plan)
    passed, result = ToffeeUTReviewIntakeChecker().set_workspace(str(tmp_path)).do_check()
    assert passed and result['phase'] == 'intake' and result['nodes'] == [NODE]

    replay = {'run': 'baseline/run'}
    decisions = {NODE: {'verdict': 'verification'}}
    monkeypatch.setattr(bug_review, 'verify_execution', lambda *_: replay)
    monkeypatch.setattr(bug_review, 'review_decisions', lambda *_: decisions)
    passed, result = ToffeeUTReviewReproduceChecker().set_workspace(str(tmp_path)).do_check()
    assert passed and result['phase'] == 'reproduce' and result['rtl_cases'] == []

    passed, result = ToffeeUTReviewFixChecker().set_workspace(str(tmp_path)).do_check()
    assert passed and result['phase'] == 'fix' and result['outcome'] == 'reproduction_only'

    passed, result = ToffeeUTReviewPublishChecker().set_workspace(str(tmp_path)).do_check()
    assert passed and result['phase'] == 'publish' and result['outcome'] == 'reproduction_only'

    monkeypatch.setattr(bug_review, 'verify_execution',
                        lambda *_: (_ for _ in ()).throw(ValueError('缺少原版复跑记录')))
    passed, result = ToffeeUTReviewReproduceChecker().set_workspace(str(tmp_path)).do_check()
    assert not passed and result['phase'] == 'reproduce'
    assert result['error_code'] == 'UT_REVIEW_REPRODUCTION_INVALID'
    assert '缺少原版复跑记录' in result['error'] and result['next_action']
    assert result['impact']
    assert bug_review.review_reproduce(tmp_path) == result

    with pytest.raises(ValueError):
        ToffeeUTReviewIntakeChecker(phase='publish')


@pytest.mark.parametrize('options,accepted,fixed', [
    ({'ut_case_followup': 'reproduce', 'ut_review_standalone': True, 'ut_authorize_fix': False},
     {'decision': {'verdict': 'verification'}}, None),
    ({'ut_case_followup': 'fix', 'ut_review_standalone': True, 'ut_authorize_fix': True},
     {'decision': {'verdict': 'rtl'}}, {'execution': {'statuses': {NODE: 'PASS'}}}),
])
def test_publication_stages_require_the_stage_authorization(tmp_path, monkeypatch, options, accepted, fixed):
    """Review and fix stages only accept already-verified deliveries under their own authorization."""
    original = {'run': 'results/run'}
    row = {'path': f'docs/bugs/open/{CASE}/report.md'}
    monkeypatch.setattr(case_publication, 'selected_cases', lambda *_: {NODE: (original, row)})
    monkeypatch.setattr(case_publication, 'verified_publications', lambda *_: (accepted, fixed))
    cfg = Config({'runtime_options': options})
    checker = (ToffeeUTCaseReproductionChecker if options['ut_case_followup'] == 'reproduce'
               else ToffeeUTCandidateFixChecker)('ut_project', 'Block', cfg)
    passed, result = checker.set_workspace(str(tmp_path)).do_check()
    assert passed
    assert result['phase'] == ('reproduce_cases' if options['ut_case_followup'] == 'reproduce'
                               else 'verify_candidate_cases')
    assert result['reviewed'] == [NODE]

    # Both accepted files can still be read after the operator closes a CASE.
    row['path'] = f'docs/bugs/closed/{CASE}/report.md'
    passed, result = checker.do_check(is_complete=True)
    assert not passed and result['error_code'] == 'UT_CASE_EVIDENCE'
    assert result['artifact'] == row['path'] and result['next_action']


def test_fix_publication_rejects_missing_authorization_and_delivery(tmp_path, monkeypatch):
    """A candidate fix needs operator authorization and a patch-bound accepted record."""
    original = {'run': 'results/run'}
    row = {'path': f'docs/bugs/open/{CASE}/report.md'}
    monkeypatch.setattr(case_publication, 'selected_cases', lambda *_: {NODE: (original, row)})
    monkeypatch.setattr(case_publication, 'verified_publications',
                        lambda *_: ({'decision': {'verdict': 'rtl'}}, None))
    cfg = Config({'runtime_options': {'ut_case_followup': 'fix', 'ut_review_standalone': True,
                                      'ut_authorize_fix': False}})
    passed, result = ToffeeUTCandidateFixChecker('ut_project', 'Block', cfg).set_workspace(str(tmp_path)).do_check()
    assert not passed and result['error_code'] == 'UT_CASE_EVIDENCE'
    assert 'ut_authorize_fix' in result['error'] and result['next_action']

    cfg = Config({'runtime_options': {'ut_case_followup': 'fix', 'ut_review_standalone': True,
                                      'ut_authorize_fix': True}})
    passed, result = ToffeeUTCandidateFixChecker('ut_project', 'Block', cfg).set_workspace(str(tmp_path)).do_check()
    assert not passed and result['artifact'] == row['path']
    assert '经重编' in result['error'] and '已验收候选修复记录' in result['expected']
    assert result['impact']

    for verdict in ('verification', 'inconclusive'):
        monkeypatch.setattr(case_publication, 'verified_publications',
                            lambda *_: ({'decision': {'verdict': verdict, 'same_failure': True}}, None))
        passed, result = ToffeeUTCandidateFixChecker('ut_project', 'Block', cfg).set_workspace(str(tmp_path)).do_check(is_complete=True)
        assert not passed and result['observed']['verdict'] == verdict
        tail = Config({'runtime_options': {'ut_case_followup': 'fix'}})
        assert case_publication.verify_followup_publications(tmp_path, 'ut_project', 'Block', tail)['ok']

    # A tampered or wrong-node publication surfaces its own bounded error.
    def reject(*_):
        raise ValueError('CASE 验收记录不属于本例或已被修改')
    monkeypatch.setattr(case_publication, 'verified_publications', reject)
    passed, result = ToffeeUTCandidateFixChecker('ut_project', 'Block', cfg).set_workspace(str(tmp_path)).do_check()
    assert not passed and '不属于本例' in result['error'] and result['impact']


def test_ut_tail_exposes_full_success_contract(tmp_path, monkeypatch):
    """The registered UT tail checker returns the same complete stage mapping as every gate."""
    original = {'run': 'results/run'}
    row = {'path': f'docs/bugs/open/{CASE}/report.md'}
    monkeypatch.setattr(case_publication, 'selected_cases', lambda *_: {NODE: (original, row)})
    monkeypatch.setattr(case_publication, 'verified_publications',
                        lambda *_: ({'decision': {'verdict': 'verification'}}, None))
    cfg = Config({'runtime_options': {'ut_case_followup': 'reproduce'}, 'write_dirs': ['ut_project']})
    checker = ToffeeUTFollowupChecker('ut_project', 'Block', cfg).set_workspace(str(tmp_path))
    assert checker.do_check() == (True, {'ok': True, 'phase': 'follow_up_failed_cases', 'reviewed': [NODE]})
    monkeypatch.setattr(case_publication, 'verified_publications', lambda *_: (None, None))
    passed, result = checker.do_check()
    assert not passed and result['error_code'] == 'UT_CASE_EVIDENCE'


def test_ut_tail_empty_followup_passes_but_independent_workflows_do_not(tmp_path, monkeypatch):
    """Only the main-workflow tail may be vacuous when no functional failure is selected."""
    monkeypatch.setattr(case_publication, 'selected_cases', lambda *_: {})
    followup_cfg = Config({'runtime_options': {'ut_case_followup': 'reproduce'}})
    checker = ToffeeUTFollowupChecker('ut_project', 'Block', followup_cfg).set_workspace(str(tmp_path))
    passed, result = checker.do_check()
    assert passed and result['reviewed'] == [] and '没有选中失败' in result['note']

    # A disabled tail, or an independent workspace abusing the tail phase, does not pass.
    for options in ({'ut_case_followup': 'none'},
                    {'ut_case_followup': 'reproduce', 'ut_review_standalone': True}):
        passed, result = ToffeeUTFollowupChecker(
            'ut_project', 'Block', Config({'runtime_options': options})).set_workspace(str(tmp_path)).do_check()
        assert not passed and result['error_code'] == 'UT_CASE_EVIDENCE'
        assert result['impact'] and result['next_action']

    # Standalone review and fix must name at least one CASE; they cannot borrow the tail pass.
    for checker_class, options in (
            (ToffeeUTCaseReproductionChecker,
             {'ut_case_followup': 'reproduce', 'ut_review_standalone': True, 'ut_authorize_fix': False}),
            (ToffeeUTCandidateFixChecker,
             {'ut_case_followup': 'fix', 'ut_review_standalone': True, 'ut_authorize_fix': True})):
        passed, result = checker_class(
            'ut_project', 'Block', Config({'runtime_options': options})).set_workspace(str(tmp_path)).do_check()
        assert not passed and result['error_code'] == 'UT_CASE_EVIDENCE'
        assert '没有选中任何 CASE' in result['error'] and result['impact']


def _native_case(tmp_path):
    """Build the exact class/source/files identity a real Verilator case registers."""
    package = tmp_path / 'ut_project/dut/Echo'
    package.mkdir(parents=True)
    (package / '__init__.py').write_text('')
    (package / 'native.so').write_bytes(b'native')
    assets = {'__init__.py': 'a' * 64, 'native.so': 'b' * 64}
    source = str((package / '__init__.py').resolve())
    files = {str((package / name).resolve()): sha for name, sha in assets.items()}
    return package, assets, source, files


def test_native_binding_accepts_real_verilator_registration_without_build_backend(tmp_path):
    """A real registration carries simulator; the manifest build may omit it."""
    package, assets, source, files = _native_case(tmp_path)
    identity = {'class': 'DUTEcho', 'source': source, 'simulator': 'verilator'}
    build = {'name': 'DUTEcho', 'files': files, 'processor': '/opt/verilator/verilator_coverage',
             'processor_sha256': 'c' * 64, 'build_id': 'build'}
    assert native_binding([identity], [build], class_name='DUTEcho', source=source, assets=assets)
    assert native_build_records({'native_builds': [build]}) == [build]
    assert native_build_records({'artifacts': [{'kind': 'native', 'build': build}]}) == [build]

    # A Verilator manifest without a backend cannot back a vendor registration.
    assert not native_binding([{**identity, 'simulator': 'gsim'}], [build],
                              class_name='DUTEcho', source=source, assets=assets)
    assert native_binding([{**identity, 'simulator': 'vcs'}], [{**build, 'simulator': 'vcs'}],
                          class_name='DUTEcho', source=source, assets=assets)
    assert not native_binding([identity], [{**build, 'simulator': 'vcs'}],
                              class_name='DUTEcho', source=source, assets=assets)

    # Class alone, another source, changed package bytes and an unknown backend never pass.
    assert not native_binding([{'class': 'DUTEcho'}], [build],
                              class_name='DUTEcho', source=source, assets=assets)
    assert not native_binding([{**identity, 'source': str(package / 'other.py')}], [build],
                              class_name='DUTEcho', source=source, assets=assets)
    changed = {**files, str((package / 'native.so').resolve()): '0' * 64}
    assert not native_binding([identity], [{**build, 'files': changed}],
                              class_name='DUTEcho', source=source, assets=assets)
    assert not native_binding([{**identity, 'simulator': 'unknown'}], [build],
                              class_name='DUTEcho', source=source, assets=assets)
    assert not native_binding([identity, identity], [build],
                              class_name='DUTEcho', source=source, assets=assets)


def test_native_build_records_rejects_malformed_index():
    """A malformed explicit native index fails closed instead of hiding evidence."""
    with pytest.raises(ValueError, match='native_builds'):
        native_build_records({'native_builds': ['not-a-build']})
