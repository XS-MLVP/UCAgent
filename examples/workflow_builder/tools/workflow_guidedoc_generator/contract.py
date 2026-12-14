# -*- coding: utf-8 -*-
"""Stable semantic section contract for generated GuideDoc documents."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import yaml


REQUIRED_SECTION_IDS = (
    "purpose",
    "inputs",
    "outputs",
    "usage",
    "execution",
    "checks",
    "failure_recovery",
)

LEGACY_HEADING_IDS = {
    "Purpose": "purpose",
    "目的": "purpose",
    "工作流目标": "purpose",
    "Inputs": "inputs",
    "输入": "inputs",
    "Outputs": "outputs",
    "输出": "outputs",
    "Usage": "usage",
    "使用方法": "usage",
    "运行方式": "usage",
    "Execution": "execution",
    "执行步骤": "execution",
    "执行": "execution",
    "Checks": "checks",
    "检查": "checks",
    "检查方法": "checks",
    "Failure Recovery": "failure_recovery",
    "失败恢复": "failure_recovery",
    "异常处理": "failure_recovery",
}

REQUIRED_OPERATION_MARKERS = {
    "inputs": ("input/<TARGET>/", "input/example"),
    "outputs": ("output/",),
    "usage": (
        "TARGET",
        "input/<TARGET>/",
        "input/example",
        "output/",
        "make check_example",
        "make run",
    ),
}


def section_id(section: dict[str, Any]) -> str:
    """Return an explicit semantic id or a backward-compatible heading mapping."""
    value = section.get("id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    heading = section.get("heading")
    return LEGACY_HEADING_IDS.get(heading, "") if isinstance(heading, str) else ""


def missing_guide_sections(root: Path, relative: str, *, allow_scaffold: bool = False) -> list[str]:
    """Check required IDs against the corresponding headings and bodies in a rendered GuideDoc."""
    guide = (root / relative).resolve()
    if not guide.is_relative_to(root.resolve() / "guide_doc") or not guide.is_file():
        return [relative]
    text = guide.read_text(encoding="utf-8")
    source = re.search(r"^<!-- GENERATED-FROM: (.+?) -->$", text, re.M)
    if source:
        # Only the spec can associate custom display titles with their semantic IDs.
        path = (root / source[1]).resolve()
        if path.parent != root.resolve() / ".workflow/guidedoc_specs" or path.suffix != ".yaml":
            return [".workflow/guidedoc_specs/<name>.yaml"]
        try:
            spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            return [source[1]]
        if (not isinstance(spec, dict) or spec.get("output") != relative
                or not isinstance(spec.get("sections"), list)):
            return [source[1]]
        present = set()
        for section in spec["sections"]:
            if not isinstance(section, dict):
                continue
            body = str(section.get("content", "")).rstrip()
            if body and f"\n## {section.get('heading')}\n\n{body}\n" in text:
                present.add(section_id(section))
    elif allow_scaffold:
        # The initial skeleton has no document spec yet; it uses the standard headings.
        present = {section_id({"heading": heading}) for heading in re.findall(r"^## (.+)$", text, re.M)}
    else:
        return ["GENERATED-FROM"]
    return [key for key in REQUIRED_SECTION_IDS if key not in present]
