"""Verify the fixed formal document order and minimum table contract."""

from pathlib import Path
import re

import pytest

from rtl2spec.documents import TEMPLATE, document_sections, template_version, validate_structure

FIXTURE = Path(__file__).parent / "fixtures/Sbuffer_design_document_zh.md"


def test_complete_fixture_and_template_agree():
    """The complete fixture follows the formal section order without comments."""
    text = FIXTURE.read_text(encoding="utf-8")
    assert validate_structure(text, "Sbuffer") == []
    assert [section['title'] for section in document_sections(text) if section['level'] == 1] == [
        '概览', '功能说明', '接口描述、时钟与复位', '附录',
    ]
    assert "<!--" not in text
    assert f"> 模板结构版本：{template_version()}" in TEMPLATE.read_text(encoding="utf-8")


@pytest.mark.parametrize("version", ["", "> 模板结构版本：v1.0.0\n> 模板结构版本：v2.0.0"])
def test_design_version_is_required_and_unique(tmp_path, monkeypatch, version):
    from rtl2spec import documents

    template = tmp_path / documents.TEMPLATE.name
    template.write_text(version + "\n", encoding="utf-8")
    monkeypatch.setattr(documents, "TEMPLATE", template)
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
        ("#### BEH-FORWARD：组合转发", "#### BEH-[NAME]：[数据流名称]"),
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
    text = FIXTURE.read_text().replace('### 开放项', '### SWAP').replace('### 适用性', '### 开放项').replace('### SWAP', '### 适用性')
    assert validate_structure(text, 'Sbuffer')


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


def test_repeatable_sections_are_explicit():
    """One component may describe multiple flows."""
    design = FIXTURE.read_text().replace("# 接口描述、时钟与复位", "#### BEH-ZERO：零输入\n\n输入为零时输出为零。\n\n# 接口描述、时钟与复位")
    assert validate_structure(design, "Sbuffer") == []
