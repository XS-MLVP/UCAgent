"""Exercise signed state review through the same gates used for delivery."""

import json

import pytest

from conftest import STATE_RTL, complete_review, draft
from rtl2spec.documents import artifact_paths, update_metadata
from rtl2spec.evidence import validate_evidence
from rtl2spec.fmagent_workflow import FMAgentAnalysisSettings
from rtl2spec.review import finalize, prepare_review, validate_review
from rtl2spec.review_states import state_baseline, state_tables
from rtl2spec.tools import RTL2SpecCommand
from rtl2spec.validation import validate


@pytest.fixture
def published_analysis(hierarchy_workspace, capture_evidence, monkeypatch):
    """Draft both documents using generated root and child analysis evidence."""
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', '1')
    return publish_analysis(hierarchy_workspace, capture_evidence)


def publish_analysis(root, capture_evidence, *, flag_citation=None):
    """Capture fixture RTL and author the three public state record shapes."""
    capture_evidence(settings=FMAgentAnalysisSettings())
    manifest, ports = validate_evidence(root, 'Sbuffer', 'DefaultConfig', expected_schema=4)
    draft(root)
    design, plan, report = artifact_paths(root, 'Sbuffer')
    view = 'outputs/evidence/Sbuffer.preprocessed.sv'
    lines = (root / view).read_text().splitlines()
    reset = next(i for i, line in enumerate(lines, 1) if 'ready_q <=' in line and 'if' in line)
    none = next(i for i, line in enumerate(lines, 1) if 'status_q <=' in line)
    flag = next(i for i, line in enumerate(lines, 1) if 'wire flag' in line)
    text = design.read_text().replace('# 附录', '[状态编码](#编码状态与复位)\n\n# 附录')
    states = (
        '## 编码、状态与复位\n\n'
        '| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |\n'
        '| --- | --- | --- | --- | --- | --- |\n'
        "| STATE-01 | ready | 接受 | 再取样 | `1'b0` | E-STATE-01 |\n"
        '| STATE-02 | status | 取样 | 再取样 | 无复位 | E-STATE-02 |\n'
        '| STATE-03 | flag | 组合 | 输入改变 | OPEN-STATE-03 | E-STATE-03 / OPEN-STATE-03 |\n')
    design.write_text(text.replace('## 端口明细', states + '\n## 端口明细'))
    open_item = ('| OPEN-STATE-03 | flag 由 ready_q 与 status_q 的组合逻辑共同驱动 | 复位期间的编码 | '
                 '核对两个寄存器的取样与复位时序 | Open |')
    text = plan.read_text().replace('\n\n### 范围与文档控制', f'\n{open_item}\n\n### 范围与文档控制')
    citations = (f'{view}:{reset}', f'{view}:{none}', flag_citation or f'{view}:{flag}')
    text = text.replace('| `E-RTL-01` | RTL/ports', ''.join(
        f'| E-STATE-{index:02d} | RTL | `{citation}` | fixture | 状态驱动 |\n'
        for index, citation in enumerate(citations, 1)) + '| `E-RTL-01` | RTL/ports')
    if flag_citation:
        text = text.replace('`outputs/evidence/Sbuffer.sv:1-8`', f'`{view}:1-8`')
    plan.write_text(text)
    update_metadata(root, 'Sbuffer', 'DefaultConfig')
    complete_review(root, analysis=FMAgentAnalysisSettings())
    target = root / 'outputs/semantic_review.json'
    value = json.loads(target.read_bytes())
    if flag_citation:
        for behavior in value['behaviors']:
            for record in (*behavior['facts'], *behavior['checks'].values()):
                for citation in record['evidence']:
                    citation['path'] = view
    value['states'] = [
        {'id': 'STATE-01', 'register': 'ready_q', 'reset': {'fact': {
            'kind': 'assignment', 'lhs': 'ready_q', 'rhs': "1'b0", 'operator': '<=', 'process': 'always_ff',
            'event': '@(posedge clock or posedge reset)', 'guards': [{'condition': 'reset', 'branch': 'then'}],
            'evidence': [{'path': view, 'start_line': reset, 'end_line': reset}],
        }}},
        {'id': 'STATE-02', 'register': 'status_q', 'reset': 'none'},
        {'id': 'STATE-03', 'register': None, 'reset': {'open': 'OPEN-STATE-03'}},
    ]
    target.write_text(json.dumps(value))
    return root, manifest, ports, (design, plan, report), target


def test_signed_states_and_reset_observation(published_analysis):
    """Preserve all three valid records and bind the root preprocessed view."""
    root, manifest, ports, _, target = published_analysis
    before = target.read_bytes()
    result = prepare_review(root, 'Sbuffer', 'DefaultConfig', analysis=FMAgentAnalysisSettings())
    assert result['reset_observation']['status'] == 'async_active_high'
    assert 'public states' in result['next_action']
    assert result['preserved'] and target.read_bytes() == before
    baseline = json.loads(before)['baseline']
    assert baseline['state_reset_port'] == 'reset'
    assert 'outputs/evidence/Sbuffer.preprocessed.sv' in baseline['sources']
    validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)


@pytest.mark.parametrize('defect', ['fact_rhs', 'fact_lhs', 'not_outermost', 'none_with_reset', 'wrong_open', 'missing_list'])
def test_mutable_state_records_are_still_checked(published_analysis, defect):
    """Reject record edits even when the tool-signed baseline is intact."""
    root, manifest, ports, _, target = published_analysis
    value = json.loads(target.read_bytes())
    fact = value['states'][0]['reset']['fact']
    if defect == 'fact_rhs':
        fact['rhs'] = "1'b1"
    elif defect == 'fact_lhs':
        fact['lhs'] = 'status_q'
    elif defect == 'not_outermost':
        fact['guards'].insert(0, {'condition': 'clock', 'branch': 'then'})
    elif defect == 'none_with_reset':
        value['states'][0]['reset'] = 'none'
    elif defect == 'wrong_open':
        value['states'][2]['reset']['open'] = 'OPEN-WRONG'
    else:
        del value['states']
    target.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='STATE-|states must be a list'):
        validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
    if defect == 'missing_list':
        result = prepare_review(root, 'Sbuffer', 'DefaultConfig', analysis=FMAgentAnalysisSettings())
        assert not result.get('preserved') and result['preserved_behaviors'] == 1
        assert json.loads(target.read_bytes())['states'] == []


@pytest.mark.parametrize('change', ['missing_driver', 'closed', 'open_description', 'evidence_description', 'reset_column'])
def test_state_baseline_refresh_rechecks_current_design(published_analysis, change):
    """Bind entire OPEN and E definitions and enforce current exemptions after re-review."""
    root, manifest, ports, (design, _, _), target = published_analysis
    value = json.loads(target.read_bytes())
    plan = artifact_paths(root, 'Sbuffer')[1]
    before = state_baseline(design.read_text() + '\n\n' + plan.read_text(), 'reset')
    replacements = {'missing_driver': ('E-STATE-03 / OPEN-STATE-03', 'OPEN-STATE-03'),
                    'closed': ('核对两个寄存器的取样与复位时序 | Open |', '核对两个寄存器的取样与复位时序 | Closed |'),
                    'open_description': ('核对两个寄存器的取样与复位时序 | Open |', '核对两个寄存器的初始编码 | Open |'),
                    'evidence_description': ('fixture | 状态驱动 |', 'fixture | 状态更新 |'),
                    'reset_column': ("`1'b0` | E-STATE-01", "`1'b1` | E-STATE-01")}
    document = design if change in {'missing_driver', 'reset_column'} else plan
    document.write_text(document.read_text().replace(*replacements[change]))
    assert state_baseline(design.read_text() + '\n\n' + plan.read_text(), 'reset') != before
    with pytest.raises(ValueError, match='stale review'):
        validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
    complete_review(root, analysis=FMAgentAnalysisSettings())
    refreshed = json.loads(target.read_bytes())
    assert refreshed['states'] == []
    refreshed['states'] = value['states']
    target.write_text(json.dumps(refreshed))
    if change in {'open_description', 'evidence_description'}:
        validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
    else:
        with pytest.raises(ValueError, match=r'design_document_zh\.md:\d+: STATE-'):
            validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)


def test_changed_settings_apply_only_when_review_is_rerun(published_analysis):
    """Keep checking a signed reset port until the prepare action signs a new choice."""
    root, _, _, _, target = published_analysis
    value = json.loads(target.read_bytes())
    value['states'] = []
    target.write_text(json.dumps(value))
    changed = FMAgentAnalysisSettings(review_states=False, review_reset_port='absent')
    tool = RTL2SpecCommand(workspace=str(root), write_dirs=['outputs'], analysis=changed)
    for action in ('lint', 'finalize'):
        result = tool._run(action, 'Sbuffer')
        assert not result['ok'] and 'missing public state records' in result['stdout']
    assert not validate(root, 'Sbuffer', 'DefaultConfig', 'review', analysis=True)['ok']
    assert not finalize(root, 'Sbuffer', 'DefaultConfig', analysis=True)['ok']
    result = prepare_review(root, 'Sbuffer', 'DefaultConfig', analysis=FMAgentAnalysisSettings(review_reset_port='absent'))
    assert result['reset_observation']['state_check_skipped']
    manifest, ports = validate_evidence(root, 'Sbuffer', 'DefaultConfig', expected_schema=4)
    validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
    assert json.loads(target.read_bytes())['baseline']['state_reset_port'] == 'absent'
    prepare_review(root, 'Sbuffer', 'DefaultConfig', analysis=FMAgentAnalysisSettings(review_states=False))
    assert 'state_fingerprint' not in json.loads(target.read_bytes())['baseline']


def test_state_tables_use_canonical_sections(published_analysis):
    """Read the actual state and open IDs from the design and plan sections."""
    _, _, _, (design, plan, _), _ = published_analysis
    text = design.read_text() + '\n\n' + plan.read_text()
    states, opens, _ = state_tables(text)
    assert [row['cells'][0] for row in states] == ['STATE-01', 'STATE-02', 'STATE-03']
    assert [row['cells'][0] for row in opens] == ['OPEN-FORMAL-01', 'OPEN-STATE-03']
    states, opens, _ = state_tables(text.replace('## 编码、状态与复位', '## Other state')
                                     .replace('### 开放项', '### Other open'))
    assert states == opens == []


@pytest.mark.parametrize('statement,expected', [
    ("always_ff @(posedge clock) status_q <= reset ? 1'b0 : io_data[1];", 'depends on reset'),
    (r"always_ff @(posedge clock) status_q <= \reset  ? 1'b0 : io_data[1];", 'depends on reset'),
    ('always @* status_q <= io_data[1];', 'edge-triggered DUT assignment'),
    ('always @(clock) status_q <= io_data[1];', 'edge-triggered DUT assignment'),
    ('always @(posedge clock) status_q <= io_data[1];', None),
    pytest.param('wire sub_out;\nChild sub(.io_out(sub_out));\n'
                 'always @(posedge clock) status_q <= sub_out;', None, id='submodule-output'),
    ("always @(negedge clock) if (!reset) status_q <= io_data[1];", 'depends on reset'),
    ("always @(posedge clock or posedge reset) if (clock) status_q <= io_data[1];", 'depends on reset'),
])
def test_single_register_none_requires_edge_trigger_and_reset_independence(
        hierarchy_workspace, capture_evidence, monkeypatch, statement, expected):
    """Reject combinational and reset-dependent writes before final acceptance."""
    rtl = STATE_RTL.replace('always_ff @(posedge clock) status_q <= io_data[1];', statement)
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', rtl)
    if '.io_out(sub_out)' in statement:
        monkeypatch.setenv('RTL2SPEC_TEST_CHILD_RTL', "module Child(output io_out); assign io_out = 1'b0; endmodule\n")
    root, manifest, ports, _, _ = publish_analysis(hierarchy_workspace, capture_evidence)
    if expected is None:
        validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
        assert finalize(root, 'Sbuffer', 'DefaultConfig', analysis=True)['ok']
    else:
        with pytest.raises(ValueError, match=expected) as error:
            validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
        assert 'STATE-02' in str(error.value) and 'Sbuffer.preprocessed.sv' in str(error.value)
        if expected == 'depends on reset':
            line = rtl.splitlines().index(statement.splitlines()[-1]) + 1
            assert f'Sbuffer.preprocessed.sv:{line}-{line}' in str(error.value)
        assert not finalize(root, 'Sbuffer', 'DefaultConfig', analysis=True)['ok']
        assert not (root / 'outputs/validation.json').exists()


@pytest.mark.parametrize('citation', ['endmodule', '// Test fixture', 'logic ready_q'])
def test_open_exemption_rejects_non_driving_rtl(published_analysis, citation):
    """A valid open item cannot turn a terminator, comment or declaration into a driver."""
    root, manifest, ports, (design, _, _), target = published_analysis
    view = 'outputs/evidence/Sbuffer.preprocessed.sv'
    lines = (root / view).read_text().splitlines()
    cited_path = 'outputs/evidence/Sbuffer.sv' if citation.startswith('//') else view
    cited = next(i for i, line in enumerate((root / cited_path).read_text().splitlines(), 1) if citation in line)
    flag = next(i for i, line in enumerate(lines, 1) if 'wire flag' in line)
    original = json.loads(target.read_bytes())['states']
    plan = artifact_paths(root, 'Sbuffer')[1]
    plan.write_text(plan.read_text().replace(f'`{view}:{flag}`', f'`{cited_path}:{cited}`'))
    complete_review(root, analysis=FMAgentAnalysisSettings())
    refreshed = json.loads(target.read_bytes())
    refreshed['states'] = original
    target.write_text(json.dumps(refreshed))
    with pytest.raises(ValueError, match=rf'STATE-03.*driving RTL.*:{cited}-{cited}'):
        validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
    assert not finalize(root, 'Sbuffer', 'DefaultConfig', analysis=True)['ok']


@pytest.mark.parametrize('citation,accepted', [('// marker', False), ('io_data[0] |', False), ('status_q;', True)])
def test_multiline_state_drive_evidence_uses_active_tokens(
        hierarchy_workspace, capture_evidence, monkeypatch, citation, accepted):
    """Match physical syntax token lines inside a drive, including an active operand."""
    rtl = STATE_RTL.replace('wire flag = ready_q | status_q;',
                            'wire flag = ready_q |\n  // marker\n`ifndef SYNTHESIS\n  io_data[0] |\n`endif\n  status_q;')
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', rtl)
    raw = 'outputs/evidence/Sbuffer.sv'
    line = next(i for i, text in enumerate(rtl.splitlines(), 1) if text.strip() == citation)
    root, manifest, ports, _, _ = publish_analysis(hierarchy_workspace, capture_evidence, flag_citation=f'{raw}:{line}')
    if not accepted:
        with pytest.raises(ValueError, match=rf'STATE-03.*driving RTL.*{raw}:{line}-{line}'):
            validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
    assert finalize(root, 'Sbuffer', 'DefaultConfig', analysis=True)['ok'] == accepted


@pytest.mark.parametrize('inactive_only', [False, True])
def test_raw_state_citations_use_active_view_coordinates(hierarchy_workspace, capture_evidence, monkeypatch, inactive_only):
    """Accept an active raw range with directives and reject an inactive raw range."""
    compiled = STATE_RTL.replace('endmodule', '`ifdef SYNTHESIS\nwire branch_marker = clock;\n`else\n'
                                "always @(posedge clock) if (reset) ready_q <= 1'b0;\n`endif\nendmodule")
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', compiled)
    root, manifest, ports, (design, _, _), target = publish_analysis(hierarchy_workspace, capture_evidence)
    value = json.loads(target.read_bytes())
    fact = value['states'][0]['reset']['fact']
    item = fact['evidence'][0]
    view, active = item['path'], item['start_line']
    raw = 'outputs/evidence/Sbuffer.sv'
    inactive = next(i for i, line in enumerate(compiled.splitlines(), 1) if 'always @(posedge clock) if' in line)
    replacement = f'`{raw}:{inactive}`' if inactive_only else f'`{view}:{active}` / `{raw}:{active}`'
    plan = artifact_paths(root, 'Sbuffer')[1]
    plan.write_text(plan.read_text().replace(f'`{view}:{active}`', replacement)
                      .replace(f'`{raw}:1-8`', f'`{view}:1-8`'))
    fact['evidence'].append({'path': raw, 'start_line': active, 'end_line': active})
    complete_review(root, analysis=FMAgentAnalysisSettings())
    refreshed = json.loads(target.read_bytes())
    refreshed['states'] = value['states']
    for behavior in refreshed['behaviors']:
        for record in (*behavior['facts'], *behavior['checks'].values()):
            for citation in record['evidence']:
                citation['path'] = view
    target.write_text(json.dumps(refreshed))
    if inactive_only:
        with pytest.raises(ValueError, match='STATE-01.*edge-triggered DUT assignment'):
            validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
        assert not finalize(root, 'Sbuffer', 'DefaultConfig', analysis=True)['ok']
    else:
        validate_review(root, 'Sbuffer', manifest, 'outputs', ports=ports)
        assert finalize(root, 'Sbuffer', 'DefaultConfig', analysis=True)['ok']
