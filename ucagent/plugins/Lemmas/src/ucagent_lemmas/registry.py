"""Discover, validate, selectively load, and render cross-cutting constraint lemmas.

Lemmas are orthogonal constraints over behavior, NOT functional specs:
- They are never staged into ``inputs/`` and never inflate ``basis: confirmed`` counts.
- Built-in Tier 0 (``core-rtl``) loads by default; Tier 1 domain/protocol packs are
  discovered via the ``ucagent.lemma_packs`` entry-point group (or explicit local paths)
  and are loaded ONLY when explicitly requested via ``runtime_options.ut_lemma_packs``.
- Auto-match hints suggest candidate packs from port/module text without force-loading.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from importlib import metadata
from pathlib import Path
import re
import warnings
from typing import Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
import yaml


BUILTIN_PACK_ID = "core-rtl"
ENTRY_POINT_GROUP = "ucagent.lemma_packs"
SKILL_ENTRY_POINT_GROUP = "ucagent.skill_packages"
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")

_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_LEMMA_ID_RE = re.compile(r"^L-[A-Z0-9]+(?:-[A-Z0-9]+)+$")

# Phrases that justify a waiver solely by pointing back at the current RTL implementation.
_SELF_JUSTIFY_PATTERNS = (
    re.compile(r"当前\s*rtl\s*(就是|如此|这样|实现|行为)", re.I),
    re.compile(r"^\s*rtl\s*(如此|就是这样|行为如此)\s*[。.]?\s*$", re.I),
    re.compile(r"按(当前)?实现(就是|如此)", re.I),
    re.compile(r"\b(matches|follows|per)\s+(the\s+)?(current\s+)?rtl\b", re.I),
    re.compile(r"\bas\s+implemented\b", re.I),
    re.compile(r"\bbecause\s+(the\s+)?rtl\b", re.I),
    re.compile(r"\b(rtl|implementation)\s+(does|is)\s+(this|that|so)\b", re.I),
    re.compile(r"当前(代码|实现|rtl)\s*(就是|如此|这样)", re.I),
    re.compile(r"rtl\s*(代码)?\s*(就是|如此|这样)", re.I),
)


class LemmaCard(BaseModel):
    """Structured, verifiable constraint card shared by Spec, TestPlan, and Bug reporting."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    pack: str
    version: str
    title: str
    applies_when: tuple[str, ...] = Field(min_length=1)
    candidate_signals: tuple[str, ...] = ()
    candidate_features: tuple[str, ...] = ()
    statement: str = Field(min_length=10)
    formal_hint: str | None = None
    exceptions_and_waivers: tuple[str, ...] = Field(min_length=1)
    trigger_recipe: str = Field(min_length=10)
    observation_points: str = Field(min_length=5)
    classic_pitfall: str | None = None
    violation_severity_hint: Literal["low", "medium", "high", "critical"] = "medium"
    best_layer: Literal["ut", "formal", "it", "system", "static"] = "ut"
    source_ref: str = Field(min_length=2)
    bug_report_template: str = Field(min_length=10)

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not _LEMMA_ID_RE.match(value):
            raise ValueError(f"lemma id must match {_LEMMA_ID_RE.pattern}: {value!r}")
        return value

    @field_validator("pack")
    @classmethod
    def _check_pack(cls, value: str) -> str:
        if not _PACK_ID_RE.match(value):
            raise ValueError(f"lemma pack id must match {_PACK_ID_RE.pattern}: {value!r}")
        return value

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        if not _SEMVER_RE.match(value):
            raise ValueError(f"lemma version must be semver: {value!r}")
        return value


class LemmaPackManifest(BaseModel):
    """Metadata describing a built-in or plugin-distributed lemma pack."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pack_id: str
    version: str
    tier: Literal[0, 1, 2]
    kind: Literal["universal", "domain", "protocol", "project"]
    title: str
    description: str = ""
    license: str = "Apache-2.0"
    tags: tuple[str, ...] = ()
    lemmas_file: str = "lemmas.yaml"
    auto_match_hints: tuple[str, ...] = ()

    @field_validator("pack_id")
    @classmethod
    def _check_pack_id(cls, value: str) -> str:
        if not _PACK_ID_RE.match(value):
            raise ValueError(f"pack_id must match {_PACK_ID_RE.pattern}: {value!r}")
        return value

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        if not _SEMVER_RE.match(value):
            raise ValueError(f"pack version must be semver: {value!r}")
        return value

    @field_validator("auto_match_hints")
    @classmethod
    def _check_hints(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for pattern in value:
            re.compile(pattern)
        return value


@dataclass(frozen=True)
class LemmaPack:
    """Validated lemma pack paired with its source directory."""

    manifest: LemmaPackManifest
    lemmas: tuple[LemmaCard, ...]
    root: Path
    source: str


def _builtin_pack_dir() -> Path:
    """Locate Tier 0 relative to this distribution."""
    return Path(__file__).resolve().parent / BUILTIN_PACK_ID


def _revision(path: Path) -> tuple[int, ...]:
    """Invalidate immutable parsed data on edits and atomic replacements, including local packs."""
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=128)
def _read_manifest(path: Path, revision: tuple[int, ...]) -> LemmaPackManifest:
    """Read only discovery metadata; the revision is part of the bounded cache key."""
    raw_manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw_manifest, dict):
        raise ValueError(f"Lemma pack manifest must be a YAML mapping: {path}")
    return LemmaPackManifest.model_validate(raw_manifest)


@lru_cache(maxsize=64)
def _read_cards(lemmas_path: Path, revision: tuple[int, ...], pack_id: str) -> tuple[LemmaCard, ...]:
    """Cache validated, immutable cards only, never a task's selection or DUT-specific suggestions."""
    raw_lemmas = yaml.safe_load(lemmas_path.read_text(encoding="utf-8"))
    if not isinstance(raw_lemmas, dict) or not isinstance(raw_lemmas.get("lemmas"), list):
        raise ValueError(f"Lemma file must contain a 'lemmas' list: {lemmas_path}")
    cards: list[LemmaCard] = []
    seen_ids: set[str] = set()
    for item in raw_lemmas["lemmas"]:
        card = LemmaCard.model_validate(item)
        if card.pack != pack_id:
            raise ValueError(f"Lemma {card.id} declares pack={card.pack!r}, expected {pack_id!r}")
        if card.id in seen_ids:
            raise ValueError(f"Duplicate lemma id {card.id!r} in pack {pack_id!r}")
        seen_ids.add(card.id)
        cards.append(card)
    if not cards:
        raise ValueError(f"Lemma pack {pack_id!r} contains no lemmas")
    return tuple(cards)


def _manifest(root: Path) -> LemmaPackManifest:
    """Resolve a local manifest and provide a useful error for a missing file."""
    path = root / 'manifest.yaml'
    if not path.is_file():
        raise ValueError(f'Lemma pack missing manifest.yaml: {root}')
    return _read_manifest(path, _revision(path))


def load_lemma_pack(pack_dir: Path | str, *, source: str = 'path') -> LemmaPack:
    """Resolve both files afresh, reusing only unchanged validated YAML revisions."""
    root = Path(pack_dir).resolve()
    manifest = _manifest(root)
    path = (root / manifest.lemmas_file).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f'Lemma pack lemmas_file missing or escapes pack root: {manifest.lemmas_file!r}')
    return LemmaPack(manifest, _read_cards(path, _revision(path), manifest.pack_id), root, source)


class PackCatalog(Mapping[str, LemmaPack]):
    """Index entry-point names without importing providers or reading unselected card files."""

    def __init__(self):
        """Each discovery has its own provider set; local paths never leak into another task."""
        self.sources = {BUILTIN_PACK_ID: _builtin_pack_dir()}

    def __iter__(self):
        """Enumerate IDs without materializing providers."""
        return iter(self.sources)

    def __len__(self):
        """Count registered IDs."""
        return len(self.sources)

    def __contains__(self, key):
        """Keep selection checks lazy even for broken providers."""
        return key in self.sources

    def _resolve(self, key):
        """Resolve the provider only for an explicit selection or a metadata hint."""
        target = self.sources[key]
        if isinstance(target, Path):
            return target, 'builtin' if key == BUILTIN_PACK_ID else f'path:{target}'
        provider = target.load()
        value = provider() if callable(provider) else provider
        return value if isinstance(value, LemmaPack) else Path(value).resolve(), f'entry_point:{key}'

    def manifest(self, key):
        """Allow suggestions to read metadata without touching any card YAML."""
        target, _ = self._resolve(key)
        return target.manifest if isinstance(target, LemmaPack) else _manifest(target)

    def __getitem__(self, key):
        """Validate an explicitly requested provider and fail loudly on a mismatched ID."""
        if key not in self.sources:
            raise KeyError(key)
        try:
            target, source = self._resolve(key)
            pack = target if isinstance(target, LemmaPack) else load_lemma_pack(target, source=source)
        except Exception as exc:
            raise ValueError(f'Cannot load selected lemma pack {key!r}: {exc}') from exc
        if key != BUILTIN_PACK_ID and pack.manifest.pack_id == BUILTIN_PACK_ID:
            raise ValueError(f'Plugin entry point {key!r} may not override built-in pack {BUILTIN_PACK_ID!r}')
        if pack.manifest.pack_id != key:
            raise ValueError(f'Expected lemma pack {key!r}, found {pack.manifest.pack_id!r}')
        return pack


def discover_lemma_packs(extra_paths: Iterable[Path | str] | None = None) -> PackCatalog:
    """Catalog installed IDs and local manifests, leaving card validation to selection."""
    packs = PackCatalog()

    for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
        if ep.name == BUILTIN_PACK_ID:
            raise ValueError(f"Plugin entry point {ep.name!r} may not override built-in pack {BUILTIN_PACK_ID!r}")
        if ep.name in packs:
            raise ValueError(f'Duplicate lemma pack id {ep.name!r} from entry point')
        packs.sources[ep.name] = ep

    for raw_path in extra_paths or ():
        path = Path(raw_path)
        candidates = [path] if (path / "manifest.yaml").is_file() else sorted(
            child for child in path.iterdir() if child.is_dir() and (child / "manifest.yaml").is_file()
        ) if path.is_dir() else [path]
        for candidate in candidates:
            pack_id = _manifest(candidate.resolve()).pack_id
            if pack_id == BUILTIN_PACK_ID:
                raise ValueError(f"External pack at {candidate} may not override built-in {BUILTIN_PACK_ID!r}")
            if pack_id in packs:
                raise ValueError(f"Duplicate lemma pack id {pack_id!r} from {candidate}")
            packs.sources[pack_id] = candidate.resolve()
    return packs


def load_selected_lemmas(
    selected: Iterable[str] | None = None,
    *,
    extra_paths: Iterable[Path | str] | None = None,
) -> tuple[list[LemmaPack], PackCatalog]:
    """Load Tier 0 plus explicitly selected Tier 1/2 packs, validating global lemma-id uniqueness."""
    available = discover_lemma_packs(extra_paths=extra_paths)
    requested: list[str] = [BUILTIN_PACK_ID]
    for name in selected or ():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"ut_lemma_packs entries must be non-empty pack IDs: {name!r}")
        pack_id = name.strip()
        if pack_id not in available:
            raise ValueError(
                f"Unknown lemma pack {pack_id!r}; available packs: {sorted(available)}"
            )
        if pack_id not in requested:
            requested.append(pack_id)

    loaded = [available[pack_id] for pack_id in requested]
    seen: dict[str, str] = {}
    for pack in loaded:
        for card in pack.lemmas:
            if card.id in seen:
                raise ValueError(
                    f"Duplicate lemma id {card.id!r} across packs {seen[card.id]!r} and {pack.manifest.pack_id!r}"
                )
            seen[card.id] = pack.manifest.pack_id
    return loaded, available


def suggest_lemma_packs(
    available: PackCatalog,
    *,
    already_loaded: Iterable[str],
    signal_text: str,
) -> list[tuple[str, list[str]]]:
    """Suggest unloaded packs whose auto_match_hints match DUT name or RTL port text.

    Suggestions never auto-load a pack; operators explicitly opt in via ``ut_lemma_packs``.
    """
    if not signal_text:
        return []
    loaded_set = set(already_loaded)
    suggestions: list[tuple[str, list[str]]] = []
    for pack_id in sorted(available):
        if pack_id in loaded_set:
            continue
        try:
            manifest = available.manifest(pack_id)
            if manifest.pack_id != pack_id:
                raise ValueError(f'manifest declares {manifest.pack_id!r}')
        except Exception as exc:
            warnings.warn(f'Skipping optional lemma hint {pack_id!r}: {exc}', RuntimeWarning, stacklevel=2)
            continue
        matched = [hint for hint in manifest.auto_match_hints if re.search(hint, signal_text, re.I)]
        if matched:
            suggestions.append((pack_id, matched))
    return suggestions


def render_lemma_index(
    packs: Iterable[LemmaPack],
    *,
    layers: Iterable[str] | None = None,
    visible_ids: set[str] | None = None,
) -> str:
    """Render a compact 1-line-per-lemma index for progressive disclosure in Design Spec/TestPlan."""
    allowed = set(layers) if layers is not None else None
    lines = [
        "| Lemma ID | Pack | Layer | Title | Applies When |",
        "| --- | --- | --- | --- | --- |",
    ]
    for pack in packs:
        tag = f"{pack.manifest.pack_id}@{pack.manifest.version}"
        for card in pack.lemmas:
            if (allowed is not None and card.best_layer not in allowed) or (visible_ids is not None and card.id not in visible_ids):
                continue
            applies = "; ".join(card.applies_when).replace("|", "/")
            title = card.title.replace("|", "/")
            lines.append(f"| `{card.id}` | `{tag}` | `{card.best_layer}` | {title} | {applies} |")
    return "\n".join(lines)


def candidate_cards(cards: Iterable[LemmaCard], signal_text: str, profile: Mapping | None = None) -> list[LemmaCard]:
    """Shortlist by positive RTL/profile clues only. Explicit domain packs and untagged cards stay visible."""
    source = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', signal_text, flags=re.S)
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', source).casefold()
    # Match signal stems at identifier boundaries: `end`, `first` and `default` are not en/rst/fault.
    words = set(re.findall('[a-z]+', text))
    features = {k for k, v in profile.items() if v is True} if isinstance(profile, Mapping) else set()
    candidates = []
    for card in cards:
        if (not text or card.pack != BUILTIN_PACK_ID or not (card.candidate_signals or card.candidate_features)
                or features.intersection(card.candidate_features)):
            candidates.append(card)
            continue
        for term in card.candidate_signals:
            if not term.isalpha():
                match = term in text
            else:
                match = term in words or (len(term) > 2 and any(word.startswith(term) for word in words))
            if match:
                candidates.append(card)
                break
    return candidates


def query_lemmas(selected, *, extra_paths=None, lemma_ids=None, layers=None, signal_text='', profile=None,
                 auto_hint=True, candidates=False, option='lemma_packs') -> dict:
    """Serve the same index, filters, selections and expansion to both public tools."""
    if layers is not None and (not isinstance(layers, list) or not layers or any(
            layer not in ('ut', 'formal', 'static', 'it', 'system') for layer in layers)):
        raise ValueError('layers must be a nonempty list of ut, formal, static, it or system')
    loaded, available = load_selected_lemmas(selected, extra_paths=extra_paths)
    tags = [f'{p.manifest.pack_id}@{p.manifest.version}' for p in loaded]
    cards = {c.id: c for p in loaded for c in p.lemmas}
    if lemma_ids is not None:
        requested = list(dict.fromkeys(lemma_ids))
        missing = [key for key in requested if key not in cards]
        if missing:
            # Unknown IDs must not trigger an eager scan of every optional pack.
            unloaded = sorted(set(available) - {p.manifest.pack_id for p in loaded})
            return {'ok': False, 'error_code': 'UT_LEMMA_NOT_FOUND' if option == 'ut_lemma_packs' else 'LEMMA_NOT_FOUND',
                    'missing_ids': missing, 'available_ids': sorted(cards), 'unloaded_packs': unloaded,
                    'error': f'Unknown or unloaded lemma IDs: {missing}.',
                    'next_action': f'Check the loaded index or enable the relevant pack in runtime_options.{option}.'}
        return {'ok': True, 'loaded_packs': tags, 'cards': [
            {'id': c.id, 'pack': c.pack, 'version': c.version, 'title': c.title, 'best_layer': c.best_layer,
             'violation_severity_hint': c.violation_severity_hint, 'markdown': render_lemma_card(c)}
            for c in (cards[key] for key in requested)]}
    visible = [c for c in cards.values() if layers is None or c.best_layer in layers]
    extra = {}
    if layers is not None:
        extra.update(layers_filter=layers, deferred_count=len(cards)-len(visible))
    if candidates:
        shortlist = candidate_cards(visible, signal_text, profile)
        extra['screened_out_count'] = len(visible)-len(shortlist)
        visible = shortlist
    ids = {c.id for c in visible}
    suggestions = suggest_lemma_packs(available, already_loaded=[p.manifest.pack_id for p in loaded],
                                      signal_text=signal_text) if auto_hint else []
    return {'ok': True, 'loaded_packs': tags, 'lemma_ids': sorted(ids),
            'index_markdown': render_lemma_index(loaded, visible_ids=ids),
            'suggestions': [{'pack_id': pid, 'matched': hits} for pid, hits in suggestions],
            'available_skills': sorted(discover_package_skills()), **extra}


def render_lemma_card(card: LemmaCard) -> str:
    """Render the full structured lemma card for TestPlan expansion or bug reporting."""
    applies = "\n".join(f"- {item}" for item in card.applies_when)
    waivers = "\n".join(f"- {item}" for item in card.exceptions_and_waivers)
    parts = [
        f"### {card.id} ({card.pack}@{card.version}) — {card.title}",
        f"**Best layer**: `{card.best_layer}` | **Severity hint**: `{card.violation_severity_hint}` | **Source**: {card.source_ref}",
        f"**Applies when**:\n{applies}",
        f"**Statement**:\n{card.statement.strip()}",
    ]
    if card.formal_hint:
        parts.append(f"**Formal hint**:\n```sv\n{card.formal_hint.strip()}\n```")
    parts.append(f"**Exceptions / valid waivers**:\n{waivers}")
    parts.append(f"**Trigger recipe**:\n{card.trigger_recipe.strip()}")
    parts.append(f"**Observation points**:\n{card.observation_points.strip()}")
    if card.classic_pitfall:
        parts.append(f"**Classic pitfall**: {card.classic_pitfall.strip()}")
    parts.append(f"**Bug report template**:\n{card.bug_report_template.strip()}")
    return "\n\n".join(parts)


def validate_lemma_disposition(entry: dict) -> list[str]:
    """Validate one entry in a Design Spec's lemma applicability table.

    Prevents silently laundering RTL defects through ``WAIVED``: every waiver must
    cite concrete external, upstream, or configuration evidence rather than simply
    stating that the current RTL behaves that way.
    """
    errors: list[str] = []
    if not isinstance(entry, dict):
        return ["lemma disposition entry must be a mapping"]
    lemma_id = entry.get("id")
    status = entry.get("status")
    evidence = str(entry.get("evidence") or "").strip()
    if not isinstance(lemma_id, str) or not _LEMMA_ID_RE.match(lemma_id):
        errors.append(f"invalid lemma id: {lemma_id!r}")
    if status not in ("APPLIES", "WAIVED", "NOT_APPLICABLE"):
        errors.append(f"{lemma_id}: status must be APPLIES, WAIVED, or NOT_APPLICABLE (got {status!r})")
        return errors
    if status == "WAIVED":
        if len(evidence) < 8:
            errors.append(f"{lemma_id}: WAIVED requires concrete non-empty evidence (upstream/protocol/config)")
        elif any(pat.search(evidence) for pat in _SELF_JUSTIFY_PATTERNS):
            errors.append(
                f"{lemma_id}: WAIVED may not self-justify solely from current RTL behavior ({evidence!r}); "
                "cite upstream producer/consumer logic, protocol clause, or configuration contract."
            )
    elif status == "NOT_APPLICABLE" and not evidence:
        errors.append(f"{lemma_id}: NOT_APPLICABLE must briefly note which applies_when condition fails")
    return errors


def build_lemma_hint(
    selected: Iterable[str] | None,
    *,
    extra_paths: Iterable[Path | str] | None = None,
    auto_hint: bool = True,
    signal_text: str = "",
    layers: Iterable[str] | None = None,
    profile: Mapping | None = None,
) -> tuple[str, list[LemmaPack], list[tuple[str, list[str]]]]:
    """Build compact prompt guidance covering loaded Tier 0/selected lemmas and optional hints."""
    loaded, available = load_selected_lemmas(selected, extra_paths=extra_paths)
    suggestions = (
        suggest_lemma_packs(available, already_loaded=[p.manifest.pack_id for p in loaded], signal_text=signal_text)
        if auto_hint
        else []
    )
    allowed = set(layers) if layers is not None else None
    all_cards = [c for p in loaded for c in p.lemmas]
    shown_cards = [c for c in all_cards if allowed is None or c.best_layer in allowed]
    candidates = candidate_cards(shown_cards, signal_text, profile)
    pack_summary = ", ".join(f"{p.manifest.pack_id}@{p.manifest.version} ({len(p.lemmas)})" for p in loaded)
    lines = [
        f"已加载约束引理包：{pack_summary}。初筛 {len(candidates)} 条，层内 {len(shown_cards)} 条。"
        "仅作候选；未列出不代表不适用。补测时可用 UTProject(action=\"lemmas\", lemma_view=\"all\") 复查全部已加载引理。",
        *(f'{c.id} [{c.best_layer}] {c.title}' for c in candidates[:24]),
    ]
    if len(candidates) > 24:
        lines.append('其余候选请用 UTProject(action="lemmas", lemma_view="candidates") 查看。')
    if suggestions:
        hint_items = "; ".join(f"{pid}（命中：{', '.join(hits[:4])}）" for pid, hits in suggestions)
        lines.append(
            f"检测到可能适用的未加载领域/协议引理包（仅提示，不自动加载；如需启用请配置 runtime_options.ut_lemma_packs）：{hint_items}"
        )
    return "\n".join(lines), loaded, suggestions


def discover_package_skills() -> dict[str, dict]:
    """Discover optional package-bundled SKILL.md entries exposed via ``ucagent.skill_packages``."""
    discovered: dict[str, dict] = {}
    for ep in metadata.entry_points(group=SKILL_ENTRY_POINT_GROUP):
        provider = ep.load()
        raw_root = provider() if callable(provider) else provider
        raw_path = Path(raw_root)
        if raw_path.is_symlink():
            continue
        root = raw_path.resolve()
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            skill_md = child / "SKILL.md"
            if not child.is_dir() or child.is_symlink() or not skill_md.is_file() or skill_md.is_symlink():
                continue
            name = child.name
            if name in discovered:
                raise ValueError(f"Duplicate package skill {name!r} from {ep.name!r} and {discovered[name]['provider']!r}")
            discovered[name] = {"name": name, "provider": ep.name, "path": skill_md}
    return discovered


def query_package_skill(skill_name: str, *, section: str | None = None) -> dict:
    """Read one discovered package skill's SKILL.md (or a single Markdown section)."""
    skills = discover_package_skills()
    if skill_name not in skills:
        return {
            "ok": False,
            "error_code": "UT_LEMMA_SKILL_NOT_FOUND",
            "available_skills": sorted(skills),
            "error": f"未找到已安装的扩展包技能：{skill_name!r}；当前可用：{sorted(skills)}。",
            "next_action": "从 available_skills 选择技能名，或确认已安装对应引理/规范扩展包（如 uca-lemma-soc / uca-lemma-riscv-spec）。",
        }
    entry = skills[skill_name]
    text = entry["path"].read_text(encoding="utf-8")
    lines = text.splitlines()
    in_fence = False
    in_frontmatter = bool(lines and lines[0].strip() == "---")
    headings: list[tuple[int, int, str]] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if in_frontmatter:
            if idx > 0 and stripped == "---":
                in_frontmatter = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_RE.match(line)
        if match:
            headings.append((len(match.group(1)), idx, match.group(2).strip()))
    sections_map = {str(i): title for i, (_, _, title) in enumerate(headings, 1)}
    base = {
        "ok": True,
        "skill": skill_name,
        "provider": entry["provider"],
        "available_skills": sorted(skills),
        "source": str(entry["path"]),
        "sections": sections_map,
    }
    if section is None:
        return {**base, "content": text}
    key = section.strip()
    matches = [int(key) - 1] if key in sections_map else [
        i for i, (_, _, title) in enumerate(headings) if title == key
    ]
    if len(matches) != 1:
        return {
            **base,
            "ok": False,
            "error_code": "UT_LEMMA_SKILL_SECTION_UNAVAILABLE",
            "error": f"技能 {skill_name!r} 不存在或无法唯一匹配小节 {section!r}。",
            "next_action": "从 sections 中选择编号或完整标题重试。",
        }
    idx = matches[0]
    level, start, title = headings[idx]
    raw_lines = text.splitlines(keepends=True)
    end = next((line_no for depth, line_no, _ in headings[idx + 1:] if depth <= level), len(raw_lines))
    return {**base, "section": title, "content": "".join(raw_lines[start:end])}
