# -*- coding: utf-8 -*-
"""Turn-scoped tool invocation telemetry ledger for observation without interception."""

from contextvars import ContextVar, Token
import hashlib
import json
import logging
import math
from pathlib import Path
import threading
import time
from typing import Any
from uuid import uuid4


SCHEMA_VERSION = 1

_LOGGER = logging.getLogger(__name__)
_UNSET = object()
_LEDGER_CALL_DEPTH: ContextVar[int] = ContextVar("ucagent_tool_ledger_depth", default=0)


def is_nested_ledger_call() -> bool:
    """Return True when executing inside an already-recorded top-level tool call."""
    return _LEDGER_CALL_DEPTH.get() > 0


def enter_ledger_call() -> Token:
    """Increment the context-local tool call depth for nesting deduplication."""
    return _LEDGER_CALL_DEPTH.set(_LEDGER_CALL_DEPTH.get() + 1)


def exit_ledger_call(token: Token) -> None:
    """Restore the context-local tool call depth after a tool call returns."""
    _LEDGER_CALL_DEPTH.reset(token)


def resolve_tool_ledger_config(cfg: Any) -> tuple[bool, bool]:
    """Read and strictly validate ``tool_ledger.{enable,record_args_sha}`` booleans."""
    section = None
    if cfg is not None:
        get_value = getattr(cfg, "get_value", None)
        if callable(get_value):
            section = get_value("tool_ledger", None)
        elif isinstance(cfg, dict):
            section = cfg.get("tool_ledger")
    if section is None:
        return True, True
    if hasattr(section, "as_dict"):
        section = section.as_dict()
    if not isinstance(section, dict):
        raise ValueError("tool_ledger configuration must be a mapping")
    enable = section.get("enable", True)
    record_args_sha = section.get("record_args_sha", True)
    if type(enable) is not bool:
        raise ValueError("tool_ledger.enable must be a boolean")
    if type(record_args_sha) is not bool:
        raise ValueError("tool_ledger.record_args_sha must be a boolean")
    return enable, record_args_sha


def _unwrap_tool_message(result: Any) -> tuple[Any, bool]:
    """Extract content from a LangChain-like ToolMessage without importing LangChain."""
    if hasattr(result, "content") and hasattr(result, "tool_call_id"):
        return result.content, getattr(result, "status", None) == "error"
    return result, False


def measure_tool_args(raw_args: Any, *, record_args_sha: bool) -> tuple[int, str | None]:
    """Return canonical argument length and optional truncated SHA-256 without raw text."""
    clean = (
        {key: value for key, value in raw_args.items() if key != "ctx"}
        if isinstance(raw_args, dict)
        else raw_args
    )
    try:
        serialized = json.dumps(
            clean,
            ensure_ascii=False,
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        serialized = str(clean)
    digest = (
        hashlib.sha256(serialized.encode("utf-8", errors="replace")).hexdigest()[:16]
        if record_args_sha
        else None
    )
    return len(serialized), digest


def measure_tool_result(result: Any) -> int:
    """Measure approximate tool output size in characters/bytes."""
    content, _ = _unwrap_tool_message(result)
    if content is None:
        return 0
    if isinstance(content, (str, bytes)):
        return len(content)
    try:
        return len(json.dumps(content, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return len(str(content))


def unwrap_tool_payload(result: Any) -> tuple[Any, bool]:
    """Unwrap ToolMessage wrappers, text content blocks, and JSON object strings.

    Returns ``(payload, is_error_status)`` so core classifiers and tool-specific
    subclasses inspect the same normalized shape across direct, LangChain, and MCP
    call paths.
    """
    content, is_msg_error = _unwrap_tool_message(result)
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
            else:
                return content, is_msg_error
        content = "".join(parts)
    if isinstance(content, str):
        stripped = content.strip()
        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
            except (TypeError, ValueError):
                return content, is_msg_error
            if isinstance(parsed, dict):
                return parsed, is_msg_error
    return content, is_msg_error


def classify_tool_outcome(
    result: Any = None,
    *,
    error: BaseException | None = None,
    force_exit: bool = False,
) -> str:
    """Classify a tool call outcome into ``ok``, ``error``, or ``timeout``.

    Applies identically across direct return values, LangChain ``ToolMessage``
    wrappers (including JSON-encoded strings and text content blocks), and MCP
    boundaries.
    """
    if error is not None:
        return "timeout" if isinstance(error, TimeoutError) else "error"
    if force_exit:
        return "timeout"
    payload, is_msg_error = unwrap_tool_payload(result)
    if is_msg_error:
        text = payload if isinstance(payload, str) else str(payload)
        return "timeout" if "timed out" in text.lower() else "error"
    if isinstance(payload, dict):
        err_val = payload.get("error")
        if err_val:
            return "timeout" if isinstance(err_val, str) and "timed out" in err_val.lower() else "error"
        if payload.get("success") is False:
            return "error"
        if payload.get("ok") is False and payload.get("error_code"):
            return "error"
    if isinstance(payload, str) and payload.lstrip().startswith("[ERROR]"):
        return "timeout" if "timed out" in payload.lower() else "error"
    return "ok"


def _percentile(values: list[int], pct: float) -> int:
    """Compute a nearest-rank integer percentile for a sorted or unsorted list."""
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[index]


class ToolLedger:
    """Thread-safe append-only JSONL ledger tracking turns and top-level tool calls."""

    def __init__(
        self,
        workspace: str | Path,
        session_id: str,
        *,
        owner: str = "Agent",
        backend: str = "unknown",
        stage_manager: Any = None,
        record_args_sha: bool = True,
    ):
        """Initialize ledger paths and counters without touching the filesystem."""
        safe_session = "".join(
            ch if (ch.isalnum() or ch in {"-", "_"}) else "_" for ch in str(session_id)
        ) or "session"
        self.workspace = Path(workspace).resolve()
        self.session_id = safe_session
        self.owner = str(owner)
        self.backend = str(backend)
        self.stage_manager = stage_manager
        self.record_args_sha = bool(record_args_sha)
        self.path = (
            self.workspace
            / ".ucagent"
            / "telemetry"
            / "tool_ledger"
            / f"{safe_session}.jsonl"
        )
        self._lock = threading.RLock()
        self._active_turn: dict[str, Any] | None = None
        self._turn_count = 0
        self._total_calls = 0
        self._total_errors = 0
        self._last_turn_calls = 0
        self._max_turn_calls = 0
        self._last_turn_errors = 0
        self._out_of_turn_calls = 0
        self._write_errors = 0

    def current_stage_index(self) -> int | None:
        """Return the current stage index when a StageManager is attached."""
        return self._stage_index()

    def _stage_index(self) -> int | None:
        """Read the current stage index when a StageManager is attached."""
        if self.stage_manager is None:
            return None
        value = getattr(self.stage_manager, "stage_index", None)
        return value if type(value) is int else None

    def _validation_revision(self) -> int:
        """Read the current validation revision counter when available."""
        if self.stage_manager is None:
            return 0
        value = getattr(self.stage_manager, "validation_revision", 0)
        return value if type(value) is int else 0

    def _append(self, record: dict[str, Any]) -> None:
        """Lazily create the ledger directory and append one JSONL record without breaking calls."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError as exc:
            self._write_errors += 1
            _LOGGER.warning("ToolLedger failed to append record to %s: %s", self.path, exc)

    def open_turn(self, *, backend: str | None = None, tokens_before: int = -1) -> str:
        """Begin tracking a new backend turn and return its unique turn ID."""
        turn_id = uuid4().hex
        with self._lock:
            self._turn_count += 1
            if backend:
                self.backend = str(backend)
            self._active_turn = {
                "turn_id": turn_id,
                "turn_index": self._turn_count,
                "backend": self.backend,
                "started": time.time(),
                "mono": time.monotonic(),
                "stage_before": self._stage_index(),
                "val_before": self._validation_revision(),
                "tokens_before": (
                    tokens_before
                    if type(tokens_before) is int and tokens_before >= 0
                    else -1
                ),
                "calls": 0,
                "errors": 0,
                "result_chars": 0,
                "duplicate_calls": 0,
                "seen_signatures": set(),
            }
        return turn_id

    def close_turn(
        self,
        turn_id: str,
        *,
        reason: str = "finished",
        tokens_after: int = -1,
    ) -> dict[str, Any] | None:
        """Finalize the matching active turn and append its summary JSONL record."""
        ended = time.time()
        ended_mono = time.monotonic()
        with self._lock:
            turn = self._active_turn
            if turn is None or turn["turn_id"] != turn_id:
                return None
            self._active_turn = None
            stage_after = self._stage_index()
            val_after = self._validation_revision()
            validations = max(0, val_after - turn["val_before"])
            tokens_before = turn["tokens_before"]
            valid_after = type(tokens_after) is int and tokens_after >= 0
            if tokens_before >= 0 and valid_after:
                tokens = max(0, tokens_after - tokens_before)
            elif valid_after and turn["turn_index"] == 1:
                tokens = tokens_after
            else:
                tokens = -1
            calls = turn["calls"]
            errors = turn["errors"]
            self._last_turn_calls = calls
            self._last_turn_errors = errors
            if calls > self._max_turn_calls:
                self._max_turn_calls = calls
            record = {
                "type": "turn",
                "schema_version": SCHEMA_VERSION,
                "session_id": self.session_id,
                "owner": self.owner,
                "backend": turn["backend"],
                "turn_id": turn_id,
                "turn_index": turn["turn_index"],
                "started": round(turn["started"], 6),
                "ended": round(ended, 6),
                "duration_ms": max(0, int(round((ended_mono - turn["mono"]) * 1000))),
                "reason": str(reason),
                "stage_before": turn["stage_before"],
                "stage_after": stage_after,
                "validations": validations,
                "tool_calls": calls,
                "tool_errors": errors,
                "result_chars": turn["result_chars"],
                "duplicate_calls": turn["duplicate_calls"],
                "tokens": tokens,
            }
            self._append(record)
            return record

    def record_call(
        self,
        *,
        tool_name: str,
        started: float,
        duration_ms: int,
        outcome: str,
        result_chars: int,
        args_chars: int,
        args_sha: str | None,
        stage_index: Any = _UNSET,
    ) -> dict[str, Any]:
        """Record one top-level tool invocation against the active turn or out-of-turn."""
        with self._lock:
            resolved_stage = (
                self._stage_index() if stage_index is _UNSET else stage_index
            )
            turn = self._active_turn
            if turn is not None:
                turn_id = turn["turn_id"]
                turn["calls"] += 1
                seq = turn["calls"]
                if outcome != "ok":
                    turn["errors"] += 1
                turn["result_chars"] += result_chars
                if args_sha is not None:
                    sig = (tool_name, args_sha)
                    if sig in turn["seen_signatures"]:
                        turn["duplicate_calls"] += 1
                    else:
                        turn["seen_signatures"].add(sig)
            else:
                turn_id = None
                seq = None
                self._out_of_turn_calls += 1
            self._total_calls += 1
            if outcome != "ok":
                self._total_errors += 1
            record = {
                "type": "call",
                "schema_version": SCHEMA_VERSION,
                "session_id": self.session_id,
                "owner": self.owner,
                "turn_id": turn_id,
                "seq": seq,
                "tool": str(tool_name),
                "stage_index": resolved_stage,
                "started": round(started, 6),
                "duration_ms": max(0, int(duration_ms)),
                "outcome": str(outcome),
                "result_chars": max(0, int(result_chars)),
                "args_chars": max(0, int(args_chars)),
                "args_sha": args_sha,
            }
            self._append(record)
            return record

    def summary(self) -> dict[str, Any]:
        """Return a compact snapshot of live ledger counters."""
        with self._lock:
            return {
                "path": str(self.path),
                "turns": self._turn_count,
                "total_calls": self._total_calls,
                "total_errors": self._total_errors,
                "last_turn_calls": self._last_turn_calls,
                "max_turn_calls": self._max_turn_calls,
                "last_turn_errors": self._last_turn_errors,
                "out_of_turn_calls": self._out_of_turn_calls,
                "write_errors": self._write_errors,
            }

    def status_line(self) -> str:
        """Render a concise one-line status summary for status displays."""
        with self._lock:
            suffix = f", write_errors={self._write_errors}" if self._write_errors else ""
            if self._turn_count == 0 and self._total_calls == 0:
                return f"idle{suffix}"
            if self._turn_count == 0:
                return (
                    f"turns=0, calls={self._total_calls}, errors={self._total_errors}{suffix}"
                )
            return (
                f"turns={self._turn_count}, last={self._last_turn_calls}, "
                f"max={self._max_turn_calls}, errors={self._total_errors}{suffix}"
            )


def summarize_ledger(path: str | Path) -> dict[str, Any]:
    """Compute offline turn and tool metrics from a ToolLedger JSONL file."""
    ledger_path = Path(path)
    turns: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    if ledger_path.is_file():
        for raw_line in ledger_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            item = json.loads(line)
            kind = item.get("type")
            if kind == "turn":
                turns.append(item)
            elif kind == "call":
                calls.append(item)

    calls_per_turn = [int(turn.get("tool_calls", 0)) for turn in turns]
    chars_per_turn = [int(turn.get("result_chars", 0)) for turn in turns]
    total_chars = sum(int(call.get("result_chars", 0)) for call in calls)
    out_of_turn_calls = sum(1 for call in calls if call.get("turn_id") is None)
    duplicate_calls = sum(int(turn.get("duplicate_calls", 0)) for turn in turns)
    effective_turns = sum(
        1
        for turn in turns
        if int(turn.get("validations", 0)) > 0
        or (
            turn.get("stage_before") is not None
            and turn.get("stage_after") != turn.get("stage_before")
        )
    )

    outcome_counts: dict[str, int] = {}
    error_count = 0
    streak = 0
    max_error_streak = 0
    by_tool_acc: dict[str, dict[str, int]] = {}
    by_stage_acc: dict[str, dict[str, Any]] = {}
    for call in calls:
        outcome = str(call.get("outcome", "ok"))
        outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
        is_err = outcome != "ok"
        if is_err:
            error_count += 1
            streak += 1
            if streak > max_error_streak:
                max_error_streak = streak
        else:
            streak = 0

        tool_name = str(call.get("tool", "unknown"))
        t_acc = by_tool_acc.setdefault(
            tool_name, {"calls": 0, "errors": 0, "result_chars": 0, "duration_ms": 0}
        )
        t_acc["calls"] += 1
        t_acc["errors"] += 1 if is_err else 0
        t_acc["result_chars"] += int(call.get("result_chars", 0))
        t_acc["duration_ms"] += int(call.get("duration_ms", 0))

        stage_val = call.get("stage_index")
        stage_key = "none" if stage_val is None else str(stage_val)
        s_acc = by_stage_acc.setdefault(
            stage_key, {"calls": 0, "errors": 0, "seen_check": False, "before_check": 0}
        )
        s_acc["calls"] += 1
        s_acc["errors"] += 1 if is_err else 0
        if not s_acc["seen_check"]:
            if tool_name in {"Check", "Complete"}:
                s_acc["seen_check"] = True
            else:
                s_acc["before_check"] += 1

    total_calls = len(calls)
    in_turn_calls = total_calls - out_of_turn_calls
    turn_count = len(turns)
    by_tool = {
        name: {
            "calls": acc["calls"],
            "errors": acc["errors"],
            "result_chars": acc["result_chars"],
            "avg_duration_ms": round(acc["duration_ms"] / acc["calls"], 2),
        }
        for name, acc in sorted(by_tool_acc.items())
    }
    by_stage = {
        key: {
            "calls": acc["calls"],
            "errors": acc["errors"],
            "calls_before_first_check": acc["before_check"],
        }
        for key, acc in sorted(by_stage_acc.items())
    }
    return {
        "turns": turn_count,
        "total_calls": total_calls,
        "out_of_turn_calls": out_of_turn_calls,
        "calls_per_turn": {
            "p50": _percentile(calls_per_turn, 50),
            "p95": _percentile(calls_per_turn, 95),
            "max": max(calls_per_turn, default=0),
        },
        "result_chars_per_turn": {
            "p50": _percentile(chars_per_turn, 50),
            "p95": _percentile(chars_per_turn, 95),
            "max": max(chars_per_turn, default=0),
            "total": total_chars,
        },
        "outcome_counts": outcome_counts,
        "failure_rate": round(error_count / total_calls, 4) if total_calls else 0.0,
        "max_error_streak": max_error_streak,
        "duplicate_call_count": duplicate_calls,
        "duplicate_call_rate": (
            round(duplicate_calls / in_turn_calls, 4) if in_turn_calls else 0.0
        ),
        "effective_turn_count": effective_turns,
        "effective_turn_rate": (
            round(effective_turns / turn_count, 4) if turn_count else 0.0
        ),
        "by_tool": by_tool,
        "by_stage": by_stage,
    }
