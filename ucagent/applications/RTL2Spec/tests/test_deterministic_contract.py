"""Exercise objective artifact gates and permissive boundaries with captured inputs."""

import json
import re

import pytest

from conftest import RTL, complete_review, draft, fixture_model
from rtl2spec.contracts import contract_rows
from rtl2spec.documents import artifact_paths, update_metadata
from rtl2spec.generic_evidence import generate_generic
from dvspec.model_yaml import dump_model, load_yaml_record
from rtl2spec.review import finalize
from rtl2spec.validation import validate


@pytest.fixture
def current(tmp_path):
    """Create a valid document with actual captured RTL, then keep edits isolated."""
    source = tmp_path / 'inputs/Sbuffer'
    source.mkdir(parents=True)
    (source / 'top.sv').write_text(RTL)
    generate_generic(tmp_path, 'Sbuffer', 'Generic')
    draft(tmp_path)
    update_metadata(tmp_path, 'Sbuffer', 'Generic', generic=True)
    result = validate(tmp_path, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result
    return tmp_path


def set_cell(text, table, column, value, index=0):
    """Mutate one canonical cell without relying on unrelated prose or row formatting."""
    row = contract_rows(text)[table][index]
    lines = text.splitlines()
    cells = lines[row['line']-1].split('|')
    cells[column+1] = ' ' + value + ' '
    lines[row['line']-1] = '|'.join(cells)
    return '\n'.join(lines) + '\n'


@pytest.mark.parametrize('workflow', ['xiangshan', 'generic'])
@pytest.mark.parametrize('scaffold_state', ['missing', 'reformatted', 'different_facts'])
def test_port_scaffold_is_only_a_drafting_aid(request, workflow, scaffold_state):
    """A correct port table can be reviewed and accepted without an exact helper file."""
    root = request.getfixturevalue('artifacts' if workflow == 'xiangshan' else 'current')
    generic = workflow == 'generic'
    config = 'Generic' if generic else 'DefaultConfig'
    scaffold = root / 'outputs/evidence/ports.md'
    if scaffold_state == 'missing':
        scaffold.unlink()
    elif scaffold_state == 'reformatted':
        scaffold.write_text(scaffold.read_text() + '\nExtra drafting notes.\n')
    else:
        scaffold.write_text('\n# Drafting notes\n\nExample port: fake_input, I/999.\n')
    complete_review(root, 'Sbuffer', config, generic=generic)
    result = validate(root, 'Sbuffer', config, 'review', generic=generic)
    assert result['ok'], result
    result = finalize(root, 'Sbuffer', config, generic=generic)
    assert result['ok'], result
    assert validate(root, 'Sbuffer', config, 'final', generic=generic)['ok']
    assert scaffold.exists() is (scaffold_state != 'missing')


@pytest.mark.parametrize('workflow', ['xiangshan', 'generic'])
def test_editing_scaffold_cannot_authorize_wrong_appendix_facts(request, workflow):
    """Appendix facts are checked against actual RTL regardless of helper-file content."""
    root = request.getfixturevalue('artifacts' if workflow == 'xiangshan' else 'current')
    generic = workflow == 'generic'
    config = 'Generic' if generic else 'DefaultConfig'
    design, _, _ = artifact_paths(root, 'Sbuffer')
    text = set_cell(design.read_text(), 'ports', 4, 'I/999')
    design.write_text(text)
    (root / 'outputs/evidence/ports.md').write_text(text)
    complete_review(root, 'Sbuffer', config, generic=generic)
    result = finalize(root, 'Sbuffer', config, generic=generic)
    assert not result['ok'], result
    assert 'direction/width' in result['error'], result


@pytest.mark.parametrize('table,column,value,rule', [
    ('evidence',4,'','TABLE_FIELDS'),
    ('open',4,'Pass','STATUS_VALUE'),
    ('ports',2,'TODO','PLACEHOLDER'),
    ('ports',1,'undefined.bus','INTERFACE_UNDEFINED'),
    ('ports',6,'N/A','PORT_FIELDS'),
    ('ports',3,'outputs/evidence/Sbuffer.sv:99999','PORT_LOCATION'),
    ('ports',3,'outputs/evidence/Sbuffer.sv:8','PORT_LOCATION'),
    ('evidence',2,'outputs/evidence/Sbuffer.sv:99999','SOURCE_LOCATION'),
    ('evidence',2,'outputs/evidence/Sbuffer.sv:8-2','SOURCE_LOCATION'),
    ('evidence',2,'inputs/Sbuffer/unregistered.sv:1','SOURCE_LOCATION'),
    ('evidence',2,'no location','EVIDENCE_LOCATION'),
])
def test_machine_fields_reject_invalid_values(current, table, column, value, rule):
    """Each failure reports the precise artifact, line and repairable contract rule."""
    design, _, _ = artifact_paths(current, 'Sbuffer')
    index = 0
    design.write_text(set_cell(design.read_text(), table, column, value, index))
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'], result
    assert any(e.get('rule') == rule for e in result['observed']), result
    assert result['artifact'] and result['next_action']
    assert all(e.get('line', 1) >= 1 for e in result['observed'])


@pytest.mark.parametrize('mutation,rule', [
    ('missing_behavior_fields','BEHAVIOR_FIELD'), ('bare_inapplicability','BEHAVIOR_FIELD'),
    ('placeholder','PLACEHOLDER'), ('renamed_header','TABLE_HEADER'),
    ('duplicate_evidence','ID_DUPLICATE'),
    ('missing_open','ID_UNDEFINED'), ('fake_definition_in_note','ID_UNDEFINED'),
    ('extra_cell','TABLE_FIELDS'), ('empty_cell','TABLE_FIELDS'),
    ('duplicate_logical','INTERFACE_DUPLICATE'), ('report_claim','SIGNOFF_EVIDENCE'),
])
def test_structural_defects_block_acceptance(current, mutation, rule):
    """A freshly prepared semantic review cannot launder deterministic document defects."""
    design, _, report = artifact_paths(current, 'Sbuffer')
    text = design.read_text()
    original = text
    if mutation == 'missing_behavior_fields':
        text = re.sub(r'(#### BEH-FORWARD[^\n]*\n).*?(?=\n# 接口描述、时钟与复位)', r'\1\n', text, flags=re.S)
    elif mutation == 'bare_inapplicability':
        text = re.sub(r'\*\*操作与条件\*\*[^\n]+', '**操作与条件**：N/A', text)
    elif mutation == 'placeholder':
        text = re.sub(r'\*\*操作与条件\*\*[^\n]+', '**操作与条件**：[给出模式、初态、合法输入、发起方和接收条件。]', text)
    elif mutation == 'renamed_header':
        text = text.replace('| Evidence ID | 类型 |', '| Other | 类型 |')
    elif mutation.startswith('duplicate_'):
        key = {'duplicate_evidence':'evidence', 'duplicate_logical':'interfaces'}[mutation]
        row = contract_rows(text)[key][0]
        lines = text.splitlines()
        lines.insert(row['line'], lines[row['line']-1])
        text = '\n'.join(lines)+'\n'
    elif mutation == 'missing_open':
        row = contract_rows(text)['open'][0]
        lines = text.splitlines()
        lines[row['line']-1] = '未解决 OPEN-FORMAL-01'
        text = '\n'.join(lines)+'\n'
    elif mutation == 'fake_definition_in_note':
        text += '\n- BEH-NOTE: mentions cannot define behaviors.\n'
    elif mutation in {'extra_cell','empty_cell'}:
        row = contract_rows(text)['evidence'][0]
        lines = text.splitlines()
        lines[row['line']-1] += ' extra |' if mutation == 'extra_cell' else ''
        text = '\n'.join(lines)+'\n' if mutation == 'extra_cell' else set_cell(text,'evidence',4,'')
    elif mutation == 'report_claim':
        report.write_text(report.read_text()+'\n| Item | Status | Evidence |\n| --- | --- | --- |\n| Formal / assertion | Pass | An authored claim |\n')
    assert text != original or mutation.startswith('report_')
    design.write_text(text)
    complete_review(current, 'Sbuffer', 'Generic', generic=True)
    result = finalize(current, 'Sbuffer', 'Generic', generic=True)
    assert not result['ok'], result
    assert any(e.get('rule') == rule for e in result['observed']), result
    assert not (current / 'outputs/validation.json').exists()


def test_reasoned_inapplicability_and_empty_open_table_are_valid(current):
    """Do not invent open problems or disallow prose explanations for absent features."""
    plan, _, _ = artifact_paths(current, 'Sbuffer')
    lines = [line for line in plan.read_text().splitlines() if not line.startswith('| `OPEN-FORMAL-01` |')]
    plan.write_text('\n'.join(lines).replace('OPEN-FORMAL-01','未运行，无本次待关闭问题'))
    update_metadata(current, 'Sbuffer', 'Generic', generic=True)
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result


def test_shared_logical_mapping_and_extra_prose_tables_are_valid(current):
    """Port grouping is many-to-one and unrelated prose tables remain extensible."""
    design, _, _ = artifact_paths(current, 'Sbuffer')
    text = set_cell(design.read_text(), 'ports', 1, 'control.reset', 0)
    text += '\n| Note | Value |\n| --- | --- |\n| HDL expression | `data[7:0]` and `a \\| b` |\n'
    design.write_text(text)
    fixture_model(current, 'Sbuffer')
    update_metadata(current, 'Sbuffer', 'Generic', generic=True)
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result


def test_many_to_many_checks_and_source_range_formats_are_valid(current):
    """Allow shared checks, scenarios and coverage without requiring one-to-one mappings."""
    design, _, _ = artifact_paths(current, 'Sbuffer')
    text = design.read_text().replace('# 接口描述、时钟与复位', '''#### BEH-SECOND：共同转发约束

**操作与条件**：已知输入稳定，沿用组合转发路径。

**时序与结果**：组合稳定后，输出与输入一致。

# 接口描述、时钟与复位''')
    design.write_text(text.replace('| BEH-FORWARD | E-RTL-01 |', '| BEH-FORWARD | E-RTL-01 |\n| BEH-SECOND | E-RTL-01 |', 1))
    text = set_cell(design.read_text(), 'ports', 3, '[declaration](evidence/Sbuffer.sv#L3-L4)', 0)
    design.write_text(set_cell(text, 'evidence', 2, '`outputs/evidence/Sbuffer.sv:2-8`'))
    fixture_model(current, 'Sbuffer')
    update_metadata(current, 'Sbuffer', 'Generic', generic=True)
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result


def test_review_requires_current_behavior_plan_links(current):
    """An existing but unrelated coverage ID cannot satisfy the selected behavior plan."""
    complete_review(current, 'Sbuffer', 'Generic', generic=True)
    path = current/'outputs/semantic_review.json'
    value = json.loads(path.read_text())
    value['behaviors'][0]['checks']['verification_plan']['bindings'][0]['bins'] = ['CP-DATA.high']
    path.write_text(json.dumps(value))
    result = validate(current, 'Sbuffer', 'Generic', 'review', generic=True)
    assert not result['ok'] and 'bindings' in result['error'], result


def test_review_pass_and_closed_document_issue_do_not_claim_execution(current):
    """Names containing formal/coverage do not turn document reviews into tool execution."""
    plan, _, report = artifact_paths(current, 'Sbuffer')
    text = plan.read_text()
    row = contract_rows(text)['open'][0]
    lines = text.splitlines()
    lines.insert(row['line'], '| OPEN-FORMAL-TEXT | Corrected the written assumption | Documentation | Reviewed against current source | Closed |')
    plan.write_text('\n'.join(lines)+'\n')
    report.write_text(report.read_text()+'\n| Item | Status | Evidence |\n| --- | --- | --- |\n| Formal plan review | Pass | Reviewed text, no proof execution |\n')
    update_metadata(current, 'Sbuffer', 'Generic', generic=True)
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result


@pytest.mark.parametrize('defect', ['missing', 'bad_priority', 'unknown_target_check', 'unknown_scenario',
    'unknown_bin', 'duplicate_binding', 'orphan_bin', 'missing_source', 'wrong_config', 'wrong_rtl',
    'source_digest', 'foreign_behavior', 'missing_candidate_review', 'missing_trace', 'trace_edit', 'plan_edit'])
def test_machine_contract_blocks_document_acceptance(current, defect):
    folder = current / 'outputs'
    model = folder / 'Sbuffer_model.yaml'
    data = load_yaml_record(model.read_text())
    target = data['testpoints']['TP-DATA']
    binding = target['bindings'][0]
    if defect == 'bad_priority':
        target['priority'] = 'P9'
    elif defect.startswith('unknown_'):
        field = {'unknown_target_check': 'check', 'unknown_scenario': 'scenario', 'unknown_bin': 'bins'}[defect]
        binding[field] = {'check': 'BEH-FORWARD.unknown', 'scenario': 'SCN-UNKNOWN', 'bins': ['CP-DATA.high']}[field]
    elif defect == 'duplicate_binding':
        target['bindings'].append(binding)
    elif defect == 'orphan_bin':
        binding.pop('bins')
    elif defect == 'missing_source':
        data['sources'].clear()
    elif defect == 'wrong_config':
        data['config'] = 'Other'
    elif defect == 'wrong_rtl':
        data['rtl_sha256'] = '0' * 64
    elif defect == 'source_digest':
        data['sources']['SRC-RTL']['sha256'] = '1' * 64
    elif defect == 'foreign_behavior':
        data['behaviors']['BEH-FOREIGN'] = data['behaviors'].pop('BEH-FORWARD')
    elif defect == 'missing_candidate_review':
        data['scenario_reviews'] = []
    if defect in {'missing', 'missing_trace'}:
        (model if defect == 'missing' else folder / 'Sbuffer_trace.md').unlink()
    elif defect in {'trace_edit', 'plan_edit'}:
        path = folder / ('Sbuffer_trace.md' if defect == 'trace_edit' else 'Sbuffer_verification_plan_zh.md')
        path.write_text(path.read_text() + 'unaudited result')
    else:
        model.write_text(dump_model(data))
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'] and 'model_render' in result['next_action'], result


def test_equivalent_original_and_preprocessed_port_locations(current):
    """Both source-map origins and captured preprocessing views can locate the same port."""
    design, _, _ = artifact_paths(current, 'Sbuffer')
    for value in ['`inputs/Sbuffer/top.sv:3`', '`outputs/evidence/Sbuffer.preprocessed.sv:3`',
                  '`inputs/Sbuffer/top.sv:3` / `outputs/evidence/Sbuffer.sv:3`']:
        design.write_text(set_cell(design.read_text(), 'ports', 3, value, 0))
        update_metadata(current, 'Sbuffer', 'Generic', generic=True)
        result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
        assert result['ok'], result


def test_absent_verification_modes_allow_explained_not_applicable(current):
    """Inapplicable modes need no fake execution receipts or manufactured results."""
    report = artifact_paths(current, 'Sbuffer')[2]
    report.write_text(report.read_text() + '\n| Item | Status | Evidence |\n| --- | --- | --- |\n| Formal / assertion | NotApplicable | No formal harness in scope |\n')
    assert validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)['ok']


def test_empty_parameter_state_and_optional_scenario_tables(current):
    """No fictitious parameter, FSM or extra scenario is needed for a simple module."""
    design, _, _ = artifact_paths(current, 'Sbuffer')
    text = design.read_text()
    assert not contract_rows(text)['states'] and '# 内置寄存器' not in text
    design.write_text(text)
    update_metadata(current, 'Sbuffer', 'Generic', generic=True)
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result


def test_non_ansi_declaration_locations_and_inactive_branches(tmp_path):
    """Accept classic body declarations but never use an inactive branch as a port origin."""
    from rtl2spec.documents import port_locations
    from rtl2spec.generic_evidence import validate_generic_evidence

    source = tmp_path/'inputs/Block'
    source.mkdir(parents=True)
    (source/'top.v').write_text('module Block(a);\n`ifdef OTHER\ninput [3:0] a;\n`else\ninput [7:0] a;\n`endif\nendmodule\n')
    generate_generic(tmp_path,'Block','Generic')
    _, ports = validate_generic_evidence(tmp_path,'Block','Generic')
    locations = port_locations(tmp_path,'Block',ports,generic=True)['a']
    assert ('inputs/Block/top.v',1) in locations
    assert ('inputs/Block/top.v',5) in locations
    assert ('outputs/evidence/Block.sv',5) in locations
    assert ('inputs/Block/top.v',3) not in locations
    assert ('outputs/evidence/Block.sv',3) not in locations


@pytest.mark.parametrize('value', ['N/A.', '不适用。', '无。', '—'])
def test_punctuation_is_not_an_inapplicability_reason(current, value):
    """A sentence terminator cannot turn a bare missing-content label into an explanation."""
    design, _, _ = artifact_paths(current, 'Sbuffer')
    text = re.sub(r'\*\*操作与条件\*\*[^\n]+', '**操作与条件**：'+value, design.read_text())
    design.write_text(text)
    result = validate(current,'Sbuffer','Generic','draft',generic=True)
    assert not result['ok'] and any(e.get('rule') == 'BEHAVIOR_FIELD' for e in result['observed'])


@pytest.mark.parametrize('replacement', ['', '| 文档状态 | Verified |'])
def test_missing_or_invalid_document_state_fails(current, replacement):
    design = artifact_paths(current, 'Sbuffer')[0]
    design.write_text(design.read_text().replace('| 文档状态 | Draft |', replacement))
    result = validate(current, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'] and any(issue.get('rule') == 'DOCUMENT_STATE' for issue in result['observed'])


def test_closed_open_item_cannot_back_an_open_review(current):
    """Review records must refer to a currently unresolved entry in the canonical table."""
    plan, _, _ = artifact_paths(current,'Sbuffer')
    plan.write_text(set_cell(plan.read_text(),'open',4,'Closed'))
    complete_review(current,'Sbuffer','Generic',generic=True)
    path=current/'outputs/semantic_review.json'
    value=json.loads(path.read_text())
    value['behaviors'][0]['checks']['assumptions'].update(status='open',open_id='OPEN-FORMAL-01')
    path.write_text(json.dumps(value))
    result=validate(current,'Sbuffer','Generic','review',generic=True)
    assert not result['ok'] and 'Open/Deferred' in result['error']


@pytest.mark.parametrize('defect,rule', [('behavior_id','ID_FORMAT'),('evidence_id','ID_DUPLICATE')])
def test_malformed_identity_has_a_bounded_diagnostic(current, defect, rule):
    """Invalid behavior IDs and repeated evidence IDs produce contract errors, not parser crashes."""
    design, plan, _ = artifact_paths(current,'Sbuffer')
    target = design
    text=target.read_text()
    if defect == 'behavior_id':
        text=text.replace('#### BEH-FORWARD','#### BEH-invalid')
    else:
        row=contract_rows(text)['evidence'][0]
        lines=text.splitlines()
        lines.insert(row['line'],lines[row['line']-1])
        text='\n'.join(lines)+'\n'
    target.write_text(text)
    result=validate(current,'Sbuffer','Generic','draft',generic=True)
    assert not result['ok'] and any(e.get('rule')==rule for e in result['observed']), result
    assert len(result['observed'])<=12
