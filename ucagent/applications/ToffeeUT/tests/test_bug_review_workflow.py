"""Test review routing and the boundary between an observed failure and a verified fix."""

from types import SimpleNamespace
import pytest

from toffee_ut.bug_review import ReviewCase, review_gate
from toffee_ut.case_pack import review_note_title
from toffee_ut.plugin import get_plugin
from toffee_ut.tools import create_tools
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin
from ucagent.util.file_policy import is_file_writeable


@pytest.mark.parametrize('mode', ['reproduce', 'fix'])
def test_review_routing_isolated_write_policy(tmp_path, monkeypatch, mode):
    """Only the selected fix copy can be edited; review cannot call ordinary UT build/run tools."""
    monkeypatch.setenv('HOME', str(tmp_path/'home'))
    monkeypatch.setattr('toffee_ut.bug_review.load_review', lambda _: {
        'dut':'Queue', 'project':'ut_project', 'mode':mode, 'original_run':'results/run',
        'nodes':{'tests/a::test_b':{'case':'BUG-01-CASE-01-b'}},
        'rtl_inputs':{'inputs/rtl/queue.sv':'hash'}})
    loaded = LoadedPlugin(get_plugin(), 'toffee-ut', 'test')
    config = resolve_task_configuration(str(tmp_path), 'Queue', plugins=[loaded], plugin_workflow='toffee-ut:bug_review')
    cfg = config.cfg
    stages = {s.name:s for s in cfg.stage}
    assert list(stages) == ['review_intake','reproduce_and_diagnose','rebuild_and_verify_fix','publish_review']
    assert stages['rebuild_and_verify_fix'].skip == (mode != 'fix')
    def writable(p):
        return is_file_writeable(p, cfg.un_write_dirs, cfg.write_dirs)[0]
    assert writable('candidate/inputs/rtl/queue.sv') == (mode == 'fix')
    folder = 'handoff/run/BUG-01-CASE-01-b/'
    assert writable(folder+'reproduce.md') and writable(folder+'fix.md') == (mode == 'fix')
    assert not any(writable(p) for p in (folder+'report.md',folder+'waveform.fst','handoff/run/other/fix.md','review-plan.json'))
    assert not writable('candidate/ut_project/testbenches/model.py') and not writable('baseline/inputs/rtl/queue.sv')
    tools = create_tools(SimpleNamespace(workspace=tmp_path, output_dir='review', dut_name='Queue', cfg=cfg))
    assert [tool.name for tool in tools] == ['ReviewCase'] and cfg.manager_tools == []
    if mode == 'reproduce':
        assert not tools[0]._run('fix')['ok']


def test_review_result_tracks_actual_rebuild_and_unchanged_node(tmp_path, monkeypatch, contract_writer):
    """A narrated success cannot hide a failed candidate or substitute a different execution."""
    node = 'testbenches/queue/tests/test_response.py::test_ready[short]'
    ref = 'baseline/ut_project/testbenches/queue/tests/test_response.py'
    (tmp_path/ref).parent.mkdir(parents=True); (tmp_path/ref).touch()
    case = 'BUG-001-CASE-001-ready'
    folder = tmp_path/'handoff/run'/case
    first = 'AssertionError: the second response repeated the first response'
    test = node.partition('::')[0]
    plan = dict(mode='fix', dut='Queue', project='ut_project', source_identity={test: 'fixture'}, original_run='results/run', seed=17,
                nodes={node:{'case':case,'status':'FAIL','selftest':False,'phase':'call','native_bound':True,'failure':first}})
    replay = dict(run='baseline/run', statuses={node:'FAIL'}, native_bound={node:True}, native_seeds={node:17}, failures={node:first},
                  phases={node:{'setup':'passed','call':'failed','teardown':'passed'}})
    candidate = dict(run='candidate/run', statuses={node:'FAIL'})
    monkeypatch.setattr('toffee_ut.bug_review.load_review', lambda _:plan)
    monkeypatch.setattr('toffee_ut.bug_review.verify_execution', lambda _, action:replay if action=='reproduce' else candidate)
    row = dict(verdict='rtl', same_failure=True, first_mismatch='Second response repeated', stimulus='Two valid requests',
               oracle='FIFO ordered', sampling='Second rising handshake', next_action='Repair pointer', refs=[ref])
    decision = dict(kind='review_decision', replay_run='baseline/run', cases={node:row})

    def write_note(directory, document, data):
        """Write the canonical heading and a short reader-facing note with the typed record."""
        path = directory / (document + '.md')
        contract_writer(path, data)
        title = review_note_title(directory / 'report.md', plan['dut'], document)
        text = path.read_text().replace('# Contract', title, 1)
        path.write_text(text.replace('```yaml', 'Compared the original and replay logs.\n\n```yaml', 1))

    write_note(folder, 'reproduce', decision)
    plan['mode'] = 'reproduce'
    assert review_gate(tmp_path,'publish')['outcome'] == 'reproduction_only'
    plan['mode'] = 'fix'
    result = dict(kind='review_result', nodeid=node, outcome='targeted_pass', replay_run='baseline/run', fix_run='candidate/run',
                  expected='One response per request', scope='original one case')
    write_note(folder, 'fix', result)
    preflight = ReviewCase(workspace=str(tmp_path), cfg=None)
    assert preflight.invoke({'action': 'check_format', 'nodeid': node, 'document': 'fix'})['ok']
    with pytest.raises(ValueError, match='still_failing'):
        review_gate(tmp_path,'publish')
    candidate['statuses'][node]='PASS'
    assert review_gate(tmp_path,'publish')['outcome']=='targeted_pass'
    # Same BUG and build, opposite results: verify each report against its own node.
    other = node.replace('[short]', '[long]')
    second = 'BUG-001-CASE-002-long'
    plan['nodes'][other] = {**plan['nodes'][node], 'case':second}
    for key in ('statuses','native_bound','native_seeds','phases','failures'):
        replay[key][other] = replay[key][node]
    candidate['statuses'][other]='FAIL'
    folder2 = folder.parent/second
    write_note(folder2, 'reproduce', {**decision, 'cases':{other:row}})
    write_note(folder2, 'fix', {**result, 'nodeid':other, 'outcome':'still_failing'})
    assert review_gate(tmp_path,'publish')['outcome']=='still_failing'
    second_note = folder2 / 'fix.md'
    correct = second_note.read_text()
    second_note.write_text(correct.replace('CASE-002', 'CASE-001', 1))
    rejected = preflight.invoke({'action': 'check_format', 'nodeid': other, 'document': 'fix'})
    assert rejected['error_code'] == 'UT_REVIEW_FORMAT' and 'BUG-001-CASE-002 Queue' in rejected['error']
    with pytest.raises(ValueError, match='BUG-001-CASE-002 Queue'):
        review_gate(tmp_path,'publish')
    write_note(folder2, 'fix', result)
    with pytest.raises(ValueError, match='nodeid must be'):
        review_gate(tmp_path,'publish')
    for field, invalid in [('native_bound', False), ('native_seeds', 7),
                           ('phases', {'setup':'failed','teardown':'passed'})]:
        valid = replay[field][node]
        replay[field][node] = invalid
        with pytest.raises(ValueError, match='reproduced DUT failure|首个诊断'):
            review_gate(tmp_path,'reproduce')
        replay[field][node] = valid
    row['same_failure']=False
    write_note(folder, 'reproduce', decision)
    with pytest.raises(ValueError, match='reproduced DUT failure'):
        review_gate(tmp_path,'fix')
