import hashlib
import json
import shutil
from zipfile import ZipFile

import pytest

from conftest import fixture_model, RTL, complete_review, draft
from rtl2spec.contracts import tables_by_section
from rtl2spec.documents import ARTIFACT_TEXT, GUIDES, artifact_paths, generate_port_scaffold, update_metadata
from rtl2spec.generic_evidence import generate_generic
from rtl2spec.interface_definitions import definition_path, load_definition
from rtl2spec.review import finalize
from rtl2spec.validation import validate


def write_definition(root, module='Sbuffer'):
    example = (GUIDES / 'interface_definition.md').read_text().split('```json\n')[1].split('\n```')[0]
    value = json.loads(example)
    value['module'] = module
    standard, custom = value['interfaces']
    standard.update(name='input.data', purpose='接收上游数据供组合转发', ports=[{'name': 'io_data', 'shape': 'I/8', 'role': '数据'}],
                    rules=['上游保持输入。'])
    custom.update(name='output.data', ports=[{'name': 'io_result', 'shape': 'O/8', 'role': '数据'}],
                  rules=['输出反映输入，无条件 a || b。'])
    custom['ports'][0]['attributes'] = {'power_domain': 'PD_IO', 'registered': 'no'}
    path = root / definition_path(module)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False))
    return path, value


@pytest.mark.parametrize('generic', [True, False])
def test_optional_interfaces_end_to_end(workspace, command, generic):
    source, _ = write_definition(workspace)
    config = 'Generic' if generic else 'DefaultConfig'
    if generic:
        top = workspace / 'inputs/Sbuffer/top.sv'
        top.parent.mkdir()
        top.write_text(RTL)
        generate_generic(workspace, 'Sbuffer', config)
    else:
        result = command._run('evidence', 'Sbuffer', config)
        assert result['ok'], result
    folder = workspace / 'outputs'
    manifest = json.loads((folder / 'evidence/manifest.json').read_bytes())
    assert manifest['interface_definition'] == {'path': 'inputs/Sbuffer.interfaces.json',
                                                'sha256': hashlib.sha256(source.read_bytes()).hexdigest()}
    draft(workspace)
    design, _, _ = artifact_paths(workspace, 'Sbuffer')
    scaffold = (folder / 'evidence/ports.md').read_text()
    table = scaffold[scaffold.index('| 用户定义接口'):].replace(
        'TODO', 'OPEN-SENDER-01：等待上游提供实现以核对。', 1).replace('TODO', 'E-RTL-01：组合输出取当前输入。')
    table = table.replace('`PD_IO` | `用户定义` | E-RTL-01：组合输出取当前输入。',
                          '`PD_IO` | `用户定义` | OPEN-DOMAIN：需集成方提供域映射。')
    text = design.read_text().replace('I | 8 | 组合', 'I | 8 | aclk 上升沿采样').replace(
        'O | 8 | 组合', 'O | 8 | aclk 上升沿更新').replace('## 设计依据与范围', table + '\n\n## 设计依据与范围')
    text = text.replace('测试激励 / DUT', '上游发送方 / DUT').replace('DUT / 检查器', 'DUT / 错误收集器')
    assert '| `input.data` | `接收上游数据供组合转发` |' in scaffold
    text = text.replace('提供需组合转发的数据', '接收上游数据供组合转发')
    design.write_text(text)
    plan = design
    plan.write_text(plan.read_text().replace('\n\n### 范围与文档控制', '\n| `OPEN-SENDER-01` | input.data 未见发送端 | 环境假设 | 核对上游实现 | Open |\n'
                                   '| `OPEN-DOMAIN` | io_result.power_domain 缺电源域资料 | 域归属 | 确认域映射 | Open |\n\n### 范围与文档控制'))
    fixture_model(workspace, 'Sbuffer')
    update_metadata(workspace, 'Sbuffer', config, generic=generic)
    original = design.read_text()
    original_plan = plan.read_text()

    def check(phase):
        return validate(workspace, 'Sbuffer', config, phase, generic=generic)

    assert check('draft')['ok'], check('draft')
    domain_row = next(line for line in original.splitlines() if '`PD_IO`' in line)
    for before, after, rule in [
        ('O | 8 | aclk 上升沿更新', 'O | 8 | bclk', 'INTERFACE_PORT'),
        ('DUT / 错误收集器', 'DUT / 其他', 'INTERFACE_PEER'),
        ('接收上游数据供组合转发', '记录中断事件', 'INTERFACE_PURPOSE'),
        ('`input.data` | `standard`', '`input.data` | `custom`', 'INTERFACE_REQUIREMENT'),
        ('`上游保持输入。`', '`上游无需保持输入。`', 'INTERFACE_REQUIREMENT'),
        ('E-RTL-01：组合输出', 'OPEN-MISSING：组合输出', 'INTERFACE_FINDING'),
        ('OPEN-SENDER-01：等待', 'OPEN-FORMAL-01：等待', 'INTERFACE_FINDING'),
        ('`PD_IO`', '`PD_OTHER`', 'SIGNAL_ATTRIBUTE'),
        ('`PD_IO` | `用户定义`', '`PD_IO` | RTL', 'SIGNAL_ATTRIBUTE'),
        ('io_result.power_domain 缺', 'io_result.power_domain_extra 缺', 'SIGNAL_ATTRIBUTE_FINDING'),
        ('OPEN-DOMAIN：需', 'E-UNKNOWN：需', 'SIGNAL_ATTRIBUTE_FINDING'),
        (domain_row, '', 'SIGNAL_ATTRIBUTE'),
        (domain_row, domain_row + '\n' + domain_row, 'SIGNAL_ATTRIBUTE'),
    ]:
        assert before in original or before in original_plan
        design.write_text(original.replace(before, after))
        plan.write_text(original_plan.replace(before, after))
        result = check('draft')
        assert not result['ok'] and rule in {issue.get('rule') for issue in result['observed']}, result
    design.write_text(original)
    plan.write_text(original_plan)
    complete_review(workspace, 'Sbuffer', config, generic=generic)
    result = finalize(workspace, 'Sbuffer', config, generic=generic)
    assert result['ok'], result
    assert check('final')['ok']
    with ZipFile(folder / 'Sbuffer_ExpertReview.zip') as bundle:
        assert bundle.read(definition_path('Sbuffer')) == source.read_bytes()
        assert domain_row in bundle.read(design.relative_to(workspace).as_posix()).decode()
    source.write_text(source.read_text() + '\n')
    assert 'changed or removed' in check('final')['error']
    source.unlink()
    assert not check('evidence')['ok']


@pytest.mark.parametrize('mutation', ['module', 'unknown', 'missing_protocol', 'custom_protocol', 'empty_rules',
                                      'duplicate_rule', 'duplicate_name', 'duplicate_port', 'invalid_shape', 'empty'])
def test_invalid_interface_input(tmp_path, mutation):
    path, value = write_definition(tmp_path)
    standard, custom = value['interfaces']
    if mutation == 'module':
        value['module'] = 'Other'
    elif mutation == 'unknown':
        standard['ports'][0]['align'] = 1
    elif mutation == 'missing_protocol':
        del standard['protocol']
    elif mutation == 'custom_protocol':
        custom['protocol'] = 'invented'
    elif mutation == 'empty_rules':
        custom['rules'] = []
    elif mutation == 'duplicate_rule':
        standard['rules'] *= 2
    elif mutation == 'duplicate_name':
        custom['name'] = standard['name']
    elif mutation == 'duplicate_port':
        custom['ports'] = standard['ports']
    elif mutation == 'invalid_shape':
        custom['ports'][0]['shape'] = 'output 8'
    else:
        value['interfaces'] = []
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='Sbuffer.interfaces.json'):
        load_definition(tmp_path, 'Sbuffer')


def test_missing_then_added_or_invalid_input(tmp_path):
    top = tmp_path / 'inputs/Sbuffer/top.sv'
    top.parent.mkdir(parents=True)
    top.write_text(RTL)
    generate_generic(tmp_path, 'Sbuffer', 'Generic')
    assert 'interface_definition' not in json.loads((tmp_path / 'outputs/evidence/manifest.json').read_bytes())
    path, _ = write_definition(tmp_path)
    assert not validate(tmp_path, 'Sbuffer', 'Generic', 'evidence', generic=True)['ok']
    path.write_text('{"module":"Top","module":"Top"}')
    with pytest.raises(ValueError, match='duplicate JSON key'):
        load_definition(tmp_path, 'Sbuffer')
    path.unlink()
    path.symlink_to(top)
    with pytest.raises(ValueError, match='symbolic link'):
        load_definition(tmp_path, 'Sbuffer')


@pytest.mark.parametrize('name,shape', [('nonexistent', 'I/8'), ('io_data', 'O/8'), ('io_data', 'I/4')])
def test_definition_must_match_elaborated_ports(tmp_path, name, shape):
    path, value = write_definition(tmp_path)
    value['interfaces'][0]['ports'][0].update(name=name, shape=shape, attributes={'exists_when': 'HAS_DATA == 1'})
    path.write_text(json.dumps(value))
    top = tmp_path / 'inputs/Sbuffer/top.sv'
    top.parent.mkdir()
    top.write_text(RTL)
    with pytest.raises(ValueError, match=f'input.data/{name}: defined.*RTL'):
        generate_generic(tmp_path, 'Sbuffer', 'Generic')
    assert not (tmp_path / 'outputs').exists()


def test_appendix_scaffold_groups_interleaved_ports_without_changing_facts(tmp_path):
    source = tmp_path / 'inputs/Sbuffer/top.sv'
    source.parent.mkdir(parents=True)
    source.write_text('''module Sbuffer (
    input clock,
    input [7:0] io_data,
    input reset,
    output [7:0] io_result,
    input io_valid
);
assign io_result = io_valid ? io_data : 0;
endmodule
''')

    def port_table(output):
        generate_generic(tmp_path, 'Sbuffer', 'Generic', output_dir=output)
        scaffold = generate_port_scaffold(tmp_path, 'Sbuffer', 'Generic', generic=True, output_dir=output).read_text()
        tables = tables_by_section(scaffold)[ARTIFACT_TEXT['ports_title']]
        return next(table['rows'] for table in tables if table['header'] == ARTIFACT_TEXT['port_header'])

    original = {row['cells'][0]: row['cells'] for row in port_table('rtl_only')}
    assert list(original) == ['clock', 'io_data', 'reset', 'io_result', 'io_valid']
    path, value = write_definition(tmp_path)
    value['interfaces'][0]['ports'].insert(0, {'name': 'io_valid', 'shape': 'I/1', 'role': '输入有效'})
    path.write_text(json.dumps(value))
    grouped = [row['cells'] for row in port_table('with_definition')]
    assert [row[0] for row in grouped] == ['io_valid', 'io_data', 'io_result', 'clock', 'reset']
    for cells in grouped:
        previous = original[cells[0]]
        assert cells[3:6] == previous[3:6]


@pytest.mark.parametrize('attributes', [None, {}, {'register': 'yes'}, {'registered': True},
                                       {'active_state': 'maybe'}, {'synchronous_to': ''}, {'power_domain': ['PD_IO']}])
def test_invalid_signal_attributes(tmp_path, attributes):
    path, definition = write_definition(tmp_path)
    definition['interfaces'][0]['ports'][0]['attributes'] = attributes
    path.write_text(json.dumps(definition))
    with pytest.raises(ValueError, match=r'ports\.0\.attributes'):
        load_definition(tmp_path, 'Sbuffer')


def test_published_interface_examples(tmp_path):
    guide = (GUIDES / 'interface_definition.md').read_text()
    examples = [json.loads(block.split('\n```')[0]) for block in guide.split('```json\n')[1:]]
    (tmp_path / 'inputs').mkdir()
    for example in examples:
        module = example['module']
        (tmp_path / definition_path(module)).write_text(json.dumps(example))
        definition, _ = load_definition(tmp_path, module)
        if module == 'StreamBridge':
            expected = {(interface.name, port.name, key, value) for interface in definition.interfaces
                        for port in interface.ports for key, value in port.attributes.items()}
            table = next(table for tables in tables_by_section(guide).values() for table in tables
                         if table['header'] == ARTIFACT_TEXT['signal_attribute_header'])
            assert expected == {tuple(row['cells'][:4]) for row in table['rows']}
    shutil.copytree(GUIDES.parents[2] / 'examples/GenericBlock', tmp_path / 'inputs/GenericBlock')
    generate_generic(tmp_path, 'GenericBlock', 'Generic')
    scaffold = generate_port_scaffold(tmp_path, 'GenericBlock', 'Generic', generic=True).read_text()
    assert '| `reg.write` | `使能时将上游数据写入寄存器` |' in scaffold
    assert '`enable` | `synchronous_to` | `clock 上升沿` | `用户定义`' in scaffold
