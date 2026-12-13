"""Exercise actual diagram sources, their evidence and portable rendering."""

import json
import shutil
from pathlib import Path
from xml.etree import ElementTree as XML

import pytest

from rtl2spec.documents import markdown_tokens
from rtl2spec.contracts import check_figure_gaps, tables_by_section
from rtl2spec.figures import atlas, check_plan, design_figures, export_enabled, flowchart, timing_rows
from ucagent.util.config import Config


DESIGN = (Path(__file__).parent/'fixtures/Sbuffer_design_document_zh.md').read_text()
CAPTION = next(line for line in DESIGN.splitlines() if line.startswith('FIG-FORWARD｜'))


HANDOFF = '''
### 时序与状态

| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 跨域撤销采样图 | OPEN-DOMAIN | DUT 看不到接收时钟 | 同配置顶层连线和采样时钟约束 | 对齐两时钟并标出接收端实际采纳撤销的沿 |
'''


@pytest.mark.parametrize('status', ['Open', 'Deferred'])
def test_expert_handoff_is_not_a_figure(status):
    errors = []
    check_figure_gaps(tables_by_section(HANDOFF), {'OPEN-DOMAIN': status}, lambda *issue: errors.append(issue))
    assert not errors
    assert design_figures(HANDOFF, markdown_tokens(HANDOFF)) == []
    assert list(atlas(HANDOFF)) == ['figures/README.md']


@pytest.mark.parametrize('original,replacement,status', [
    ('时序与状态', '开放项', 'Open'), ('缺少的输入', '其他', 'Open'),
    ('接收时钟', '接收时钟', 'Closed'), ('OPEN-DOMAIN', 'OPEN-UNDEFINED', 'Open'),
    ('跨域撤销采样图', 'FIG-DOMAIN', 'Open'), ('同配置顶层连线和采样时钟约束', '', 'Open'),
    ('DUT 看不到接收时钟', 'AI不方便生成', 'Open'), ('对齐两时钟并标出接收端实际采纳撤销的沿', '待专家补齐', 'Open'),
])
def test_expert_handoff_needs_local_actionable_fields(original, replacement, status):
    errors = []
    check_figure_gaps(tables_by_section(HANDOFF.replace(original, replacement)), {'OPEN-DOMAIN': status}, lambda *issue: errors.append(issue))
    assert errors and errors[0][0] == 'FIGURE_GAP'


@pytest.mark.parametrize('replacement', ['', CAPTION.replace('P-FORWARD','P-ABSENT'),
                                          CAPTION.replace('E-RTL-01','E-ABSENT')])
def test_caption_must_address_actual_behavior_and_evidence(replacement):
    text = DESIGN.replace(CAPTION, replacement)
    with pytest.raises(ValueError):
        design_figures(text, markdown_tokens(text))


def test_verification_plan_references_design_only():
    figures = design_figures(DESIGN, markdown_tokens(DESIGN))
    check_plan(markdown_tokens('用 FIG-FORWARD 检查稳定后的输出。'), figures)
    with pytest.raises(ValueError, match='undefined'):
        check_plan(markdown_tokens('FIG-MISSING'), figures)
    with pytest.raises(ValueError, match='keep the figure'):
        check_plan(markdown_tokens('```wavedrom\n{}\n```'), figures)


@pytest.mark.parametrize('source', ['![图](local.svg)', '<svg><text>波形</text></svg>', '<img src="other.svg">',
                                     '```mermaid extra\nflowchart LR\nA --> B\n```'])
def test_figures_cannot_bypass_export_via_embedding(source):
    with pytest.raises(ValueError):
        design_figures(source, markdown_tokens(source))


@pytest.mark.parametrize('source', ['A[恶意<script>] --> B', 'click A "https://example.org"',
                                     'A --> B --> C', '%%{init: {}}%%', 'A --> B\nA[二] --> B\nA[三] --> C'])
def test_unsupported_flowchart_fails_before_render(source):
    with pytest.raises(ValueError):
        flowchart('flowchart LR\n'+source)


@pytest.mark.parametrize('source', [{'events': [['T2','A','二'],['T1','B','一']]}, {'signal': []},
    {'signal': [{'name':'a','wave':'.1'}]}, {'signal': [{'name':'A','wave':'0'},{'name':'B','wave':'10'}]},
    {'signal': [{'name':'a','wave':'0'}], 'config': {'skin':'external'}}])
def test_invalid_timing_data_fails(source):
    with pytest.raises(ValueError):
        timing_rows('rtl-events' if 'events' in source else 'wavedrom',json.dumps(source))


@pytest.mark.parametrize('kind,data,expected', [
    ('rtl-events', {'events':[['T0','ROB','冲刷'],['T5','FTQ','重定向']]}, '圆点'),
    ('rtl-events', {'events':[['T0','入口','请求'],['首次获准沿','出口','完成']]}, '行距'),
    ('wavedrom', {'signal':[{'name':'输出','wave':'x.01'}]}, '电平未知'),
])
def test_timing_svg_needs_no_external_renderer(monkeypatch, kind, data, expected):
    monkeypatch.setattr(shutil, 'which', lambda name: None)
    before, tail = DESIGN.split('```mermaid\n'); _, after = tail.split('```', 1)
    text = before + f'```{kind}\n{json.dumps(data,ensure_ascii=False)}\n```' + after
    files = atlas(text)
    svg = XML.fromstring(files['figures/FIG-FORWARD.svg'])
    assert svg.tag.endswith('}svg') and expected in ''.join(svg.itertext())
    assert CAPTION.split('｜')[1] in ''.join(svg.itertext()) and 'E-RTL-01' in ''.join(svg.itertext())
    assert 'FIG-FORWARD.svg' in files['figures/README.md'].decode()
    assert {name.rsplit('.',1)[-1] for name in files} == {'json','svg','md'}


def test_export_setting_requires_resolved_boolean():
    for flag in (False, True):
        assert export_enabled(Config({'runtime_options': {'rtl2spec_export_figures': flag}})) is flag
    with pytest.raises(ValueError, match='boolean'):
        export_enabled(Config({'runtime_options': {'rtl2spec_export_figures': 'true'}}))
    assert list(atlas('简单直连，无需图解。')) == ['figures/README.md']
