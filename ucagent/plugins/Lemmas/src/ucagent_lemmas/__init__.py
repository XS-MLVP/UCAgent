"""Cross-workflow orthogonal hardware constraint lemmas capability plugin for UCAgent."""

__version__ = "0.1.0"

from .registry import (
    BUILTIN_PACK_ID,
    ENTRY_POINT_GROUP,
    SKILL_ENTRY_POINT_GROUP,
    LemmaCard,
    LemmaPack,
    LemmaPackManifest,
    build_lemma_hint,
    discover_lemma_packs,
    discover_package_skills,
    load_lemma_pack,
    load_selected_lemmas,
    query_lemmas,
    query_package_skill,
    render_lemma_card,
    render_lemma_index,
    suggest_lemma_packs,
    validate_lemma_disposition,
)

__all__ = [
    "__version__",
    "BUILTIN_PACK_ID",
    "ENTRY_POINT_GROUP",
    "SKILL_ENTRY_POINT_GROUP",
    "LemmaCard",
    "LemmaPack",
    "LemmaPackManifest",
    "build_lemma_hint",
    "discover_lemma_packs",
    "discover_package_skills",
    "load_lemma_pack",
    "load_selected_lemmas",
    "query_lemmas",
    "query_package_skill",
    "render_lemma_card",
    "render_lemma_index",
    "suggest_lemma_packs",
    "validate_lemma_disposition",
]
