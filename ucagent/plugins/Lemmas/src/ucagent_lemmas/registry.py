"""Discover, validate, selectively load, and render cross-cutting constraint lemmas.

Lemmas are orthogonal constraints over behavior, NOT functional specs:
- They are never staged into ``inputs/`` and never inflate ``basis: confirmed`` counts.
- Built-in Tier 0 (``core-rtl``) loads by default; Tier 1 domain/protocol packs are
  discovered via the ``ucagent.lemma_packs`` entry-point group (or explicit local paths)
  and are loaded ONLY when explicitly requested via ``runtime_options.ut_lemma_packs``.
- Auto-match hints suggest candidate packs from port/module text without force-loading.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
import re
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

    model_config = ConfigDict(extra="forbid")

    id: str
    pack: str
    version: str
    title: str
    applies_when: list[str] = Field(min_length=1)
    statement: str = Field(min_length=10)
    formal_hint: str | None = None
    exceptions_and_waivers: list[str] = Field(min_length=1)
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

    model_config = ConfigDict(extra="forbid")

    pack_id: str
    version: str
    tier: Literal[0, 1, 2]
    kind: Literal["universal", "domain", "protocol", "project"]
    title: str
    description: str = ""
    license: str = "Apache-2.0"
    tags: list[str] = Field(default_factory=list)
    lemmas_file: str = "lemmas.yaml"
    auto_match_hints: list[str] = Field(default_factory=list)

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
    def _check_hints(cls, value: list[str]) -> list[str]:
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
    return Path(__file__).resolve().parent / BUILTIN_PACK_ID


def load_lemma_pack(pack_dir: Path | str, *, source: str = "path") -> LemmaPack:
    """Load and validate a single lemma pack directory containing manifest + lemmas YAML."""
    root = Path(pack_dir).resolve()
    manifest_path = root / "manifest.yaml"
    if not manifest_path.is_file():
        raise ValueError(f"Lemma pack missing manifest.yaml: {root}")
    raw_manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw_manifest, dict):
        raise ValueError(f"Lemma pack manifest must be a YAML mapping: {manifest_path}")
    manifest = LemmaPackManifest.model_validate(raw_manifest)
    lemmas_path = (root / manifest.lemmas_file).resolve()
    if not lemmas_path.is_relative_to(root) or not lemmas_path.is_file():
        raise ValueError(f"Lemma pack lemmas_file missing or escapes pack root: {manifest.lemmas_file!r}")
    raw_lemmas = yaml.safe_load(lemmas_path.read_text(encoding="utf-8"))
    if not isinstance(raw_lemmas, dict) or not isinstance(raw_lemmas.get("lemmas"), list):
        raise ValueError(f"Lemma file must contain a 'lemmas' list: {lemmas_path}")
    cards: list[LemmaCard] = []
    seen_ids: set[str] = set()
    for item in raw_lemmas["lemmas"]:
        card = LemmaCard.model_validate(item)
        if card.pack != manifest.pack_id:
            raise ValueError(f"Lemma {card.id} declares pack={card.pack!r}, expected {manifest.pack_id!r}")
        if card.id in seen_ids:
            raise ValueError(f"Duplicate lemma id {card.id!r} in pack {manifest.pack_id!r}")
        seen_ids.add(card.id)
        cards.append(card)
    if not cards:
        raise ValueError(f"Lemma pack {manifest.pack_id!r} contains no lemmas")
    return LemmaPack(manifest=manifest, lemmas=tuple(cards), root=root, source=source)


def discover_lemma_packs(extra_paths: Iterable[Path | str] | None = None) -> dict[str, LemmaPack]:
    """Return built-in Tier 0 plus discovered entry-point and explicit local lemma packs."""
    packs: dict[str, LemmaPack] = {}
    builtin = load_lemma_pack(_builtin_pack_dir(), source="builtin")
    packs[builtin.manifest.pack_id] = builtin

    for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
        provider = ep.load()
        target = provider() if callable(provider) else provider
        pack = target if isinstance(target, LemmaPack) else load_lemma_pack(target, source=f"entry_point:{ep.name}")
        if pack.manifest.pack_id in packs and pack.manifest.pack_id != BUILTIN_PACK_ID:
            raise ValueError(f"Duplicate lemma pack id {pack.manifest.pack_id!r} from entry point {ep.name!r}")
        if pack.manifest.pack_id == BUILTIN_PACK_ID:
            raise ValueError(f"Plugin entry point {ep.name!r} may not override built-in pack {BUILTIN_PACK_ID!r}")
        packs[pack.manifest.pack_id] = pack

    for raw_path in extra_paths or ():
        path = Path(raw_path)
        candidates = [path] if (path / "manifest.yaml").is_file() else sorted(
            child for child in path.iterdir() if child.is_dir() and (child / "manifest.yaml").is_file()
        ) if path.is_dir() else [path]
        for candidate in candidates:
            pack = load_lemma_pack(candidate, source=f"path:{candidate}")
            if pack.manifest.pack_id == BUILTIN_PACK_ID:
                raise ValueError(f"External pack at {candidate} may not override built-in {BUILTIN_PACK_ID!r}")
            if pack.manifest.pack_id in packs:
                raise ValueError(f"Duplicate lemma pack id {pack.manifest.pack_id!r} from {candidate}")
            packs[pack.manifest.pack_id] = pack
    return packs


def load_selected_lemmas(
    selected: Iterable[str] | None = None,
    *,
    extra_paths: Iterable[Path | str] | None = None,
) -> tuple[list[LemmaPack], dict[str, LemmaPack]]:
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
    available: dict[str, LemmaPack],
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
        pack = available[pack_id]
        matched = [hint for hint in pack.manifest.auto_match_hints if re.search(hint, signal_text, re.I)]
        if matched:
            suggestions.append((pack_id, matched))
    return suggestions


def render_lemma_index(
    packs: Iterable[LemmaPack],
    *,
    layers: Iterable[str] | None = None,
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
            if allowed is not None and card.best_layer not in allowed:
                continue
            applies = "; ".join(card.applies_when).replace("|", "/")
            title = card.title.replace("|", "/")
            lines.append(f"| `{card.id}` | `{tag}` | `{card.best_layer}` | {title} | {applies} |")
    return "\n".join(lines)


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
    deferred_cards = [c for c in all_cards if allowed is not None and c.best_layer not in allowed]
    pack_summary = ", ".join(f"{p.manifest.pack_id}@{p.manifest.version} ({len(p.lemmas)})" for p in loaded)
    layer_note = (
        f"按层级过滤仅展开 {sorted(allowed)}（{len(shown_cards)}/{len(all_cards)} 条；其余 {len(deferred_cards)} 条应诚实移交对应验证层而非强行造脆弱 UT）"
        if allowed is not None
        else "Layer 导引：`ut` 为单模块 UT 主攻；`formal` 建议辅以 BMC/SVA（UT 可做定向压测）；`it`/`system`/`static` 若超出当前单模块边界，可显式记录移交而非脑造脆弱 mock"
    )
    lines = [
        f"已加载约束引理包：{pack_summary}（横切底线约束，不放入 inputs/，不计入 FC/CK 的 confirmed 数量）。",
        f"{layer_note}。",
        "使用分工：Design Spec 中列《适用引理清单》（APPLIES / WAIVED / NOT_APPLICABLE；WAIVED 须附上游/协议/配置证据，不得写“当前 RTL 如此”）；"
        "TestPlan 将 APPLIES 条目的 trigger_recipe 与 observation_points 展开进 invariant/CH-*:guarantee 检查项，禁止用当前 RTL 覆盖引理断言；"
        "报 Bug 时引用 `id (pack@version)` 并要求修复或书面豁免。",
        render_lemma_index(loaded, layers=layers),
    ]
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
        root = Path(raw_root).resolve()
        if not root.is_dir() or root.is_symlink():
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
