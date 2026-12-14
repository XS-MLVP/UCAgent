# -*- coding: utf-8 -*-
"""
MiniWorkflow 自定义检查器

这个模块包含了计算器文档生成器工作流所需的自定义检查器。
"""

import os
from pathlib import Path
import re
from ucagent import Checker
from my_tools import document_headings


class RequiredInputsChecker(Checker):
    """Require each input even when a reference pattern currently matches nothing."""

    def __init__(self, files: list[str], *, cfg=None):
        """Use the same concrete input paths as the stage's reading gate."""
        super().__init__()
        self.files = files

    def do_check(self, **kwargs):
        """Reject absent, unreadable or empty inputs before accepting generated prose."""
        for name in self.files:
            try:
                if not Path(self.get_path(name)).read_text(encoding="utf-8").strip():
                    raise ValueError("文件内容为空")
            except (OSError, ValueError) as error:
                return False, {
                    "error_code": "REQUIRED_INPUT_UNAVAILABLE",
                    "error": f"无法使用必读资料 {name}：{error}",
                    "artifact": name,
                    "next_action": "请恢复原始资料，用 ReadTextFile 重新阅读后再调用 Check。",
                }
        return True, {"files": self.files}


class MarkdownFormatChecker(Checker):
    """Reject Markdown written with escaped line breaks in place of newlines."""

    def __init__(self, file_path: str, *, cfg=None):
        """Check the named workspace-relative document."""
        super().__init__()
        self.file_path = file_path

    def do_check(self, **kwargs):
        """Report the first line with a literal escaped newline."""
        try:
            lines = Path(self.get_path(self.file_path)).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as error:
            return False, {
                "error_code": "MARKDOWN_READ_FAILED",
                "error": f"无法读取 {self.file_path}：{error}",
                "artifact": self.file_path,
                "next_action": "检查工作区相对路径和文本编码，修复后重新调用 Check。",
            }
        for number, line in enumerate(lines, 1):
            if "\\n" in line:
                return False, {
                    "error_code": "MARKDOWN_ESCAPED_NEWLINE",
                    "error": "请使用真实换行，不要在 Markdown 中写字面量 \\n。",
                    "artifact": self.file_path,
                    "location": f"{self.file_path}:{number}",
                    "next_action": "将此行的字面量 \\n 替换为真实换行，然后重新调用 Check。",
                }
        return True, {"file": self.file_path}


class WordCountChecker(Checker):
    """
    文档字数检查器

    功能：检查文档的字数是否在指定范围内
    用途：确保文档内容充实，不会太短或太长
    """

    def __init__(
        self, file_path: str, word_min: int = 0, word_max: int = 10000, **kwargs
    ):
        """
        初始化检查器

        参数:
            file_path: 要检查的文件路径
            word_min: 最小字数要求
            word_max: 最大字数限制
            **kwargs: 其他参数（包含 need_human_check 等）
        """
        super().__init__()

        # 保存参数
        self.file_path = file_path
        self.word_min = word_min
        self.word_max = word_max

        # 设置是否需要人工检查（从 kwargs 中获取）
        self.set_human_check_needed(kwargs.get("need_human_check", False))

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """
        执行检查逻辑

        参数:
            timeout: 超时时间（秒），0 表示不限制
            **kwargs: 其他参数

        返回:
            (is_pass, result):
                - is_pass (bool): True 表示检查通过，False 表示失败
                - result (dict|str): 检查结果详情
        """
        # 处理文件路径
        # 如果有workspace属性，使用get_path；否则直接使用相对/绝对路径
        if hasattr(self, "workspace") and self.workspace:
            abs_path = self.get_path(self.file_path)
        else:
            # 独立使用时，直接处理路径
            abs_path = (
                os.path.abspath(self.file_path)
                if not os.path.isabs(self.file_path)
                else self.file_path
            )

        # 检查文件是否存在
        if not os.path.exists(abs_path):
            return False, {
                "error_code": "WORD_COUNT_INPUT_MISSING",
                "error": f"文件不存在：{self.file_path}",
                "artifact": self.file_path,
                "expected": "文档应在此工作区相对路径存在。",
                "next_action": "在该路径创建文档，然后重新调用 Check。",
            }

        try:
            # 读取文件内容
            with open(abs_path, "r", encoding="utf-8") as f:
                content = f.read()

            # 统计字数（中文字符 + 英文单词）
            chinese_chars = len(re.findall(r"[\u4e00-\u9fa5]", content))
            english_words = len(re.findall(r"\b[a-zA-Z]+\b", content))
            total_words = chinese_chars + english_words

            # 检查字数是否在范围内
            if total_words < self.word_min:
                return False, {
                    "error_code": "WORD_COUNT_BELOW_MINIMUM",
                    "error": "文档字数不足",
                    "artifact": self.file_path,
                    "observed": {"counted_units": total_words},
                    "expected": {"minimum": self.word_min, "maximum": self.word_max},
                    "shortage": self.word_min - total_words,
                    "next_action": f"补充至少 {self.word_min - total_words} 个相关计数单位，然后调用 Check。",
                }

            if total_words > self.word_max:
                return False, {
                    "error_code": "WORD_COUNT_ABOVE_MAXIMUM",
                    "error": "文档字数超出限制",
                    "artifact": self.file_path,
                    "observed": {"counted_units": total_words},
                    "expected": {"minimum": self.word_min, "maximum": self.word_max},
                    "excess": total_words - self.word_max,
                    "next_action": f"删减至少 {total_words - self.word_max} 个非必要计数单位，然后调用 Check。",
                }

            # 检查通过
            return True, {
                "message": "字数检查通过",
                "current_words": total_words,
                "required_range": f"{self.word_min}-{self.word_max}",
                "file_path": self.file_path,
            }

        except (OSError, UnicodeError) as e:
            # 捕获异常，返回错误信息
            return False, {
                "error_code": "WORD_COUNT_READ_FAILED",
                "error": f"读取 {self.file_path} 失败：{e}",
                "artifact": self.file_path,
                "next_action": "检查文件编码和读取错误，修复后调用 Check。",
            }


class RequiredSectionsChecker(Checker):
    """
    必需章节检查器

    功能：检查文档是否包含所有必需的章节
    用途：确保文档结构完整，符合模板要求
    """

    def __init__(self, file_path: str, required_sections: list, **kwargs):
        """
        初始化检查器

        参数:
            file_path: 要检查的文件路径
            required_sections: 必需章节列表（二级标题文本）
            **kwargs: 其他参数，如 workspace
        """
        # 调用父类初始化
        super().__init__()

        # 设置 workspace（如果传入）
        if "workspace" in kwargs:
            self.workspace = kwargs["workspace"]

        # 保存参数
        self.file_path = file_path
        self.required_sections = required_sections

        # 设置是否需要人工检查
        self.set_human_check_needed(kwargs.get("need_human_check", False))

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """
        执行检查逻辑

        参数:
            timeout: 超时时间（秒）
            **kwargs: 其他参数

        返回:
            (is_pass, result): 检查结果
        """
        # 处理文件路径
        # 如果有workspace属性，使用get_path；否则直接使用相对/绝对路径
        if hasattr(self, "workspace") and self.workspace:
            abs_path = self.get_path(self.file_path)
        else:
            # 独立使用时，直接处理路径
            abs_path = (
                os.path.abspath(self.file_path)
                if not os.path.isabs(self.file_path)
                else self.file_path
            )

        # 检查文件是否存在
        if not os.path.exists(abs_path):
            return False, {
                "error_code": "REQUIRED_SECTIONS_INPUT_MISSING",
                "error": f"文件不存在：{self.file_path}",
                "artifact": self.file_path,
                "next_action": "生成或登记该工作区文件后重新调用 Check。",
            }

        try:
            # 读取文件内容
            with open(abs_path, "r", encoding="utf-8") as f:
                content = f.read()

            found_sections = [title for level, title in document_headings(content) if level == 2]
            matched = [title for title in found_sections if title in self.required_sections]
            if matched != self.required_sections:
                missing_sections = [name for name in self.required_sections if name not in matched]
                return False, {
                    "error_code": "REQUIRED_SECTIONS_INVALID",
                    "error": "必需的二级标题缺失、重复或顺序错误。",
                    "artifact": self.file_path,
                    "missing_sections": missing_sections,
                    "required_sections": self.required_sections,
                    "found_sections": found_sections[:12],
                    "next_action": f"按顺序各写一次二级标题：{', '.join(self.required_sections)}，然后调用 Check。",
                }

            # 检查通过
            return True, {
                "message": "章节检查通过",
                "required_sections": self.required_sections,
                "found_sections": found_sections,
                "file_path": self.file_path,
            }

        except (OSError, UnicodeError) as e:
            # 捕获异常
            return False, {
                "error_code": "REQUIRED_SECTIONS_READ_FAILED",
                "error": f"读取 {self.file_path} 失败：{e}",
                "artifact": self.file_path,
                "next_action": "检查文件编码和读取错误，修复后调用 Check。",
            }


# 导出检查器类
__all__ = ["RequiredInputsChecker", "MarkdownFormatChecker", "WordCountChecker", "RequiredSectionsChecker"]
