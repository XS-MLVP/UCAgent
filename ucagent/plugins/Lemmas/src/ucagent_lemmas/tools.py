"""Generic MCP tool exposing constraint lemmas and installed lemma/spec package skills to any UCAgent workflow."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from ucagent import UCTool

from .registry import (
    discover_package_skills,
    load_selected_lemmas,
    query_package_skill,
    render_lemma_card,
    render_lemma_index,
    suggest_lemma_packs,
)


class QueryLemmasArgs(BaseModel):
    """Arguments for inspecting loaded constraint lemmas or bundled extension skills."""

    model_config = ConfigDict(extra="forbid")
    lemma_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, min_length=1, max_length=10,
        description='Up to ten lemma IDs (e.g. ["L-HS-HOLD-01"]) to expand full structured cards. Omit for index and suggestions.',
    )
    skill: str | None = Field(
        default=None, pattern="^[a-z][a-z0-9-]{0,63}$",
        description='Read a bundled SKILL.md exposed by an installed lemma/spec package (e.g. "uca-lemma-soc" or "uca-lemma-riscv-spec").',
    )
    section: str | None = Field(
        default=None, min_length=1, max_length=160,
        description="Optional Markdown heading or 1-based section ID when reading a skill.",
    )
    layers: list[str] | None = Field(
        default=None, min_length=1, max_length=5,
        description='Optional best_layer filter (subset of ["ut", "formal", "it", "system", "static"]) when listing the index.',
    )


def _cfg_first(cfg: Any, keys: tuple[str, ...], default: Any = None) -> Any:
    if cfg is None:
        return default
    for key in keys:
        val = cfg.get_value(key, None)
        if val is not None:
            return val
    return default


class QueryLemmas(UCTool):
    """Inspect Tier 0/plugin hardware constraint lemmas and external lemma/spec package skills."""

    name: str = "QueryLemmas"
    description: str = (
        "Inspect loaded orthogonal hardware constraint lemmas (index, full cards by lemma_ids) "
        "or read bundled SKILL.md guidance from installed lemma/spec extension packages."
    )
    args_schema: type[BaseModel] = QueryLemmasArgs
    workspace: str
    dut: str = ""
    cfg: Any = None

    def _run(self, lemma_ids=None, skill=None, section=None, layers=None, run_manager=None) -> dict:
        try:
            args = QueryLemmasArgs(lemma_ids=lemma_ids, skill=skill, section=section, layers=layers)
            if args.lemma_ids is not None and args.skill is not None:
                raise ValueError("Provide either lemma_ids or skill, not both")
            if args.section is not None and args.skill is None:
                raise ValueError("Provide section only together with skill")
            if args.skill is not None:
                return query_package_skill(args.skill, section=args.section)

            selected = _cfg_first(self.cfg, ("runtime_options.lemma_packs", "runtime_options.ut_lemma_packs"), None)
            extra_paths = _cfg_first(self.cfg, ("runtime_options.lemma_pack_paths", "runtime_options.ut_lemma_pack_paths"), None)
            auto_hint = bool(_cfg_first(self.cfg, ("runtime_options.lemma_auto_hint", "runtime_options.ut_lemma_auto_hint"), True))
            cfg_layers = _cfg_first(self.cfg, ("runtime_options.lemma_layers", "runtime_options.ut_lemma_layers"), None)
            active_layers = args.layers if args.layers is not None else cfg_layers

            loaded, available = load_selected_lemmas(selected, extra_paths=extra_paths)
            pack_tags = [f"{p.manifest.pack_id}@{p.manifest.version}" for p in loaded]
            card_map = {card.id: card for pack in loaded for card in pack.lemmas}

            if args.lemma_ids is None:
                suggestions = []
                if auto_hint:
                    chunks = [str(self.dut)] if self.dut else []
                    ws_root = Path(self.workspace).resolve()
                    rtl_entries = _cfg_first(self.cfg, ("runtime_options.ut_rtl_dirs",), None) or []
                    rtl_suffixes = {".v", ".sv", ".vh", ".svh", ".scala", ".fir"}
                    seen_files: list[Path] = []
                    for rel in rtl_entries:
                        target = (ws_root / rel).resolve()
                        if not target.is_relative_to(ws_root):
                            continue
                        if target.is_file() and target.suffix.lower() in rtl_suffixes:
                            seen_files.append(target)
                        elif target.is_dir():
                            seen_files.extend(sorted(p for p in target.iterdir() if p.is_file() and p.suffix.lower() in rtl_suffixes))
                        if len(seen_files) >= 3:
                            break
                    for rtl_file in seen_files[:3]:
                        try:
                            chunks.append(rtl_file.read_text(encoding="utf-8", errors="ignore")[:32768])
                        except OSError:
                            pass
                    suggestions = [
                        {"pack_id": pid, "matched": hits}
                        for pid, hits in suggest_lemma_packs(
                            available,
                            already_loaded=[p.manifest.pack_id for p in loaded],
                            signal_text="\n".join(chunks),
                        )
                    ]
                allowed = set(active_layers) if active_layers is not None else None
                visible_ids = sorted(
                    cid for cid, card in card_map.items()
                    if allowed is None or card.best_layer in allowed
                )
                resp: dict[str, Any] = {
                    "ok": True,
                    "loaded_packs": pack_tags,
                    "lemma_ids": visible_ids,
                    "index_markdown": render_lemma_index(loaded, layers=active_layers),
                    "suggestions": suggestions,
                    "available_skills": sorted(discover_package_skills()),
                }
                if active_layers is not None:
                    resp["layers_filter"] = list(active_layers)
                    resp["deferred_count"] = len(card_map) - len(visible_ids)
                return resp

            requested = list(dict.fromkeys(args.lemma_ids))
            missing = [cid for cid in requested if cid not in card_map]
            if missing:
                unloaded_index = {
                    card.id: pack.manifest.pack_id
                    for pack_id, pack in available.items()
                    if pack_id not in {p.manifest.pack_id for p in loaded}
                    for card in pack.lemmas
                }
                unloaded_hits = {cid: unloaded_index[cid] for cid in missing if cid in unloaded_index}
                hint = (
                    f"其中 {unloaded_hits} 属于未加载插件包，请通过 runtime_options.lemma_packs 或 ut_lemma_packs 启用。"
                    if unloaded_hits else "请核对已加载引理 ID，或省略 lemma_ids 查看完整索引。"
                )
                return {
                    "ok": False,
                    "error_code": "LEMMA_NOT_FOUND",
                    "missing_ids": missing,
                    "unloaded_matches": unloaded_hits,
                    "available_ids": sorted(card_map),
                    "error": f"未找到已加载引理：{missing}。{hint}",
                    "next_action": hint,
                }
            return {
                "ok": True,
                "loaded_packs": pack_tags,
                "cards": [
                    {
                        "id": cid,
                        "pack": card_map[cid].pack,
                        "version": card_map[cid].version,
                        "best_layer": card_map[cid].best_layer,
                        "title": card_map[cid].title,
                        "violation_severity_hint": card_map[cid].violation_severity_hint,
                        "markdown": render_lemma_card(card_map[cid]),
                    }
                    for cid in requested
                ],
            }
        except (ValueError, KeyError, TypeError, OSError) as error:
            return {"ok": False, "error_code": "LEMMA_TOOL_ERROR", "error": str(error)[:2000]}


def create_tools(context) -> list[UCTool]:
    """Instantiate the shared QueryLemmas tool for any active workflow."""
    return [QueryLemmas(workspace=str(context.workspace), dut=str(context.dut_name or ""), cfg=context.cfg)]
