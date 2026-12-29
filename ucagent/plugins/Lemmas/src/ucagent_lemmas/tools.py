"""Generic MCP tool exposing constraint lemmas and installed lemma/spec package skills to any UCAgent workflow."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ucagent import UCTool

from .registry import query_lemmas, query_package_skill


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
    layers: list[Literal['ut', 'formal', 'it', 'system', 'static']] | None = Field(
        default=None, min_length=1, max_length=5,
        description='Optional best_layer filter (subset of ["ut", "formal", "it", "system", "static"]) when listing the index.',
    )


def _cfg_first(cfg: Any, keys: tuple[str, ...], default: Any = None) -> Any:
    """Prefer a shared plugin setting over its workflow counterpart."""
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
    budget_category: str = Field(default="inspect", exclude=True)
    description: str = (
        "Inspect loaded orthogonal hardware constraint lemmas (index, full cards by lemma_ids) "
        "or read bundled SKILL.md guidance from installed lemma/spec extension packages."
    )
    args_schema: type[BaseModel] = QueryLemmasArgs
    workspace: str
    dut: str = ""
    cfg: Any = None

    def _run(self, lemma_ids=None, skill=None, section=None, layers=None, run_manager=None) -> dict:
        """Inspect an installed skill, a loaded card, or the requested layers of the index."""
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

            chunks = [self.dut]
            if not args.lemma_ids and auto_hint:
                root = Path(self.workspace).resolve()
                for rel in _cfg_first(self.cfg, ('runtime_options.ut_rtl_dirs',), []) or []:
                    target = (root / rel).resolve()
                    if not target.is_relative_to(root):
                        continue
                    for path in sorted(target.iterdir()) if target.is_dir() else [target]:
                        if (path.suffix.lower() not in {'.v', '.sv', '.vh', '.svh', '.scala', '.fir'}
                                or not path.is_file() or not path.resolve().is_relative_to(root)):
                            continue
                        with path.open(encoding='utf-8', errors='ignore') as stream:
                            chunks.append(stream.read(32768))
                        if len(chunks) == 4:
                            break
                    if len(chunks) == 4:
                        break
            return query_lemmas(selected, extra_paths=extra_paths, lemma_ids=args.lemma_ids,
                                layers=active_layers, signal_text='\n'.join(chunks), auto_hint=auto_hint)
        except (ValueError, KeyError, TypeError, OSError) as error:
            return {"ok": False, "error_code": "LEMMA_TOOL_ERROR", "error": str(error)[:2000]}


def create_tools(context) -> list[UCTool]:
    """Instantiate the shared QueryLemmas tool for any active workflow."""
    return [QueryLemmas(workspace=str(context.workspace), dut=str(context.dut_name or ""), cfg=context.cfg)]
