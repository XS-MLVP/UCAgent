# -*- coding: utf-8 -*-
"""
MiniWorkflow 自定义工具

这个模块包含了计算器文档生成器工作流所需的自定义工具。
"""

import os
from pathlib import Path
import re
from markdown_it import MarkdownIt
from pydantic import BaseModel, Field
from ucagent import UCTool


def read_document(file_path: str) -> str:
    """Read a UTF-8 document relative to this single-task launch's workspace."""
    workspace = os.environ.get("UCAGENT_WORKSPACE")
    if not workspace:
        raise ValueError("请在已启动的单任务工作区调用此工具。")
    root = Path(workspace).resolve()
    path = Path(file_path)
    target = (root / path).resolve()
    if path.is_absolute() or ".." in path.parts or not target.is_relative_to(root):
        raise ValueError("请使用工作区内的相对路径。")
    return target.read_text(encoding="utf-8")


def document_headings(content: str) -> list[tuple[int, str]]:
    """Return top-level Markdown headings, excluding examples in code or quotations."""
    tokens = MarkdownIt().parse(content)
    return [(int(token.tag[1:]), tokens[index + 1].content.strip())
            for index, token in enumerate(tokens) if token.type == "heading_open" and token.level == 0]


class CountWordsArgs(BaseModel):
    """CountWords 工具的参数定义"""

    file_path: str = Field(description="要统计字数的工作区相对路径")


class CountWords(UCTool):
    """
    统计文档字数工具

    功能：统计指定 Markdown 文件的字数和段落数
    用途：用于验证文档内容是否充实，满足字数要求
    """

    name: str = "CountWords"
    description: str = "统计指定 Markdown 文件的字数和段落数，返回统计信息"
    args_schema: type[BaseModel] = CountWordsArgs

    def _run(self, file_path: str, run_manager=None) -> str:
        """统计工作区文档的字数、非空行数和标题数。"""
        try:
            content = read_document(file_path)

            # 统计中文字符数（不包括标点符号和空格）
            chinese_chars = len(re.findall(r"[\u4e00-\u9fa5]", content))

            # 统计英文单词数
            english_words = len(re.findall(r"\b[a-zA-Z]+\b", content))

            # 总字数 = 中文字符数 + 英文单词数
            total_words = chinese_chars + english_words

            # 统计段落数（非空行数）
            paragraphs = len([line for line in content.split("\n") if line.strip()])

            sections = len(document_headings(content))

            # 返回统计结果
            result = f"""字数统计结果：
- 总字数: {total_words} 字
- 中文字符: {chinese_chars} 字
- 英文单词: {english_words} 词
- 段落数: {paragraphs} 段
- 章节数: {sections} 章节
- 文件路径: {file_path}"""

            return result

        except (OSError, ValueError) as e:
            return f"错误：统计字数失败 - {str(e)}"


class ExtractSectionsArgs(BaseModel):
    """ExtractSections 工具的参数定义"""

    file_path: str = Field(description="要提取章节的 Markdown 文件的工作区相对路径")


class ExtractSections(UCTool):
    """
    提取文档章节结构工具

    功能：提取 Markdown 文件中的所有章节标题及其层级
    用途：用于检查文档结构是否完整，是否包含必需章节
    """

    name: str = "ExtractSections"
    description: str = "提取 Markdown 文件中的所有章节标题，返回章节列表和层级结构"
    args_schema: type[BaseModel] = ExtractSectionsArgs

    def _run(self, file_path: str, run_manager=None) -> str:
        """按层级列出工作区文档的实际 Markdown 标题。"""
        try:
            sections = document_headings(read_document(file_path))

            # 如果没有找到章节
            if not sections:
                return "未找到任何章节标题（以 # 开头的行）"

            # 格式化输出章节列表
            result_lines = [f"文档章节结构（共 {len(sections)} 个章节）：\n"]

            for level, title in sections:
                # 使用缩进表示层级
                indent = "  " * (level - 1)
                result_lines.append(f"{indent}{'#' * level} {title}")

            # 统计各层级章节数量
            level_counts = {}
            for level, _ in sections:
                level_counts[level] = level_counts.get(level, 0) + 1

            result_lines.append("\n章节层级统计：")
            for level in sorted(level_counts.keys()):
                result_lines.append(f"  - {level}级标题: {level_counts[level]} 个")

            return "\n".join(result_lines)

        except (OSError, ValueError) as e:
            return f"错误：提取章节失败 - {str(e)}"


# 导出工具类
__all__ = ["CountWords", "ExtractSections"]
