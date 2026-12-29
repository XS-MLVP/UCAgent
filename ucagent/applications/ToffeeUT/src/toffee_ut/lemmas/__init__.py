"""Thin ToffeeUT adapter delegating to the bundled ``ucagent/plugins/Lemmas`` capability plugin."""

import hashlib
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
    query_lemmas,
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
    "query_lemmas",
    "query_package_skill",
    "render_lemma_card",
    "render_lemma_index",
    "suggest_lemma_packs",
    "validate_lemma_disposition",
    "lemma_catalog",
    "verified_cards",
    "screening_inputs",
]


def lemma_catalog(selected=None, extra_paths=None):
    """Identify the selected rule text and exceptions independently of a model-authored TestPlan."""
    loaded, _ = load_selected_lemmas(selected, extra_paths=extra_paths)
    return {card.id: {'pack': card.pack, 'version': card.version, 'pack_version': pack.manifest.version,
                      'statement': card.statement, 'applies_when': list(card.applies_when),
                      'exceptions': list(card.exceptions_and_waivers),
                      'sha256': hashlib.sha256(card.model_dump_json().encode()).hexdigest()}
            for pack in loaded for card in pack.lemmas}


def verified_cards(design, record, catalog):
    """Reject current evidence recorded with different rules, including changed exception text."""
    cards = record.get('lemma_cards', {})
    if design.get('lemma_dispositions') and catalog is None:
        catalog = lemma_catalog()
    for item in design.get('lemma_dispositions') or ():
        key = item['id']
        if key not in catalog or cards.get(key) != catalog[key]:
            raise ValueError(f'{key}: 引理未绑定本轮版本或卡片已改变，核对适用性并重新运行。')
    return cards


def screening_inputs(workspace, dut, inventory):
    """Read the same bounded, inventoried RTL sample and current profile at startup and on demand."""
    import yaml

    from ..workspace.paths import local_path
    from ..workspace.specifications import read_spec

    chunks = [str(dut)]
    for rel in sorted(inventory['rtl'])[:3]:
        try:
            with local_path(workspace, rel).open(encoding='utf-8', errors='ignore') as stream:
                chunks.append(stream.read(32768))
        except OSError:
            continue
    path = (Path(inventory['project']) / inventory['design_spec']).as_posix()
    try:
        design = read_spec(local_path(workspace, path), 'design', dut, required=False) or {}
    except (OSError, ValueError, yaml.YAMLError):
        design = {}
    return '\n'.join(chunks), design
