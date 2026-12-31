"""Protocol-agnostic read-only waveform inspection and deterministic predicate replay."""

from __future__ import annotations

import ast
from hashlib import sha256
import operator
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from ucagent import ManagerTool
from ucagent.core.plugins import load_plugin

from .paths import direct_path
from .topology import Contract

MAX_LIST_SIGNALS = 100
MAX_SAMPLE_EDGES = 64
MAX_VALUE_PROFILE = 32
MAX_QUERY_SIGNALS = 16


class WaveformQuerySpec(Contract):
    """Serializable, replayable waveform inspection query over an accepted peer bundle."""

    side: Literal["peer_a", "peer_b"] = Field(description="Which peer bundle under inputs/ to inspect.")
    nodeid: str = Field(min_length=3, description="Exact pytest nodeid from the peer's cross-evidence.json.")
    waveform: str | None = Field(default=None, description="Optional run-relative FST path; defaults to the node's sole capture.")
    action: Literal["list_signals", "window_sample", "predicate_stats", "value_profile"]
    clock: str | None = Field(default=None, description="Full or suffix signal name of the clock for edge-aligned queries.")
    clock_edge: Literal["posedge", "negedge"] = "posedge"
    signals: list[str] = Field(default_factory=list, max_length=MAX_QUERY_SIGNALS,
                               description="Signal names (exact or unique suffix) to sample or profile.")
    signal_filter: str | None = Field(default=None, max_length=200,
                                      description="Substring filter for list_signals.")
    predicate: str | None = Field(default=None, max_length=400,
                                  description="Boolean/comparison expression over signals and prev(sig) for predicate_stats.")
    begin_time: int | None = Field(default=None, ge=0)
    end_time: int | None = Field(default=None, ge=0)
    max_edges: int = Field(default=32, ge=1, le=MAX_SAMPLE_EDGES)


_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_BIN_OPS = {
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.Add: operator.add,
    ast.Sub: operator.sub,
}


def _parse_bits(raw: str | None) -> int | None:
    if not isinstance(raw, str) or not raw:
        return None
    cleaned = raw.strip().lower()
    if set(cleaned) <= {"0", "1"}:
        return int(cleaned, 2)
    return None


def parse_predicate_signals(expr: str) -> tuple[ast.Expression, list[str]]:
    """Parse a restricted side-effect-free predicate expression and extract referenced signal aliases."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as error:
        raise ValueError(f"Invalid predicate syntax: {error}") from error
    names: list[str] = []

    def check(node):
        if isinstance(node, ast.Expression):
            check(node.body)
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            for value in node.values:
                check(value)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.Invert, ast.USub)):
            check(node.operand)
        elif isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            check(node.left)
            check(node.right)
        elif isinstance(node, ast.Compare):
            check(node.left)
            for op, comp in zip(node.ops, node.comparators):
                if type(op) not in _CMP_OPS:
                    raise ValueError(f"Unsupported comparison operator in predicate: {type(op).__name__}")
                check(comp)
        elif isinstance(node, ast.Call):
            if (not isinstance(node.func, ast.Name) or node.func.id != "prev"
                    or len(node.args) != 1 or node.keywords or not isinstance(node.args[0], ast.Name)):
                raise ValueError("Only prev(signal_name) calls are permitted in predicates")
            sig = node.args[0].id
            if sig not in names:
                names.append(sig)
        elif isinstance(node, ast.Name):
            if node.id not in names:
                names.append(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, bool)):
            return
        else:
            raise ValueError(f"Unsupported syntax in waveform predicate: {type(node).__name__}")

    check(tree)
    if not names:
        raise ValueError("Waveform predicate must reference at least one signal")
    return tree, names


def _eval_predicate(tree: ast.Expression, current: dict[str, int | None], previous: dict[str, int | None] | None) -> bool:
    def _eval(node):
        if isinstance(node, ast.Expression):
            return bool(_eval(node.body))
        if isinstance(node, ast.Constant):
            return int(node.value)
        if isinstance(node, ast.Name):
            val = current.get(node.id)
            if val is None:
                raise LookupError(f"unknown value for {node.id}")
            return val
        if isinstance(node, ast.Call):
            if previous is None:
                raise LookupError("no previous clock edge")
            sig = node.args[0].id
            val = previous.get(sig)
            if val is None:
                raise LookupError(f"unknown previous value for {sig}")
            return val
        if isinstance(node, ast.UnaryOp):
            operand = _eval(node.operand)
            if isinstance(node.op, ast.Not):
                return not bool(operand)
            if isinstance(node.op, ast.Invert):
                return ~int(operand)
            return -int(operand)
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                for item in node.values:
                    if not _eval(item):
                        return False
                return True
            for item in node.values:
                if _eval(item):
                    return True
            return False
        if isinstance(node, ast.BinOp):
            return _BIN_OPS[type(node.op)](int(_eval(node.left)), int(_eval(node.right)))
        if isinstance(node, ast.Compare):
            left = _eval(node.left)
            for op, comp in zip(node.ops, node.comparators):
                right = _eval(comp)
                if not _CMP_OPS[type(op)](left, right):
                    return False
                left = right
            return True
        raise ValueError(f"Unsupported AST node: {type(node).__name__}")

    try:
        return bool(_eval(tree))
    except LookupError:
        return False


def _resolve_signal(requested: str, available: list[str]) -> str:
    if requested in available:
        return requested
    suffix = "." + requested
    matches = [name for name in available if name.endswith(suffix)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(f"Signal {requested!r} not found in waveform catalog")
    # Prefer the shallowest hierarchy match if one is strictly shortest, else require explicit path.
    by_depth = sorted(matches, key=lambda n: (n.count("."), len(n)))
    if by_depth[0].count(".") < by_depth[1].count("."):
        return by_depth[0]
    raise ValueError(f"Ambiguous signal {requested!r}; choose one of: {by_depth[:5]}")


def _load_peer_waveform(workspace: Path, side: str, nodeid: str, waveform: str | None) -> tuple[Path, str, str]:
    from .audit import load_peer_summary

    bundle_root = direct_path(workspace, f"inputs/{side}")
    summary, _ = load_peer_summary(workspace, side)
    cases = summary["cases"]
    if nodeid not in cases:
        raise ValueError(f"{side}: unknown pytest nodeid {nodeid!r}")
    case_waves = cases[nodeid]["waveforms"]
    if not case_waves:
        raise ValueError(f"{side}: node {nodeid!r} has no recorded waveform capture")
    if waveform is None:
        if len(case_waves) != 1:
            raise ValueError(f"{side}: node {nodeid!r} has multiple captures; specify waveform from {sorted(case_waves)}")
        wf_rel, expected_sha = next(iter(case_waves.items()))
    else:
        if waveform not in case_waves:
            raise ValueError(f"{side}: waveform {waveform!r} is not attributed to {nodeid!r}")
        wf_rel, expected_sha = waveform, case_waves[waveform]
    wf_path = direct_path(bundle_root, wf_rel)
    actual_sha = sha256(wf_path.read_bytes()).hexdigest()
    if actual_sha != expected_sha:
        raise ValueError(f"{side}: waveform {wf_rel} digest mismatch (expected {expected_sha}, got {actual_sha})")
    return wf_path, wf_rel, expected_sha


def _extract_clock_edges(timeline: list[dict], clock_full: str, clock_edge: str) -> list[dict]:
    from_val, to_val = ("0", "1") if clock_edge == "posedge" else ("1", "0")
    edges = []
    for prev, curr in zip(timeline, timeline[1:]):
        if prev["values"].get(clock_full) == from_val and curr["values"].get(clock_full) == to_val:
            edges.append({"time": curr["time"], "pre": prev["values"], "post": curr["values"]})
    return edges


def evaluate_waveform_query(workspace: Path, spec: WaveformQuerySpec) -> dict[str, Any]:
    """Deterministically execute a read-only waveform query against an accepted peer FST."""
    load_plugin("toffee-ut", check_dependencies=False)
    from toffee_ut.waveforms.query import SignalGroups, WaveQuery, read_waveform_capture

    wf_path, wf_rel, wf_sha = _load_peer_waveform(workspace, spec.side, spec.nodeid, spec.waveform)
    all_signals_set: set[str] = set()
    offset = 0
    catalog = None
    while True:
        page = read_waveform_capture(
            wf_path,
            WaveQuery(signal_offset=offset, signal_limit=200),
            cache_metadata=False,
        )
        if catalog is None:
            catalog = page
        page_names = [
            item["name"] for item in page.get("signals", [])
            if isinstance(item, dict) and item.get("name")
        ]
        if not page_names and isinstance(page.get("signal_names"), list):
            page_names = list(page["signal_names"])
        all_signals_set.update(page_names)
        if len(page_names) < 200 or offset >= 4000:
            break
        offset += len(page_names)
    all_signals = sorted(all_signals_set)

    if spec.action == "list_signals":
        filtered = [s for s in all_signals if not spec.signal_filter or spec.signal_filter.lower() in s.lower()]
        return {
            "side": spec.side,
            "nodeid": spec.nodeid,
            "waveform": wf_rel,
            "waveform_sha256": wf_sha,
            "begin_time": catalog["begin_time"],
            "end_time": catalog["end_time"],
            "total_signals": len(filtered),
            "signals": filtered[:MAX_LIST_SIGNALS],
        }

    if not spec.clock:
        raise ValueError(f"action={spec.action} requires a clock signal name")
    clock_full = _resolve_signal(spec.clock, all_signals)

    if spec.action == "predicate_stats":
        if not spec.predicate:
            raise ValueError("predicate_stats requires a predicate expression")
        tree, aliases = parse_predicate_signals(spec.predicate)
        alias_map = {alias: _resolve_signal(alias, all_signals) for alias in aliases}
        target_signals = list(dict.fromkeys(alias_map.values()))
    else:
        if not spec.signals:
            raise ValueError(f"action={spec.action} requires at least one signal in signals")
        alias_map = {sig: _resolve_signal(sig, all_signals) for sig in spec.signals}
        target_signals = list(dict.fromkeys(alias_map.values()))

    begin = catalog["begin_time"] if spec.begin_time is None else max(catalog["begin_time"], spec.begin_time)
    end = (catalog["end_time"] + 1) if spec.end_time is None else min(catalog["end_time"] + 1, spec.end_time + 1)
    if end <= begin:
        raise ValueError("Empty waveform query time window")

    non_clock = [s for s in target_signals if s != clock_full]
    extras = [s for s in all_signals if s != clock_full and s not in non_clock]
    while len(non_clock) < 2 and extras:
        non_clock.append(extras.pop(0))
    if len(non_clock) < 2:
        raise ValueError("Waveform capture needs at least two non-clock signals to inspect")
    groups = SignalGroups(clocks=[clock_full], inputs=non_clock[:1], outputs=non_clock[1:])
    rows = read_waveform_capture(
        wf_path,
        WaveQuery(begin_time=begin, end_time=end, signal_groups=groups),
        cache_metadata=False,
    )["timeline"]
    edges = _extract_clock_edges(rows, clock_full, spec.clock_edge)

    base = {
        "side": spec.side,
        "nodeid": spec.nodeid,
        "waveform": wf_rel,
        "waveform_sha256": wf_sha,
        "clock": clock_full,
        "clock_edge": spec.clock_edge,
        "total_edges": len(edges),
    }

    if spec.action == "window_sample":
        sampled = []
        for idx, edge in enumerate(edges[:spec.max_edges]):
            vals = {alias: edge["post"].get(full) for alias, full in alias_map.items()}
            sampled.append({"edge_index": idx, "tick": edge["time"], "values": vals})
        return {**base, "resolved_signals": alias_map, "samples": sampled, "truncated": len(edges) > spec.max_edges}

    if spec.action == "value_profile":
        profiles = {}
        for alias, full in alias_map.items():
            seen: list[str] = []
            changes = 0
            last = None
            int_vals: list[int] = []
            for edge in edges:
                raw = edge["post"].get(full)
                if raw is None:
                    continue
                if last is not None and raw != last:
                    changes += 1
                last = raw
                if raw not in seen and len(seen) < MAX_VALUE_PROFILE:
                    seen.append(raw)
                parsed = _parse_bits(raw)
                if parsed is not None:
                    int_vals.append(parsed)
            profiles[alias] = {
                "full_signal": full,
                "distinct_count": len(seen),
                "distinct_values_sample": seen,
                "changes": changes,
                "min_int": min(int_vals) if int_vals else None,
                "max_int": max(int_vals) if int_vals else None,
            }
        return {**base, "profiles": profiles}

    # predicate_stats
    matched = 0
    current_run = 0
    max_run = 0
    first_tick = None
    last_tick = None
    prev_vals: dict[str, int | None] | None = None
    for edge in edges:
        curr_vals = {alias: _parse_bits(edge["post"].get(full)) for alias, full in alias_map.items()}
        if _eval_predicate(tree, curr_vals, prev_vals):
            matched += 1
            current_run += 1
            if current_run > max_run:
                max_run = current_run
            if first_tick is None:
                first_tick = edge["time"]
            last_tick = edge["time"]
        else:
            current_run = 0
        prev_vals = curr_vals

    return {
        **base,
        "predicate": spec.predicate,
        "resolved_signals": alias_map,
        "matched_edges": matched,
        "max_consecutive_edges": max_run,
        "first_match_tick": first_tick,
        "last_match_tick": last_tick,
    }


class InspectCrossWaveform(ManagerTool):
    """Read-only, protocol-agnostic waveform query tool for CrossVerify audit agents."""

    name: str = "InspectCrossWaveform"
    description: str = (
        "Inspect accepted peer FST waveforms under inputs/peer_a or inputs/peer_b without loading raw binary traces. "
        "Supports list_signals, window_sample, predicate_stats (including prev(sig) change detection), and value_profile. "
        "Returns digest-verified results that CrossVerifyChecker independently replays."
    )
    args_schema: type[WaveformQuerySpec] = WaveformQuerySpec
    manager: Any = None

    def bind(self, manager):
        self.manager = manager
        self.call_time_out = 120
        return self

    def _run(self, **kwargs):
        try:
            spec = WaveformQuerySpec.model_validate(kwargs)
            workspace = Path(self.manager.workspace).resolve()
            result = evaluate_waveform_query(workspace, spec)
            return {"ok": True, **result}
        except (OSError, ValueError, ImportError, KeyError, TypeError) as error:
            return {
                "ok": False,
                "error_code": "CROSS_WAVEFORM_QUERY",
                "error": str(error)[:1200],
                "next_action": "Check peer cross-evidence.json for valid nodeid/waveforms and use list_signals first.",
            }
