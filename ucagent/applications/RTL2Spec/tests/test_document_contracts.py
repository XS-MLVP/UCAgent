"""Regress metadata isolation and exact interface mapping with captured inputs."""

import json

import pytest

from conftest import RTL, draft, fixture_model
from rtl2spec.contracts import validate_contract
from rtl2spec.documents import GUIDES, QUALITY_TEMPLATE, TEMPLATE, document_sections, artifact_paths, generate_port_scaffold, markdown_tokens, update_metadata
from rtl2spec.generic_evidence import generate_generic, record_generic_related_sources, validate_generic_evidence
from rtl2spec.review import prepare_review
from rtl2spec.validation import validate, validate_ports, validate_quality_report


@pytest.fixture
def documents(tmp_path):
    """Capture independent top/helper digests before drafting a complete document."""
    source = tmp_path / "inputs/Sbuffer"
    source.mkdir(parents=True)
    (source / "top.sv").write_text(RTL)
    (source / "helper.sv").write_text("module helper(input wire clk); endmodule\n")
    generate_generic(tmp_path, "Sbuffer", "Generic")
    record_generic_related_sources(tmp_path, "Sbuffer", "Generic", ["helper.sv"])
    draft(tmp_path)
    return tmp_path


def test_generated_plan_reports_the_changed_line(documents):
    _, plan, _ = artifact_paths(documents, 'Sbuffer')
    plan.write_text(plan.read_text().replace('验证计划', '错误计划', 1))
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'] and f'{plan.name}:2' in result['error']


def test_metadata_preserves_other_hashes_and_three_column_tables(documents):
    """Metadata updates one value cell and each registered source's own digest only."""
    design, _, report = artifact_paths(documents, "Sbuffer")
    manifest, _ = validate_generic_evidence(documents, "Sbuffer", "Generic")
    source = manifest["related_sources"][0]
    foreign = "a" * 64
    original = design.read_text()
    original += f"\nUnrelated source SHA-256 `{foreign}`.\n"
    original += f"\n| ID | Type | Path | Digest | Use |\n| --- | --- | --- | --- | --- |\n| `{source['evidence_id']}` | Related source | `{source['path']}:1` | SHA-256 `{foreign}` / Generic | helper |\n"
    design.write_text(original)
    report.write_text("\n# Review\n\n| Item | Status | Value |\n| --- | --- | --- |\n| 生成日期 | Pass | 2000-01-01 |\n| 适用配置 | Pass | `Wrong` |\n")
    update_metadata(documents, "Sbuffer", "Generic", generic=True)
    assert f"Unrelated source SHA-256 `{foreign}`." in design.read_text()
    assert f"SHA-256 `{source['sha256']}` / Generic" in design.read_text()
    assert "| 生成日期 | Pass | " in report.read_text()
    assert "| 适用配置 | Pass | `Generic` |" in report.read_text()
    before = [p.read_bytes() for p in (design, report)]
    update_metadata(documents, "Sbuffer", "Generic", generic=True)
    assert [p.read_bytes() for p in (design, report)] == before


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "extra", "direction", "width", "fenced"])
def test_exact_port_contract_rejects_invalid_mappings(documents, mutation):
    """Missing, duplicate, invented and incorrectly typed ports cannot pass."""
    design, _, _ = artifact_paths(documents, "Sbuffer")
    text = design.read_text()
    _, ports = validate_generic_evidence(documents, "Sbuffer", "Generic")
    row = next(line for line in text.splitlines() if line.startswith('| `io_data`'))
    replacement = {
        "missing": "", "duplicate": row + "\n" + row,
        "extra": row.replace("`io_data`", "`invented`"),
        "direction": row.replace("I | 8", "O | 8"), "width": row.replace("I | 8", "I | 9"),
        "fenced": "\n```markdown\n\n" + row + "\n```\n",
    }[mutation]
    assert validate_ports(text.replace(row, replacement), ports)


def test_logical_clock_alias_is_not_an_rtl_port(documents):
    """Only the exact interface column defines mappings; prose names stay logical."""
    design, _, _ = artifact_paths(documents, "Sbuffer")
    _, ports = validate_generic_evidence(documents, "Sbuffer", "Generic")
    text = design.read_text().replace("`clock`", "`clk`").replace("`reset`", "`rst_n`")
    for port in ports:
        port["name"] = {"clock": "clk", "reset": "rst_n"}.get(port["name"], port["name"])
    text += "\nLogical `clock` and `reset` denote abstract controls.\n"
    assert validate_ports(text, ports) == []


def test_port_scaffold_contains_exact_facts(documents):
    """The generated table preserves ordering and exact widths for model annotation."""
    path = generate_port_scaffold(documents, "Sbuffer", "Generic", generic=True)
    text = path.read_text()
    _, ports = validate_generic_evidence(documents, "Sbuffer", "Generic")
    for port in ports:
        assert f"`{port['name']}`" in text
    assert "`I` | `8`" in text and "`O` | `8`" in text
    assert "| 方向 | 位宽 | 时钟域 |" in text
    assert "inputs/Sbuffer/top.sv:5" in text


def test_declared_figure_count_must_exclude_expert_handoffs(documents):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    text = design.read_text().replace('# 附录', '[待核问题](#补图需求)\n\n# 附录')
    text = text.replace('## 端口明细', '''## 补图需求

| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 复位场景见证轨迹 | OPEN-FORMAL-01 | 未运行形式化，RTL 推导不是见证 | 带复位约束的覆盖运行记录 | 专家核对采样条件、标出覆盖事件并附可重放轨迹 |

```rtl-sketch
参考草图（未核验，非实测）｜OPEN-FORMAL-01｜复位场景见证轨迹
已知：输入组合转发到输出 [E-RTL-01] ┄?→ 待核：覆盖见证在何时采样？
```

## 端口明细''')
    design.write_text(text)
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    text = design.read_text()
    assert validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)['ok']
    start = text.index('![未核验参考草图')
    design.write_text(text[:start] + text[text.index('</details>', start)+10:])
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'] and any('rtl-sketch' in issue.get('error', '') for issue in result['observed'])
    design.write_text(text)
    plan = artifact_paths(documents, 'Sbuffer')[0]
    plan.write_text(plan.read_text().replace('| 设计图数 | 1 |', '| 设计图数 | 2 |'))
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'] and any(issue.get('rule') == 'FIGURE_COUNT' for issue in result['observed'])


@pytest.mark.parametrize('before,after,rule', [
    ('| 软件配置 | None |', '| 软件配置 | Present |', 'SOFTWARE_CONFIG'),
    ('| 关键时序 | None |', '| 关键时序 | BEH-FORWARD |', 'TIMING_FIGURE'),
    ('无采样边沿或事务顺序，E-RTL-01', 'E-RTL-01', 'DESIGN_SCOPE'),
])
def test_plan_decisions_require_matching_design_content(documents, before, after, rule):
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    plan = artifact_paths(documents, 'Sbuffer')[0]
    plan.write_text(plan.read_text().replace(before, after))
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert any(issue.get('rule') == rule for issue in result['observed']), result


@pytest.mark.parametrize('start,end,replacement,rule', [
    ('# 概览', '## 术语与缩写', '无。', 'REQUIRED_PROSE'),
    ('# 功能说明', '## 数据通路', '- 组合转发。', 'REQUIRED_PROSE'),
    ('# 功能说明', '## 数据通路', '- 组合转发。\n\n输入直达输出。', 'REQUIRED_PROSE'),
    ('# 功能说明', '## 数据通路', '输入直达输出。', 'FEATURE_LIST'),
    ('# 功能说明', '## 数据通路', '输入直达输出。\n\n- 暂无', 'FEATURE_LIST'),
    ('**时序与结果**', '```mermaid', '：', 'BEHAVIOR_FIELD'),
    ('# 接口描述、时钟与复位', '# 附录', 'N/A', 'REQUIRED_PROSE'),
], ids=['overview', 'list-only', 'list-first', 'no-features', 'placeholder', 'missing-timing', 'interfaces'])
def test_design_requires_explanation_before_details(documents, start, end, replacement, rule):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    text = design.read_text()
    design.write_text(text[:text.index(start) + len(start)] + '\n\n' + replacement + '\n\n' + text[text.index(end):])
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert any(issue.get('rule') == rule for issue in result['observed']), result


@pytest.mark.parametrize('title', ['功能和特性描述', '接口和数据流'])
@pytest.mark.parametrize('replacement', [
    '', 'N/A', '> 仅引用说明。', '```text\n示例\n```', '[见附录](#接口分组)',
    '![接口图](example.svg)', '- BEH-FORWARD、E-RTL-01',
])
def test_component_subsections_need_their_own_explanation(documents, title, replacement):
    design, plan, report = artifact_paths(documents, 'Sbuffer')
    manifest, ports = validate_generic_evidence(documents, 'Sbuffer', 'Generic')
    text = design.read_text()
    chapter = '# 接口描述、时钟与复位'
    block = text[text.index('## 数据通路'):text.index(chapter)]
    second = block.replace('数据通路', '控制通路').replace('BEH-FORWARD', 'BEH-CONTROL')
    begin = second.index('### ' + title) + len('### ' + title)
    second = second[:begin] + '\n\n' + replacement + '\n\n' + second[second.index('#', begin):]
    issues = validate_contract(documents, 'Sbuffer', manifest, ports, text.replace(chapter, second + chapter),
                               report.read_text(), 'outputs')
    missing = [issue for issue in issues if issue['rule'] == 'REQUIRED_PROSE']
    assert len(missing) == 1 and f'控制通路 / {title}' in missing[0]['error']


def test_component_features_and_interfaces_can_use_lists(documents):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    text = design.read_text().replace('这条通路不缓存', '- 这条通路不缓存').replace('上游驱动 `input.data`', '1. 上游驱动 `input.data`')
    design.write_text(text)
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result


@pytest.mark.parametrize('title', ['Corner Case', '性能指标要求'])
def test_optional_design_chapters_cannot_be_empty(documents, title):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    design.write_text(design.read_text().replace('# 附录', f'# {title}\n\n不适用。\n\n# 附录'))
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert any(issue.get('rule') == 'REQUIRED_PROSE' and title in issue['error'] for issue in result['observed'])


def test_design_title_links_to_its_own_plan(documents):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    design.write_text(design.read_text().replace('[配套验证计划](Sbuffer_verification_plan_zh.md)', '验证计划'))
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert any(issue.get('rule') == 'VERIFICATION_PLAN_LINK' for issue in result['observed'])


def test_runtime_guide_example_satisfies_the_draft_contract(tmp_path):
    """Complete teaching artifacts must pass draft and review against the published RTL."""
    def example(guide_name, language):
        guide = (GUIDES / guide_name).read_text(encoding="utf-8")
        block, = [token.content for token in markdown_tokens(guide) if token.type == "fence" and token.info == language]
        return block
    source = tmp_path / "inputs/ExampleBlock"
    source.mkdir(parents=True)
    (source / "ExampleBlock.sv").write_text(example("design_document_guide.md", "verilog"), encoding="utf-8")
    generate_generic(tmp_path, "ExampleBlock", "DefaultConfig")
    generate_port_scaffold(tmp_path, "ExampleBlock", "DefaultConfig", generic=True)
    design, plan, report = artifact_paths(tmp_path, "ExampleBlock")
    design.write_text(example("design_document_guide.md", "markdown"), encoding="utf-8")
    fixture_model(tmp_path, "ExampleBlock")
    report.write_text(
        example("quality_review_guide.md", "markdown"),
        encoding="utf-8",
    )
    update_metadata(tmp_path, "ExampleBlock", "DefaultConfig", generic=True)
    result = validate(tmp_path, "ExampleBlock", "DefaultConfig", "draft", generic=True)
    assert result["ok"], result
    prepare_review(tmp_path, "ExampleBlock", "DefaultConfig", generic=True)
    path = tmp_path / "outputs/semantic_review.json"
    current = json.loads(path.read_text())
    guide = (GUIDES / "source_review_guide.md").read_text(encoding="utf-8")
    example = json.loads(guide.split("```json\n", 1)[1].split("\n```", 1)[0])
    example["baseline"] = current["baseline"]
    example["behaviors"][0]["fingerprint"] = current["baseline"]["behavior_fingerprints"]["BEH-FORWARD"]
    path.write_text(json.dumps(example), encoding="utf-8")
    result = validate(tmp_path, "ExampleBlock", "DefaultConfig", "review", generic=True)
    assert result["ok"], result


@pytest.mark.parametrize("public_status", [False, True])
def test_public_status_table_keeps_the_existing_structure(documents, public_status):
    """Synthetic public encodings and omitted inapplicable encodings keep draft structure valid."""
    design, _, _ = artifact_paths(documents, "Sbuffer")
    text = design.read_text(encoding="utf-8")
    if public_status:
        header = "| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |"
        table = header + "\n| --- | --- | --- | --- | --- | --- |"
        state = "## 编码、状态与复位\n\n" + table + "\n| `STATE-STATUS` | public response status: OK=0 | response accepted | next response | response invalid during reset | `E-RTL-01` |\n"
        text = text.replace('# 附录', '[状态编码](#编码状态与复位)\n\n# 附录')
        text = text.replace('## 端口明细', state + '\n## 端口明细')
    else:
        assert "编码、状态与复位" not in text
    design.write_text(text, encoding="utf-8")
    update_metadata(documents, "Sbuffer", "Generic", generic=True)
    result = validate(documents, "Sbuffer", "Generic", "draft", generic=True)
    assert result["ok"], result


@pytest.mark.parametrize('original,replacement,rule', [
    ('Combinational Logic', '组合逻辑', 'GLOSSARY'),
    ('输出只取决于当前输入，不需要等待时钟。', 'N/A', 'GLOSSARY'),
    ('[按功能查接口](#接口分组)', '`[按功能查接口](#接口分组)`', 'APPENDIX_LINK'),
    ('(#端口明细)', '(#端口定义)', 'APPENDIX_LINK'),
    ('#证据索引', '#证据', 'APPENDIX_LINK'),
    ('## 行为依据\n\n[查看证据索引](#证据索引)',
     '[证据索引](#证据索引)\n\n## 行为依据', 'APPENDIX_LINK'),
    ('[返回概览](#概览)', '[返回概览](#概况)', 'APPENDIX_LINK'),
    ('# 附录', '[地址](#寄存器明细)\n\n# 附录', 'APPENDIX_LINK'),
    ('# 附录', '| 参数 | 值 |\n| --- | --- |\n| 位宽 | 8 |\n\n# 附录', 'BODY_TABLE'),
    ('| BEH-FORWARD | E-RTL-01 |', '', 'BEHAVIOR_EVIDENCE'),
    ('| BEH-FORWARD | E-RTL-01 |', '| BEH-FORWARD | E-RTL-01 |\n| BEH-FORWARD | E-RTL-01 |', 'BEHAVIOR_EVIDENCE'),
    ('| BEH-FORWARD | E-RTL-01 |', '| BEH-FORWARD | E-MISSING |', 'ID_UNDEFINED'),
    ('# 附录', '# 专题：时钟域边界\n\n不适用。\n\n# 附录', 'DESIGN_TOPIC'),
])
def test_reader_contract_rejects_incomplete_navigation_or_basis(documents, original, replacement, rule):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    text = design.read_text()
    assert original in text
    design.write_text(text.replace(original, replacement, 1))
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert any(issue.get('rule') == rule for issue in result['observed']), result


@pytest.mark.parametrize('defect', ['none', 'duplicate', 'fake', 'long', 'inventory'])
def test_behavior_example_and_stable_links(documents, defect):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    table = '| 输入示例 | 预期结果 |\n| --- | --- |\n| 低电平 | 输出为零 |\n'
    if defect == 'long':
        table += '| 高电平 | 输出为一 |\n' * 3
    if defect == 'inventory':
        table = table.replace('预期结果', '端口位宽')
    link = '[查看转发](#BEH-FORWARD)'
    if defect == 'duplicate':
        link += '\n\n<a id="extra"></a><a id="extra"></a>'
    if defect == 'fake':
        link += '\n\n[缺失](#missing) `<a id="missing"></a>`'
    text = design.read_text().replace('# 接口描述、时钟与复位', table + '\n# 接口描述、时钟与复位')
    design.write_text(text.replace('# 附录', link + '\n\n# 附录'))
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    if defect == 'none':
        assert result['ok'], result
    else:
        rule = 'APPENDIX_LINK' if defect in ('duplicate', 'fake') else 'BODY_TABLE'
        assert any(issue.get('rule') == rule for issue in result['observed']), result


@pytest.mark.parametrize('defect', ['unknown', 'empty', 'blank', 'extra', 'long', 'duplicate', 'wrong_section'])
def test_summary_tables_are_bounded_and_use_declared_interfaces(documents, defect):
    """Keep inventories out of the body and distinguish top-level groups from internal endpoints."""
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    header = '| 接口名 | 接口类型 | 对接模块 | 功能简述 |\n| --- | --- | --- | --- |\n'
    row = '| input.data | 输入 | 上游 | 提供数据 |\n'
    table = header + row
    mutations = {'unknown': table.replace('input.data', 'missing'), 'empty': header,
                 'blank': table.replace('上游', ''), 'extra': table.replace('上游', '上游 | 数据'),
                 'long': header + row * 9, 'duplicate': table + '\n' + table, 'wrong_section': table}
    title = '系统位置' if defect == 'wrong_section' else '接口概述'
    design.write_text(design.read_text().replace('# 功能说明', f'## {title}\n\n数据由上游送入。\n\n{mutations[defect]}\n# 功能说明'))
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert any(issue.get('rule') == 'BODY_TABLE' for issue in result['observed']), result


def test_module_specific_topics_are_repeatable_with_linked_details(documents):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    text = design.read_text().replace('# 附录', '''# 专题：跨域责任

组合转发不提供时钟同步（BEH-FORWARD），跨域时由集成方处理。

# 专题：采样窗口

在输入传播稳定后取样（BEH-FORWARD），见[采样表](#专项明细)。

# 附录''')
    design.write_text(text.replace('## 端口明细', '''## 专项明细

| 条件 | 允许采样 |
| --- | --- |
| 输入未稳定 | 否 |

## 端口明细'''))
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert result['ok'], result


def test_generation_resources_preserve_the_behavioral_boundary():
    """Writing rules agree without adding a runtime semantic or keyword gate."""
    template = TEMPLATE.read_text(encoding="utf-8")
    generation = (GUIDES / "design_document_guide.md").read_text(encoding="utf-8")
    review = (GUIDES / "source_review_guide.md").read_text(encoding="utf-8")
    for text in (generation, review):
        assert '事务历史' in text and 'BEH.CHK' in text
    assert 'generic_scaffold' in generation
    assert 'guide_doc/design_document_guide.md' in review
    for obligation in ('时钟域', '关键时序图', '软件配置', '预期输出', '字段位宽'):
        assert obligation in template
    assert '公开输出的实际驱动式' in review and '确认配置分支确实影响该输出' in review
    assert 'semantic_review.json' in review and '真实内部 RTL 表达' in review
    assert '证据索引' in {section['title'] for section in document_sections(template)}


def test_quality_report_blocks_keep_canonical_order_and_level(documents):
    """The six audit blocks cannot be hidden by reordering or demoting headings."""
    _, _, report = artifact_paths(documents, "Sbuffer")
    text = report.read_text(encoding="utf-8")
    swapped = text.replace("## 输入基线", "## SWAP", 1).replace(
        "## 源码复核发现", "## 输入基线", 1
    ).replace("## SWAP", "## 源码复核发现", 1)
    assert any(issue["rule"] == "QUALITY_REPORT_ORDER" for issue in validate_quality_report(swapped))
    demoted = text.replace("## 输入基线", "### 输入基线", 1)
    assert any(issue["rule"] == "QUALITY_REPORT_SECTION" for issue in validate_quality_report(demoted))
    heading_only = text.replace(
        "BEH-FORWARD was compared with the captured assignment and its E-RTL-01 range.",
        "### 复核条目",
        1,
    )
    assert any(
        issue["rule"] == "QUALITY_REPORT_CONTENT"
        and "源码复核发现" in issue["error"]
        for issue in validate_quality_report(heading_only)
    )


@pytest.mark.parametrize("body,valid", [
    ("| Item | Finding |\n| --- | --- |", False),
    ("| Item | Finding |\n| --- | --- |\n| | |", False),
    ("<!-- findings still pending -->", False),
    ("### Findings", False),
    ("```text\nExample only\n```", False),
    ("No simulation was run; this report only checks captured evidence.", True),
    ("| Item | Finding |\n| --- | --- |\n| Simulation | Unrun |", True),
])
def test_quality_report_requires_visible_findings(body, valid):
    """Each audit section needs prose or populated data, rather than an empty table."""
    title, *sections = document_sections(QUALITY_TEMPLATE.read_text())
    text = "\n# " + title["title"] + "\n"
    text += "".join("\n## " + section["title"] + "\n\n" + body + "\n"
                    for section in sections)
    errors = validate_quality_report(text)
    assert (not errors) == valid, errors
    if not valid:
        assert len([issue for issue in errors if issue["rule"] == "QUALITY_REPORT_CONTENT"]) == 6


@pytest.mark.parametrize("extra,before", [("# Another report", False), ("## Preamble", True)])
def test_quality_report_has_one_leading_title(extra, before):
    """All six report sections must belong to a single canonical report title."""
    title, *sections = document_sections(QUALITY_TEMPLATE.read_text())
    text = "\n# " + title["title"] + "\n"
    text += "".join("\n## " + section["title"] + "\n\nObserved finding.\n"
                    for section in sections)
    text = "\n" + extra + "\n" + text if before else text + "\n" + extra + "\n"
    assert any(issue["rule"] == "QUALITY_REPORT_TITLE" for issue in validate_quality_report(text))
