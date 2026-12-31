"""Replay physical synthetic traces through WaveInfo and evidence gates; no DUT is built."""

import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import quote

import pytest
import yaml

from toffee_ut.workspace.specifications import read_spec
from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.verification_report.summary import summarize
from toffee_ut.failure_review.report_documents import export_case
from toffee_ut.workspace.paths import digest, file_revision, source_identity, write_json
from toffee_ut.simulation.pytest_runner import current_run, run_tests
from toffee_ut.simulation.waveform import (
    WaveArgs,
    inspect_waveform,
    validate_waveform_evidence,
    waveform_revision,
)
from toffee_ut.tools.wave_info import WaveInfo
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import Config
from ucagent.util.waveform_viewer import load_waveform_metadata


@pytest.mark.parametrize('suffix', ['usdb', 'fsdb'])
def test_unavailable_reader_does_not_blame_capture(tmp_path, suffix, monkeypatch):
    """Reader startup failures require operator help rather than a new waveform."""
    from toffee_ut.waveforms.query import WaveQuery, read_waveform_capture
    from toffee_ut.waveforms.readers import WaveformUnavailable

    path = tmp_path / f'fixture.{suffix}'
    path.write_bytes(b'fixture only')
    monkeypatch.delenv('UVD_HOME', raising=False)
    monkeypatch.delenv('UVS_HOME', raising=False)
    if suffix == 'fsdb':
        import wavekit
        def unavailable(*args):
            """Emulate an unavailable native reader installation."""
            raise RuntimeError('Failed to initialize FSDB runtime.')
        monkeypatch.setattr(wavekit, 'FsdbReader', unavailable)
    with pytest.raises(WaveformUnavailable, match='operator'):
        read_waveform_capture(path, WaveQuery())


@pytest.mark.parametrize("waveform_input", ["vcd", "fst"], indirect=True)
def test_verified_observation_requires_original_wave_at_every_gate(project, waveform_input, contract_writer, reader_report):
    """Static review, triage and final delivery rely on actual samples, including after an earlier success."""
    data, reference = waveform_input
    node = reference["nodeid"]
    path = project / "ut_project" / reference["waveform"]
    issue = 'docs/bugs/open/BUG-001-CASE-001-mismatch/report.md'
    result = export_case(project, 'ut_project', 'Block', issue, case_markdown(reader_report, {
        "kind": "issue", "run": data["record"]["run"], "nodeids": [node],
        "classification": "rtl", "requirement": "R1", "evidence": "Controlled audit FAIL", "next_action": "Inspect actual DUT separately",
        "waveform_evidence": [reference]}))
    assert result['ok']
    static = project / "ut_project/docs/reviews/Block-static-review.md"
    review = read_spec(static, "static_review", "Block")
    review["candidates"] = [{"id": "candidate", "source": "inputs/Block.sv", "line": 1,
        "hypothesis": "Controlled audit candidate", "status": "rtl", "evidence": "Controlled audit FAIL",
        "requirement": "R1", "run": data["record"]["run"], "nodeids": [node],
        "waveform_evidence": [reference]}]
    contract_writer(static, review)
    assert audit_project(project, "Block", phase="static_validation")["ok"]
    assert audit_project(project, "Block", phase="triage")["ok"]
    report = summarize(project, "Block", "ut_project")
    assert report['status'] == 'FAIL' and not report['rca'] and not report['rca_warnings']
    assert report['progress']['percent'] == 100 and report['progress']['cell_results'] == {'FAIL': 1}
    assert report['checkpoints']['C1']['cases'] == ['BUG-001-CASE-001']
    assert report['checkpoints']['C1']['status'] == 'FAIL'
    table = (project / 'ut_project/docs/Report.md').read_text().split('<details>', 1)[0]
    assert '1 / 1 | FAIL |' in table and '[BUG-001-CASE-001](bugs/open/' in table
    assert audit_project(project, "Block", phase="final")["ok"]
    path.unlink()
    for phase in ("triage", "static_validation", "final"):
        result = audit_project(project, "Block", phase=phase)
        assert not result["ok"], (phase, result)


@pytest.mark.parametrize("change", [{"begin_time": None}, {"end_time": 22}, {"end_time": 4},
                                   {"test_case_name": "unknown"}, {"waveform": "../outside.vcd"},
                                   {"signal_groups": {"inputs": ["TOP.missing"], "outputs": ["TOP.response"]}}])
def test_wrong_context_cannot_produce_observations(project, waveform_input, change):
    """Unknown signals or nodes and unsupported windows fail without inventing observations."""
    _, sample = waveform_input
    args = {"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"], "begin_time": 4, "end_time": 16}
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    assert not tool._run(**{**args, **change})["ok"]


@pytest.mark.parametrize("at,request_bit,response", [(0, "0", "0000"), (9, "1", "10xz"), (20, "1", "0011")])
def test_exact_samples_at_first_held_and_last_time(project, waveform_input, at, request_bit, response):
    """A sample includes held values, the exact binary width, and both endpoint timestamps."""
    checked, sample = waveform_input
    groups = {"inputs": ["TOP.request"], "outputs": ["TOP.response"]}
    values = {"TOP.request": request_bit, "TOP.response": response}
    args = WaveArgs(test_case_name=sample["nodeid"], signal_groups=groups, begin_time=at, end_time=at + 1)
    assert inspect_waveform(project, "ut_project", "Block", args)["timeline"] == [{"time": at, "values": values}]
    validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]],
                               [{**sample, "signal_groups": groups, "at_time": at, "values": values}])


@pytest.fixture
def reader_report():
    """Use the documented complete reader example when exercising synthetic export bindings."""
    guide = Path(__file__).parents[2] / 'src/toffee_ut/guide_doc/ut_results.md'
    return guide.read_text().split('````markdown\n', 1)[1].split('## 机器关联', 1)[0]


def case_markdown(prose, issue):
    """Build the public tool's complete proposal, without creating a maintained draft file."""
    return prose.rstrip() + '\n\n## 机器关联\n\n```yaml\n' + yaml.safe_dump(issue, sort_keys=False) + '```\n'


@pytest.mark.parametrize('waveform_input', ['fst', 'vcd'], indirect=True)
def test_task_observation_replays_across_readers(project, waveform_input, reader_report, monkeypatch):
    """Task-local references expand to verified full entries; neither a changed value nor an expired id works."""
    from toffee_ut.tools.selection import create_tools

    checked, sample = waveform_input
    cfg = Config({'runtime_options': {}, 'write_dirs': ['ut_project']})
    context = SimpleNamespace(workspace=project, dut_name='Block', output_dir='ut_project', cfg=cfg)
    tools = {tool.name: tool for tool in create_tools(context)}
    other = {tool.name: tool for tool in create_tools(context)}
    wave, publish = tools['WaveInfo'], tools['UTProject']
    query = {'test_case_name': sample['nodeid'], 'signal_groups': sample['signal_groups'],
             'begin_time': 4, 'end_time': 16, 'at_time': 9}
    assert not wave.invoke({**query, 'at_time': 16})['ok']
    assert not wave.invoke({**query, 'events': [{'event': 'change', 'signal': 'TOP.clk'}]})['ok']
    observation = wave.invoke(query)
    assert observation['ok'] and observation['at_time'] == 9
    observation['timeline'][1]['values']['TOP.response'] = '0000'
    ref = {'observation_id': observation['observation_id'], 'analysis': sample['analysis']}
    issue = {'kind': 'issue', 'classification': 'rtl', 'run': checked['record']['run'], 'nodeids': [sample['nodeid']],
             'requirement': 'R1', 'evidence': 'Observed unknown output', 'next_action': 'Check the reset contract',
             'waveform_evidence': [ref]}
    report = 'docs/bugs/open/BUG-001-CASE-001-reference/report.md'
    args = {'action': 'export_case', 'report': report, 'markdown': case_markdown(reader_report, issue)}
    assert not other['UTProject'].invoke(args)['ok']
    invalid = dict(issue, waveform_evidence=[dict(ref, values={'TOP.response': '0000'})])
    assert not publish.invoke({**args, 'markdown': case_markdown(reader_report, invalid)})['ok']
    wrong = dict(issue, nodeids=[sample['nodeid'] + '[other]'])
    assert 'observation_id' in publish.invoke({**args, 'markdown': case_markdown(reader_report, wrong)})['error']
    assert not (project / 'ut_project' / report).exists()
    monkeypatch.setitem(sys.modules, 'pywellen', None)
    result = publish.invoke(args)
    assert result['ok'], result
    receipt = project / 'ut_project/results/case-reviews/BUG-001-CASE-001-reference/original.json'
    recorded, = json.loads(receipt.read_text())['issue']['waveform_evidence']
    assert recorded == {**sample, 'at_time': 9, 'begin_time': 4, 'end_time': 16,
                        'signal_groups': {**sample['signal_groups'], 'internal': []}}
    name, = result['waveforms']
    assert name == 'waveform-BUG-001-CASE-001-reference' + Path(sample['waveform']).suffix
    meta = (Path(result['directory']) / (name + '.json')).relative_to(project).as_posix()
    _, payload = load_waveform_metadata(project, meta)
    assert payload['test_case'] == sample['nodeid'] and payload['signals'] == list(sample['values'])
    assert (payload['start'], payload['end'], payload['cursor']) == ('4', '15', '9')
    assert not (project / 'ut_project' / (sample['waveform'] + '.json')).exists()
    assert other['UTProject'].invoke({'action': 'export_case', 'report': report})['ok']
    assert publish.invoke({'action': 'audit', 'phase': 'triage'})['ok']
    pinned = Config({'runtime_options': {'ut_waveform_readers': {Path(sample['waveform']).suffix[1:]: ['pywellen']}},
                     'write_dirs': []})
    context.cfg = pinned
    audit = next(tool for tool in create_tools(context) if tool.name == 'UTProject')
    assert not audit.invoke({'action': 'audit', 'phase': 'triage'})['ok']
    assert publish.invoke({'action': 'audit', 'phase': 'triage'})['ok']


def test_viewer_requires_explicit_writable_current_observation(project, waveform_input, monkeypatch):
    """Viewer publication respects write policy, original identity, and existing settings."""
    from toffee_ut.tools import UTProject

    monkeypatch.setenv('HOME', str(project.parent / 'home'))
    _, sample = waveform_input
    common = dict(workspace=str(project), dut='Block', project='ut_project')
    wave = WaveInfo(**common, cfg=Config({'write_dirs': []}))
    result = wave.invoke({'test_case_name': sample['nodeid'], 'signal_groups': sample['signal_groups'],
                          'begin_time': 4, 'end_time': 16, 'at_time': 5})
    relative = 'ut_project/' + sample['waveform'] + '.json'
    meta = project / relative
    args = {'action': 'focus_wave', 'observation_id': result['observation_id']}
    denied = UTProject(**common, observations=wave.observations, cfg=Config({'write_dirs': ['ut_project/docs']}))
    assert not denied.invoke(args)['ok'] and not meta.exists()
    project_tool = UTProject(**common, observations=wave.observations, cfg=Config({'write_dirs': ['ut_project']}))
    response = project_tool.invoke(args)
    assert response['ok'] and response['url'].endswith(relative), response
    _, payload = load_waveform_metadata(project, relative)
    assert payload['signals'] == list(sample['values'])
    assert (payload['start'], payload['end'], payload['cursor']) == ('4', '15', '5')
    original = meta.read_bytes()
    assert not project_tool.invoke(args)['ok'] and meta.read_bytes() == original
    meta.unlink()
    (project / 'ut_project' / sample['waveform']).write_text('changed')
    assert not project_tool.invoke(args)['ok'] and not meta.exists()


def test_export_design_case_verifies_original_and_preserves_existing_pack(project, waveform_input, reader_report):
    """The maintained report and trace stand alone, without another reader copy."""
    from toffee_ut.tools import UTProject
    checked, sample = waveform_input
    root = project / 'ut_project'
    relative = 'docs/bugs/open/BUG-001-CASE-001-mismatch/report.md'
    report = root / relative
    name = 'waveform-BUG-001-CASE-001-mismatch.vcd'
    issue = dict(kind='issue', run=checked['record']['run'], nodeids=[sample['nodeid']],
                 classification='rtl', requirement='R1', waveform_evidence=[sample],
                 evidence='Mismatch during request', next_action='Check the output')
    markdown = case_markdown(reader_report + 'First mismatch on request. `docs/spec/design/Block.md`。', issue)
    wave = root / sample['waveform']
    kwargs = dict(workspace=str(project), dut='Block', project='ut_project')
    args = dict(action='export_case', report=relative, markdown=markdown)
    for protected in ('ut_project/docs/bugs/open', 'ut_project/results/case-reviews',
                      f'ut_project/docs/bugs/open/*/{name}.json',
                      'ut_project/docs/bugs/open/*/original.log'):
        denied = UTProject(**kwargs, cfg=Config({'runtime_options': {}, 'write_dirs': ['ut_project'],
                                               'un_write_dirs': [protected]}))
        assert not denied.invoke(args)['ok'] and not report.parent.exists()
        assert not (root / 'results/case-reviews').exists()
    tool = UTProject(**kwargs, cfg=Config({'runtime_options': {},
                                         'write_dirs':['ut_project/docs/bugs/open', 'ut_project/results/case-reviews']}))
    for link in ('../other/original.log', f'%2e%2e/{name}', 'unshipped.log',
                 f'/wave/?meta=another/{name}.json', f'/wave/?meta=ut_project/{Path(relative).parent}/{name}.json'):
        bad = {**args, 'markdown': case_markdown(reader_report + f'\n\n[无关材料]({link})', issue)}
        result = tool.invoke(bad)
        assert not result['ok'] and 'not in this CASE' in result['error']
        assert not report.parent.exists()
    result = tool.invoke(args)
    assert result['ok'], result
    dest = Path(result['directory'])
    assert dest == report.parent and result['report'] == relative
    assert {p.name for p in dest.iterdir()} == {'report.md', name, name + '.json', 'original.log'}
    assert result['waveforms'] == [name]
    assert (dest / name).read_bytes() == wave.read_bytes()
    text = (dest/'report.md').read_text()
    url, = result['viewer_urls']
    assert f'[打开波形并定位]({url})' in text and '时间戳 **5**' in text and sample['nodeid'] in text
    assert 'TOP.clk, TOP.request, TOP.response' in text
    assert f'[波形原文件]({name})' in text
    meta = dest / (name + '.json')
    original = meta.read_bytes()
    assert json.loads(original)['cursor'] == '5'
    meta.write_bytes(original + b' ')
    assert not tool.invoke(args)['ok']
    meta.write_bytes(original)
    assert 'First mismatch' in text and '```yaml' not in text and '## 机器关联' not in text
    assert 'spec/design/Block.md' in text
    assert tool.invoke(args) == result and tool.invoke(dict(action='export_case', report=relative)) == result
    receipt = root / 'results/case-reviews' / dest.name / 'original.json'
    assert receipt.is_file()
    assert not tool.invoke({**args, 'markdown': markdown + '\nEdited'})['ok'] and report.read_text() == text
    (dest / 'fix.md').write_text('Unaccepted claim')
    assert not tool.invoke(args)['ok']
    (dest / 'fix.md').unlink()
    (dest/'report.md').write_text('Reviewer notes')
    assert not tool.invoke(args)['ok'] and (dest/'report.md').read_text() == 'Reviewer notes'
    report.write_text(text)
    wave.unlink()
    assert tool.invoke(dict(action='export_case', report=relative)) == result


def test_web_open_preserves_case_and_focus(project, waveform_input, reader_report):
    """The browser and the report open one signed view; neither creates unaccepted CASE files."""
    from fastapi.testclient import TestClient
    from ucagent.interfaces.server.api_cmd import ControlApiServer
    from ucagent.runtime.control.controller import Controller

    checked, sample = waveform_input
    report = 'docs/bugs/open/BUG-01-CASE-02-窗口[1](#2)/report.md'
    issue = dict(kind='issue', run=checked['record']['run'], nodeids=[sample['nodeid']], classification='rtl',
                 requirement='R1', waveform_evidence=[dict(sample, begin_time=0, end_time=21)],
                 evidence='Mismatch at t=5', next_action='Review the reset')
    result = export_case(project, 'ut_project', 'Block', report, case_markdown(reader_report, issue))
    folder = Path(result['directory'])
    wave = 'waveform-BUG-01-CASE-02-窗口[1](#2).vcd'
    assert result['waveforms'] == [wave]
    assert f']({quote(wave)})' in (folder / 'report.md').read_text()
    before = {p.name: digest(p) for p in folder.iterdir()}
    cfg = Config({'write_dirs': ['ut_project'], 'services': {'cmd': {'xpra': {}, 'waveform_viewers': {'vcd': {'kind': 'web', 'url': '/surfer/'}}}}})
    server = ControlApiServer(Controller(SimpleNamespace(workspace=str(project), cfg=cfg)), sock='', password='test')
    try:
        with TestClient(server._app) as client:
            client.auth = ('user', server.password)
            link, = result['viewer_urls']
            assert f']({link})' in (folder / 'report.md').read_text()
            assert client.get(link, follow_redirects=False).status_code == 303
            opened = client.post('/api/waveform/metadata', json={'waveform_file':
                (folder / wave).relative_to(project).as_posix()}).json()
            assert opened['url'] == link
            payload = client.get('/api/waveform/metadata', params={'meta': opened['meta']}).json()
            assert payload['waveform_file'] == wave
            assert payload['signals'] == ['TOP.clk', 'TOP.request', 'TOP.response']
            assert (payload['start'], payload['end'], payload['cursor']) == ('0', '20', '5')
    finally:
        server._running = True
        server.stop()
    assert {p.name: digest(p) for p in folder.iterdir()} == before
    assert export_case(project, 'ut_project', 'Block', report) == result


def test_handoff_rebinds_only_the_reviewers_view(project, waveform_input, reader_report):
    """Rebuild the link and signature at the independent destination, preserving the original bundle."""
    from toffee_ut.failure_review.review_workspace import load_review, prepare_review

    checked, sample = waveform_input
    root = project / 'ut_project'
    record = checked['record']
    run = root / record['run']
    # Complete the synthetic intake with an identifiable package and a recorded call diagnostic.
    lib = root / 'dut/Block/native.so'
    lib.write_bytes(b'synthetic intake fixture')
    checked['manifest']['artifacts'][0]['build']['files'][str(lib)] = digest(lib)
    checked['cases']['cases'][sample['nodeid']]['phases']['call']['failure'] = 'response mismatch'
    for name in ('manifest', 'cases'):
        path = run / (name + '.json')
        write_json(path, checked[name])
        record['files'][path.name] = digest(path)
    record['extra_inputs'] = ['inputs/interface.md']
    record['source_after'] = source_identity(root, project, record['extra_inputs'])
    write_json(run / 'receipt.json', record)
    issue = dict(kind='issue', run=record['run'], nodeids=[sample['nodeid']], classification='rtl',
                 requirement='R1', waveform_evidence=[dict(sample, begin_time=4, end_time=16)],
                 evidence='Response mismatch', next_action='Inspect the response')
    report = 'docs/bugs/open/BUG-01-CASE-01-response/report.md'
    result = export_case(project, 'ut_project', 'Block', report, case_markdown(reader_report, issue))
    original = Path(result['directory'])
    before = {p.name: digest(p) for p in original.iterdir()}
    output = project.with_name(project.name + '-review')
    prepare_review(project, 'ut_project', 'Block', [original], output)
    assert load_review(output)['nodes'][sample['nodeid']]['rtl_requirement'] == 'R1'
    copied, = (output / 'handoff').glob('*/*/report.md')
    meta = copied.with_name('waveform-BUG-01-CASE-01-response.vcd.json').relative_to(output).as_posix()
    assert f'](/wave/?meta={meta})' in copied.read_text()
    assert result['viewer_urls'][0] not in copied.read_text()
    _, payload = load_waveform_metadata(output, meta)
    assert (payload['start'], payload['end'], payload['cursor']) == ('4', '15', '5')
    assert before == {p.name: digest(p) for p in original.iterdir()}
    closed = root / report.replace('/open/', '/closed/')
    closed.parent.parent.mkdir(exist_ok=True)
    original.rename(closed.parent)
    assert export_case(project, 'ut_project', 'Block', closed.relative_to(root).as_posix())['viewer_urls'] == []


def test_long_case_names_leave_room_for_distinct_viewer_files(tmp_path):
    """Two descriptions differing past the UTF-8 filename limit must still download distinctly."""
    from toffee_ut.failure_review.waveform_views import waveform_name

    case = 'BUG-001-CASE-001-' + '保持' * 39
    names = {waveform_name(case + suffix, '.fsdb', replay=replay) for suffix in ('甲', '乙') for replay in (False, True)}
    assert len(names) == 4
    for name in names:
        assert name.startswith('waveform-BUG-001-CASE-001-保持')
        (tmp_path / (name + '.json')).touch()


@pytest.mark.parametrize('begin,end', [(0, None), (True, 10), (0, False), (6, 10), (0, 5), (0, 22)])
def test_reject_invalid_evidence_window(project, waveform_input, begin, end):
    """Even with correct values, a partial, invalid or out-of-recording view cannot be published."""
    checked, sample = waveform_input
    sample['begin_time'] = begin
    if end is not None:
        sample['end_time'] = end
    with pytest.raises(ValueError):
        validate_waveform_evidence(project, 'ut_project', 'Block', checked, [sample['nodeid']], [sample])


def test_export_unconfirmed_reports_missing_wave_and_refuses_pass(project, waveform_input, reader_report):
    """A missing trace is a visible limitation; another node or a PASS cannot stand in."""
    checked, sample = waveform_input
    root = project/'ut_project'
    report = 'docs/bugs/open/BUG-01-CASE-02-mismatch/report.md'
    issue = dict(kind='issue', run=checked['record']['run'], nodeids=[sample['nodeid']], classification='unconfirmed',
                 evidence='Original comparison did not match', next_action='Recover the optional waveform')
    (root/sample['waveform']).unlink()
    result = export_case(project, 'ut_project', 'Block', report, case_markdown(reader_report, issue))
    assert result['waveforms'] == [] and '文件缺失' in (Path(result['directory'])/'report.md').read_text()
    issue['nodeids'] = [sample['nodeid']+'[other]']
    with pytest.raises(ValueError, match='No recorded failure'):
        export_case(project, 'ut_project', 'Block', 'docs/bugs/open/BUG-01-CASE-03-passed/report.md',
                    case_markdown(reader_report, issue))


@pytest.mark.parametrize('old,new', [('## 9. 根因分析', '## 原因是什么？'),
                                      ('## 5. 当前 RTL 行为', '## 6. 缺陷触发过程'),
                                      ('| 直接错误 |', '| 其他说明 |'),
                                      ('**报告状态**：', '**备注**：')])
def test_case_export_rejects_incomplete_reader_contract(reader_report, old, new):
    """Out-of-order sections, missing required summary fields and invalid front matter block publication."""
    from toffee_ut.failure_review.report_documents import validate_reader_layout
    with pytest.raises(ValueError, match='CASE'):
        validate_reader_layout(reader_report.strip().replace(old, new))


@pytest.mark.parametrize("change", [
    {"nodeid": "unknown::node"}, {"waveform": "results/unit-audit-only/waveforms/other.vcd"},
    {"waveform": "../outside.vcd"}, {"at_time": 15}, {"at_time": 21}, {"at_time": -1}, {"at_time": True},
    {"at_time": "5"}, {"analysis": "  "}, {"unexpected": 0}, {"receipt": "extra-field"},
    {"signal_groups": {"inputs": ["TOP.request", "TOP.request"], "outputs": ["TOP.response"], "clocks": ["TOP.clk"]}},
    {"signal_groups": {"inputs": ["TOP.request", "TOP.clk"], "outputs": ["TOP.response"], "clocks": ["TOP.clk"]}},
    {"signal_groups": {"inputs": [], "outputs": ["TOP.response"], "clocks": ["TOP.clk", "TOP.request"]}},
    {"signal_groups": {"inputs": ["TOP.request"], "outputs": ["TOP.response"], "other": ["TOP.clk"]}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "10zx"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "10xz", "extra": "0"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1"}},
    {"values": {"TOP.clk": 1, "TOP.request": "1", "TOP.response": "10xz"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "X"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "10XZ"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "010xz"}},
], ids=["unknown-node", "other-case-file", "outside-path", "other-event", "past-end", "before-start", "bool-time",
        "string-time", "blank-analysis", "extra-field", "extra-receipt", "duplicate-in-role", "duplicate-across-roles",
        "empty-inputs", "unknown-role", "xz-swapped", "extra-signal", "missing-value", "numeric-value", "invalid-value",
        "uppercase", "wrong-width"])
def test_invalid_observations_fail_direct_replay(project, waveform_input, change):
    """A run record does not validate a claim with wrong provenance, schema, time or bits."""
    checked, sample = waveform_input
    with pytest.raises(ValueError):
        validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]], [{**sample, **change}])


def test_duplicate_node_cannot_stand_in_for_another(project, waveform_input):
    """Every requested node must have its own observation even when the entry count matches."""
    checked, sample = waveform_input
    with pytest.raises(ValueError):
        validate_waveform_evidence(project, "ut_project", "Block", checked, list(checked["cases"]["cases"]), [sample, sample])


def test_changed_waveform_revision_invalidates_even_an_identical_observation(project, waveform_input):
    """Keeping all signal values intact cannot substitute for the recorded waveform bytes."""
    checked, sample = waveform_input
    path = project / "ut_project" / sample["waveform"]
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]], [sample])


@pytest.mark.parametrize("trace", ["", "not a waveform\n"])
def test_unreadable_wave_cannot_produce_a_sample(project, checked_evidence, attach_wave, monkeypatch, trace):
    """A matching file identity alone cannot turn empty or malformed bytes into observations."""
    node = next(iter(checked_evidence["cases"]["cases"]))
    sample = attach_wave(node, trace=trace)
    monkeypatch.setattr("toffee_ut.simulation.waveform.current_run", lambda *args, **kwargs: checked_evidence)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    result = tool._run(test_case_name=node, signal_groups=sample["signal_groups"], begin_time=4, end_time=6)
    assert not result["ok"] and result["next_action"] and "timeline" not in result


@pytest.mark.parametrize("filename", ["quiet.vcd", "quiet.fst"])
def test_nonzero_start_and_quiet_tail_are_part_of_the_recording(project, checked_evidence, attach_wave, monkeypatch, filename):
    """Recorded timestamps bound the window even when no selected signal changes at its end."""
    node = next(iter(checked_evidence["cases"]["cases"]))
    attach_wave(node, filename, trace='''$timescale 1ns $end
$scope module TOP $end
$var wire 1 ! request $end
$var wire 4 # response [3:0] $end
$upscope $end
$enddefinitions $end
#7
0!
b0000 #
#10
1!
b0011 #
#20
''')
    monkeypatch.setattr("toffee_ut.simulation.waveform.current_run", lambda *args, **kwargs: checked_evidence)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    catalog = tool.invoke({"test_case_name": node})
    assert (catalog["begin_time"], catalog["end_time"]) == (7, 20)
    groups = {"inputs": ["TOP.request"], "outputs": ["TOP.response"]}
    args = {"test_case_name": node, "signal_groups": groups, "begin_time": 20, "end_time": 21}
    assert tool.invoke(args)["timeline"] == [{"time": 20, "values": {"TOP.request": "1", "TOP.response": "0011"}}]
    assert not tool.invoke({**args, "begin_time": 6})["ok"]


def test_waveinfo_runtime_unavailable(project, waveform_input, monkeypatch):
    """A missing reader returns a task-level recovery action instead of a fabricated sample."""
    _, sample = waveform_input
    monkeypatch.setitem(sys.modules, "pywellen", None)
    monkeypatch.setitem(sys.modules, "wavekit", None)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    result = tool.invoke({"test_case_name": sample["nodeid"]})
    assert not result["ok"] and result["error_code"] == "UT_WAVEFORM_UNAVAILABLE" and result["next_action"]
    assert "pywellen" not in str(result)


@pytest.mark.parametrize("waveform_input", ["vcd", "fst"], indirect=True)
def test_repeated_local_queries_on_read_only_workspace(project, waveform_input, monkeypatch):
    """Catalog and half-open timeline stay deterministic without any writable directory."""
    checked, sample = waveform_input
    cfg = Config({"write_dirs": [], "un_write_dirs": ["ut_project"]})
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    assert to_mcp_tool(tool).parameters["additionalProperties"] is False
    monkeypatch.setitem(sys.modules, "wavekit", None)
    monkeypatch.chdir(project)
    paths = [project, *project.rglob("*")]
    modes = {p: p.stat().st_mode for p in paths}
    try:
        # chmod changes ctime, so publish the read-only recordings' final revisions.
        root = project / 'ut_project'
        record = checked['record']
        for relative in record['waveforms']:
            path = root / relative
            path.chmod(modes[path] & ~0o222)
            record['waveforms'][relative] = list(file_revision(path))
        write_json(root / record['run'] / 'receipt.json', record)
        for p, mode in modes.items():
            if p.stat().st_mode & 0o222:
                p.chmod(mode & ~0o222)
        before = {p: (p.stat().st_mtime_ns, digest(p) if p.is_file() else None) for p in paths}
        for _ in range(2):
            catalog = tool.invoke({"test_case_name": sample["nodeid"], "signal_query": "TOP.re*",
                                   "signal_offset": 1, "signal_limit": 1})
            assert catalog["ok"] and catalog["total"] == 2 and "receipt" not in catalog, catalog
            assert catalog["signals"] == [{"name": "TOP.response", "width": 4}]
            assert (catalog["begin_time"], catalog["end_time"]) == (0, 20)
            result = tool.invoke({"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"],
                                  "begin_time": 4, "end_time": 15})
            assert result["ok"] and "receipt" not in result and result["waveform"] == sample["waveform"], result
            assert result["timeline"] == [
                {"time": 4, "values": {"TOP.clk": "0", "TOP.request": "0", "TOP.response": "0000"}},
                {"time": 5, "values": sample["values"]},
                {"time": 10, "values": {**sample["values"], "TOP.clk": "0"}}]
        after = {p: (p.stat().st_mtime_ns, digest(p) if p.is_file() else None) for p in [project, *project.rglob("*")]}
        assert before == after
    finally:
        for p, mode in modes.items():
            p.chmod(mode)


def test_waveinfo_fixed_seed_ignores_newer_delta_for_another_seed(project, waveform_input):
    """A targeted rerun without a recording must not hide the fixed seed's full capture."""
    checked, sample = waveform_input
    seed = checked["record"]["seed"]
    node = sample["nodeid"]
    delta = run_tests(project, "Block", targets=[node], seed=seed + 1, waveforms=False, line_coverage_required=False)
    assert delta["ok"] and not delta["full_selection"], delta
    cfg = Config({"seed": seed + 1, "runtime_options": {"ut_run_seed": seed}})
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    result = tool.invoke({"test_case_name": node, "signal_groups": sample["signal_groups"],
                          "begin_time": 5, "end_time": 6})
    assert result["ok"] and result["run"] == checked["record"]["run"], result
    assert result["timeline"] == [{"time": 5, "values": sample["values"]}]


def test_waveinfo_missing_fixed_seed_requires_explicit_archive(project, waveform_input):
    """Only a fixed seed constrains implicit lookup, and a miss cannot issue an observation."""
    checked, sample = waveform_input
    other = checked["record"]["seed"] + 1
    cfg = Config({"seed": other, "runtime_options": {"ut_run_seed": other}})
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    query = {"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"],
             "begin_time": 5, "end_time": 6, "at_time": 5}
    missing = tool.invoke(query)
    assert not missing["ok"] and "observation_id" not in missing, missing
    run = checked["record"]["run"]
    assert tool.invoke({**query, "run": run})["run"] == run
    cfg.set_value("runtime_options.ut_run_seed", None)
    assert tool.invoke(query)["run"] == run


def test_waveinfo_archive_is_current_and_does_not_move_latest(project, waveform_input):
    """An explicit archived run is inspected in place and stale inputs cannot reuse it."""
    data, sample = waveform_input
    root = project / "ut_project"
    run = data["record"]["run"]
    latest = root / "results/Block-runs.json"
    write_json(latest, {"run": "results/another-selection"})
    before = digest(latest)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block",
                    cfg=Config({"write_dirs": [], "un_write_dirs": []}))
    args = {"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"],
            "run": run, "begin_time": 5, "end_time": 6}
    response = tool.invoke(args)
    assert response["ok"] and response["run"] == run and digest(latest) == before, response
    assert response["timeline"] == [{"time": 5, "values": sample["values"]}]
    (root / "pytest.ini").write_text("[pytest]\n# input changed since this run\n")
    stale = tool.invoke(args)
    assert not stale["ok"] and "不适用" in stale["error"]
    assert digest(latest) == before


def test_catalog_rejects_wrong_dut_and_modified_run_seed(project, waveform_input):
    """A readable trace and valid node name cannot substitute for the recorded run."""
    checked, sample = waveform_input
    query = {"test_case_name": sample["nodeid"]}
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Other", cfg=Config({"write_dirs": []}))
    assert not tool.invoke(query)["ok"]
    receipt = project / 'ut_project' / checked['record']['run'] / 'receipt.json'
    write_json(receipt, {**checked["record"], "seed": checked["record"]["seed"] + 1})
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    assert not tool.invoke(query)["ok"]


def test_waveinfo_verifies_only_selected_recording_and_reuses_time_bounds(project, waveform_input, monkeypatch):
    """Catalog and sample queries share verification while strict replay still reads originals."""
    from toffee_ut.workspace import paths
    from toffee_ut.waveforms import query, readers

    checked, sample = waveform_input
    root = project / "ut_project"
    selected = root / sample["waveform"]
    other, = (root / path for path in checked["record"]["waveforms"] if path != sample["waveform"])
    other.write_text("Modified recording belonging to another case")
    coverage = Path(checked["manifest"]["artifacts"][0]["path"])
    assert current_run(project, "ut_project")["record"]["run"] == checked["record"]["run"]
    coverage.write_text("Modified coverage does not affect a waveform query")
    hashed, scanned = [], []
    time_bounds = readers._time_bounds

    def track_hash(path):
        """Record full-content reads through the real hash implementation."""
        hashed.append(Path(path))
        return digest(path)

    def track_bounds(path, file_format):
        """Record complete time-bound scans independently of catalog generation."""
        scanned.append(path)
        return time_bounds(path, file_format)

    monkeypatch.setattr(paths, "digest", track_hash)
    monkeypatch.setattr(readers, "_time_bounds", track_bounds)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    catalog = tool.invoke({"test_case_name": sample["nodeid"]})
    assert catalog["ok"], catalog
    assert selected not in hashed and scanned == [selected]
    assert other not in hashed and coverage not in hashed
    hashed.clear()
    args = {"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"],
            "begin_time": 5, "end_time": 6}
    window = tool.invoke(args)
    assert window["ok"] and window["timeline"][0]["values"] == sample["values"], window
    assert not hashed and scanned == [selected]

    decode = query._decode

    def edit_while_reading(*args, **kwargs):
        """Change the recording after consulting the verified warm revision."""
        result = decode(*args, **kwargs)
        before = selected.stat()
        selected.write_bytes(selected.read_bytes().replace(b"#20", b"#21"))
        os.utime(selected, ns=(before.st_atime_ns, before.st_mtime_ns))
        return result

    with monkeypatch.context() as during_decode:
        during_decode.setattr(query, "_decode", edit_while_reading)
        concurrent_edit = tool.invoke(args)
        assert not concurrent_edit["ok"] and "分析期间波形文件发生了变化" in concurrent_edit["error"]
    rejected = tool.invoke(args)
    assert not rejected["ok"] and "被改动" in rejected["error"], rejected
    with pytest.raises(ValueError, match="被改动"):
        validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]], [sample])


def test_same_class_waveform_capability_and_instance_selection(project):
    """Distinguish per-instance capture failures across parameterized nodes in a single run."""
    from toffee_ut.simulation.waveform import _selected_waveform

    root = project / 'ut_project'
    package = root / 'dut/Block'
    package.mkdir(parents=True)
    (package / '__init__.py').write_text('''"""Native fixture double for instance ownership."""
class DUTBlock:
    SIMULATOR = 'verilator'
    def __init__(self, mode): self.mode = mode
    def SetCoverage(self, path): pass
    def GetCovMetrics(self): return 0
    def GetXClock(self): return None
    def GetWaveFormat(self):
        if self.mode == 'query_error': raise RuntimeError('query failed')
        return 'none' if self.mode == 'unsupported' else 'vcd'
    def SetWaveform(self, path):
        if self.mode == 'partial': raise RuntimeError('capture failed')
        from pathlib import Path
        Path(path).write_text('test recording')
    def Finish(self): pass
''')
    (root / 'testbenches/block/tests/test_contract.py').write_text('''import pytest
from ut_project.dut.Block import DUTBlock
@pytest.fixture(params=['unsupported', 'partial', 'query_error'])
def devices(request):
    return [DUTBlock('ok'), DUTBlock(request.param)]
def test_pair(devices):
    assert len(devices) == 2
''')
    result = run_tests(project, 'Block')
    assert result['ok'] and result['tests'] == {'PASS': 3}, result
    checked = current_run(project, 'ut_project')
    for mode, supported in [('unsupported', False), ('partial', True), ('query_error', None)]:
        node = f'testbenches/block/tests/test_contract.py::test_pair[{mode}]'
        case = checked['cases']['cases'][node]
        first, second = case['native_duts']
        assert first['instance'] != second['instance']
        assert second['waveform_supported'] is supported, node
        assert not case['waveforms']
        errors = len(case['waveform_errors'])
        assert (errors >= 3 if mode == 'unsupported' else errors == 3), node
        with pytest.raises(ValueError, match='Multiple DUT instances.*no attributable waveform.*rerun this node'):
            _selected_waveform(project, 'ut_project', 'Block', checked, WaveArgs(test_case_name=node))


def test_slotted_wrapper_no_capture_keeps_one_identity(project):
    """Discovery during fixture setup, call and cleanup must work without weak-reference support."""
    root = project / 'ut_project'
    (root / 'conftest.py').write_text('''import pytest
class Slotted:
    __slots__ = ()
    def SetCoverage(self, path): pass
    def GetCovMetrics(self): return 0
    def GetXClock(self): return None
    def Finish(self): pass

@pytest.fixture
def native_dut():
    return Slotted()
''')
    (root / 'testbenches/block/tests/test_contract.py').write_text(
        'def test_device(native_dut):\n    assert native_dut.GetCovMetrics() == 0\n')
    result = run_tests(project, 'Block', waveforms=False, line_coverage_required=False)
    assert result['tests'] == {'PASS': 1}, result
    case, = current_run(project, 'ut_project')['cases']['cases'].values()
    assert len(case['native_duts']) == 1 and not case['waveforms']


@pytest.mark.parametrize('selftest', ['first', 'last', 'neither'])
def test_slotted_shared_fixture_has_no_per_case_waveform(project, selftest):
    """Shared instances remain ambiguous across all users, even with no capture in a selftest."""
    root = project / 'ut_project'
    (root / 'conftest.py').write_text('''import pytest
from pathlib import Path
class Slotted:
    __slots__ = ('path',)
    def SetCoverage(self, path): pass
    def GetCovMetrics(self): return 0
    def GetXClock(self): return None
    def SetWaveform(self, path):
        assert not hasattr(self, 'path')
        self.path = Path(path)
    def Finish(self):
        if hasattr(self, 'path'):
            self.path.write_text('shared test recording')
@pytest.fixture(scope='session')
def native_dut():
    dut = Slotted()
    yield dut
    dut.Finish()
''')
    (root / 'testbenches/block/tests/test_contract.py').write_text('import pytest\n' + ''.join(
        ('@pytest.mark.selftest\n' if name == selftest else '') +
        f'def test_{name}(native_dut):\n    assert native_dut.GetCovMetrics() == 0\n' for name in ('first', 'last')))
    assert run_tests(project, 'Block')['tests'] == {'PASS': 2}
    cases = current_run(project, 'ut_project')['cases']['cases'].values()
    assert len({case['native_duts'][0]['instance'] for case in cases}) == 1
    assert all(not case['waveforms'] and (case['selftest'] or case['waveform_errors']) for case in cases)


@pytest.mark.parametrize("workers,scope", [(1, "function"), (2, "function"), (1, "session")])
def test_capture_hook_records_paths_without_advancing_a_dut(project, workers, scope, monkeypatch):
    """Serial/xdist adapter doubles test capture only, not native simulation correctness."""
    root = project / "ut_project"
    (root / "conftest.py").write_text('''import pytest
from pathlib import Path
class CaptureDouble:
    def SetCoverage(self, path): raise AssertionError("No actual coverage in this adapter double")
    def GetCovMetrics(self): return 0
    def GetXClock(self): return None
    def SetWaveform(self, path): self.path = path
    def Step(self, *args): raise AssertionError("Capture must not advance simulation")
    def Finish(self): Path(self.path).write_text("decoder-double-only")
@pytest.fixture(scope=SCOPE)
def native_dut(request):
    dut = CaptureDouble()
    if request.scope == "function":
        request.getfixturevalue("toffee_register_dut")(dut)
    yield dut
    dut.Finish()
'''.replace('SCOPE', repr(scope)))
    (root / "testbenches/block/tests/test_contract.py").write_text('''import pytest
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("value", [1, 2])
def test_capture(native_dut, value):
    assert value in (1, 2)
''')
    from toffee_ut.workspace import paths as path_helpers

    hashed = []
    def record_digest(path):
        """Count actual content hashing done by the UT host."""
        hashed.append(Path(path))
        return digest(path)

    monkeypatch.setattr(path_helpers, "digest", record_digest)
    result = run_tests(project, "Block", workers=workers)
    assert result["ok"], result
    checked = current_run(project, "ut_project")
    paths = [wave["path"] for case in checked["cases"]["cases"].values() for wave in case["waveforms"]]
    assert all(path.suffix not in {".fst", ".log", ".xml", ".html"} for path in hashed)
    if scope == "session":
        assert not paths and checked["cases"]["counts"] == {"PASS": 2}
        assert all(any("waveform ownership is ambiguous" in error for error in case["waveform_errors"])
                   for case in checked["cases"]["cases"].values())
        return
    assert len(paths) == len(set(paths)) == 2
    assert all((root / path).read_text() == "decoder-double-only" for path in paths)
    assert all(isinstance(revision, list) for revision in checked["record"]["waveforms"].values())
    assert set(checked["record"]["files"]) == {"cases.json", "manifest.json"}
    (root / paths[0]).unlink()
    assert current_run(project, "ut_project")["record"]["run"] == checked["record"]["run"]
    (root / paths[0]).write_text("changed")
    with pytest.raises(ValueError, match="录制后被改动"):
        waveform_revision(root, checked["record"], paths[0])
    assert waveform_revision(root, checked["record"], paths[1])[0] == root / paths[1]


@pytest.mark.parametrize("waveform_input", ["vcd", "fst"], indirect=True)
def test_opt_in_wave_receipt_is_new_and_replayable(project, waveform_input):
    """Only an authorized explicit cursor can publish a separate non-replacing record."""
    from toffee_ut.evidence import _observations

    checked, sample = waveform_input
    common = dict(workspace=str(project), project="ut_project", dut="Block")
    query = dict(test_case_name=sample["nodeid"], signal_groups=sample["signal_groups"],
                 begin_time=4, end_time=16, at_time=9)
    options = {"runtime_options": {"ut_record_observations": True}}
    ordinary = WaveInfo(**common, cfg=Config({"write_dirs": []})).invoke(query)
    assert ordinary["ok"] and "observation_receipt" not in ordinary
    denied = WaveInfo(**common, cfg=Config(dict(options, write_dirs=[]))).invoke(query)
    assert not denied["ok"]
    tool = WaveInfo(**common, cfg=Config(dict(options, write_dirs=["ut_project/results"])))
    first = tool.invoke(query)
    assert first["ok"], first
    path = project / "ut_project" / first["observation_receipt"]
    original = path.read_bytes()
    second = tool.invoke(query)
    assert second["ok"] and first["observation_receipt"] != second["observation_receipt"]
    assert path.read_bytes() == original

    def replay(time=9):
        return _observations(project, "ut_project", "Block", checked, sample["nodeid"], time, {"TOP.response"})

    assert len(replay()) == 2
    with pytest.raises(ValueError, match="WaveInfo"):
        replay(10)
    changed = json.loads(original)
    changed["values"]["TOP.response"] = "invalid"
    write_json(path, changed)
    with pytest.raises(ValueError, match="differs"):
        replay()


@pytest.mark.parametrize("invalid", [
    {"targets": []}, {"targets": ["n", "n"]}, {"targets": [[]]}, {"seed": True},
    {"cycle": -1}, {"scope": None}, {"handshake": ["v"]}, {"require_observation": 0},
    {"clock": "pending"}, {"project": "../outside"},
])
def test_public_native_regression_validates_selection_before_reading_a_project(tmp_path, invalid):
    from toffee_ut import verify_native_regression

    selection = dict(recipe={}, seed=0, targets=["n"], scope="TOP.Block", clock="clk",
                     output="response", witness="pending", cycle=0)
    with pytest.raises(ValueError, match="Invalid native regression selection"):
        verify_native_regression(tmp_path, "Block", **{**selection, **invalid})
    assert not list(tmp_path.iterdir())
