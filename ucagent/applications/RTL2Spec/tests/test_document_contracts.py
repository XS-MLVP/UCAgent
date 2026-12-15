"""Regress metadata isolation and exact interface mapping with captured inputs."""

import json

import pytest

from conftest import RTL, draft
from rtl2spec.contracts import contract_rows, validate_contract
from rtl2spec.documents import ARTIFACT_TEXT, GUIDES, QUALITY_TEMPLATE, TEMPLATE, document_sections, artifact_paths, generate_port_scaffold, markdown_tokens, update_metadata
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


def test_plan_status_diagnostic_uses_its_own_physical_line(documents):
    """Report a plan edit against the plan's physical coordinates."""
    design, plan, report = artifact_paths(documents, 'Sbuffer')
    plan_text = plan.read_text()
    row = contract_rows(plan_text)['coverage'][0]
    lines = plan_text.splitlines()
    lines[row['line'] - 1] = lines[row['line'] - 1].replace(row['cells'][8], 'Pass', 1)
    manifest, ports = validate_generic_evidence(documents, 'Sbuffer', 'Generic')
    issues = validate_contract(documents, 'Sbuffer', manifest, ports, design.read_text(),
                               '\n'.join(lines), report.read_text(), 'outputs')
    assert any(issue['rule'] == 'STATUS_VALUE' and issue['artifact'] == f'outputs/{plan.name}'
               and issue['line'] == row['line'] for issue in issues)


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
    row = next(line for line in text.splitlines() if line.startswith('| `IO-INPUT-01`'))
    replacement = {
        "missing": "", "duplicate": row + "\n" + row.replace("IO-INPUT-01", "IO-EXTRA"),
        "extra": row.replace("`io_data`", "`invented`"),
        "direction": row.replace("I/8", "O/8"), "width": row.replace("I/8", "I/9"),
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
        assert f"`IO-{port['index']:03d}`" in text
    assert "`I/8`" in text and "`O/8`" in text
    assert "inputs/Sbuffer/top.sv:5" in text


def test_declared_figure_count_must_exclude_expert_handoffs(documents):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    update_metadata(documents, 'Sbuffer', 'Generic', generic=True)
    text = design.read_text().replace('### 时序与状态', '''### 时序与状态

| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 复位场景见证轨迹 | OPEN-FORMAL-01 | 未运行形式化，RTL 推导不是见证 | 带复位约束的覆盖运行记录 | 专家核对采样条件、标出覆盖事件并附可重放轨迹 |

```rtl-sketch
参考草图（未核验，非实测）｜OPEN-FORMAL-01｜复位场景见证轨迹
已知：输入组合转发到输出 [E-RTL-01] ┄?→ 待核：覆盖见证在何时采样？
```''')
    design.write_text(text)
    assert validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)['ok']
    start = text.index('```rtl-sketch')
    design.write_text(text[:start] + text[text.index('\n```', start)+4:])
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'] and any('rtl-sketch' in issue.get('error', '') for issue in result['observed'])
    design.write_text(text.replace('| 设计图数 | `3` |', '| 设计图数 | `4` |'))
    result = validate(documents, 'Sbuffer', 'Generic', 'draft', generic=True)
    assert not result['ok'] and any(issue.get('rule') == 'FIGURE_COUNT' for issue in result['observed'])


def test_xiangshan_databook_rejects_untraceable_integration_views():
    """The XiangShan-specific review keeps integration tables evidence-linked."""
    from types import SimpleNamespace
    from rtl2spec.contracts import check_xiangshan_databook

    def row(cells, line):
        return {"cells": cells.split(" | "), "line": line, "raw_count": len(cells.split(" | "))}

    def table(header, *rows):
        return [{"header": header.split(" / "), "rows": list(rows)}]

    tables = {
        "初始化到首次结果": table("步骤 / 参与方 / 前置条件 / 操作 / 可观察结果 / 行为与证据",
            row("初始化 | 测试控制 | 有效 | 建立状态 | 清除有效位 | P-FORWARD、E-RTL-01", 1),
            row("首次输入 | 输入源 | 就绪 | 驱动 | 捕获输入 | P-FORWARD、E-RTL-01", 2),
            row("首次观察 | 检查器 | 稳定 | 采样 | 输出相等 | P-FORWARD、E-RTL-01", 3)),
        "子通道与对端责任": table("逻辑接口 / 子通道 / 接受或生效条件 / 采样与载荷 / 等待或取消 / DUT 保证与对端义务 / 行为与证据",
            row("input.data | 组合直连 | 输入变化 | 组合稳定 | 无队列 | DUT 转发，检查器稳定后采样 | P-FORWARD、E-RTL-01", 4)),
        "关键资源与冲突": table("事务或资源关系 / 触发与比较条件 / 保证顺序或优先级 / 不应推断什么 / 行为与证据",
            row("输入与组合输出 | 驱动已知值 | 输入在组合稳定后可观察 | 不推断寄存周期 | P-FORWARD、E-RTL-01", 10)),
        "配置对接口的影响": table("参数 ID / 默认值或来源 / 受影响的逻辑接口 / 可观察差异 / 适用范围 / 证据",
            row("PARAM-01 | RTL 固定 | input.data | 8 位 | 当前声明 | E-RTL-01", 5)),
        "正常与对照场景": table("场景 / 触发与观测条件 / 接受或完成判定 / 图号 / 行为与证据",
            row("正常 | 输入变化 | 输出跟随 | FIG-NORMAL | P-FORWARD、E-RTL-01", 6),
            row("对照 | 复位变化 | 输出不变 | FIG-RESET | P-FORWARD、E-RTL-01", 7)),
        "验证架构与采样点": table("场景 / 图号 / 驱动与前置条件 / 采样点与预期 / CASE 与 CK",
            row("正常 | FIG-NORMAL | 驱动输入 | 输出相等 | CASE-NORMAL、CK-RESULT", 8),
            row("对照 | FIG-RESET | 切换复位 | 输出不变 | CASE-RECOVERY、CK-RESULT", 9)),
    }
    sections = [{'title': '正常与对照场景', 'line': 5}]
    figures = [SimpleNamespace(identifier="FIG-NORMAL", kind="rtl-events", references="P-FORWARD, E-RTL-01", line=8),
               SimpleNamespace(identifier="FIG-RESET", kind="wavedrom", references="P-FORWARD, E-RTL-01", line=9)]
    definitions = {prefix: set(values) for prefix, values in {
        "PARAM": ["PARAM-01"], "P": ["P-FORWARD"], "E": ["E-RTL-01"],
        "CASE": ["CASE-NORMAL", "CASE-RECOVERY"], "CK": ["CK-RESULT"],
    }.items()}
    errors = []
    check_xiangshan_databook(sections, tables, {"input.data": {}}, definitions,
        {"CK-RESULT": {"case": {"CASE-NORMAL", "CASE-RECOVERY"}, "p": {"P-FORWARD"}}},
        figures, lambda code, detail, line=1: errors.append(code))
    assert errors == []
    figures[1].line = 2
    check_xiangshan_databook(sections, tables, {"input.data": {}}, definitions,
        {"CK-RESULT": {"case": {"CASE-NORMAL", "CASE-RECOVERY"}, "p": {"P-FORWARD"}}},
        figures, lambda code, detail, line=1: errors.append(code))
    assert 'XS_SCENARIO_FIGURE' in errors
    tables["正常与对照场景"][0]["rows"][1]["cells"][3] = "FIG-NORMAL"
    errors = []
    check_xiangshan_databook(sections, tables, {"input.data": {}}, definitions,
        {"CK-RESULT": {"case": {"CASE-NORMAL", "CASE-RECOVERY"}, "p": {"P-FORWARD"}}},
        figures, lambda code, detail, line=1: errors.append(code))
    assert "XS_SCENARIO_PAIR" in errors and "XS_SCENARIO_TRACE" in errors
    figures[0].references = 'E-RTL-01'
    errors.clear()
    check_xiangshan_databook(sections, tables, {"input.data": {}}, definitions,
        {"CK-RESULT": {"case": {"CASE-NORMAL", "CASE-RECOVERY"}, "p": {"P-FORWARD"}}},
        figures, lambda code, detail, line=1: errors.append(code))
    assert "XS_SCENARIO_FIGURE" in errors


def test_verification_chapter_links_to_its_own_plan(documents):
    design, _, _ = artifact_paths(documents, 'Sbuffer')
    before, chapter = design.read_text().split('## 验证说明', 1)
    design.write_text(before + '## 验证说明' + chapter.replace('[验证计划](Sbuffer_verification_plan_zh.md)', '验证计划'))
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
    plan.write_text(example("verification_plan_guide.md", "markdown"), encoding="utf-8")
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
    example["behaviors"][0]["fingerprint"] = current["baseline"]["behavior_fingerprints"]["P-FORWARD"]
    path.write_text(json.dumps(example), encoding="utf-8")
    result = validate(tmp_path, "ExampleBlock", "DefaultConfig", "review", generic=True)
    assert result["ok"], result


@pytest.mark.parametrize("public_status", [False, True])
def test_public_status_table_keeps_the_existing_structure(documents, public_status):
    """Synthetic public encodings and an evidence-backed empty table keep draft structure valid."""
    design, _, _ = artifact_paths(documents, "Sbuffer")
    text = design.read_text(encoding="utf-8")
    if public_status:
        header = "| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |"
        table = header + "\n| --- | --- | --- | --- | --- | --- |"
        text = text.replace(table, table + "\n| `STATE-STATUS` | public response status: OK=0 | response accepted | next response | response invalid during reset | `E-RTL-01` |")
        text = text.replace("没有公开状态或协议编码，本表不适用，依据 E-RTL-01；复位电平不改变输出关系。",
                            "Synthetic structure-only example: public response status encoding; no hardware behavior is proved.")
    else:
        assert "`STATE-01`" not in text
        assert "本表不适用" in text
    design.write_text(text, encoding="utf-8")
    update_metadata(documents, "Sbuffer", "Generic", generic=True)
    result = validate(documents, "Sbuffer", "Generic", "draft", generic=True)
    assert result["ok"], result


def test_generation_resources_preserve_the_behavioral_boundary():
    """Writing rules agree without adding a runtime semantic or keyword gate."""
    template = TEMPLATE.read_text(encoding="utf-8")
    generation = (GUIDES / "design_document_guide.md").read_text(encoding="utf-8")
    review = (GUIDES / "source_review_guide.md").read_text(encoding="utf-8")
    for text in (template, generation, review):
        for obligation in ("内部控制 FSM", "事务历史", "P/CK/COV/CASE"):
            assert obligation in text
    assert "generic_scaffold" in generation
    assert "guide_doc/design_document_guide.md" in review
    for obligation in ("公开状态", "payload 保持", "吞吐"):
        assert obligation in template
    for text in (template, review):
        for obligation in ("公开输出的实际驱动式", "完整条件及寄存延迟",
                           "内部控制退出条件与公开完成输出", "控制阶段进入/退出"):
            assert obligation in text
    assert "配置对输出的作用须有驱动路径依据" in template
    assert "确认配置分支确实影响该输出" in review
    assert "semantic_review.json" in review and "真实内部 RTL 表达" in review
    timing = next(section for section in ARTIFACT_TEXT["contract"]["required_prose_sections"]
                  if section["title"] == "时序与状态")
    assert "内部控制 FSM" in timing["description"]
    assert "仍须描述接口时序" in timing["description"]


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
        "P-FORWARD was compared with the captured assignment and its E-RTL-01 range.",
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
