"""Review intake binds a human CASE to genuine pytest failures in temporary workspaces."""

import json
import os
from pathlib import Path
import shutil

import pytest
import yaml

from toffee_ut.simulation.dut_build import build_dut
from toffee_ut.failure_review.publication_records import select_history
from toffee_ut.failure_review.report_documents import export_case, reader_report, write_original_files
from toffee_ut.checkers import ToffeeUTFollowupChecker
from toffee_ut.tools.review_ut_case import ReviewUTCase
from toffee_ut.workspace.paths import digest, file_revision, source_identity, write_json
from toffee_ut.workspace.project_setup import inspect_inputs
from toffee_ut.failure_review.review_workspace import load_review, prepare_review
from toffee_ut.simulation.pytest_runner import archived_run, run_tests
from toffee_ut.workspace.spec_sources import capture_source_documents, record_source_documents
from ucagent.util.config import Config


TEST = 'testbenches/block/tests/test_contract.py'
FIRST = TEST + '::test_assertion[exact::one]'
SECOND = TEST + '::test_cleanup'


def report_at(workspace, run, node=FIRST, name='BUG-001-CASE-001-assertion', *, project='ut_project', legacy=False):
    """Use the shipped reader layout and preserve the original nodeid verbatim."""
    root = workspace / project
    issue = {'kind': 'issue', 'run': run, 'nodeids': [node], 'classification': 'verification',
             'evidence': 'Original pytest diagnostic', 'next_action': 'Review the independent oracle'}
    base = root / 'docs/bugs/open'
    front = (root / 'docs/bugs/issue_template.md').read_text().split('```yaml\n', 1)[0]
    markdown = front + '```yaml\n' + yaml.safe_dump(issue, sort_keys=False) + '```\n'
    if legacy:
        base.mkdir(parents=True, exist_ok=True)
        path = base / f'{name}.md'
        path.write_text(markdown)
        return path
    report = base / name / 'report.md'
    export_case(workspace, project, 'Block', report.relative_to(root).as_posix(), markdown)
    return report


@pytest.fixture
def original(project):
    """Create a standalone source, including a harmless adopted package and three pytest outcomes."""
    source = project / 'source'
    source.mkdir()
    for name in ('inputs', 'ut_project'):
        (project / name).rename(source / name)
    root = source / 'ut_project'
    (root / TEST).write_text('''import pytest
@pytest.mark.parametrize('i', [1], ids=['exact::one'])
def test_assertion(i):
    assert i == 2, 'original assertion witness'

@pytest.fixture
def cleanup():
    yield
    raise ValueError('original teardown witness')

@pytest.mark.selftest
def test_cleanup(cleanup):
    pass

def test_pass():
    pass
''')
    package = source / 'adopted'
    package.mkdir()
    (package / '__init__.py').write_text('"""Synthetic package, no hardware execution."""\nSIMULATOR = "verilator"\n')
    (root / 'dut').mkdir(exist_ok=True)
    (root / 'dut/__init__.py').touch()
    (root / 'dut/Block').symlink_to(package, target_is_directory=True)
    write_json(root / 'results/input_inventory.json', inspect_inputs(source, 'Block', documents=['inputs/interface.md'],
                                                                      rtl_dirs=['inputs']))
    record_source_documents(source, 'Block', 'ut_project', capture_source_documents(
        source, 'Block', 'ut_project', ['inputs/interface.md']))
    return source


def failing_reports(source):
    """Run actual pytest and register each of its distinct raw failures independently."""
    result = run_tests(source, 'Block', seed=37, line_coverage_required=False)
    assert result['ok'] and result['tests'] == {'FAIL': 1, 'ERROR': 1, 'PASS': 1}, result
    return [report_at(source, result['run']), report_at(source, result['run'], SECOND, 'BUG-001-CASE-002-teardown')]


def test_full_cleanup_preserves_case_originals(original):
    """An older CASE remains selectable after a new full replaces its run."""
    reports = failing_reports(original)
    historical = select_history(original, 'ut_project', 'Block', [reports[0].parent.name])
    run = historical[FIRST][0]['run']
    latest = run_tests(original, 'Block', seed=37, line_coverage_required=False)
    assert latest['ok'] and latest['full_run'] != run
    assert select_history(original, 'ut_project', 'Block', [reports[0].parent.name]) == historical


def test_hashes_selected_raw_failures_and_materializes_only_recorded_files(original):
    """Baseline can rerun a non-native infrastructure failure; candidate is independent and package-free."""
    reports = failing_reports(original)
    output = original.parent / 'review'
    (original / '.ucagent/settings.json').write_text('private')
    (original / 'inputs/unlisted.bin').write_text('not recorded')
    index = original / 'ut_project/results/Block-runs.json'
    run = json.loads(index.read_bytes())['full']['run']
    original_bytes = (original / 'ut_project' / run / 'receipt.json').read_bytes()
    index.unlink()  # the recorded archive is sufficient without the index
    before = {p: digest(p) for p in original.rglob('*') if p.is_file()}
    result = prepare_review(original, 'ut_project', 'Block', list(reversed(reports)), output)
    plan = load_review(output)
    assert result['ok'] and result['workspace'] == str(output)
    assert plan['original_run'] == json.loads(original_bytes)['run'] and plan['seed'] == 37
    assert plan['recipe'] is None and plan['rtl_inputs'] == {}
    assert plan['nodes'][FIRST]['status'] == 'FAIL' and plan['nodes'][FIRST]['phase'] == 'call'
    assert 'original assertion witness' in plan['nodes'][FIRST]['failure']
    assert plan['nodes'][SECOND]['selftest'] and plan['nodes'][SECOND]['phase'] == 'teardown'
    assert plan['nodes'][SECOND]['status'] == 'ERROR' and 'original teardown witness' in plan['nodes'][SECOND]['failure']
    assert plan['expected_native']['package'] == 'dut/Block'
    assert plan['source_identity'] == json.loads(original_bytes)['source_after']
    assert plan['confirmed_requirements'] == {'R1': 'inputs/interface.md'}
    assert {p: digest(p) for p in original.rglob('*') if p.is_file()} == before
    assert not (output / 'candidate/ut_project/dut/Block').exists()
    assert (output / 'candidate/ut_project/dut/__init__.py').is_file()
    assert (output / 'baseline/ut_project/dut/Block').is_dir() and not (output / 'baseline/ut_project/dut/Block').is_symlink()
    for side in ('candidate', 'baseline'):
        target = output / side
        assert not (target / '.ucagent').exists()
        assert not (target / 'inputs/unlisted.bin').exists()
        assert list((target / 'ut_project/results').iterdir()) == [target / 'ut_project/results/input_inventory.json']
        assert digest(target / 'inputs/interface.md') == digest(original / 'inputs/interface.md')
    assert source_identity(output / 'baseline/ut_project', output / 'baseline', plan['extra_inputs']) == plan['source_identity']
    record_source_documents(output / 'baseline', 'Block', 'ut_project', plan['independent_sources'])
    replay = run_tests(output / 'baseline', 'Block', targets=list(plan['nodes']), seed=plan['seed'], line_coverage_required=False)
    assert replay['ok'] and replay['tests'] == {'ERROR': 1, 'FAIL': 1}
    assert load_review(output) == plan


def test_folder_binds_verified_handoff_to_its_in_place_report(original):
    """The official CASE or its reader copy can select evidence; copies are not trusted as source workspaces."""
    report, _ = failing_reports(original)
    parent = original.parent
    assert prepare_review(original, 'ut_project', 'Block', [report.parent], parent / 'official')['ok']
    folder = parent / 'design-copy' / report.parent.name
    shutil.copytree(report.parent, folder)
    assert prepare_review(original, 'ut_project', 'Block', [folder], parent / 'verified')['ok']
    reader = folder / 'report.md'
    # A previously published reproduction does not become this run's evidence.
    (folder / 'reproduce.md').write_text('previous run')
    assert prepare_review(original, 'ut_project', 'Block', [reader], parent / 'from-file')['ok']
    assert not list((parent / 'from-file/handoff').rglob('reproduce.md'))
    reader.write_text(reader.read_text() + 'unverified annotation\n')
    with pytest.raises(ValueError, match='不一致'):
        prepare_review(original, 'ut_project', 'Block', [folder], parent / 'conflict')
    assert not (parent / 'conflict').exists()
    with pytest.raises(ValueError, match='原始来源工作区'):
        prepare_review(folder, 'ut_project', 'Block', [folder], parent / 'no-source')


def test_legacy_report_and_delivery_remain_unchanged_alongside_new_case(original):
    """Read an existing flat issue and package without appending to or migrating either of them."""
    root = original / 'ut_project'
    run = run_tests(original, 'Block', seed=37, line_coverage_required=False)['run']
    old = report_at(original, run, SECOND, 'BUG-001-CASE-002-teardown', legacy=True)
    archive = root / 'docs/case-packs' / Path(run).name / old.stem
    prose, issue = reader_report(old)
    write_original_files(original, 'ut_project', 'Block', old, prose, issue,
                         archived_run(original, 'ut_project', run), archive, historical=True)
    before = {p: digest(p) for p in [old, *archive.iterdir()]}
    new = report_at(original, run)
    assert new.is_file() and prepare_review(original, 'ut_project', 'Block', [archive], original.parent / 'legacy')['ok']
    found = select_history(original, 'ut_project', 'Block', ['BUG-001-CASE-001', 'BUG-001-CASE-002'])
    assert found[FIRST][1]['path'] == new.relative_to(root).as_posix()
    assert found[SECOND][1]['path'] == old.relative_to(root).as_posix()
    with pytest.raises(ValueError, match='编号重复'):
        report_at(original, run, SECOND, 'BUG-001-CASE-002-renamed')
    with pytest.raises(ValueError, match='本轮 CASE'):
        report_at(original, run, SECOND, 'BUG-001-CASE-007-duplicate')
    with pytest.raises(ValueError, match='/report.md'):
        export_case(original, 'ut_project', 'Block', old.relative_to(root).as_posix())
    cfg = Config({'runtime_options': {'ut_review_standalone': True, 'ut_review_cases': ['BUG-001-CASE-002'],
                                      'ut_case_followup': 'reproduce'}, 'write_dirs': ['ut_project']})
    tool = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=cfg)
    assert tool.invoke({'action': 'list'})['cases'][0]['availability'] == 'historical_only'
    assert not tool.invoke({'action': 'reproduce', 'nodeid': SECOND})['ok']
    assert {p: digest(p) for p in [old, *archive.iterdir()]} == before


def test_followup_selection_requires_its_own_original_receipt(original, monkeypatch):
    """A broken binding blocks the selected failure but not a separately verified sibling."""
    from ucagent import VerifyAgent
    from ucagent.core.plugins import LoadedPlugin
    from toffee_ut.plugin import get_plugin

    root = original / 'ut_project'
    test = root / TEST
    test.write_text(test.read_text() + '\ndef test_sibling():\n    assert 1 == 2\n')
    sibling = TEST + '::test_sibling'
    result = run_tests(original, 'Block', seed=37, line_coverage_required=False)
    assert result['ok'] and result['tests']['FAIL'] == 2, result
    first = report_at(original, result['run'])
    report_at(original, result['run'], sibling, 'BUG-002-CASE-001-sibling')
    receipt = root / 'results/case-reviews' / first.parent.name / 'original.json'
    saved = receipt.read_bytes()
    receipt.unlink()
    cfg = Config({'runtime_options': {'ut_case_followup': 'reproduce', 'ut_followup_cases': [FIRST]},
                  'write_dirs': ['ut_project']})
    tool = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=cfg)
    checker = ToffeeUTFollowupChecker('ut_project', 'Block', cfg).set_workspace(str(original))
    for action in ({'action': 'list'}, {'action': 'reproduce', 'nodeid': FIRST}):
        rejected = tool.invoke(action)
        assert not rejected['ok'] and FIRST in rejected['error'] and 'original.json' in rejected['error'], rejected
        assert 'ut_followup_cases' in rejected['next_action'] and 'ut_review_cases' not in rejected['next_action']
    passed, diagnostic = checker.do_check()
    assert not passed and diagnostic['next_action'] == rejected['next_action']
    assert not receipt.exists()
    assert 'ut_task_stages' in diagnostic['next_action'] and 'follow_up_failed_cases' in diagnostic['next_action']
    monkeypatch.setenv('HOME', str(original.parent / 'home'))
    launch = {'workspace': str(original), 'dut_name': 'Block', 'output': 'ut_project', 'no_embed_tools': True,
              'plugins': [LoadedPlugin(get_plugin(), 'toffee-ut', 'test')], 'applications': ['toffee-ut:ut']}
    options = {'common.agent.backend.key_name': 'blank', 'skill.use_skill': False, 'common.agent.langfuse.enable': False}
    # Simulate an interrupted full delivery with follow-up disabled, using the real progress writer.
    full = VerifyAgent(**launch, cfg_override=options)
    try:
        manager = full.stage_manager
        manager.stage_index = next(i for i, stage in enumerate(manager.stages) if stage.name == 'record_and_report_bugs')
        assert manager.stages[-1].name == 'follow_up_failed_cases' and manager.stages[-1].is_skipped()
        manager.save_stage_info()
    finally:
        full._startup_cleanup.close()
    progress = original / '.ucagent/ucagent_info.json'
    before = progress.read_bytes()
    scoped = {**options, 'runtime_options.ut_task': 'Reproduce only the intact case',
              'runtime_options.ut_task_stages': ['follow_up_failed_cases'],
              'runtime_options.ut_case_followup': 'reproduce', 'runtime_options.ut_followup_cases': [sibling]}
    agent = VerifyAgent(**launch, cfg_override=scoped)
    try:
        assert agent.stage_manager.get_current_stage().name == 'follow_up_failed_cases'
        listed = agent.get_tool_by_name('ReviewUTCase').invoke({'action': 'list'})
        assert listed['ok'] and [case['nodeid'] for case in listed['cases']] == [sibling], listed
        agent.stage_manager.get_current_stage().meta_data['reviewing'] = sibling
        agent.stage_manager.save_stage_info()
        assert progress.read_bytes() == before
    finally:
        agent._startup_cleanup.close()
    continued = VerifyAgent(**launch, cfg_override=scoped)
    try:
        assert continued.stage_manager.get_current_stage().meta_data['reviewing'] == sibling
        assert progress.read_bytes() == before
    finally:
        continued._startup_cleanup.close()
    resumed = VerifyAgent(**launch, cfg_override=options)
    try:
        assert resumed.stage_manager.get_current_stage().name == 'record_and_report_bugs'
        assert resumed.stage_manager.stages[-1].is_skipped()
    finally:
        resumed._startup_cleanup.close()
    receipt.write_bytes(saved)
    assert tool.invoke({'action': 'list'})['cases'][0]['nodeid'] == FIRST


def test_followup_tool_replays_and_publishes_in_one_ut_workspace(original):
    """Exercise the agent tool through real pytest replay, without a CLI or another mission."""
    reports = failing_reports(original)
    cfg = Config({'runtime_options': {'ut_case_followup': 'reproduce'}, 'write_dirs': ['ut_project']})
    tool = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=cfg)
    checker = ToffeeUTFollowupChecker('ut_project', 'Block', cfg).set_workspace(str(original))
    listing = tool.invoke({'action': 'list'})
    assert listing['ok'] and [row['nodeid'] for row in listing['cases']] == [FIRST], listing
    pending = tool.invoke({'action': 'compare_batch'})
    assert pending['ok'] and [case['state'] for case in pending['cases']] == ['not_replayed'], pending
    assert not (original / '.ucagent/toffee-ut-reviews').exists()
    assert not tool.invoke({'action': 'compare_batch', 'nodeid': SECOND})['ok']
    assert not checker.do_check()[0]
    assert not tool.invoke({'action': 'reproduce', 'nodeid': SECOND})['ok']
    index = original / 'ut_project/results/Block-runs.json'
    original_runs = index.read_bytes()
    other_receipt = index.parent / 'case-reviews' / reports[1].parent.name / 'original.json'
    original_other = other_receipt.read_bytes()
    (index.parent.parent / listing['run'] / 'stdout.log').unlink()
    other_receipt.write_text('{}')
    try:
        result = tool.invoke({'action': 'reproduce', 'nodeid': FIRST})
    finally:
        other_receipt.write_bytes(original_other)
    assert result['ok'] and result['statuses'] == {FIRST: 'FAIL'}, result
    comparison = tool.invoke({'action': 'compare_batch'})
    assert comparison['ok'] and comparison['cases'][0]['state'] == 'matched', comparison
    assert comparison['cases'][0]['replay_run'] == 'results/' + Path(result['run']).name
    assert not tool.invoke({'action': 'fix', 'nodeid': FIRST})['ok']
    decision = {'kind': 'review_decision', 'cases': {FIRST: {
        'verdict': 'verification', 'same_failure': True, 'first_mismatch': 'Same assertion',
        'stimulus': 'One test input', 'oracle': 'Fixture assertion', 'sampling': 'Call phase',
        'next_action': 'Inspect the assertion', 'refs': [f'baseline/ut_project/{TEST}']}}}
    title = listing['cases'][0]['reproduce_title']
    note = f'\n{title}\n\n[原报告](./report.md) · [复跑日志][log]\n\n```yaml\n' + yaml.safe_dump(decision) + '```\n'
    for link in ('../../../baseline/run/stdout.log', '../other-case/reproduce.log', '%2e%2e/report.md', 'missing.log'):
        rejected = tool.invoke({'action': 'record_reproduction', 'nodeid': FIRST,
                                'markdown': note + f'\n[log]: {link}\n'})
        assert not rejected['ok'] and 'not in this CASE' in rejected['error'], rejected
    rejected = tool.invoke({'action': 'record_reproduction', 'nodeid': FIRST,
                            'markdown': note + '\n[log]: reproduce.log\n\n<a href="../foreign">other</a>\n'})
    assert not rejected['ok'] and 'HTML' in rejected['error'], rejected
    assert tool.invoke({'action': 'record_reproduction', 'nodeid': FIRST,
                        'markdown': note + '\n[log]: reproduce.log\n'})['ok']
    denied_cfg = Config({'runtime_options': {'ut_case_followup': 'reproduce'}, 'write_dirs': ['ut_project'],
                         'un_write_dirs': ['ut_project/results/case-reviews']})
    denied = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=denied_cfg)
    assert not denied.invoke({'action': 'publish', 'nodeid': FIRST})['ok']
    assert not (reports[0].parent / 'reproduce.md').exists()
    published = tool.invoke({'action': 'publish', 'nodeid': FIRST})
    assert published['ok'], published
    folder = original / published['delivery']
    assert {p.name for p in folder.iterdir()} == {'report.md', 'original.log', 'reproduce.md', 'reproduce.log'}
    assert FIRST in (folder / 'original.log').read_text() and SECOND not in (folder / 'original.log').read_text()
    assert folder == reports[0].parent
    assert not (original / 'ut_project/docs/case-packs').exists()
    assert index.read_bytes() == original_runs
    assert tool.invoke({'action': 'publish', 'nodeid': FIRST}) == published
    assert checker.do_check() == (True, {'ok': True, 'phase': 'follow_up_failed_cases', 'reviewed': [FIRST]})
    delivered = (folder / 'reproduce.md').read_text()
    assert '(reproduce.log)' in delivered and '不能单独确认硬件采样沿' in delivered
    assert 'kind: review_decision' not in delivered and '../../../baseline/' not in delivered
    evidence = (folder / 'reproduce.log').read_text()
    assert result['run'].removeprefix('baseline/ut_project/') in evidence
    assert FIRST in evidence and SECOND not in evidence and 'AssertionError' in evidence
    (folder / 'reproduce.log').unlink()
    rejected = tool.invoke({'action': 'list'})
    assert not rejected['ok'] and 'reproduce.log' in rejected['error']
    assert 'ut_followup_cases' in rejected['next_action'] and 'ut_review_cases' not in rejected['next_action']
    passed, diagnostic = checker.do_check()
    assert not passed and diagnostic['next_action'] == rejected['next_action']
    assert not tool.invoke({'action': 'publish', 'nodeid': FIRST})['ok']
    (folder / 'reproduce.log').write_text(evidence)
    assert checker.do_check()[0]
    shutil.rmtree(original / '.ucagent/toffee-ut-reviews')
    assert checker.do_check()[0]
    assert tool.invoke({'action': 'compare_batch'})['cases'][0]['state'] == 'archived_only'
    assert tool.invoke({'action': 'publish', 'nodeid': FIRST}) == published
    assert export_case(original, 'ut_project', 'Block', reports[0].relative_to(original / 'ut_project').as_posix())['ok']
    (folder / 'receipt.json').write_text('{}')
    assert not checker.do_check()[0]
    (folder / 'receipt.json').unlink()
    (folder / 'reproduce.md').write_text('Do not replace this note')
    assert not checker.do_check()[0]
    assert not tool.invoke({'action': 'publish', 'nodeid': FIRST})['ok']
    assert (folder / 'reproduce.md').read_text() == 'Do not replace this note'


def test_standalone_review_pins_history_after_new_latest_and_distinguishes_relocation(original):
    """Moving or changing the worktree never redirects a CASE to the most recent run."""
    report, _ = failing_reports(original)
    index = original / 'ut_project/results/Block-runs.json'
    historical = json.loads(index.read_text())['full']['run']
    newer = run_tests(original, 'Block', targets=[TEST + '::test_pass'], seed=41, line_coverage_required=False)
    assert newer['ok'] and newer['run'] != historical
    cfg = Config({'runtime_options': {'ut_review_standalone': True, 'ut_review_cases': [report.parent.name],
                                      'ut_case_followup': 'reproduce'}, 'write_dirs': ['ut_project']})
    tool = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=cfg)
    listed = tool.invoke({'action': 'list'})
    assert listed['ok'] and listed['cases'][0]['run'] == historical, listed
    action = {'action': 'reproduce', 'nodeid': FIRST}
    assert tool.invoke(action)['seed'] == 37
    assert json.loads(index.read_text())['latest']['run'] == newer['run']
    assert json.loads(index.read_text())['full']['run'] == historical
    moved = original.parent / 'moved'
    shutil.copytree(original, moved, symlinks=False, ignore=shutil.ignore_patterns('toffee-ut-reviews', 'toffee-ut-case-locks'))
    assert export_case(moved, 'ut_project', 'Block', report.relative_to(original / 'ut_project').as_posix())['run'] == historical
    tool = ReviewUTCase(workspace=str(moved), project='ut_project', dut='Block', cfg=cfg)
    listed = tool.invoke({'action': 'list'})
    assert listed['run'] == historical and listed['cases'][0]['availability'] == 'historical_only', listed
    rejected = tool.invoke(action)
    assert not rejected['ok'] and '只可读历史' in rejected['error'], rejected
    (original / 'ut_project' / TEST).write_text('# changed verification inputs\n')
    tool = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=cfg)
    assert tool.invoke({'action': 'list'})['cases'][0]['availability'] == 'incomparable'
    stale = tool.invoke({'action': 'compare_batch'})['cases'][0]
    assert stale['state'] == 'incomparable' and TEST in stale['changed_inputs']


def test_standalone_review_lists_incomparable_runtime_without_replacing_evidence(original, monkeypatch):
    """A different runtime must not hide a registered CASE or permit a substitute replay."""
    report, _ = failing_reports(original)
    cfg = Config({'runtime_options': {'ut_review_standalone': True, 'ut_review_cases': [report.parent.name],
                                      'ut_case_followup': 'reproduce'}, 'write_dirs': ['ut_project']})
    tool = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=cfg)
    before = report.read_bytes()
    with monkeypatch.context() as changed:
        changed.setattr('toffee_ut.simulation.pytest_runner.runtime_info', lambda: {})
        listed = tool.invoke({'action': 'list'})
        assert listed['ok'], listed
        case, = listed['cases']
        assert case['availability'] == 'incomparable' and case['nodeid'] == FIRST
        assert 'RunToffee' not in case['detail']
        rejected = tool.invoke({'action': 'reproduce', 'nodeid': FIRST})
        assert not rejected['ok'] and 'RunToffee' not in rejected['error']
    assert report.read_bytes() == before
    assert tool.invoke({'action': 'list'})['cases'][0]['availability'] == 'replayable'


def test_independent_workflow_binds_authority_and_preserves_ut_progress(original, monkeypatch):
    """Launch through the real registry; approval and CASE prerequisites are checked before creating anything."""
    from ucagent import VerifyAgent
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.plugins import LoadedPlugin
    from ucagent.util.functions import save_ucagent_info
    from toffee_ut.plugin import get_plugin

    report, _ = failing_reports(original)
    save_ucagent_info(str(original), {'stage_index': 100, 'meta': {'workflow': 'UT'}})
    ut_progress = original / '.ucagent/ucagent_info.json'
    before = ut_progress.read_bytes()
    selector = ['BUG-001-CASE-001']
    plugin = [LoadedPlugin(get_plugin(), 'toffee-ut', 'test')]
    override = {'common.agent.backend.key_name': 'blank', 'common.agent.langfuse.enable': False, 'runtime_options.ut_review_cases': selector}
    for extra, msg in (({}, 'ut_authorize_fix'), ({'runtime_options.ut_authorize_fix': True}, '只有证实')):
        with pytest.raises(ValueError, match=msg):
            resolve_task_configuration(str(original), 'Block', plugins=plugin,
                                       applications=['toffee-ut:fix'], cfg_override={**override, **extra})
    assert not (original / '.ucagent/toffee-ut-reviews').exists()
    monkeypatch.setenv('HOME', str(original.parent / 'home'))
    agent = VerifyAgent(workspace=str(original), dut_name='Block', output='ut_project', plugins=plugin,
                        applications=['toffee-ut:review'], cfg_override=override, no_embed_tools=True)
    try:
        available = {tool.name for tool in agent.test_tools}
        assert {'ReviewUTCase', 'Check', 'Complete'} <= available
        assert not available & {'EditTextFile', 'RunToffee', 'BuildToffeeDUT', 'RunBashCommand', 'UTProject'}
        assert agent.cfg.get_value('tools.mcp_only') is True
        assert agent.stage_manager.get_current_stage().name == 'reproduce_cases'
        tool = agent.get_tool_by_name('ReviewUTCase')
        assert tool.invoke({'action': 'list'})['cases'][0]['availability'] == 'replayable'
        assert not tool.invoke({'action': 'prepare_fix', 'nodeid': FIRST})['ok']
        # Reader notes without their acceptance record must not look like a new replayable CASE.
        orphan = report.with_name('reproduce.md')
        orphan.write_text('Preserve this delivery')
        error = tool.invoke({'action': 'list'})
        assert not error['ok'] and 'reproduce.json' in error['error']
        assert 'ut_review_cases' in error['next_action'] and '重启' in error['next_action']
        with pytest.raises(ValueError, match=r'reproduce\.json.*ut_review_cases.*重启'):
            resolve_task_configuration(str(original), 'Block', plugins=plugin,
                                       applications=['toffee-ut:review'], cfg_override=override)
        assert orphan.read_text() == 'Preserve this delivery'
        orphan.unlink()
        report.write_text(report.read_text() + '\nA different maintained report.\n')
        error = tool.invoke({'action': 'list'})
        assert not error['ok'] and '文件缺失或被改动' in error['error']
        assert '新工作区' in error['next_action']
        passed, diagnostic = agent.stage_manager.get_current_stage().checker[0].do_check()
        assert not passed and diagnostic['next_action'] == error['next_action']
        agent.stage_manager.save_stage_info()
        assert ut_progress.read_bytes() == before
        assert list((original / '.ucagent').glob('toffee-ut-reproduce-*.json'))
    finally:
        agent._startup_cleanup.close()


def test_root_flat_project_can_run_and_replay_without_bootstrap_again(tmp_path, contract_writer):
    """The actual flat Toffee layout participates in the same exact-node history workflow."""
    from toffee_ut.workspace.project_setup import scaffold

    scaffold(tmp_path, 'Block', '.')
    (tmp_path / 'conftest.py').touch()
    case = 'tests/test_block.py'
    node = case + '::test_bad[r::1]'
    (tmp_path / case).write_text("import pytest\n@pytest.mark.parametrize('i', [1], ids=['r::1'])\n"
                                 "def test_bad(i):\n    assert i == 2, 'checked fixture witness'\n")
    (tmp_path / 'docs/spec/design/source.txt').write_text('Independent fixture expectation\n')
    contract_writer(tmp_path / 'docs/spec/design/Block.md', {
        'kind': 'design', 'dut': 'Block', 'requirements': [{'id': 'R1', 'statement': 'Fixture expectation',
        'precondition': 'One value', 'observation': 'Returned value', 'timing': 'On call',
         'source': 'docs/spec/design/source.txt', 'basis': 'confirmed'}]})
    record_source_documents(tmp_path, 'Block', '.', capture_source_documents(
        tmp_path, 'Block', '.', ['docs/spec/design/source.txt']))
    run = run_tests(tmp_path, 'Block', '.', seed=19, line_coverage_required=False)
    assert run['ok'] and run['tests'] == {'FAIL': 1}, run
    report_at(tmp_path, run['run'], node, project='.')
    cfg = Config({'runtime_options': {'ut_review_standalone': True, 'ut_case_followup': 'reproduce',
                                      'ut_review_cases': ['BUG-001-CASE-001']}})
    tool = ReviewUTCase(workspace=str(tmp_path), project='.', dut='Block', cfg=cfg)
    result = tool.invoke({'action': 'reproduce', 'nodeid': node})
    assert result['ok'] and result['seed'] == 19 and result['statuses'] == {node: 'FAIL'}, result


def test_super_delegates_followup_to_a_tool_enabled_sub(original, monkeypatch):
    """Drive the real Super/Sub dispatcher with a scripted Sub and a real pytest replay."""
    from ucagent import VerifyAgent
    from ucagent.core.plugins import LoadedPlugin
    from toffee_ut.plugin import get_plugin

    failing_reports(original)
    monkeypatch.setenv('HOME', str(original.parent / 'home'))
    agent = VerifyAgent(workspace=str(original), dut_name='Block', output='ut_project',
        plugins=[LoadedPlugin(get_plugin(), 'toffee-ut', 'test')], applications=['toffee-ut:ut'],
        cfg_override={'runtime_options.agent_mode': 'multi', 'agent_run.agent_role': 'super', 'multi.super.delegation.max_parallel_subs': 1, 'runtime_options.ut_case_followup': 'reproduce', 'runtime_options.ut_task': 'Reproduce the recorded CASE', 'runtime_options.ut_task_stages': ['follow_up_failed_cases'], 'common.agent.backend.key_name': 'blank', 'multi.sub.profiles.default.agent.backend.key_name': 'langchain', 'multi.sub.profiles.toffee_ut_runner.agent.backend.key_name': 'langchain', 'multi.sub.profiles.toffee_case_reviewer.agent.backend.key_name': 'langchain', 'skill.use_skill': False, 'common.agent.langfuse.enable': False, 'vmanager.llm_suggestion.check_fail_refinement.enable': False, 'vmanager.llm_suggestion.check_pass_refinement.enable': False}, no_embed_tools=True, no_history=True)
    service = agent.multi_agent

    def run(sub):
        """Use the same bound tools as the model, then submit the checked stage."""
        tools = {tool.name: tool for tool in sub.test_tools}
        assert {'ReviewUTCase', 'Check', 'SubmitTaskResult'} <= tools.keys()
        assert not {'RunToffee', 'RunBashCommand', 'EditTextFile'} & tools.keys()
        tools['ReadTextFile'].invoke({'path': 'guide_doc/ut_bug_review.md'})
        case_tool = tools['ReviewUTCase']
        listed, = case_tool.invoke({'action': 'list'})['cases']
        assert listed['nodeid'] == FIRST
        replay = case_tool.invoke({'action': 'reproduce', 'nodeid': FIRST})
        assert replay['statuses'] == {FIRST: 'FAIL'}, replay
        decision = {'kind': 'review_decision', 'replay_run': replay['run'], 'cases': {FIRST: {
            'verdict': 'verification', 'same_failure': True, 'first_mismatch': 'Same assertion',
            'stimulus': 'One test input', 'oracle': 'Fixture assertion', 'sampling': 'Call phase',
            'next_action': 'Inspect the assertion', 'refs': [f'baseline/ut_project/{TEST}']}}}
        assert case_tool.invoke({'action': 'record_reproduction', 'nodeid': FIRST, 'markdown':
            f'\n{listed["reproduce_title"]}\n\nObserved the original assertion.\n\n```yaml\n'
            + yaml.safe_dump(decision) + '```\n'})['ok']
        assert case_tool.invoke({'action': 'publish', 'nodeid': FIRST})['ok']
        assert tools['Check'].invoke({})['check_pass']
        tools['SetCurrentStageJournal'].invoke({'journal': 'Replayed and published the CASE'})
        tools['SubmitTaskResult'].invoke({'status': 'ready', 'summary': 'Replayed and published the CASE'})

    try:
        service.runner_factory = run
        service.submit({'plan_id': 'review', 'tasks': [{'task_ref': 'case', 'instruction': 'Use the case follow-up tool'}]})
        result = service.wait('review', 20)
        assert result['plans']['review']['state'] == 'completed', result
        assert list((original / 'ut_project/docs/bugs/open').rglob('reproduce.md'))
        assert not (original / 'ut_project/docs/case-packs').exists()
    finally:
        service.close(5)
        agent._startup_cleanup.close()


def test_rejects_mixed_runs_duplicate_pairs_or_nodes_and_pass(original):
    """Exact selected bindings cannot be elided, deduplicated, or inferred from another receipt."""
    first, second = failing_reports(original)
    output = original.parent / 'rejected'
    root = original / 'ut_project'
    run = json.loads((root / 'results/Block-runs.json').read_text())['full']['run']
    for node, slug, message in ((SECOND, 'BUG-001-CASE-001-conflict', '编号重复'),
                                (FIRST, 'BUG-001-CASE-003-duplicate', '本轮 CASE'),
                                (TEST + '::test_pass', 'BUG-001-CASE-005-pass', 'No recorded failure')):
        with pytest.raises(ValueError, match=message):
            report_at(original, run, node, slug)
        assert not (root / 'docs/bugs/open' / slug).exists()
    other_run = run_tests(original, 'Block', seed=43)['run']
    mixed = report_at(original, other_run, SECOND, 'BUG-001-CASE-004-other')
    for group, message in (([first, first], '重复选择'), ([first, mixed], '同一个原始 run')):
        with pytest.raises(ValueError, match=message):
            prepare_review(original, 'ut_project', 'Block', group, output)
        assert not output.exists()
    assert second.is_file()


def test_original_bundle_excludes_same_class_helper_waveforms(original):
    """The report must select the same DUT source as WaveInfo even when helpers share its class."""
    root = original / 'ut_project'
    run = run_tests(original, 'Block', seed=37, line_coverage_required=False)['run']
    checked = archived_run(original, 'ut_project', run)
    case = checked['cases']['cases'][FIRST]
    for instance, source in [('selected', root / 'dut/Block/__init__.py'), ('helper', root / 'conftest.py')]:
        identity = {'class': 'DUTBlock', 'source': str(source.resolve()), 'instance': instance}
        path = root / run / (instance + '.vcd')
        path.write_text(f'$comment {instance} $end\n')
        relative = path.relative_to(root).as_posix()
        checked['record']['waveforms'][relative] = list(file_revision(path))
        case['native_duts'].append(identity)
        case['waveforms'].append({'path': relative, 'native_dut': identity})
    issue = {'classification': 'verification', 'run': run, 'nodeids': [FIRST]}
    prose = (root / 'docs/bugs/issue_template.md').read_text().split('\n## 机器关联', 1)[0]
    folder = original / 'BUG-01-CASE-01-instance'
    files = write_original_files(original, 'ut_project', 'Block', folder / 'report.md', prose, issue, checked, folder)
    name = 'waveform-BUG-01-CASE-01-instance.vcd'
    assert set(files) == {'report.md', 'original.log', name, name + '.json'}
    view = json.loads((folder / (name + '.json')).read_text())
    assert view['signals'] == [] and not {'start', 'end', 'cursor'}.intersection(view)
    assert (folder / name).read_text() == '$comment selected $end\n'


def test_case_conflicts_and_receipts_fail_closed_without_rewriting(original, contract_writer):
    """Reject hand-authored, redirected and ambiguous CASEs even when their bytes look plausible."""
    first, second = failing_reports(original)
    root = original / 'ut_project'
    run = json.loads((root / 'results/Block-runs.json').read_text())['full']['run']
    relative = first.relative_to(root).as_posix()
    receipt = root / 'results/case-reviews' / first.parent.name / 'original.json'
    contents = receipt.read_bytes()
    receipt.unlink()
    with pytest.raises(ValueError, match='缺少原始 CASE 验收记录'):
        select_history(original, 'ut_project', 'Block', ['BUG-001-CASE-001'])
    receipt.write_bytes(contents)
    forged = json.loads(contents)
    forged['case_identity']['nodeid'] = SECOND
    write_json(receipt, forged)
    with pytest.raises(ValueError, match='运行或节点不匹配'):
        export_case(original, 'ut_project', 'Block', relative)
    receipt.write_bytes(contents)
    replay_receipt = receipt.with_name('reproduce.json')
    replay_receipt.symlink_to(receipt)
    with pytest.raises(ValueError, match='符号链接'):
        export_case(original, 'ut_project', 'Block', relative)
    replay_receipt.unlink()
    alias = first.parent.with_name('BUG-001-CASE-010-alias')
    alias.symlink_to(first.parent, target_is_directory=True)
    with pytest.raises(ValueError, match='符号链接'):
        export_case(original, 'ut_project', 'Block', (alias / 'report.md').relative_to(root).as_posix())
    alias.unlink()
    legacy = first.parent.with_suffix('.md')
    contract_writer(legacy, {'kind': 'issue', 'run': 'results/older', 'nodeids': [FIRST], 'classification': 'unconfirmed'})
    before = {p: p.read_bytes() for p in (first, second, legacy, receipt)}
    with pytest.raises(ValueError, match='唯一'):
        select_history(original, 'ut_project', 'Block', ['BUG-001-CASE-001'])
    with pytest.raises(ValueError, match='编号重复'):
        export_case(original, 'ut_project', 'Block', relative)
    assert {p: p.read_bytes() for p in before} == before
    closed = legacy.parent.with_name('closed')
    closed.mkdir(exist_ok=True)
    legacy.rename(closed / legacy.name)
    with pytest.raises(ValueError, match='冲突'):
        select_history(original, 'ut_project', 'Block', [first.parent.name])
    with pytest.raises(ValueError, match='编号重复'):
        report_at(original, run, FIRST, 'BUG-001-CASE-001-new-title')


def test_cli_publishes_and_rechecks_without_a_second_output_directory(original, capsys):
    """The direct CLI uses the same in-place contract as UTProject."""
    from toffee_ut.cli import main

    run = run_tests(original, 'Block', seed=37, line_coverage_required=False)['run']
    draft = original.parent / 'draft.md'
    root = original / 'ut_project'
    front = (root / 'docs/bugs/issue_template.md').read_text().split('```yaml\n', 1)[0]
    issue = {'kind': 'issue', 'run': run, 'nodeids': [FIRST], 'classification': 'verification',
             'evidence': 'Original assertion witness', 'next_action': 'Read the recorded checker output'}
    draft.write_text(front + '```yaml\n' + yaml.safe_dump(issue) + '```\n')
    report = 'docs/bugs/open/BUG-001-CASE-001-assertion/report.md'
    args = ['export-case', str(original), 'Block', '--report', report]
    assert main([*args, '--markdown-file', str(draft)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['run'] == run and result['nodeid'] == FIRST and result['report'] == report
    assert main(args) == 0 and json.loads(capsys.readouterr().out) == result
    with pytest.raises(SystemExit) as error:
        main([*args, '--output', str(original.parent / 'forbidden-copy')])
    assert error.value.code == 2 and not (original.parent / 'forbidden-copy').exists()
    closed = report.replace('/open/', '/closed/')
    (root / 'docs/bugs/closed').mkdir(exist_ok=True)
    (root / report).parent.rename((root / closed).parent)
    assert export_case(original, 'ut_project', 'Block', closed)['run'] == run
    with pytest.raises(ValueError, match='docs/bugs/open'):
        export_case(original, 'ut_project', 'Block', closed, draft.read_text())
    cfg = Config({'runtime_options': {'ut_review_standalone': True, 'ut_review_cases': ['BUG-001-CASE-001'],
                                      'ut_case_followup': 'reproduce'}})
    tool = ReviewUTCase(workspace=str(original), project='ut_project', dut='Block', cfg=cfg)
    case, = tool.invoke({'action': 'list'})['cases']
    assert case['report'] == closed and case['availability'] == 'historical_only'
    assert not tool.invoke({'action': 'reproduce', 'nodeid': FIRST})['ok']


def test_stale_source_hash_and_output_path_boundaries(original):
    """Intake rejects stale sources, redirected or overlapping roots, and weak fix provenance."""
    reports = failing_reports(original)
    output = original.parent / 'review'
    symlink = original.parent / 'out-alias'
    symlink.symlink_to(output)
    for path in (original, original.parent, original / 'within', symlink):
        with pytest.raises(ValueError):
            prepare_review(original, 'ut_project', 'Block', reports, path)
    for name in ('.', '../ut_project', '/ut_project', 'sub/ut_project'):
        with pytest.raises(ValueError, match='标识符'):
            prepare_review(original, name, 'Block', reports, output)
    with pytest.raises(ValueError, match='package-files'):
        prepare_review(original, 'ut_project', 'Block', reports, output, 'fix')
    prepare_review(original, 'ut_project', 'Block', reports, output)
    with pytest.raises(ValueError, match='尚不存在'):
        prepare_review(original, 'ut_project', 'Block', reports, output)
    (original / 'ut_project' / TEST).write_text('changed')
    with pytest.raises(ValueError, match='不适用于当前输入来源'):
        prepare_review(original, 'ut_project', 'Block', reports, original.parent / 'stale')
    plan_path = output / 'review-plan.json'
    plan = json.loads(plan_path.read_bytes())
    write_json(plan_path, {**plan, 'seed': False})
    with pytest.raises(ValueError, match='seed'):
        load_review(output)
    write_json(plan_path, plan)
    readme, *_ = plan['handoff_files']
    (output / readme).write_text('substitution')
    with pytest.raises(ValueError, match='阅读材料'):
        load_review(output)


def test_rejects_changed_run_record_and_redirected_review_input(original):
    """Changed case records and redirected candidate inputs cannot enter a review."""
    reports = failing_reports(original)
    output = original.parent / 'review'
    prepare_review(original, 'ut_project', 'Block', reports, output)
    path = output / 'candidate/inputs/Block.sv'
    path.unlink()
    path.symlink_to(original / 'inputs/Block.sv')
    with pytest.raises(ValueError, match='允许的工作区之外|符号链接'):
        load_review(output)
    path.unlink()
    os.link(original / 'inputs/Block.sv', path)
    with pytest.raises(ValueError, match='链接文件'):
        load_review(output)
    root = original / 'ut_project'
    data = json.loads((root / 'results/Block-runs.json').read_bytes())
    cases = root / data['full']['run'] / 'cases.json'
    cases.write_bytes(cases.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='已改动或缺失'):
        prepare_review(original, 'ut_project', 'Block', reports, original.parent / 'forged')


@pytest.mark.parametrize('private', ['.ucagent/private.key', 'ut_project/results/previous/stdout.log'])
def test_recorded_inventory_cannot_export_private_inputs_or_old_results(original, private):
    """An input inventory cannot export private files or old run logs."""
    root = original / 'ut_project'
    secret = original / private
    secret.parent.mkdir(exist_ok=True, parents=True)
    if not secret.exists():
        secret.write_bytes(b'test-only-private')
    inventory = root / 'results/input_inventory.json'
    data = json.loads(inventory.read_bytes())
    data['documents'][private] = digest(secret)
    write_json(inventory, data)
    reports = failing_reports(original)
    with pytest.raises(ValueError, match='私有输入|原始 results'):
        prepare_review(original, 'ut_project', 'Block', reports, original.parent / 'unsafe')


@pytest.mark.parametrize('recipe_source', ['inputs/Block.fir', './inputs//Block.fir'])
def test_gsim_fix_authorizes_only_recorded_fir_source(original, monkeypatch, recipe_source):
    """An inventoried sibling FIR file is not part of the authorized GSim recipe."""
    from toffee_ut.failure_review.replay_and_rebuild import _candidate

    root = original / 'ut_project'
    (root / 'dut/Block').unlink()
    source = 'inputs/Block.fir'
    (original / source).write_text('circuit Block :\n')
    (original / 'inputs/other.fir').write_text('circuit Other :\n')
    write_json(root / 'results/input_inventory.json', inspect_inputs(original, 'Block', rtl_dirs=['inputs']))
    monkeypatch.setattr('toffee_ut.simulation.dut_build.shutil.which', lambda name: '/controlled/picker')
    def compile_fixture(command, *args):
        """Emit only the GSim wrapper declaration for receipt validation."""
        dest = Path(command[command.index('--tdir') + 1])
        dest.mkdir()
        (dest / '__init__.py').write_text("class DUTBlock:\n    SIMULATOR = 'gsim'\n")
        return 0, ''
    monkeypatch.setattr('toffee_ut.simulation.dut_build.execute', compile_fixture)
    assert build_dut(original, 'Block', 'ut_project', recipe_source, simulator='gsim')['ok']
    output = original.parent / 'fix'
    prepare_review(original, 'ut_project', 'Block', failing_reports(original), output, 'fix', require_build=True)
    plan = load_review(output)
    assert plan['rtl_inputs'] == {source: digest(original / source)}
    (output / 'candidate' / source).write_text('circuit Block :\n  ; edited\n')
    assert _candidate(output, plan)[1].keys() == {source}
    (output / 'candidate/inputs/other.fir').write_text('edited')
    with pytest.raises(ValueError):
        _candidate(output, plan)


def test_fix_recipe_uses_only_recorded_build_rtl_closure(original, monkeypatch):
    """Use the actual receipt producer with an intercepted compiler; distinguish output vs source RTL."""
    root = original / 'ut_project'
    (root / 'dut/Block').unlink()
    (original / 'inputs/Block.sv').write_text('`include "defs.svh"\n')
    (original / 'inputs/other.v').write_text('// not a build input\n')
    inc = original / 'inputs/inc'
    inc.mkdir()
    (inc / 'defs.svh').write_text('// preprocessing fixture\n')
    (inc / 'empty').mkdir()
    write_json(root / 'results/input_inventory.json', inspect_inputs(original, 'Block', rtl_dirs=['inputs']))
    monkeypatch.setattr('toffee_ut.simulation.dut_build.shutil.which', lambda name: '/controlled/picker')

    def compile_fixture(command, cwd, *args):
        """Emit harmless identity assets only; no simulated hardware or build-pass claim."""
        dest = Path(command[command.index('--tdir') + 1])
        dest.mkdir()
        (dest / '__init__.py').write_text('class DUTBlock: pass\n')
        (dest / 'generated.sv').write_text('// native output\n')
        return 0, ''

    monkeypatch.setattr('toffee_ut.simulation.dut_build.execute', compile_fixture)
    result = build_dut(original, 'Block', 'ut_project', 'inputs/Block.sv', include_dirs=['inputs/inc'],
                       timing=True, rtl_defines=['MODE=1'])
    assert result['ok'], result
    reports = failing_reports(original)
    output = original.parent / 'fix'
    prepare_review(original, 'ut_project', 'Block', reports, output, 'fix')
    plan = load_review(output)
    assert plan['rtl_inputs'] == {p: digest(original / p) for p in ['inputs/Block.sv', 'inputs/inc/defs.svh']}
    assert plan['recipe'] == {k: v for k, v in result['options'].items() if k != 'export_name'}
    assert plan['expected_native']['package_files'] == result['package_files']
    assert (output / 'candidate/inputs/inc/empty').is_dir()
    assert not (output / 'candidate/ut_project/dut/Block').exists()
    receipt = root / result['logs'] / 'build.json'
    bad_receipt = json.loads(receipt.read_bytes())
    del bad_receipt['package_files']
    write_json(receipt, bad_receipt)
    with pytest.raises(ValueError, match='package-files'):
        prepare_review(original, 'ut_project', 'Block', reports, original.parent / 'weak', 'fix')


def test_review_launch_selection_requires_complete_plan_inputs(original):
    """Accept an untagged handoff and reject missing source files or mismatched launch options."""
    from toffee_ut.workflows.bug_review import validate_review_source

    report, _ = failing_reports(original)
    target = original.parent / "selected-review"
    assert prepare_review(original, "ut_project", "Block", [report], target)["ok"]
    categories = {p.relative_to(target).as_posix(): "misc" for p in target.rglob("*") if p.is_file()}
    args = dict(source=target, dut_name="Block", output="review", categories=categories)
    validate_review_source(**args)
    for change in ({"dut_name": "Other"}, {"output": "wrong"}):
        with pytest.raises(ValueError, match="output review"):
            validate_review_source(**{**args, **change})
    for name in ("review-plan.json", "baseline/inputs/Block.sv", next(iter(load_review(target)["handoff_files"]))):
        assert name in categories
        with pytest.raises(ValueError, match="prepare-review"):
            validate_review_source(**{**args, "categories": {k: v for k, v in categories.items() if k != name}})
