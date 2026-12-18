"""Check the published peripheral document and exercise its observable RTL contract."""

import shutil
import subprocess
from pathlib import Path

import pytest

from rtl2spec.contracts import validate_contract
from rtl2spec.documents import GUIDES, artifact_paths, markdown_tokens, template_version, update_metadata
from rtl2spec.evidence import parse_ports
from rtl2spec.generic_evidence import generate_generic
from rtl2spec.review import behavior_fingerprints, behavior_ids
from rtl2spec.validation import validate


@pytest.fixture
def peripheral_example(tmp_path, request):
    """Extract the actual teaching artifacts so the tests cannot drift to a second RTL copy."""
    module, guide_name = getattr(request, "param", ("EventLatch", "peripheral_example.md"))
    guide = (GUIDES / guide_name).read_text(encoding="utf-8")
    blocks = {token.info: token.content for token in markdown_tokens(guide) if token.type == "fence"}
    source = tmp_path / f"inputs/{module}/{module}.sv"
    source.parent.mkdir(parents=True)
    source.write_text(blocks["verilog"], encoding="utf-8")
    design, plan = [token.content for token in markdown_tokens(guide) if token.type == "fence" and token.info == "markdown"]
    return source, design, plan


@pytest.fixture
def published_draft(tmp_path, peripheral_example):
    """Bind the published register map to the captured top and verified evidence ranges."""
    source, document, plan_text = peripheral_example
    module = source.stem
    assert f"> 模板结构版本：{template_version()}" in plan_text
    generate_generic(tmp_path, module, "DefaultConfig")
    design, plan, report = artifact_paths(tmp_path, module)
    plan.write_text(plan_text)
    design.write_text(document, encoding="utf-8")
    report.write_text(f"Draft for {module}; no simulation or formal results recorded.\n", encoding="utf-8")
    update_metadata(tmp_path, module, "DefaultConfig", generic=True)
    return design, module


@pytest.mark.parametrize('peripheral_example', [('EventLatch', 'peripheral_example.md'), ('ByteCounter', 'counter_example.md')], indirect=True)
def test_peripheral_document_uses_current_evidence(tmp_path, published_draft):
    """Accept verified byte offsets, including distinct read/write views of the very same offsets."""
    _, module = published_draft
    result = validate(tmp_path, module, "DefaultConfig", "draft", generic=True)
    assert result["ok"], result


@pytest.mark.parametrize('edit', ['misplaced', 'contradictory'])
def test_timing_diagram_matches_its_behavior(tmp_path, published_draft, edit):
    design, module = published_draft
    if edit == 'misplaced':
        text = design.read_text()
        timing = text[text.index('![图 2 '):text.index('实际等待时间取决于')]
        design.write_text(text.replace(timing, '').replace('# 接口描述、时钟与复位', timing + '# 接口描述、时钟与复位'))
    else:
        plan = artifact_paths(tmp_path, module)[1]
        plan.write_text(plan.read_text().replace('| 关键时序 | P-ACCESS |', '| 关键时序 | None、P-ACCESS |'))
    result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
    assert any(issue.get('rule') == 'TIMING_FIGURE' for issue in result['observed']), result


@pytest.mark.parametrize('peripheral_example', [('ByteCounter', 'counter_example.md')], indirect=True)
def test_register_map_uses_captured_xiangshan_top(tmp_path, peripheral_example):
    """Bind offsets to the captured top in the selected output directory, not generic-only views."""
    source, document, plan_text = peripheral_example
    module = source.stem
    output_dir = 'deliverables'
    captured = tmp_path / output_dir / 'evidence' / source.name
    captured.parent.mkdir(parents=True)
    shutil.copyfile(source, captured)
    plan_text = plan_text.replace('outputs/evidence/', 'deliverables/evidence/').replace('.preprocessed.sv:', '.sv:')
    document = document.replace('outputs/evidence/', 'deliverables/evidence/').replace('.preprocessed.sv:', '.sv:')
    ports = parse_ports(captured.read_text(), module)
    from rtl2spec.figures import design_figures
    figures = design_figures(document, markdown_tokens(document), plan_text)
    for replacement, rule in [('ByteCounter.sv:18', None), ('ByteCounter.sv:19', 'REGISTER_OFFSET'),
                              ('ByteCounter.preprocessed.sv:18', 'REGISTER_EVIDENCE')]:
        issues = validate_contract(tmp_path, module, {'schema_version': 2, 'related_sources': []}, ports,
                                   document, plan_text.replace('ByteCounter.sv:18`', replacement + '`'), '', output_dir, figures=figures)
        if rule is None:
            assert not issues, issues
        else:
            assert any(issue['rule'] == rule for issue in issues), issues


def test_register_field_change_invalidates_source_review(peripheral_example):
    """A changed side effect in the shared register map cannot reuse a previous behavior review."""
    _, document, plan_text = peripheral_example
    document += "\n\n" + plan_text
    ids = behavior_ids(document)
    rewritten = document.replace('返回沿前中断，不清除', '返回沿前中断并清除')
    previous = behavior_fingerprints(document, ids)
    current = behavior_fingerprints(rewritten, ids)
    assert ids and all(previous[identifier] != current[identifier] for identifier in ids)


def test_register_table_outside_register_chapter_fails(tmp_path, published_draft):
    design, module = published_draft
    text = design.read_text()
    address_table = next(block for block in text.split('\n\n') if block.startswith('| 字节偏移 |'))
    design.write_text(text.replace(address_table, '').replace('# 接口描述、时钟与复位', address_table + '\n\n# 接口描述、时钟与复位'))
    result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
    assert any(issue.get('rule') == 'REGISTER_TABLE' for issue in result['observed'])


def test_field_overlap_checked_across_split_tables(tmp_path, published_draft):
    design, module = published_draft
    text = design.read_text()
    assert text.count('| 寄存器 | 位段 |') == 2
    design.write_text(text.replace('| ACK | 0 | clear', '| STATUS | 0 | clear'))
    result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
    assert any(issue.get('rule') == 'REGISTER_BITS' for issue in result['observed'])


def test_interleaved_logical_group_fails_without_an_interface_file(tmp_path, published_draft):
    design, module = published_draft
    lines = design.read_text().splitlines(keepends=True)
    grant = next(line for line in lines if line.startswith('| `grant_i` |'))
    lines.remove(grant)
    lines.insert(next(index for index, line in enumerate(lines) if line.startswith('| `write_i` |')), grant)
    design.write_text(''.join(lines))
    result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
    assert not result['ok'] and any(issue.get('rule') == 'PORT_GROUP_ORDER' for issue in result['observed'])


@pytest.mark.parametrize('original,replacement,rule', [
    ('`irq_o` | `registered` | `yes`', '`irq_o` | `registered` | `unknown`', 'SIGNAL_ATTRIBUTE'),
    ('`ready_o` | `registered`', '`missing_o` | `registered`', 'SIGNAL_ATTRIBUTE'),
    ('`no` | RTL | E-BUS', '`no` | 用户定义 | E-BUS', 'SIGNAL_ATTRIBUTE'),
    ('`no` | RTL | E-BUS', '`no` | RTL | OPEN-RUN', 'SIGNAL_ATTRIBUTE_FINDING'),
])
def test_rtl_only_signal_attributes(tmp_path, published_draft, original, replacement, rule):
    design, module = published_draft
    text = design.read_text()
    assert original in text
    design.write_text(text.replace(original, replacement))
    result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
    assert not result['ok'] and any(issue.get('rule') == rule for issue in result['observed'])


@pytest.mark.parametrize('before,after,rule', [
    ('0x01 | ACK', '0x02 | ACK', 'REGISTER_OFFSET'),
    ('0x01 | ACK', '0x00 | ACK', 'REGISTER_OFFSET'),
    ('7:1 | 保留 | 7 | RO', '8:1 | 保留 | 7 | RO', 'REGISTER_BITS'),
    ('7:1 | 保留 | 7 | RO', '7:0 | 保留 | 7 | RO', 'REGISTER_BITS'),
    ('pending | 1 | RO', 'pending | 2 | RO', 'REGISTER_WIDTH'),
    ('pending | 1 | RO | 0', 'pending | 1 | RO | 2', 'REGISTER_RESET'),
    ('pending | 1 | RO | 0', 'pending | 1 | RW | 0', 'REGISTER_ACCESS'),
    ('| STATUS | 0 | pending', '| STATUS | 0 | P-UNKNOWN pending', 'ID_UNDEFINED'),
    ('| STATUS | 0 | pending', '| ABSENT | 0 | pending', 'REGISTER_FIELD'),
    ('| 字节偏移 | 寄存器', '| 偏移错误 | 寄存器', 'REGISTER_TABLE'),
    ('| 软件寄存器映射 | Present', '| 软件寄存器映射 | None', 'REGISTER_TABLE'),
    ('| 软件寄存器映射 | Present', '| 删除范围声明 | Present', 'REGISTER_SCOPE'),
    ('字节地址选择状态读与确认写，E-BUS、E-FLAG', 'E-BUS、E-FLAG', 'REGISTER_SCOPE'),
    ('W | addr_i | -', 'W | irq_o | -', 'REGISTER_VIEW'),
    ('W | addr_i | -', 'W | addr_i | STATUS', 'REGISTER_ALIAS'),
    ('0x01 | ACK', 'OPEN-DECODE-MISSING | ACK', 'REGISTER_OFFSET'),
    ('| 始终译码 | E-FLAG', '| 始终译码 | E-PORT', 'REGISTER_EVIDENCE'),
])
def test_register_defects_fail_draft(tmp_path, published_draft, before, after, rule):
    """Require a repair at the offending register row, not just a successful Markdown parse."""
    design, module = published_draft
    if before in (tmp_path / f"outputs/{module}_verification_plan_zh.md").read_text():
        design = artifact_paths(tmp_path, module)[1]
    text = design.read_text(encoding="utf-8")
    assert before in text
    design.write_text(text.replace(before, after), encoding="utf-8")
    result = validate(tmp_path, module, "DefaultConfig", "draft", generic=True)
    issue = next(issue for issue in result['observed'] if issue.get('rule') == rule)
    assert issue['line'] and issue['next_action']
    if rule == 'REGISTER_OFFSET' and after.startswith('0x'):
        assert 'expected 0x1' in issue['error'] and 'EventLatch.preprocessed.sv:23' in issue['error']


@pytest.mark.parametrize('alias,passes', [('-', False), ('STATUS', True), ('ALTERNATE', False)])
def test_same_direction_requires_explicit_alias(tmp_path, published_draft, alias, passes):
    """Same-direction views at the same byte offset require an explicit canonical alias target."""
    design, module = published_draft
    text = design.read_text()
    for row in text.splitlines():
        if row.startswith(('| 0x00 | STATUS', '| STATUS |')):
            text = text.replace(row, row + '\n' + row.replace('STATUS', 'ALTERNATE', 1).replace('| - |', f'| {alias} |'))
    design.write_text(text)
    result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
    assert result['ok'] == passes, result
    if not passes:
        assert any(issue.get('rule') in {'REGISTER_ALIAS','REGISTER_COLLISION'} for issue in result['observed'])


def test_indirect_decode_needs_unresolved_item_not_a_guessed_offset(tmp_path, peripheral_example):
    """A masked address can be documented as unresolved, not certified as a single byte offset."""
    source, text, plan_text = peripheral_example
    source.write_text(source.read_text().replace("addr_i == 2'd1", "(addr_i & 2'd1) == 2'd1"))
    module = source.stem
    generate_generic(tmp_path, module, 'DefaultConfig')
    design, plan, report = artifact_paths(tmp_path, module)
    design.write_text(text)
    plan.write_text(plan_text)
    report.write_text('Draft; no execution results.\n')
    update_metadata(tmp_path, module, 'DefaultConfig', generic=True)
    original = design.read_text()
    original_plan = plan.read_text()
    for state, offset, expected in [('Open', '0x01', 'REGISTER_DECODE'), ('Closed', 'OPEN-DECODE-ACK', 'REGISTER_OFFSET'),
                                    ('Open', 'OPEN-DECODE-ACK', None)]:
        design.write_text(original.replace('0x01 | ACK', offset + ' | ACK'))
        plan.write_text(original_plan.replace('| OPEN-RUN | 未执行',
                          f'| OPEN-DECODE-ACK | Masked decode | ACK alias range unknown | Inspect active address mask | {state} |\n| OPEN-RUN | 未执行', 1))
        result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
        assert (result['ok'] if expected is None else any(issue.get('rule') == expected for issue in result['observed'])), result


@pytest.mark.skipif(not shutil.which("verilator"), reason="Verilator is optional for the teaching RTL simulation")
@pytest.mark.parametrize('peripheral_example,bench_name', [(('EventLatch','peripheral_example.md'),'PeripheralCheck'),
                         (('ByteCounter','counter_example.md'),'CounterCheck')], indirect=['peripheral_example'])
def test_peripheral_access_and_configuration_traces(tmp_path, peripheral_example, bench_name):
    """Replay the published scenarios on the very RTL shown to document authors."""
    source, _, _ = peripheral_example
    bench = Path(__file__).parent / 'fixtures' / f'{bench_name}.sv'
    build = tmp_path / "build"
    subprocess.run(["verilator", "--binary", "--timing", "-j", "2", "--top-module", bench_name,
                    "--Mdir", str(build), str(source), str(bench)], check=True, capture_output=True, text=True)
    subprocess.run([str(build / f'V{bench_name}')], cwd=tmp_path, check=True)
