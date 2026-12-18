"""Verify the fixed formal document order and minimum table contract."""

from pathlib import Path
import re

import pytest

from rtl2spec.documents import TEMPLATE, document_sections, template_version, validate_structure

PLAN = Path(__file__).parent / "fixtures/Sbuffer_verification_plan_zh.md"
FIXTURE = Path(__file__).parent / "fixtures/Sbuffer_design_document_zh.md"


def test_complete_fixture_and_template_agree():
    """The complete fixture follows the formal section order without comments."""
    text = FIXTURE.read_text(encoding="utf-8")
    assert validate_structure(text, "Sbuffer") == []
    plan = PLAN.read_text()
    assert validate_structure(plan, "Sbuffer", plan=True) == []
    assert [section['title'] for section in document_sections(text) if section['level'] == 1] == [
        '概览', '功能说明', '接口描述、时钟与复位', '附录',
    ]
    assert validate_structure(text + "\n\n" + plan, "Sbuffer")
    assert validate_structure(text, "Sbuffer", plan=True)
    assert "<!--" not in text
    assert f"> 模板结构版本：{template_version()}" in TEMPLATE.read_text(encoding="utf-8")


@pytest.mark.parametrize("version", ["", "> 模板结构版本：v0.0.0"])
def test_plan_version_must_match_design(tmp_path, monkeypatch, version):
    from rtl2spec import documents

    template = tmp_path / documents.PLAN_TEMPLATE.name
    template.write_text(version + "\n", encoding="utf-8")
    monkeypatch.setattr(documents, "PLAN_TEMPLATE", template)
    with pytest.raises(ValueError, match="version"):
        template_version()


@pytest.mark.parametrize(
    "original,replacement",
    [
        ("**Sbuffer 设计文档**", "**Another 设计文档**"),
        ("# 概览", "# 自定义摘要"),
        ("# 概览", "## 概览"),
        ("# 概览", ""),
        ("# 概览", "# 概览\n\n### 跳过层级"),
        ("## 术语与缩写", ""),
        ("## 术语与缩写", "## 系统背景\n\n## 术语与缩写"),
        ("# 附录", ""),
        ("## 行为依据", "## 接口分组"),
        ("## 接口分组", "### 接口分组"),
        ("# 接口描述、时钟与复位", "# 接口描述\n\n# 时钟与复位"),
        ("#### P-FORWARD：组合转发", "#### P-[NAME]：[数据流名称]"),
    ],
)
def test_heading_contract(original, replacement):
    """Renamed, missing, extra or incorrectly nested headings cannot pass."""
    text = FIXTURE.read_text(encoding="utf-8").replace(original, replacement)
    result = validate_structure(text, "Sbuffer")
    assert result and result[0]["expected"]
    assert "guide_doc/design_document_guide.md" in result[0]["next_action"]


def test_heading_order_is_checked():
    """The right titles in the wrong order are rejected."""
    text = PLAN.read_text(encoding="utf-8")
    text = text.replace("## 形式化属性契约", "## SWAP").replace(
        "## 验证策略与 Testplan", "## 形式化属性契约"
    ).replace("## SWAP", "## 验证策略与 Testplan")
    assert validate_structure(text, "Sbuffer", plan=True)


@pytest.mark.parametrize("mutation", ["missing", "extra", "moved", "fenced", "commented", "quoted"])
def test_tables_are_checked_per_section(mutation):
    """Required tables remain part of the structure contract; extra evidence tables are allowed."""
    text = FIXTURE.read_text(encoding="utf-8")
    table = re.search(r'^\| 逻辑接口 .+\n(?:\|[^\n]+\n)+', text, re.M)[0]
    if mutation == "missing":
        text = text.replace(table, "")
    elif mutation == "extra":
        text = text.replace(table, table + "\n\n" + table)
    elif mutation == "moved":
        text = text.replace(table, "").replace(
            "# 功能说明", "# 功能说明\n\n" + table
        )
    elif mutation == "fenced":
        text = text.replace(table, "```text\n" + table + "\n```")
    elif mutation == "commented":
        text = text.replace(table, "<!--\n" + table + "\n-->")
    else:
        text = text.replace(table, "\n".join("> " + line for line in table.splitlines()))
    result = validate_structure(text, "Sbuffer")
    if mutation == "extra":
        assert result == []
    else:
        assert result and result[0]["error"].startswith("table count")


def test_inapplicable_scenarios_can_be_omitted():
    """A DUT without a boundary or recovery path need not manufacture CASE sections."""
    text = PLAN.read_text().split("### CASE-NORMAL", 1)[0]
    assert validate_structure(text, "Sbuffer", plan=True) == []


def test_repeatable_sections_are_explicit():
    """One component may describe multiple flows; plans may repeat scenarios."""
    design = FIXTURE.read_text().replace("# 接口描述、时钟与复位", "#### P-ZERO：零输入\n\n输入为零时输出为零。\n\n# 接口描述、时钟与复位")
    plan = PLAN.read_text()
    extra = plan[plan.index("### CASE-EXTRA"):].replace("CASE-EXTRA", "CASE-ZERO")
    assert validate_structure(design, "Sbuffer") == []
    assert validate_structure(plan + "\n" + extra, "Sbuffer", plan=True) == []


def test_no_behavior_definition_fails():
    """The behavior block requires at least one P-* definition."""
    text = FIXTURE.read_text(encoding="utf-8").replace("#### P-FORWARD：组合转发", "")
    assert validate_structure(text, "Sbuffer")


@pytest.mark.parametrize('original,replacement', [
    ('## 控制通路', ''),
    ('## 控制通路', '## 数据通路'),
    ('## 控制通路', '## 接口分组'),
    ('## 控制通路', '## P-OTHER：嵌套行为'),
    ('## 控制通路', '### 控制通路'),
    ('## 控制通路', '## 空组\n\n## 控制通路'),
    ('### 功能和特性描述', ''),
    ('### 功能和特性描述', '### 接口和数据流'),
    ('### 接口和数据流', '### 功能和特性描述'),
    ('### 接口和数据流', '> ### 接口和数据流'),
    ('### 接口和数据流', '```markdown\n\n### 接口和数据流\n\n```'),
    ('#### P-CONTROL：组合转发', ''),
    ('#### P-CONTROL', '### P-CONTROL'),
    ('#### P-CONTROL', '## P-CONTROL'),
])
def test_each_component_requires_its_own_ordered_sections(original, replacement):
    text = FIXTURE.read_text()
    text = text.replace('# 功能说明', '## 当前实例限制\n\n无缓存。\n\n# 功能说明')
    text = text.replace('# 附录', '## 接线示例\n\n按位直连。\n\n# 附录')
    chapter = '# 接口描述、时钟与复位'
    block = text[text.index('## 数据通路'):text.index(chapter)]
    second = block.replace('数据通路', '控制通路').replace('P-FORWARD', 'P-CONTROL')
    assert not validate_structure(text.replace(chapter, second + chapter), 'Sbuffer')
    invalid = second.replace(original, replacement)
    assert validate_structure(text.replace(chapter, invalid + chapter), 'Sbuffer')


def test_component_subsections_cannot_swap_positions():
    text = FIXTURE.read_text().replace('### 功能和特性描述', '### 临时标题')
    text = text.replace('### 接口和数据流', '### 功能和特性描述').replace('### 临时标题', '### 接口和数据流')
    assert validate_structure(text, 'Sbuffer')


def test_code_and_comments_do_not_create_headings():
    """Fenced headings and comments cannot satisfy the formal heading contract."""
    text = FIXTURE.read_text(encoding="utf-8")
    example = "\n\n````markdown\n# Example\n```text\n| A | B |\n| --- | --- |\n```\n````\n\n<!--\n# Hidden\n-->\n"
    assert validate_structure(text + example, "Sbuffer") == []
    assert validate_structure("", "Sbuffer")
    with pytest.raises(ValueError, match="unclosed"):
        validate_structure(text + "\n```markdown\n# Incomplete\n", "Sbuffer")


def test_contract_is_loaded_from_template(tmp_path, monkeypatch):
    """Changing the maintained template changes validation without a duplicated heading list."""
    from rtl2spec import documents

    template = tmp_path / "template.md"
    template.write_text(
        TEMPLATE.read_text(encoding="utf-8").replace("# 概览", "# 新摘要"),
        encoding="utf-8",
    )
    monkeypatch.setattr(documents, "TEMPLATE", template)
    text = FIXTURE.read_text(encoding="utf-8")
    assert validate_structure(text, "Sbuffer")
    assert validate_structure(text.replace("# 概览", "# 新摘要"), "Sbuffer") == []
