"""Test review routing and the boundary between an observed failure and a verified fix."""

from types import SimpleNamespace
from pathlib import Path
import pytest

from toffee_ut.checkers.rules.bug_review import review_fix, review_publish, review_reproduce
from toffee_ut.tools.review_case import ReviewCase
from toffee_ut.failure_review.report_documents import review_note_title
from toffee_ut.plugin import get_plugin
from toffee_ut.tools import create_tools
from toffee_ut.workflows.bug_review import prepare_context as prepare_bug_review
from ucagent import ProcessDispatcher
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin
from ucagent.util.file_policy import is_file_writeable


@pytest.mark.parametrize('mode', ['reproduce', 'fix'])
def test_review_routing_isolated_write_policy(tmp_path, monkeypatch, mode):
    """Only the selected fix copy can be edited; review cannot call ordinary UT build/run tools."""
    monkeypatch.setenv('HOME', str(tmp_path/'home'))
    plan = {
        'dut':'Queue', 'project':'ut_project', 'mode':mode, 'original_run':'results/run',
        'nodes':{'tests/a::test_b':{'case':'BUG-01-CASE-01-b'}},
        'rtl_inputs':{'inputs/rtl/queue.sv':'hash'}}
    monkeypatch.setattr('toffee_ut.workflows.bug_review.load_review', lambda _: plan)
    monkeypatch.setattr('toffee_ut.tools.review_case.load_review', lambda _: plan)
    loaded = LoadedPlugin(get_plugin(), 'toffee-ut', 'test')
    assert next(row for row in loaded.plugin.workflows if row.name == 'bug_review').template_context_factory is prepare_bug_review
    workflow = Path(__file__).resolve().parents[2] / 'src/toffee_ut/workflows/bug_review.yaml'
    config = resolve_task_configuration(str(tmp_path), 'Queue', plugins=[loaded], workflow_config_file=str(workflow))
    cfg = config.cfg
    stages = {s.name:s for s in cfg.stage}
    assert list(stages) == ['review_intake','reproduce_and_diagnose','rebuild_and_verify_fix','publish_review']
    assert stages['rebuild_and_verify_fix'].skip == (mode != 'fix')
    def writable(p):
        return is_file_writeable(p, cfg.un_write_dirs, cfg.write_dirs)[0]
    assert writable('candidate/inputs/rtl/queue.sv') == (mode == 'fix')
    folder = 'handoff/run/BUG-01-CASE-01-b/'
    assert writable(folder+'reproduce.md') and writable(folder+'fix.md') == (mode == 'fix')
    assert not any(writable(p) for p in (folder+'report.md',folder+'waveform-BUG-01-CASE-01-b.fst','handoff/run/other/fix.md','review-plan.json'))
    assert not writable('candidate/ut_project/testbenches/model.py') and not writable('baseline/inputs/rtl/queue.sv')
    tools = create_tools(SimpleNamespace(workspace=tmp_path, output_dir='review', dut_name='Queue', cfg=cfg))
    assert [tool.name for tool in tools] == ['ReviewCase'] and cfg.manager_tools == []
    if mode == 'reproduce':
        assert not tools[0]._run('fix')['ok']


def test_isolated_review_sub_can_run_only_review_actions(tmp_path, monkeypatch):
    """A delegated review can use its native case tool without the regular UT runner."""
    from ucagent.core.multi_agent.super_agent.contracts import SubProfile, profile_backend_config
    from ucagent.core.multi_agent.super_agent.sub import SubSession

    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr('toffee_ut.workflows.bug_review.load_review', lambda _: {
        'dut': 'Queue', 'project': 'ut_project', 'mode': 'reproduce', 'original_run': 'results/run',
        'nodes': {'tests/a::test_b': {'case': 'BUG-01-CASE-01-b'}}, 'rtl_inputs': {}})
    loaded = LoadedPlugin(get_plugin(), 'toffee-ut', 'test')
    workflow = Path(__file__).resolve().parents[2] / 'src/toffee_ut/workflows/bug_review.yaml'
    cfg = resolve_task_configuration(str(tmp_path), 'Queue', plugins=[loaded], applications=['toffee-ut:bug_review'],
                                     workflow_config_file=str(workflow),
                                     cfg_override=[{'agent_run.agent_role': 'super', 'runtime_options.agent_mode': 'multi', 'skill.enabled': False,
                                                    'runtime_options.ut_review_session': True}]).cfg
    profile = SubProfile.model_validate(cfg.get_value('multi.sub.profiles.toffee_bug_reviewer').as_dict())
    parent = SimpleNamespace(plugins=[loaded], processes=ProcessDispatcher({}), test_tools=create_tools(SimpleNamespace(
        workspace=tmp_path, output_dir='review', dut_name='Queue', cfg=cfg)), managed_artifacts={},
        output_dir=str(tmp_path / 'review'), dut_name='Queue', multi_agent_business_names={'ReviewCase', 'RunToffee', 'ReadTextFile', 'EditTextFile'})
    sub = SubSession.__new__(SubSession)
    sub.parent = parent
    sub.cfg = profile_backend_config(cfg, profile)
    sub.workspace = str(tmp_path)
    sub.record = SimpleNamespace(profile=profile, split=False, lease=SimpleNamespace(steps=[]))
    sub.isolated = False
    sub.stage_manager = SimpleNamespace(stages=[], new_tools=lambda: [])
    sub.file_access_policy = lambda: {'write_dirs': cfg.write_dirs, 'un_write_dirs': cfg.un_write_dirs}
    tools = {tool.name: tool for tool in SubSession.build_tools(sub)}
    assert isinstance(tools['ReviewCase'].delegate, ReviewCase)
    assert {'ReadTextFile', 'EditTextFile', 'Check'} <= tools.keys()
    assert not {'ReviewUTCase', 'RunToffee', 'RunBashCommand', 'BuildToffeeDUT'} & tools.keys()
    sub.record.split = True
    assert 'ReviewCase' not in {tool.name for tool in SubSession.build_tools(sub)}


def test_review_result_tracks_actual_rebuild_and_unchanged_node(tmp_path, monkeypatch, contract_writer):
    """A narrated success cannot hide a failed candidate or substitute a different execution."""
    node = 'testbenches/queue/tests/test_response.py::test_ready[short]'
    ref = 'baseline/ut_project/testbenches/queue/tests/test_response.py'
    (tmp_path/ref).parent.mkdir(parents=True); (tmp_path/ref).touch()
    case = 'BUG-001-CASE-001-ready'
    folder = tmp_path/'handoff/run'/case
    first = 'AssertionError: the second response repeated the first response'
    test = node.partition('::')[0]
    spec = 'inputs/fifo.md'
    (tmp_path / 'baseline/inputs').mkdir()
    (tmp_path / 'baseline' / spec).write_text('Responses follow request order.')
    plan = dict(mode='fix', dut='Queue', project='ut_project', original_run='results/run', seed=17,
                source_identity={test: 'fixture', 'workspace:' + spec: 'spec'},
                independent_sources={spec: 'spec'}, confirmed_requirements={'Q-ORDER': spec},
                nodes={node:{'case':case,'status':'FAIL','selftest':False,'phase':'call','native_bound':True,'failure':first,
                             'rtl_requirement': 'Q-ORDER',
                             'phases': {'call': {'outcome': 'failed', 'failure': first}}}})
    replay = dict(run='baseline/run', statuses={node:'FAIL'}, native_bound={node:True}, native_seeds={node:17}, failures={node:first},
                  phases={node:{'setup':'passed','call':'failed','teardown':'passed'}})
    candidate = dict(run='candidate/run', statuses={node:'FAIL'}, targeted_pass=False)
    monkeypatch.setattr('toffee_ut.checkers.rules.bug_review.load_review', lambda _:plan)
    monkeypatch.setattr('toffee_ut.checkers.rules.bug_review.verify_execution', lambda _, action:replay if action=='reproduce' else candidate)
    monkeypatch.setattr('toffee_ut.tools.review_case.load_review', lambda _:plan)
    monkeypatch.setattr('toffee_ut.tools.review_case.verify_execution', lambda _, action:replay if action=='reproduce' else candidate)
    row = dict(verdict='rtl', same_failure=True, first_mismatch='Second response repeated', stimulus='Two valid requests',
               oracle='FIFO ordered', sampling='Second rising handshake', next_action='Repair pointer',
               requirement='Q-ORDER', refs=[ref, 'baseline/' + spec])
    decision = dict(kind='review_decision', replay_run='baseline/run', cases={node:row})

    def write_note(directory, document, data):
        """Write the canonical heading and a short reader-facing note with the typed record."""
        path = directory / (document + '.md')
        contract_writer(path, data)
        title = review_note_title(directory / 'report.md', plan['dut'], document)
        text = path.read_text().replace('# Contract', title, 1)
        path.write_text(text.replace('```yaml', 'Compared the original and replay logs.\n\n```yaml', 1))

    for change in ({'refs': [ref]}, {'requirement': 'not-confirmed'}):
        write_note(folder, 'reproduce', {**decision, 'cases': {node: {**row, **change}}})
        assert 'requirement' in review_reproduce(tmp_path)['error']
    write_note(folder, 'reproduce', decision)
    plan['nodes'][node]['rtl_requirement'] = 'Q-OTHER'
    assert 'waveform_evidence' in review_reproduce(tmp_path)['error']
    plan['nodes'][node]['rtl_requirement'] = 'Q-ORDER'
    plan['mode'] = 'reproduce'
    assert review_publish(tmp_path)['outcome'] == 'reproduction_only'
    plan['mode'] = 'fix'
    result = dict(kind='review_result', nodeid=node, outcome='targeted_pass', replay_run='baseline/run', fix_run='candidate/run',
                  expected='One response per request', scope='original one case')
    write_note(folder, 'fix', result)
    preflight = ReviewCase(workspace=str(tmp_path), cfg=None)
    assert preflight.invoke({'action': 'check_format', 'nodeid': node, 'document': 'fix'})['ok']
    rejected = review_publish(tmp_path)
    assert not rejected['ok'] and 'still_failing' in rejected['error']
    candidate['statuses'][node]='PASS'
    candidate['targeted_pass'] = True
    assert review_publish(tmp_path)['outcome'] == 'targeted_pass'
    # Same BUG and build, opposite results: verify each report against its own node.
    other = node.replace('[short]', '[long]')
    second = 'BUG-001-CASE-002-long'
    plan['nodes'][other] = {**plan['nodes'][node], 'case':second}
    for key in ('statuses','native_bound','native_seeds','phases','failures'):
        replay[key][other] = replay[key][node]
    candidate['statuses'][other]='FAIL'
    candidate['targeted_pass'] = False
    folder2 = folder.parent/second
    write_note(folder2, 'reproduce', {**decision, 'cases':{other:row}})
    write_note(folder2, 'fix', {**result, 'nodeid':other, 'outcome':'still_failing'})
    assert review_publish(tmp_path)['outcome'] == 'still_failing'
    second_note = folder2 / 'fix.md'
    correct = second_note.read_text()
    second_note.write_text(correct.replace('CASE-002', 'CASE-001', 1))
    rejected = preflight.invoke({'action': 'check_format', 'nodeid': other, 'document': 'fix'})
    assert rejected['error_code'] == 'UT_REVIEW_FORMAT' and 'BUG-001-CASE-002 Queue' in rejected['error']
    rejected = review_publish(tmp_path)
    assert not rejected['ok'] and 'BUG-001-CASE-002 Queue' in rejected['error']
    write_note(folder2, 'fix', result)
    rejected = review_publish(tmp_path)
    assert not rejected['ok'] and 'nodeid 必须为' in rejected['error']
    for field, invalid in [('native_bound', False), ('native_seeds', 7),
                           ('phases', {'setup':'failed','teardown':'passed'})]:
        valid = replay[field][node]
        replay[field][node] = invalid
        rejected = review_reproduce(tmp_path)
        assert not rejected['ok'] and any(text in rejected['error'] for text in ('归因为 RTL', '首个诊断'))
        replay[field][node] = valid
    row['same_failure']=False
    write_note(folder, 'reproduce', decision)
    rejected = review_fix(tmp_path)
    assert not rejected['ok'] and '归因为 RTL' in rejected['error']

    # A matching assertion alone cannot explain a different cleanup error.
    row.update(verdict='verification', same_failure=True)
    write_note(folder, 'reproduce', decision)
    plan['nodes'][node] = {**plan['nodes'][node], 'status': 'ERROR', 'phases': {
        'call': {'outcome': 'failed', 'failure': first},
        'teardown': {'outcome': 'failed', 'failure': 'RuntimeError: cleanup'}}}
    replay['statuses'][node] = 'ERROR'
    replay['phases'][node] = {'setup': 'passed', 'call': 'failed', 'teardown': 'failed'}
    replay['secondary_failures'] = {node: {'teardown': 'RuntimeError: other'}}
    assert not review_reproduce(tmp_path)['ok']
    replay['secondary_failures'][node]['teardown'] = 'RuntimeError: cleanup'
    assert review_reproduce(tmp_path)['ok']


def test_review_gate_reports_chinese_reason_and_location(tmp_path, monkeypatch):
    """A failed isolated-review gate must name the node, seed and read-only scope in Chinese."""
    import re

    node = 'testbenches/queue/tests/test_response.py::test_ready[short]'
    case = 'BUG-01-CASE-01-ready'
    plan = {'mode': 'reproduce', 'dut': 'Queue', 'project': 'ut_project', 'original_run': 'results/run', 'seed': 17,
            'source_identity': {},
            'nodes': {node: {'case': case, 'status': 'FAIL', 'selftest': False, 'phase': 'call',
                             'phases': {'call': {'outcome': 'failed', 'failure': 'AssertionError: original witness'}},
                             'native_bound': True, 'failure': 'AssertionError: original witness'}}}
    replay = {'run': 'baseline/results/run', 'statuses': {node: 'FAIL'}, 'native_bound': {node: False},
              'native_seeds': {node: 17}, 'failures': {node: 'AssertionError: original witness'},
              'phases': {node: {'setup': 'passed', 'call': 'failed', 'teardown': 'passed'}}}
    folder = tmp_path / 'handoff' / 'run' / case
    folder.mkdir(parents=True)
    (folder / 'reproduce.md').write_text('Observed the original failure.\n', encoding='utf-8')
    row = {'verdict': 'rtl', 'same_failure': True, 'first_mismatch': 'witness', 'stimulus': 'one request',
           'oracle': 'FIFO order', 'sampling': 'rising edge', 'next_action': 'repair pointer'}
    monkeypatch.setattr('toffee_ut.checkers.rules.bug_review.load_review', lambda _: plan)
    monkeypatch.setattr('toffee_ut.checkers.rules.bug_review.verify_execution', lambda *_: replay)
    monkeypatch.setattr('toffee_ut.failure_review.diagnosis.parse_review_note',
                        lambda *_: ('', {'replay_run': replay['run'], 'cases': {node: row}}))
    result = review_reproduce(tmp_path)
    assert result['error_code'] == 'UT_REVIEW_REPRODUCTION_INVALID' and result['phase'] == 'reproduce'
    assert node in result['error'] and 'seed' in result['error'] and '17' in result['error']
    assert 'native_bound=False' in result['error'] and 'call' in result['error']
    for field in ('error', 'impact', 'next_action'):
        assert re.search(r'[\u4e00-\u9fff]', result[field]), (field, result)
    assert '只修改' in result['next_action'] and '不得改动' in result['next_action']
