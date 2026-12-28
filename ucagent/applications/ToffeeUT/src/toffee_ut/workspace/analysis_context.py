"""Load optional pre-run extension analysis artifacts as quasi-spec clues.

Extension analyzers (e.g., deterministic Chisel/Scala comment, assertion, and 1-hop
neighborhood extractors) run outside ToffeeUT's core HDL-agnostic runtime and hand
read-only clue files via ``runtime_options.ut_analysis_sources``.

These artifacts are intentionally kept outside ``inputs/`` and are NEVER accepted
as ``basis: confirmed`` golden specifications: stale comments or code/comment
contradictions must surface as ``inferred`` or ``conflict`` clues.
"""

from __future__ import annotations

import json
from pathlib import Path

from .paths import local_path


def configured_analysis_sources(cfg) -> list[str] | None:
    """Validate ``runtime_options.ut_analysis_sources`` as null or workspace-relative paths."""
    sources = cfg.get_value("runtime_options.ut_analysis_sources", None)
    if sources is None:
        return None
    if not isinstance(sources, list) or any(not isinstance(item, str) or not item.strip() for item in sources):
        raise ValueError("runtime_options.ut_analysis_sources must be null or a list of workspace-relative paths")
    return [item.strip() for item in sources]


def _summarize_clue_file(path: Path) -> str:
    """Return a compact one-line summary for a JSON or Markdown analysis artifact."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            trust = data.get("trust", "quasi-spec-clue")
            stats = []
            for key in ("comments", "assertions", "conflicts", "neighbors", "stale_candidates"):
                val = data.get(key)
                if isinstance(val, list):
                    stats.append(f"{key}={len(val)}")
            commit = data.get("source_commit")
            if commit:
                stats.append(f"commit={str(commit)[:9]}")
            detail = ", ".join(stats) if stats else f"keys={','.join(sorted(data)[:6])}"
            return f"trust={trust}; {detail}"
    text = path.read_text(encoding="utf-8", errors="ignore")
    return f"{len(text.splitlines())} 行"


def build_analysis_hint(workspace: str | Path, sources: list[str] | None) -> tuple[str, list[dict]]:
    """Validate configured analysis sources and render concise prompt guidance."""
    if not sources:
        return "无外挂扩展分析线索（如需接入外部 RTL/HDL 注释、断言或 1-hop 邻域切片线索，请配置 runtime_options.ut_analysis_sources）。", []
    entries: list[dict] = []
    lines = [
        "已挂载扩展分析线索（仅作准规范线索，严禁直接作为 basis=confirmed 依据；若注释/断言与 RTL 冲突，须显式标 conflict）：",
    ]
    for rel in sources:
        path = local_path(workspace, rel)
        if not path.is_file():
            raise ValueError(f"Configured runtime_options.ut_analysis_sources file not found: {rel!r}")
        summary = _summarize_clue_file(path)
        entries.append({"path": rel, "summary": summary})
        lines.append(f"- `{rel}`（{summary}）")
    return "\n".join(lines), entries
