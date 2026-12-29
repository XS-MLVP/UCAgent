#!/usr/bin/env python3
"""Check source-repository links, template resources, and packaging from the project root."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ._standard import PLAN_TEMPLATE, model_files
from .documents import QUALITY_TEMPLATE, TEMPLATE, markdown_tokens, template_version


ROOT = Path.cwd()
EXCLUDED_PARTS = {
    ".git",
    ".cache",
    ".ucagent",
    "node_modules",
    "third_party",
    "build",
    "dist",
}


def is_repository_owned(path: Path) -> bool:
    """Exclude generated workspaces and build artifacts from source documentation checks."""
    parts = path.relative_to(ROOT).parts
    if not parts or EXCLUDED_PARTS.intersection(parts):
        return False
    if parts[0] in {"inputs", "outputs", "guide_doc"}:
        return False
    return True


def main() -> int:
    """Report broken source links and missing or inconsistent plugin resources."""
    if not all((ROOT / name).is_file() for name in ("pyproject.toml", "ucagent-plugin.toml")):
        print("ERROR: Run make repo-lint from the RTL2Spec project root.", file=sys.stderr)
        return 1
    errors: list[str] = []
    generated_links = {ROOT / 'tests/fixtures/Sbuffer_design_document_zh.md': model_files('Sbuffer')[2]}
    markdown_files = [path for path in ROOT.rglob("*.md") if is_repository_owned(path)]
    for source in markdown_files:
        tokens = markdown_tokens(source.read_text(encoding="utf-8"))
        for raw in (child.attrGet(attr) for token in tokens for child in token.children or []
                    for kind, attr in (("link_open", "href"), ("image", "src")) if child.type == kind):
            link = urlsplit(raw)
            if link.scheme or link.netloc or not link.path or raw == generated_links.get(source):
                continue
            fragment = link.fragment
            target = (source.parent / unquote(link.path)).resolve()
            if not target.exists():
                errors.append(f"broken link: {source.relative_to(ROOT)} -> {raw}")
                continue
            if fragment.startswith("L") and fragment[1:].isdigit() and target.is_file():
                line_count = sum(
                    1 for _ in target.open(encoding="utf-8", errors="replace")
                )
                if int(fragment[1:]) > line_count:
                    errors.append(
                        f"line out of range: {source.relative_to(ROOT)} -> {raw}"
                    )

    resources = ROOT / "src/rtl2spec"
    for template in (TEMPLATE, PLAN_TEMPLATE, QUALITY_TEMPLATE):
        local = [template] if template == QUALITY_TEMPLATE else []
        if not template.is_file() or list(resources.rglob(template.name)) != local:
            errors.append(f"expected one canonical template: templates/{template.name}")
    try:
        template_version()
    except (OSError, ValueError) as exc:
        errors.append(str(exc))
    for relative in (
        "guide_doc/design_document_guide.md",
        "guide_doc/verification_plan_guide.md",
        "guide_doc/verification_model.md",
        "guide_doc/initial_specifications.md",
        "guide_doc/quality_review_guide.md",
        "guide_doc/peripheral_example.md",
        "guide_doc/counter_example.md",
        "guide_doc/generic_generation_guide.md",
        "guide_doc/xiangshan_input_guide.md",
        "guide_doc/source_review_guide.md",
        "guide_doc/finalization_guide.md",
        "guide_doc/fmagent_analysis_guide.md",
        "assets/artifact_templates.json",
        "skills/interface-transactions/SKILL.md",
        "skills/behavior-to-checks/SKILL.md",
        "skills/evidence-figures/SKILL.md",
        "workflows/xiangshan_design_document.yaml",
        "workflows/xiangshan_fmagent_analysis.yaml",
        "workflows/generic_design_document.yaml",
        "launch_configs/xiangshan_fmagent_analysis.yaml",
    ):
        if not (resources / relative).is_file():
            errors.append(f"missing plugin resource: {relative}")
    manifest = tomllib.loads((ROOT / "ucagent-plugin.toml").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    if (
        project.get("entry-points", {}).get("ucagent.plugins", {}).get(manifest["name"])
        != manifest["entry"]
    ):
        errors.append("source manifest and installed plugin entry point disagree")

    print(
        f"Repository Markdown files={len(markdown_files)}; "
        "module artifacts are validated by the plugin stage checkers"
    )
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
