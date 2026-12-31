# -*- coding: utf-8 -*-
"""Categorized soft/hard tool budget governance scoped by backend turn and stage.

Each ``turn`` corresponds to one ``AgentSession.run_turn()`` boundary. For
managed CLI backends (such as Codex or OpenCode), a single ``run_turn()`` wraps
the entire subprocess execution and may contain multiple internal LLM requests
and tool calls; turn budgets apply across all calls within that ``run_turn()``
and reset on the next ``run_turn()`` or forward stage/batch progress.
"""

import threading
from typing import Any

from ucagent.util.file_policy import normalize_relative_path


_ALLOWED_TOP_KEYS = frozenset(
    {"enable", "default_hard_overrun", "tool_categories", "turn", "stage"}
)
_ALLOWED_RULE_KEYS = frozenset({"max_effective", "max_trial_error", "hard_overrun"})
_VALID_OUTCOMES = frozenset({"effective", "trial_error", "exempt"})

DEFAULT_TOOL_CATEGORIES: dict[str, frozenset[str]] = {
    "control": frozenset(
        {
            "CurrentTips",
            "Check",
            "Complete",
            "SetCurrentStageJournal",
            "JournalInfo",
            "RoleInfo",
            "Exit",
            "GoToStage",
            "Status",
            "Detail",
            "SubmitTaskResult",
            "CompleteSubStage",
            "ListSkill",
            "ToDoState",
            "GetToDoSummary",
            "CreateToDo",
            "CompleteToDoSteps",
            "UndoToDoSteps",
            "ResetToDo",
            "HumanHelp",
            "ArbitContextSummary",
        }
    ),
    "inspect": frozenset(
        {
            "ReadTextFile",
            "ReadBinFile",
            "PathList",
            "SearchText",
            "GetFileInfo",
            "FindFiles",
            "SemanticSearchInGuideDoc",
            "MemoryGet",
            "WorkDiff",
            "StageDiff",
        }
    ),
    "mutate": frozenset(
        {
            "EditTextFile",
            "DeleteTextLines",
            "ReplaceStringInFile",
            "DeleteFile",
            "CopyFile",
            "MoveFile",
            "CreateDirectory",
            "MemoryPut",
            "WorkCommit",
            "StageCommit",
        }
    ),
    "execution": frozenset({"RunBashCommand", "RunSkillScript"}),
}

_TOOL_TO_DEFAULT_CATEGORY: dict[str, str] = {
    tool_name: category
    for category, names in DEFAULT_TOOL_CATEGORIES.items()
    for tool_name in names
}


class ToolBudgetExceeded(RuntimeError):
    """Raised when a tool category keeps exceeding its soft budget past hard_overrun."""

    def __init__(self, diagnostic: dict[str, Any]):
        """Store the structured diagnostic payload alongside the exception message."""
        self.diagnostic = dict(diagnostic)
        super().__init__(str(diagnostic.get("error", "Tool budget exceeded.")))


def _as_plain_dict(value: Any, label: str) -> dict[str, Any]:
    """Convert a Config-like mapping to a plain dict or raise ValueError."""
    if hasattr(value, "as_dict"):
        value = value.as_dict()
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return value


def _require_non_negative_int(value: Any, label: str) -> int:
    """Validate a strict non-negative integer (rejecting booleans)."""
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def parse_category_rule(
    raw: Any,
    *,
    default_hard_overrun: int = 3,
    label: str = "tool_budget rule",
) -> dict[str, int]:
    """Parse and strictly validate one category budget rule mapping."""
    mapping = _as_plain_dict(raw, label)
    unknown = sorted(set(mapping.keys()) - _ALLOWED_RULE_KEYS)
    if unknown:
        raise ValueError(f"{label} contains unknown keys: {unknown}")
    rule: dict[str, int] = {}
    for key in ("max_effective", "max_trial_error"):
        if key in mapping and mapping[key] is not None:
            value = _require_non_negative_int(mapping[key], f"{label}.{key}")
            if value < 1:
                raise ValueError(f"{label}.{key} must be a positive integer")
            rule[key] = value
    if "hard_overrun" in mapping and mapping["hard_overrun"] is not None:
        rule["hard_overrun"] = _require_non_negative_int(
            mapping["hard_overrun"], f"{label}.hard_overrun"
        )
    else:
        rule["hard_overrun"] = _require_non_negative_int(
            default_hard_overrun, f"{label}.default_hard_overrun"
        )
    return rule


def _parse_category_rules(
    raw: Any,
    *,
    default_hard_overrun: int,
    label: str,
) -> dict[str, dict[str, int]]:
    """Parse a mapping of ``category -> budget rule``."""
    if raw is None:
        return {}
    mapping = _as_plain_dict(raw, label)
    rules: dict[str, dict[str, int]] = {}
    for category, rule_raw in mapping.items():
        if not isinstance(category, str) or not category.strip():
            raise ValueError(f"{label} category keys must be non-empty strings")
        category = category.strip()
        if category == "control":
            raise ValueError(f"{label} cannot constrain exempt category 'control'")
        rules[category] = parse_category_rule(
            rule_raw,
            default_hard_overrun=default_hard_overrun,
            label=f"{label}.{category}",
        )
    return rules


def parse_stage_tool_budget(
    raw: Any,
    *,
    default_hard_overrun: int = 3,
    stage_name: str = "",
) -> dict[str, dict[str, int]] | None:
    """Parse optional per-stage ``tool_budget`` rules from stage YAML configuration."""
    if raw is None:
        return None
    label = f"stage '{stage_name}' tool_budget" if stage_name else "stage.tool_budget"
    return _parse_category_rules(
        raw, default_hard_overrun=default_hard_overrun, label=label
    )


def resolve_tool_budget_config(cfg: Any) -> dict[str, Any]:
    """Read and strictly validate the ``tool_budget`` configuration section."""
    default = {
        "enable": False,
        "default_hard_overrun": 3,
        "tool_categories": {},
        "turn": {},
        "stage": {},
    }
    section = None
    if cfg is not None:
        get_value = getattr(cfg, "get_value", None)
        if callable(get_value):
            section = get_value("tool_budget", None)
        elif isinstance(cfg, dict):
            section = cfg.get("tool_budget")
    if section is None:
        return default
    mapping = _as_plain_dict(section, "tool_budget")
    unknown = sorted(set(mapping.keys()) - _ALLOWED_TOP_KEYS)
    if unknown:
        raise ValueError(f"tool_budget contains unknown keys: {unknown}")

    enable = mapping.get("enable", False)
    if type(enable) is not bool:
        raise ValueError("tool_budget.enable must be a boolean")
    default_hard_overrun = _require_non_negative_int(
        mapping.get("default_hard_overrun", 3),
        "tool_budget.default_hard_overrun",
    )

    raw_categories = mapping.get("tool_categories", {}) or {}
    cat_map = _as_plain_dict(raw_categories, "tool_budget.tool_categories")
    tool_categories: dict[str, str] = {}
    for tool_name, category in cat_map.items():
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise ValueError("tool_budget.tool_categories keys must be non-empty strings")
        if not isinstance(category, str) or not category.strip():
            raise ValueError(
                f"tool_budget.tool_categories.{tool_name} must be a non-empty string"
            )
        tool_categories[tool_name.strip()] = category.strip()

    return {
        "enable": enable,
        "default_hard_overrun": default_hard_overrun,
        "tool_categories": tool_categories,
        "turn": _parse_category_rules(
            mapping.get("turn", {}),
            default_hard_overrun=default_hard_overrun,
            label="tool_budget.turn",
        ),
        "stage": _parse_category_rules(
            mapping.get("stage", {}),
            default_hard_overrun=default_hard_overrun,
            label="tool_budget.stage",
        ),
    }


def normalize_reference_path(path: str) -> str | None:
    """Use the file tools' path identity and leave invalid paths unmatched."""
    # ReadTextFile rejects a trailing slash even when normpath would remove it.
    if not isinstance(path, str) or path.endswith("/"):
        return None
    try:
        return normalize_relative_path(path)
    except ValueError:
        return None


def match_unread_reference(reference_files: dict[str, bool], path: str) -> tuple[str, str] | None:
    """Return the declared key for read evidence and the canonical key for admission."""
    target = normalize_reference_path(path)
    if target is None:
        return None
    if reference_files.get(path) is False:
        return path, target
    for ref_path, was_read in reference_files.items():
        if not was_read and normalize_reference_path(ref_path) == target:
            return ref_path, target
    return None


def _new_counter() -> dict[str, int]:
    """Return a zeroed outcome counter dictionary for one category."""
    return {"effective": 0, "trial_error": 0, "soft_overrun": 0, "in_flight": 0}


class ToolBudgetGovernor:
    """Thread-safe governor enforcing soft convergence budgets with hard overrun escalation."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        default_hard_overrun: int = 3,
        tool_categories: dict[str, str] | None = None,
        turn_rules: dict[str, dict[str, int]] | None = None,
        stage_rules: dict[str, dict[str, int]] | None = None,
        stage_manager: Any = None,
    ):
        """Initialize budget rules and empty per-turn/per-stage counters."""
        self.enabled = bool(enabled)
        self.default_hard_overrun = _require_non_negative_int(
            default_hard_overrun, "default_hard_overrun"
        )
        self.tool_categories = dict(tool_categories or {})
        self.turn_rules = {k: dict(v) for k, v in (turn_rules or {}).items()}
        self.stage_rules = {k: dict(v) for k, v in (stage_rules or {}).items()}
        self.stage_manager = stage_manager
        self._lock = threading.RLock()
        self._last_stage_index = self._read_stage_index()
        self._max_stage_index = self._last_stage_index
        self._turn_counts: dict[str, dict[str, int]] = {}
        self._turn_epoch = 0
        self._stage_buckets: dict[int | None, dict[str, dict[str, int]]] = {}
        self._stage_epochs: dict[int | None, int] = {}
        self._ref_exempt_in_flight: set[tuple[int | None, str]] = set()
        self._soft_blocked = 0
        self._hard_blocked = 0
        self._stage_resets = 0
        self._turn_resets = 0

    @classmethod
    def from_config(cls, cfg: Any, *, stage_manager: Any = None) -> "ToolBudgetGovernor":
        """Construct a ToolBudgetGovernor from resolved UCAgent configuration."""
        parsed = resolve_tool_budget_config(cfg)
        return cls(
            enabled=parsed["enable"],
            default_hard_overrun=parsed["default_hard_overrun"],
            tool_categories=parsed["tool_categories"],
            turn_rules=parsed["turn"],
            stage_rules=parsed["stage"],
            stage_manager=stage_manager,
        )

    def _read_stage_index(self) -> int | None:
        """Read the current stage index when a StageManager is attached."""
        if self.stage_manager is None:
            return None
        value = getattr(self.stage_manager, "stage_index", None)
        return value if type(value) is int else None

    def _current_stage_rules(self) -> dict[str, dict[str, int]]:
        """Read optional per-stage budget overrides from the active VerifyStage."""
        if self.stage_manager is None:
            return {}
        getter = getattr(self.stage_manager, "get_current_stage", None)
        if not callable(getter):
            return {}
        try:
            stage = getter()
        except Exception:
            return {}
        overrides = getattr(stage, "tool_budget", None) if stage is not None else None
        return overrides if isinstance(overrides, dict) else {}

    def _sync_stage_boundary(self) -> None:
        """Preserve per-stage buckets across visits and reset turn counters on forward progress."""
        current = self._read_stage_index()
        if current != self._last_stage_index:
            self._last_stage_index = current
            self._stage_resets += 1
            if current is not None and (
                self._max_stage_index is None or current > self._max_stage_index
            ):
                self._max_stage_index = current
                self._turn_counts.clear()
                self._turn_epoch += 1

    def _active_stage_counts(self) -> dict[str, dict[str, int]]:
        """Return the counter dictionary for the current stage index."""
        return self._stage_buckets.setdefault(self._last_stage_index, {})

    def category_for(self, tool: Any) -> str:
        """Resolve a tool's budget category using override, declaration, then defaults."""
        name = tool if isinstance(tool, str) else getattr(tool, "name", "")
        if name in self.tool_categories:
            return self.tool_categories[name]
        declared = None if isinstance(tool, str) else getattr(tool, "budget_category", None)
        if isinstance(declared, str) and declared.strip() and declared.strip() != "general":
            return declared.strip()
        return _TOOL_TO_DEFAULT_CATEGORY.get(name, "general")

    def _effective_rule(self, scope: str, category: str) -> dict[str, int] | None:
        """Return the active rule for ``(scope, category)`` or None when unlimited."""
        if scope == "turn":
            return self.turn_rules.get(category)
        if scope == "stage":
            overrides = self._current_stage_rules()
            if category in overrides:
                return overrides[category]
            return self.stage_rules.get(category)
        return None

    def reset_turn(self) -> None:
        """Clear turn-scoped counters at the beginning of a new ``AgentSession.run_turn()``.

        For managed CLI backends (e.g., Codex, OpenCode), one ``run_turn()`` may
        span multiple internal LLM requests and MCP tool calls; this reset runs
        only when the next ``run_turn()`` begins (or on forward stage/batch progress).
        """
        with self._lock:
            self._sync_stage_boundary()
            self._turn_counts.clear()
            self._turn_epoch += 1
            self._max_stage_index = self._last_stage_index
            self._turn_resets += 1

    def reset_stage(self) -> None:
        """Clear the active stage bucket and turn counters on stage/batch advancement."""
        with self._lock:
            current = self._read_stage_index()
            self._last_stage_index = current
            if current is not None and (
                self._max_stage_index is None or current > self._max_stage_index
            ):
                self._max_stage_index = current
            self._stage_buckets.pop(current, None)
            self._stage_epochs[current] = self._stage_epochs.get(current, 0) + 1
            self._turn_counts.clear()
            self._turn_epoch += 1
            self._stage_resets += 1

    def _build_diagnostic(
        self,
        *,
        tool_name: str,
        category: str,
        scope: str,
        limit_kind: str,
        observed: int,
        limit: int,
        overrun: int,
        hard_overrun: int,
    ) -> dict[str, Any]:
        """Build a concise, deterministic convergence diagnostic for blocked calls."""
        return {
            "error_code": "TOOL_BUDGET_CONVERGE_REQUIRED",
            "error": (
                f"Tool '{tool_name}' (category '{category}') reached its {scope} "
                f"{limit_kind} budget ({observed}/{limit})."
            ),
            "tool": tool_name,
            "category": category,
            "scope": scope,
            "limit_kind": limit_kind,
            "observed": observed,
            "limit": limit,
            "overrun": overrun,
            "hard_overrun": hard_overrun,
            "next_action": (
                "Stop issuing more calls in this category for the current "
                f"{scope}. Consolidate findings already gathered and call Check, "
                "Complete, or update the required output artifact before continuing."
            ),
        }

    def _match_unread_reference_path(
        self, tool_name: str, raw_args: Any, stage_index: int | None
    ) -> tuple[int | None, str] | None:
        """Return ``(stage_index, canonical_path)`` for an unread active-stage reference read."""
        if tool_name != "ReadTextFile" or not isinstance(raw_args, dict):
            return None
        if self.stage_manager is None:
            return None
        getter = getattr(self.stage_manager, "get_current_stage", None)
        if not callable(getter):
            return None
        try:
            stage = getter()
        except Exception:
            return None
        ref_files = getattr(stage, "reference_files", None) if stage is not None else None
        if not isinstance(ref_files, dict) or not ref_files:
            return None

        match = match_unread_reference(ref_files, raw_args.get("path"))
        return (stage_index, match[1]) if match is not None else None

    def _evaluate_admission(
        self, tool: Any, *, reserve: bool, raw_args: Any = None
    ) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
        """Evaluate budget rules under lock and optionally reserve an in-flight lease."""
        if not self.enabled:
            return "allow", None, None
        category = self.category_for(tool)
        if category == "control":
            return "allow", None, None
        tool_name = tool if isinstance(tool, str) else getattr(tool, "name", "unknown")
        with self._lock:
            self._sync_stage_boundary()
            stage_index = self._last_stage_index
            ref_key = self._match_unread_reference_path(tool_name, raw_args, stage_index)
            if ref_key is not None and ref_key not in self._ref_exempt_in_flight:
                lease = None
                if reserve:
                    self._ref_exempt_in_flight.add(ref_key)
                    lease = {
                        "category": category,
                        "turn_epoch": self._turn_epoch,
                        "stage_index": stage_index,
                        "stage_epoch": self._stage_epochs.get(stage_index, 0),
                        "ref_exempt_key": ref_key,
                        "settled": False,
                    }
                return "allow", None, lease
            stage_counts = self._active_stage_counts()
            for scope, store in (("turn", self._turn_counts), ("stage", stage_counts)):
                rule = self._effective_rule(scope, category)
                if not rule:
                    continue
                counter = store.get(category)
                if counter is None:
                    continue
                for limit_key, count_key in (
                    ("max_effective", "effective"),
                    ("max_trial_error", "trial_error"),
                ):
                    limit = rule.get(limit_key)
                    if limit is None:
                        continue
                    observed = (
                        counter["effective"] + counter["in_flight"]
                        if count_key == "effective"
                        else counter["trial_error"]
                    )
                    if observed < limit:
                        continue
                    counter["soft_overrun"] += 1
                    overrun = counter["soft_overrun"]
                    hard_overrun = int(rule.get("hard_overrun", self.default_hard_overrun))
                    diagnostic = self._build_diagnostic(
                        tool_name=tool_name,
                        category=category,
                        scope=scope,
                        limit_kind=count_key,
                        observed=observed,
                        limit=limit,
                        overrun=overrun,
                        hard_overrun=hard_overrun,
                    )
                    if hard_overrun > 0 and overrun > hard_overrun:
                        self._hard_blocked += 1
                        raise ToolBudgetExceeded(diagnostic)
                    self._soft_blocked += 1
                    return "soft_block", diagnostic, None
            lease = None
            if reserve:
                for store in (self._turn_counts, stage_counts):
                    counter = store.setdefault(category, _new_counter())
                    counter["in_flight"] += 1
                lease = {
                    "category": category,
                    "turn_epoch": self._turn_epoch,
                    "stage_index": stage_index,
                    "stage_epoch": self._stage_epochs.get(stage_index, 0),
                    "settled": False,
                }
            return "allow", None, lease

    def check_admission(
        self, tool: Any, *, raw_args: Any = None
    ) -> tuple[str, dict[str, Any] | None]:
        """Decide whether to allow, soft-block, or hard-abort without reserving a slot."""
        action, diagnostic, _ = self._evaluate_admission(
            tool, reserve=False, raw_args=raw_args
        )
        return action, diagnostic

    def acquire_admission(
        self, tool: Any, *, raw_args: Any = None
    ) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
        """Atomically check budget rules and reserve an in-flight lease when allowed."""
        return self._evaluate_admission(tool, reserve=True, raw_args=raw_args)

    def release_lease(self, lease: dict[str, Any] | None) -> None:
        """Release an unused in-flight reservation without charging usage counters."""
        if lease is None or lease.get("settled"):
            return
        self.record_outcome(lease["category"], "exempt", lease=lease)

    def _settle_lease_counters_locked(
        self, lease: dict[str, Any], kind: str, *, release_in_flight: bool
    ) -> None:
        """Apply outcome and optional in-flight release to active turn and stage windows."""
        category = lease["category"]
        stage_index = lease["stage_index"]
        windows = []
        if lease["turn_epoch"] == self._turn_epoch:
            windows.append(self._turn_counts.setdefault(category, _new_counter()))
        if self._stage_epochs.get(stage_index, 0) == lease["stage_epoch"]:
            s_bucket = self._stage_buckets.setdefault(stage_index, {})
            windows.append(s_bucket.setdefault(category, _new_counter()))
        for counter in windows:
            if release_in_flight and counter["in_flight"] > 0:
                counter["in_flight"] -= 1
            if kind != "exempt":
                counter[kind] += 1

    def record_outcome(
        self,
        tool: Any,
        kind: str,
        *,
        lease: dict[str, Any] | None = None,
    ) -> None:
        """Charge a completed top-level tool call into its reserved or active window."""
        if not self.enabled:
            return
        if kind not in _VALID_OUTCOMES:
            raise ValueError(f"Unknown budget outcome kind: {kind!r}")
        if lease is not None:
            with self._lock:
                if lease.get("settled"):
                    return
                lease["settled"] = True
                ref_key = lease.get("ref_exempt_key")
                if ref_key is not None:
                    self._ref_exempt_in_flight.discard(ref_key)
                    if kind == "trial_error":
                        self._settle_lease_counters_locked(lease, kind, release_in_flight=False)
                    return
                self._settle_lease_counters_locked(lease, kind, release_in_flight=True)
            return
        if kind == "exempt":
            return
        category = self.category_for(tool)
        if category == "control":
            return
        with self._lock:
            self._sync_stage_boundary()
            stage_counts = self._active_stage_counts()
            for store in (self._turn_counts, stage_counts):
                counter = store.setdefault(category, _new_counter())
                counter[kind] += 1

    def _projected_view_locked(
        self,
    ) -> tuple[int | None, dict[str, dict[str, int]], dict[str, dict[str, int]], int]:
        """Compute a pure read-only snapshot reflecting live stage_index without mutating state."""
        current = self._read_stage_index()
        if current != self._last_stage_index:
            forward = current is not None and (
                self._max_stage_index is None or current > self._max_stage_index
            )
            turn_counts = {} if forward else self._turn_counts
            stage_counts = self._stage_buckets.get(current, {})
            stage_resets = self._stage_resets + 1
            return current, turn_counts, stage_counts, stage_resets
        return (
            self._last_stage_index,
            self._turn_counts,
            self._stage_buckets.get(self._last_stage_index, {}),
            self._stage_resets,
        )

    def summary(self) -> dict[str, Any]:
        """Return a non-mutating snapshot of live stage/turn budget state and counters."""
        with self._lock:
            stage_index, turn_counts, stage_counts, stage_resets = (
                self._projected_view_locked()
            )
            return {
                "enabled": self.enabled,
                "stage_index": stage_index,
                "soft_blocked": self._soft_blocked,
                "hard_blocked": self._hard_blocked,
                "turn_resets": self._turn_resets,
                "stage_resets": stage_resets,
                "turn_usage": {k: dict(v) for k, v in sorted(turn_counts.items())},
                "stage_usage": {k: dict(v) for k, v in sorted(stage_counts.items())},
            }

    def status_line(self) -> str:
        """Render a concise non-mutating one-line status summary for the live stage."""
        with self._lock:
            if not self.enabled:
                return "disabled"
            _, turn_counts, stage_counts, _ = self._projected_view_locked()
            turn_total = sum(
                c["effective"] + c["trial_error"] for c in turn_counts.values()
            )
            stage_total = sum(
                c["effective"] + c["trial_error"] for c in stage_counts.values()
            )
            return (
                f"enabled, turn={turn_total}, stage={stage_total}, "
                f"soft={self._soft_blocked}, hard={self._hard_blocked}"
            )
