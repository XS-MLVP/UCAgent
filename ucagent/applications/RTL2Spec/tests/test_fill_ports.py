"""Exercise the signal port index against signed analysis evidence and user declarations."""

import json
import re

import pytest

from conftest import draft
from rtl2spec.contracts import SECTIONS
from rtl2spec.documents import ARTIFACT_TEXT, artifact_paths, fill_port_table, signal_port_rows
from rtl2spec.fmagent_workflow import FMAgentAnalysisSettings
from rtl2spec.tools import RTL2SpecAnalysisCommandArgs, RTL2SpecCommand


@pytest.fixture
def port_draft(hierarchy_workspace, capture_evidence):
    """Create a design with owner template tables and explicit mapping rules."""
    root = hierarchy_workspace
    capture_evidence(settings=FMAgentAnalysisSettings())
    draft(root)
    rules = root / 'outputs/port_mapping.json'
    rules.write_text(json.dumps({'rules': [
        {'match': f'^{port}$', 'logical_interface': interface, 'description': 'fixture', 'clock_domain': 'clock'}
        for port, interface in [('clock', 'control.clock'), ('reset', 'control.reset'),
                                ('io_data', 'input.data'), ('io_result', 'output.data')]
    ], 'overrides': {'io_result': {'logical_interface': 'output.data', 'description': 'a | b', 'clock_domain': 'clock'}}}))
    return root, artifact_paths(root, 'Sbuffer')


@pytest.mark.parametrize('layout', ['missing', 'empty', 'existing', 'nested', 'same_title', 'multiple'])
def test_splice_only_the_direct_canonical_table(port_draft, layout):
    """Count header-only and nested tables, preserving unrelated text and CRLF."""
    root, (design, plan, report) = port_draft
    text = design.read_text()
    table = re.search(r'^\| ' + re.escape(ARTIFACT_TEXT['port_header'][0]) + r' .*\n(?:\|[^\n]*\n)+', text, re.M).group()
    empty = '\n'.join(table.splitlines()[:2]) + '\n'
    aux = '\n| field | result |\n| --- | --- |\n| untouched | reviewed |\n\n'
    replacements = {'missing': '', 'empty': empty, 'existing': table,
                    'nested': '#### Nested\n\n' + empty, 'multiple': table + '\n#### Nested\n\n' + empty,
                    'same_title': f'### {SECTIONS["ports"]}\n\n' + empty}
    text = text.replace(table, replacements[layout] + aux)
    design.write_bytes(text.replace('\n', '\r\n').encode())
    before = [item.read_bytes() for item in (design, plan, report)]
    if layout in {'nested', 'same_title', 'multiple'}:
        first = next(i for i, line in enumerate(text.splitlines(), 1) if line == empty.splitlines()[0])
        with pytest.raises(ValueError, match=rf'design_document_zh\.md:{first}\b.*ambiguous'):
            fill_port_table(root, 'Sbuffer', 'DefaultConfig')
        assert design.read_bytes() == before[0]
        return
    result = fill_port_table(root, 'Sbuffer', 'DefaultConfig')
    assert result['port_count'] == 4
    rows = signal_port_rows(design.read_text())
    assert [row['cells'][0] for row in rows] == ['`clock`', '`reset`', '`io_data`', '`io_result`']
    assert rows[-1]['cells'][2] == '`a | b`'
    assert aux.replace('\n', '\r\n').encode() in design.read_bytes()
    assert [plan.read_bytes(), report.read_bytes()] == before[1:]
    filled = design.read_bytes()
    fill_port_table(root, 'Sbuffer', 'DefaultConfig')
    assert design.read_bytes() == filled


def test_duplicate_peer_headings_preserve_draft(port_draft):
    """Reject two port index headings at the same level before inserting a table."""
    root, (design, _, _) = port_draft
    heading = f'## {SECTIONS["ports"]}'
    text = design.read_text().replace(heading, f'{heading}\n\n{heading}', 1)
    first, second = [line for line, value in enumerate(text.splitlines(), 1) if value == heading]
    original = text.replace('\n', '\r\n').encode()
    design.write_bytes(original)

    with pytest.raises(ValueError, match=rf'design_document_zh\.md:{first}, {second}: ambiguous'):
        fill_port_table(root, 'Sbuffer', 'DefaultConfig')
    assert design.read_bytes() == original


def test_factory_action_custom_path_and_write_policy(port_draft):
    """Route the analysis command through the runtime and protect the design write."""
    root, (design, _, _) = port_draft
    (root / 'outputs/port_mapping.json').rename(root / 'custom.json')
    tool = RTL2SpecCommand(workspace=str(root), args_schema=RTL2SpecAnalysisCommandArgs,
                           analysis=FMAgentAnalysisSettings(), write_dirs=['outputs'])
    assert tool._run('review', 'Sbuffer', port_rules_file='custom.json')['error_code'] == 'INVALID_ARGUMENTS'
    invalid = tool._run('fill_ports', 'Sbuffer', port_rules_file='../custom.json')
    assert not invalid['ok'] and 'workspace-relative POSIX path' in invalid['stdout']
    tool.un_write_dirs = [design.relative_to(root).as_posix()]
    assert tool._run('fill_ports', 'Sbuffer', port_rules_file='custom.json')['error_code'] == 'WRITE_POLICY_DENIED'
    tool.un_write_dirs = []
    result = tool._run('fill_ports', 'Sbuffer', port_rules_file='custom.json')
    assert result['ok'], result


@pytest.mark.parametrize('mapping', ['default_missing', 'empty', 'wide', 'conflict', 'extends', 'unmatched', 'unknown_interface'])
def test_user_declarations_win_and_conflicts_preserve_bytes(hierarchy_workspace, capture_evidence, mapping):
    """Preserve declared JSON ordering, escaped values and untouched document bytes on failure."""
    root = hierarchy_workspace
    full = mapping in {'default_missing', 'empty'}
    ports = [('io_result', 'O/8'), ('clock', 'I/1'), ('reset', 'I/1'), ('io_data', 'I/8')] if full else [('io_result', 'O/8')]
    definition = {'module': 'Sbuffer', 'interfaces': [{
        'name': 'output.data', 'kind': 'standard', 'protocol': 'fixture | protocol', 'version': 'v1', 'peer': 'peer',
        'clock': 'clock', 'reset': 'reset', 'rules': ['fixture obligation'],
        'ports': [{'name': name, 'shape': shape, 'role': 'data | flag'} for name, shape in ports],
    }]}
    (root / 'inputs').mkdir()
    (root / 'inputs/Sbuffer.interfaces.json').write_text(json.dumps(definition))
    capture_evidence(settings=FMAgentAnalysisSettings())
    draft(root)
    design, _, _ = artifact_paths(root, 'Sbuffer')
    original = design.read_bytes()
    data = {'rules': [], 'overrides': {}}
    if mapping in {'wide', 'conflict', 'extends', 'unknown_interface'}:
        data['rules'] = [{'match': '.*', 'logical_interface': 'control.clock', 'description': 'fixture', 'clock_domain': 'clock'}]
    if mapping == 'conflict':
        data['overrides']['io_result'] = {'logical_interface': 'output.data', 'description': 'data | flag', 'clock_domain': 'different'}
    if mapping == 'extends':
        data['rules'][0]['logical_interface'] = 'output.data'
    if mapping == 'unknown_interface':
        data['rules'][0]['logical_interface'] = 'undefined'
    if mapping != 'default_missing':
        (root / 'outputs/port_mapping.json').write_text(json.dumps(data))
    errors = {'conflict': r'io_result/output.data.clock_domain', 'extends': r'clock.logical_interface.*output.data',
              'unmatched': 'unmatched port clock', 'unknown_interface': r'clock.logical_interface.*undefined'}
    if mapping in errors:
        with pytest.raises(ValueError, match=errors[mapping]):
            fill_port_table(root, 'Sbuffer', 'DefaultConfig')
        assert design.read_bytes() == original
    else:
        fill_port_table(root, 'Sbuffer', 'DefaultConfig')
        rows = signal_port_rows(design.read_text())
        assert [row['cells'][0] for row in rows] == ['`io_result`', '`clock`', '`reset`', '`io_data`']
        assert rows[0]['cells'][2:3] == ['`data | flag`']
