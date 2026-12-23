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

SCAFFOLD_HEADINGS = ("目的", "输入", "输出", "使用方法", "执行步骤", "检查", "失败恢复")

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
    """Use the declared ID independently of the human-readable heading."""
    value = section.get("id")
    return value.strip() if isinstance(value, str) else ""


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
        headings = set(re.findall(r"^## (.+)$", text, re.M))
        present = {key for key, heading in zip(REQUIRED_SECTION_IDS, SCAFFOLD_HEADINGS, strict=True)
                   if heading in headings}
    else:
        return ["GENERATED-FROM"]
    return [key for key in REQUIRED_SECTION_IDS if key not in present]
