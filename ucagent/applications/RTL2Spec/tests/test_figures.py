"""Exercise actual diagram sources, their evidence and portable rendering."""

import hashlib
import json
import shutil
from pathlib import Path
from xml.etree import ElementTree as XML

import pytest

from rtl2spec import architecture
from rtl2spec.documents import GUIDES, diagram_paths, markdown_tokens
from rtl2spec.contracts import check_figure_gaps, tables_by_section
from rtl2spec.figures import atlas, check_plan, design_figures, export_enabled, flowchart, timing_rows, update_diagrams
from rtl2spec.sketches import reference_sketches
from ucagent.util.config import Config


DESIGN = (Path(__file__).parent/'fixtures/Sbuffer_design_document_zh.md').read_text()
CAPTION = next(line for line in DESIGN.splitlines() if line.startswith('[图 1 '))
FIGURE_ROW = next(line for line in DESIGN.splitlines() if line.startswith('| 图 1 '))


HANDOFF = '''
## 补图需求

| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 跨域撤销采样图 | OPEN-DOMAIN | DUT 看不到接收时钟 | 同配置顶层连线和采样时钟约束 | 对齐两时钟并标出接收端实际采纳撤销的沿 |
'''

SKETCH = '''```rtl-sketch
参考草图（未核验，非实测）｜OPEN-DOMAIN｜跨域撤销采样图
已知：输出观察点 [E-RTL-01] ┄?→ 待核：接收端如何采样？
待核：哪个时钟域发出请求？ ┄?→ 待核：哪个接收域先观察到取消？
```
'''
REGISTRY = '''
### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| OPEN-DOMAIN | 未知跨域采样 | 延迟 | 核验域约束 | Open |

### 证据索引

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| E-RTL-01 | RTL | top.sv:1 | config | 输出观察点 |
'''


@pytest.mark.parametrize('status', ['Open', 'Deferred'])
def test_handoff_sketch_has_editable_source_and_separate_svg(status, monkeypatch):
    errors = []
    check_figure_gaps(tables_by_section(HANDOFF), {'OPEN-DOMAIN': status}, lambda *issue: errors.append(issue))
    assert not errors
    text = HANDOFF + '\n' + SKETCH
    plan = REGISTRY.replace('| Open |', f'| {status} |')
    assert design_figures(text, markdown_tokens(text), plan) == []
    monkeypatch.setattr(shutil, 'which', lambda name: None)
    files = atlas(text, plan)
    prefix = 'figures/sketches/01-OPEN-DOMAIN'
    assert set(files) == {'figures/README.md', prefix+'.txt', prefix+'.svg'}
    assert files[prefix+'.txt'].decode() == SKETCH.split('\n', 1)[1].removesuffix('```\n')
    svg = XML.fromstring(files[prefix+'.svg'])
    assert svg.tag.endswith('}svg') and svg.findall('.//{*}path')
    for label in ('OPEN-DOMAIN', 'E-RTL-01', '接收端如何采样', '未核验，非实测'):
        assert label in ''.join(svg.itertext())
    assert 'sketches/01-OPEN-DOMAIN.svg' in files['figures/README.md'].decode()


@pytest.mark.parametrize('body', [
    HANDOFF, SKETCH, HANDOFF + '\n### 错位\n\n' + SKETCH,
    HANDOFF + SKETCH + '\n' + SKETCH,
    HANDOFF + SKETCH.replace('OPEN-DOMAIN', 'OPEN-WRONG'),
    HANDOFF + SKETCH.replace('跨域撤销采样图', '其他视图'),
    HANDOFF + SKETCH.replace('E-RTL-01', 'E-MISSING'),
    HANDOFF + SKETCH.replace('未核验，非实测', '实测波形'),
    HANDOFF + SKETCH.replace('┄?→', '-->'),
    HANDOFF + SKETCH.replace('接收端如何采样？', '接收端在T5一定采样'),
    HANDOFF + SKETCH.replace('```rtl-sketch', '```text'),
    HANDOFF + SKETCH.replace('```rtl-sketch', '```rtl-sketch extra'),
])
def test_sketch_must_be_local_distinct_and_traceable(body):
    with pytest.raises(ValueError):
        reference_sketches(body, markdown_tokens(body), REGISTRY)


def test_two_gaps_sharing_an_open_item_need_two_matching_diagrams():
    table = HANDOFF + HANDOFF.splitlines()[-1].replace('跨域撤销采样图', '另一个观测点') + '\n\n'
    other = SKETCH.replace('跨域撤销采样图', '另一个观测点')
    text = table + SKETCH + '\n' + other
    assert len(reference_sketches(text, markdown_tokens(text), REGISTRY)) == 2
    for text, plan in ((table + other + '\n' + SKETCH, REGISTRY), (table + SKETCH, REGISTRY),
                       (HANDOFF + SKETCH, REGISTRY.replace('| Open |', '| Closed |'))):
        with pytest.raises(ValueError):
            reference_sketches(text, markdown_tokens(text), plan)


def test_plan_can_only_refer_to_the_open_dependency():
    check_plan(markdown_tokens('待取得 OPEN-DOMAIN 的采样资料'), [])
    with pytest.raises(ValueError, match='OPEN-'):
        check_plan(markdown_tokens(SKETCH), [])


@pytest.mark.parametrize('original,replacement,status', [
    ('补图需求', '功能说明', 'Open'), ('缺少的输入', '其他', 'Open'),
    ('接收时钟', '接收时钟', 'Closed'), ('OPEN-DOMAIN', 'OPEN-UNDEFINED', 'Open'),
    ('跨域撤销采样图', 'FIG-DOMAIN', 'Open'), ('同配置顶层连线和采样时钟约束', '', 'Open'),
    ('DUT 看不到接收时钟', 'AI不方便生成', 'Open'), ('对齐两时钟并标出接收端实际采纳撤销的沿', '待专家补齐', 'Open'),
])
def test_expert_handoff_needs_local_actionable_fields(original, replacement, status):
    errors = []
    check_figure_gaps(tables_by_section(HANDOFF.replace(original, replacement)), {'OPEN-DOMAIN': status}, lambda *issue: errors.append(issue))
    assert errors and errors[0][0] == 'FIGURE_GAP'


@pytest.mark.parametrize('replacement', [
    '', CAPTION.replace('#图示依据', '#行为依据'), CAPTION.replace('图 1', '图 2'),
    CAPTION.replace('组合转发', '其他图名'), CAPTION + ' E-RTL-01', CAPTION + '｜依据：P-FORWARD',
    CAPTION + '长' * 60, CAPTION + '\n\n' + CAPTION, CAPTION + '\n依据：P-FORWARD',
])
def test_caption_is_a_single_short_linked_takeaway(replacement):
    text = DESIGN.replace(CAPTION, replacement)
    with pytest.raises(ValueError):
        design_figures(text, markdown_tokens(text), REGISTRY)


@pytest.mark.parametrize('replacement', [
    '', FIGURE_ROW.replace('P-FORWARD', 'P-ABSENT'), FIGURE_ROW.replace('E-RTL-01', 'E-ABSENT'),
    FIGURE_ROW.replace('E-RTL-01', 'E-RTL-01、E-RTL-01'), FIGURE_ROW.replace('输入组合传播稳定后', '-'),
    FIGURE_ROW.replace('图 1', '图 2'), FIGURE_ROW.replace('FIG-FORWARD', 'invalid'),
    FIGURE_ROW + '\n' + FIGURE_ROW,
])
def test_figure_appendix_must_match_the_caption_behavior_and_evidence(replacement):
    text = DESIGN.replace(FIGURE_ROW, replacement)
    with pytest.raises(ValueError, match='图示依据'):
        design_figures(text, markdown_tokens(text), REGISTRY)


def test_verification_plan_references_design_only():
    figures = design_figures(DESIGN, markdown_tokens(DESIGN), REGISTRY)
    check_plan(markdown_tokens('用 FIG-FORWARD 检查稳定后的输出。'), figures)
    with pytest.raises(ValueError, match='undefined'):
        check_plan(markdown_tokens('FIG-MISSING'), figures)
    with pytest.raises(ValueError, match='keep the figure'):
        check_plan(markdown_tokens('```wavedrom\n{}\n```'), figures)


@pytest.mark.parametrize('source', ['![图](local.svg)', '<svg><text>波形</text></svg>', '<img src="other.svg">',
                                     '```mermaid extra\nflowchart LR\nA --> B\n```'])
def test_figures_cannot_bypass_export_via_embedding(source):
    with pytest.raises(ValueError):
        design_figures(source, markdown_tokens(source), REGISTRY)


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
def test_timing_svg_needs_no_external_renderer(tmp_path, monkeypatch, kind, data, expected):
    monkeypatch.setattr(shutil, 'which', lambda name: None)
    before, tail = DESIGN.split('```mermaid\n'); _, after = tail.split('```', 1)
    text = before + f'```{kind}\n{json.dumps(data,ensure_ascii=False)}\n```' + after
    files = atlas(text, REGISTRY)
    rendered = update_diagrams(tmp_path, text, REGISTRY)
    assert (tmp_path/'diagrams/01.svg').read_bytes() == files['figures/FIG-FORWARD.svg']
    assert rendered.index('![图 1 ') < rendered.index('<details>') < rendered.index(f'```{kind}') < rendered.index('</details>')
    svg = XML.fromstring(files['figures/FIG-FORWARD.svg'])
    assert svg.tag.endswith('}svg') and expected in ''.join(svg.itertext())
    labels = ''.join(svg.itertext())
    assert '组合转发' in labels and labels.count('非实测') == 1
    index = files['figures/README.md'].decode()
    assert 'FIG-FORWARD.svg' in index and CAPTION.split(') ')[1] in index
    visible = ''.join(child.content for token in markdown_tokens(index) for child in token.children or [])
    for hidden in ('FIG-FORWARD', 'P-FORWARD', 'E-RTL-01', '条件：', '结论：', '依据：'):
        assert hidden not in labels and hidden not in visible
    assert {name.rsplit('.',1)[-1] for name in files} == {'json','svg','md'}


@pytest.fixture
def location_map(tmp_path, monkeypatch):
    """Exercise the guide's actual map fence with a miniature, pinned draw.io asset."""
    checkout = tmp_path/'third_party/XiangShan'
    image = checkout/architecture.IMAGE
    image.parent.mkdir(parents=True)
    image.write_text('<svg xmlns="http://www.w3.org/2000/svg" content="editor metadata">'
                     '<switch><foreignObject/><image id="label"/></switch></svg>')
    license_file = checkout/'LICENSE'
    license_file.write_text('License text')
    monkeypatch.setattr(architecture, 'IMAGE_SHA256', hashlib.sha256(image.read_bytes()).hexdigest())
    monkeypatch.setattr(architecture, 'LICENSE_SHA256', hashlib.sha256(license_file.read_bytes()).hexdigest())
    guide = (GUIDES/'xiangshan_input_guide.md').read_text()
    assert all(f'`{key}`' in guide for key in architecture.REGIONS)
    block = next(token.content for token in markdown_tokens(guide) if token.info == 'markdown')
    before, tail = DESIGN.split('```mermaid\n')
    text = before + tail.split(CAPTION)[1]
    text = text.replace('# 功能说明', '## 系统位置\n\n查看[底图](#参考资料)。\n\n'+block+'\n\n# 功能说明')
    text = text.replace('图 1 组合转发', '图 1 CtrlBlock 在香山核中的位置').replace('Sbuffer', 'CtrlBlock')
    commit = 'a'*40
    url = f'https://github.com/OpenXiangShan/XiangShan/blob/{commit}/{architecture.IMAGE}'
    text = text.replace('## 端口明细', f'## 参考资料\n\n[项目原图]({url})仅用于定位。\n\n## 端口明细')
    return text, {'root': tmp_path, 'manifest': {'module': 'CtrlBlock', 'xiangshan_commit': commit}}


def test_location_map_is_offline_and_bound_to_the_document(tmp_path, location_map, monkeypatch):
    """Render a numbered overlay without dot; export and validate precisely the same diagram."""
    monkeypatch.setattr(shutil, 'which', lambda name: None)
    text, context = location_map
    folder = tmp_path/'reports/custom'
    folder.mkdir(parents=True)
    rendered = update_diagrams(folder, text, REGISTRY, **context)
    path = folder/'CtrlBlock_design_document_zh.md'
    path.write_text(rendered)
    image = folder/'diagrams/01.svg'
    assert diagram_paths(path) == [image]
    assert update_diagrams(folder, rendered, REGISTRY, check=True, **context) == rendered
    assert atlas(rendered, REGISTRY, include_formal=False, **context) == {}
    files = atlas(rendered, REGISTRY, **context)
    assert files['figures/FIG-FORWARD.svg'] == image.read_bytes()
    assert json.loads(files['figures/FIG-FORWARD.arch.json'])['regions'] == ['decode', 'rename-dispatch', 'rob']
    svg = image.read_text()
    assert all(term in svg for term in ('CtrlBlock', '昆明湖 V2', '1  译码', '2  重命名与派发', '3  重排序缓冲区',
                                        'License text', 'id="label"'))
    assert all(term not in svg for term in ('foreignObject', 'editor metadata', 'RTL 推导，非实测'))
    assert len(XML.fromstring(svg).findall('.//{*}circle')) == 3
    with pytest.raises(ValueError, match='01.svg'):
        update_diagrams(folder, rendered.replace('"decode"', '"ifu"'), REGISTRY, check=True, **context)


@pytest.mark.parametrize('old,new,reason', [
    ('## 系统位置', '## 微架构与分工', '系统位置'),
    ('## 参考资料', '## 其他资料', '参考资料'),
    ('a'*40, 'kunminghu-v3', '参考资料'),
    ('"CtrlBlock"', '"OtherBlock"', '当前目标'),
    ('"decode"', '"rob"', 'regions'),
    ('"decode"', '"../source.svg"', 'regions'),
    ('"decode"', '[0,0,1,1]', 'regions'),
    ('"regions":', '"url":"https://example.org","regions":', '仅填'),
    ('["decode","rename-dispatch","rob"]', '[]', 'regions'),
])
def test_location_map_rejects_inconsistent_or_unsafe_input(tmp_path, location_map, old, new, reason):
    """Restrict author input to the target, a published source and known regions."""
    text, context = location_map
    with pytest.raises(ValueError, match=reason):
        update_diagrams(tmp_path, text.replace(old, new), REGISTRY, **context)
    assert not (tmp_path/'diagrams').exists()


def test_location_map_never_loads_an_unverified_checkout_image(tmp_path, location_map):
    """Neither a generic workflow nor a changed image may supply a base map."""
    text, context = location_map
    with pytest.raises(ValueError, match='香山工作区'):
        update_diagrams(tmp_path, text, REGISTRY, root=tmp_path, manifest={'module': 'CtrlBlock'})
    image = tmp_path/'third_party/XiangShan'/architecture.IMAGE
    image.write_text('<svg><script/></svg>')
    with pytest.raises(ValueError, match='mermaid'):
        update_diagrams(tmp_path, text, REGISTRY, **context)
    assert not (tmp_path/'diagrams').exists()


def test_checkout_map_requires_a_located_target_or_an_open_gap(tmp_path, location_map):
    """Accept a verified redraw or an unresolved position, not an unrelated diagram."""
    text, context = location_map
    before, tail = text.split('```xiangshan-arch\n')
    redraw = before + '```mermaid\nflowchart LR\nFE[前端] --> CTRL[目标模块 CtrlBlock]\n```' + tail.split('```', 1)[1]
    assert 'diagrams/01.svg' in update_diagrams(tmp_path, redraw, REGISTRY, **context)
    for missing in (DESIGN, redraw.replace('目标模块 CtrlBlock', 'CtrlBlockOther')):
        with pytest.raises(ValueError, match='系统位置'):
            design_figures(missing, markdown_tokens(missing), REGISTRY, **context)
    gap = DESIGN.replace('# 功能说明', '## 系统位置\n\n缺少父模块接线，见 OPEN-LOCATION。\n\n# 功能说明')
    plan = REGISTRY.replace('OPEN-DOMAIN', 'OPEN-LOCATION')
    assert design_figures(gap, markdown_tokens(gap), plan, **context)
    with pytest.raises(ValueError, match='OPEN-LOCATION'):
        design_figures(gap, markdown_tokens(gap), plan.replace('| Open |', '| Closed |'), **context)


def test_inline_graph_is_rendered_without_dot_and_preserves_source(tmp_path, monkeypatch):
    """Generate one standard image in the Markdown, with an editable source and a bounded local path."""
    monkeypatch.setattr(shutil, 'which', lambda name: None)
    design = update_diagrams(tmp_path, DESIGN, REGISTRY)
    assert update_diagrams(tmp_path, design, REGISTRY) == design
    assert update_diagrams(tmp_path, design, REGISTRY, check=True) == design
    images = [child for token in markdown_tokens(design) for child in token.children or [] if child.type == 'image']
    assert [item.attrGet('src') for item in images] == ['diagrams/01.svg']
    drawing = XML.parse(tmp_path/'diagrams/01.svg').getroot()
    assert all(int(drawing.get(key)) > 100 for key in ('width', 'height'))
    assert drawing.findall('.//{*}path') and '输入数据' in ''.join(drawing.itertext())
    for path in ('../outside.svg', 'https://invalid.example/image', 'diagrams/02.svg'):
        with pytest.raises(ValueError):
            update_diagrams(tmp_path, design.replace('diagrams/01.svg', path), REGISTRY, check=True)


@pytest.mark.parametrize('failure', ['missing', 'edited', 'source', 'symlink'])
def test_inline_preview_rejects_mismatches_without_repair_on_check(tmp_path, failure):
    """Check fails closed; only metadata may rewrite the generated asset."""
    design = update_diagrams(tmp_path, DESIGN, REGISTRY)
    path = tmp_path/'diagrams/01.svg'
    if failure == 'source':
        design = design.replace('IN[输入数据]', 'IN[输入字节]')
    elif failure == 'edited':
        path.write_text('not an SVG')
    else:
        path.unlink()
        if failure == 'symlink':
            path.symlink_to(tmp_path/'unrelated')
            with pytest.raises(ValueError, match='symlink'):
                update_diagrams(tmp_path, design, REGISTRY)
    with pytest.raises(ValueError, match='metadata'):
        update_diagrams(tmp_path, design, REGISTRY, check=True)
    if failure in {'missing', 'symlink'}:
        assert not path.exists()


@pytest.mark.parametrize('newline', ['\n', '\r\n'])
def test_adjacent_fence_keeps_image_and_caption_in_separate_blocks(tmp_path, newline):
    """A valid tight fence must not turn the next caption into hidden HTML or join the preceding prose."""
    draft = DESIGN.replace('\n\n```mermaid', '\n```mermaid').replace('```\n\n[图', '```\n[图').replace('\n', newline)
    rendered = update_diagrams(tmp_path, draft, REGISTRY)
    assert update_diagrams(tmp_path, rendered, REGISTRY, check=True) == rendered
    assert f'</details>{newline}{newline}{CAPTION}' in rendered


def test_export_setting_requires_resolved_boolean():
    for flag in (False, True):
        assert export_enabled(Config({'runtime_options': {'rtl2spec_export_figures': flag}})) is flag
    with pytest.raises(ValueError, match='boolean'):
        export_enabled(Config({'runtime_options': {'rtl2spec_export_figures': 'true'}}))
    assert list(atlas('简单直连，无需图解。', '')) == ['figures/README.md']


@pytest.mark.parametrize('wave,data', [('=.', []), ('==', ['0']), ('1=', ['A']), ('=.', ['<svg>']),
                                       ('==', ['A', 3]), ('01', ['off']), ('=.', ['a'*25])])
def test_bus_data_must_match_explicit_slots(wave, data):
    with pytest.raises(ValueError):
        timing_rows('wavedrom', json.dumps({'signal': [{'name': '总线', 'wave': wave, 'data': data}]}))


def test_atlas_exports_only_figures_and_links_to_the_signed_design():
    before, tail = DESIGN.split('```mermaid\n')
    _, after = tail.split('```', 1)
    text = before + '''```wavedrom
{"signal":[{"name":"数据","wave":"x=.-z","data":["0x3F"]},{"name":"阶段","wave":"=.=..","data":["等待","处理"]}]}
```''' + after
    text = text.replace('# 接口描述、时钟与复位', '''```rtl-events
{"events":[["获准沿","接收端","消费"]]}
```

[图 2 接收时机](#图示依据) 接收端在获准沿消费数据。

# 接口描述、时钟与复位''')
    text = text.replace(FIGURE_ROW, FIGURE_ROW + '\n| 图 2 接收时机 | FIG-ACCEPT | 获准 | P-FORWARD | E-RTL-01 |')
    duplicate = text.replace('FIG-ACCEPT', 'FIG-FORWARD')
    with pytest.raises(ValueError, match='唯一'):
        design_figures(duplicate, markdown_tokens(duplicate), REGISTRY)
    path = 'nested/review run/Sbuffer_design_document_zh.md'
    assert atlas(text, REGISTRY, include_formal=False, design_path=path) == {}
    files = atlas(text, REGISTRY, design_path=path)
    assert set(files) == {'figures/README.md', 'figures/FIG-FORWARD.svg', 'figures/FIG-FORWARD.wave.json',
                          'figures/FIG-ACCEPT.svg', 'figures/FIG-ACCEPT.events.json'}
    index = files['figures/README.md'].decode()
    assert '[图 2](../nested/review%20run/Sbuffer_design_document_zh.md#图示依据) 接收端在获准沿消费数据。' in index
    for figure in ('FIG-FORWARD', 'FIG-ACCEPT'):
        assert f'({figure}.svg)' in index
    svg = ''.join(XML.fromstring(files['figures/FIG-FORWARD.svg']).itertext())
    assert svg.count('0x3F') == 2 and svg.count('处理') == 3
