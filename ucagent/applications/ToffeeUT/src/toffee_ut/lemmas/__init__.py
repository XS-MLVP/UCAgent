"""Thin ToffeeUT adapter delegating to the bundled ``ucagent/plugins/Lemmas`` capability plugin."""

from pathlib import Path
import sys


def _ensure_lemmas_plugin_importable() -> None:
    """Resolve ``ucagent_lemmas`` from installed distributions or the bundled plugin tree."""
    try:
        import ucagent_lemmas  # noqa: F401
        return
    except ImportError:
        pass
    import ucagent

    bundled_src = Path(ucagent.__file__).resolve().parent / "plugins/Lemmas/src"
    if bundled_src.is_dir() and str(bundled_src) not in sys.path:
        sys.path.insert(0, str(bundled_src))


_ensure_lemmas_plugin_importable()

from ucagent_lemmas import (  # noqa: E402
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
    query_package_skill,
    render_lemma_card,
    render_lemma_index,
    suggest_lemma_packs,
    validate_lemma_disposition,
)

__all__ = [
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
    "query_package_skill",
    "render_lemma_card",
    "render_lemma_index",
    "suggest_lemma_packs",
    "validate_lemma_disposition",
]
