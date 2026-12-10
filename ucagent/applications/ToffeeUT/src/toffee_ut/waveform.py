"""Inspect signed run-bound waveforms and replay observations against their original bytes."""

from bisect import bisect_right
from contextlib import ExitStack
from functools import lru_cache
import gzip
from operator import itemgetter
from pathlib import Path
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from ucagent import UCTool

from .layout import project_layout
from .paths import cached_digest, file_revision, local_path
from .runner import archived_run, current_run


class SignalGroups(BaseModel):
    """Declare the signal roles needed to reason about a real DUT response."""

    model_config = ConfigDict(extra="forbid")
    clocks: list[str] = Field(default_factory=list, description="Exact DUT clock signals; empty for combinational analysis.")
    inputs: list[str] = Field(min_length=1, description="Exact relevant DUT input signals.")
    outputs: list[str] = Field(min_length=1, description="Exact relevant DUT output signals.")
    internal: list[str] = Field(default_factory=list, description="Exact internal signals needed to distinguish root-cause hypotheses.")


class WaveQuery(BaseModel):
    """Select a catalog page or an explicit, bounded signal window."""

    model_config = ConfigDict(extra="forbid")
    signal_query: str = Field(default="**", description="Signal catalog query when signal_groups is omitted.")
    signal_offset: int = Field(default=0, ge=0, description="Catalog result offset.")
    signal_limit: int = Field(default=100, ge=1, le=200, description="Maximum catalog entries.")
    signal_groups: SignalGroups | None = Field(default=None, description="Relevant clocks, inputs, outputs and optional internal signals for final observations.")
    begin_time: int | None = Field(default=None, ge=0, description="Inclusive waveform timestamp, not a test log cycle count.")
    end_time: int | None = Field(default=None, ge=1, description="Exclusive waveform timestamp; final evidence requires an explicit window.")


class WaveArgs(WaveQuery):
    """Select a recorded ToffeeUT case and inspect its capture."""

    test_case_name: str = Field(description="Exact executed pytest node ID, without a TC- prefix.")
    waveform: str | None = Field(default=None, description="Select a project-relative waveform from this case's recorded waveforms; required when more than one exists.")
    run: str | None = Field(default=None, min_length=1, description="Read an exact results/<run-id> for current inputs. Omit to use this case's delta or the full run.")


class _WaveformUnavailable(ValueError):
    """The observation cannot be made until the operator repairs the tool runtime."""


def waveform_revision(root, record, relative):
    """Check this recording's local version or the digest in a historical receipt."""
    name = local_path(root, relative)
    path = name.resolve(strict=True)
    run = local_path(root, record["run"]).resolve()
    expected = record["waveforms"].get(relative)
    if not path.is_relative_to(run) or not name.is_relative_to(run) or expected is None:
        raise ValueError(f"Waveform is outside its signed run: {relative}")
    revision = file_revision(path)
    matches = cached_digest(path, revision) == expected if isinstance(expected, str) else list(revision) == expected
    if not matches:
        raise ValueError(f"Waveform changed: {relative}")
    return path, revision


def _selected_waveform(workspace, project, dut, checked, args):
    """Bind a physical file to its signed run, executed case and registered native DUT."""
    record = checked["record"]
    if record["dut"] != dut:
        raise ValueError("The signed run belongs to another DUT")
    case = checked["cases"]["cases"].get(args.test_case_name)
    if not case or case["selftest"]:
        raise ValueError("Choose an actually executed DUT case, not a selftest or unknown node ID")
    expected = "DUT" + project_layout(workspace, dut, project)["export_name"]
    waves = [row for row in case.get("waveforms", []) if row["native_dut"]["class"] == expected
             and row["native_dut"] in case["native_duts"]]
    if args.waveform is not None:
        waves = [row for row in waves if row["path"] == args.waveform]
    if len(waves) != 1:
        raise ValueError(f"Select one recorded waveform for this case: {[row['path'] for row in case.get('waveforms', [])]}; "
                         f"capture errors: {case.get('waveform_errors', [])[:3]}. "
                         "If none exists, register the native DUT before advancing it and call RunToffee(waveforms=true)")
    relative = waves[0]["path"]
    return relative


def _time_bounds(path, file_format):
    """Read container timestamps, including quiet intervals omitted by signal change lists."""
    with path.open("rb") as stream:
        if file_format == "FST":
            # The public Signal API exposes changes, not the FST header's time bounds.
            header = stream.read(25)
            if header[:1] == b"\xfe":  # gzip-wrapped complete FST, after the two lengths
                stream.seek(17)
                with gzip.GzipFile(fileobj=stream) as wrapped:
                    header = wrapped.read(25)
            if len(header) != 25 or header[0] != 0:
                raise ValueError("The waveform header is incomplete")
            first, last = int.from_bytes(header[9:17], 'big'), int.from_bytes(header[17:25], 'big')
            if first > last:
                raise ValueError("The waveform has invalid time bounds")
            return first, last
        if file_format != "VCD":
            raise ValueError("Unsupported waveform content; select an original recording from this run")
        # Identifier codes (including '#123') and comments are not timestamps;
        # multiple records can share a physical line. Retain no signal histories.
        tokens = (token for line in stream for token in line.split())
        for token in tokens:
            if token == b"$enddefinitions":
                if next(tokens, None) != b"$end":
                    raise ValueError("Incomplete waveform declarations")
                break
            if not token.startswith(b"$") or b"$end" not in tokens:
                raise ValueError("Incomplete waveform declarations")
        else:
            raise ValueError("Missing waveform declarations")
        first = last = None
        for token in tokens:
            if token == b"$comment":
                if b"$end" not in tokens:
                    raise ValueError("Incomplete comment in waveform")
            elif token.startswith(b"#"):
                if not token[1:].isdigit():
                    raise ValueError("Invalid waveform timestamp")
                time = int(token[1:])
                if last is not None and time < last:
                    raise ValueError("Waveform timestamps are out of order")
                first, last = time if first is None else first, time
            elif not token.startswith(b"$"):
                if first is None:  # An initial dump before an explicit time is at zero.
                    first = last = 0
                if token[:1] in b"bBrRsS" and next(tokens, None) is None:
                    raise ValueError("Incomplete waveform value")
        if first is None:
            raise ValueError("The waveform has no recorded timestamps or values")
        return first, last


def _signal_query(query):
    """Compile dotted paths with literal HDL indices, hierarchy globs, braces and /regex/."""
    if not query.strip():
        raise ValueError("signal_query must not be blank")
    parts = []
    globs = {"**.": r"(?:[^.]+\.)*", "**": ".*", "*": "[^.]*"}
    for token in re.findall(r"\*\*\.|\*\*|\*|\{[^{}]*\}|/(?:\\.|[^/\\])*/|.", query, re.DOTALL):
        if token in globs:
            parts.append(globs[token])
        elif token in {"{", "}", "/"}:
            raise ValueError("Invalid signal_query: close each brace or /regex/ expression")
        elif token.startswith("{"):
            body = token[1:-1]
            span = re.fullmatch(r"(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?", body)
            if span:
                start, end = map(int, span.groups()[:2])
                step = int(span[3]) if span[3] else (1 if start <= end else -1)
                if step == 0 or abs(end - start) > 10000 or (end - start) * step < 0:
                    raise ValueError("Invalid or excessive signal_query range")
                choices = map(str, range(start, end + (1 if step > 0 else -1), step))
            else:
                choices = body.split(",")
                if not all(choices):
                    raise ValueError("Empty signal_query alternative")
            parts.append("(?:" + "|".join(map(re.escape, choices)) + ")")
        elif token.startswith("/"):
            parts.append("(?:" + token[1:-1] + ")")
        else:
            parts.append(re.escape(token))
    try:
        return re.compile("".join(parts)).fullmatch
    except re.error as error:
        raise ValueError(f"Invalid signal_query: {error}") from error


@lru_cache(maxsize=128)
def _inspect_time_bounds(path, file_format, revision):
    """Reuse the time bounds only for a verified unchanged recording."""
    bounds = _time_bounds(path, file_format)
    if file_revision(path) != revision:
        raise ValueError("Waveform changed while reading its time bounds")
    return bounds


def _decode(path, args, *, revision=None):
    """Read a supported native recording with the same exact-time contract."""
    with ExitStack() as stack:
        if path.suffix.lower() == ".usdb":
            from .usdb import UsdbReader

            reader = stack.enter_context(UsdbReader(path))
            return _decode_digital(args, reader.begin_time, reader.end_time,
                                   lambda *_: ((var.full_name, var.width, var) for var in reader.signals.values()),
                                   reader.raw_changes)
        if path.suffix.lower() == ".fsdb":
            try:
                from wavekit import FsdbReader
                from wavekit.readers.hierarchy import Signal
            except ImportError as error:
                raise _WaveformUnavailable("Waveform analysis is unavailable; ask the operator to repair the tool runtime") from error
            reader = stack.enter_context(FsdbReader(str(path)))

            def signals(stem, names):
                """Walk exact FSDB declarations without matching implicit slices."""
                pending = list(reader.top_scopes)
                while pending:
                    node = pending.pop()
                    name = node.full_name
                    if isinstance(node, Signal) and node.is_leaf:
                        yield name, node.width, node
                    elif (names is None and (name.startswith(stem) or stem.startswith(name))
                          or names is not None and any(target.startswith(name) for target in names)):
                        pending.extend(node.children)

            def load(signal, begin, end):
                """Decode wavekit's value and X/Z masks with exact integer timestamps."""
                maps = ({"0": 0, "1": 1, "x": 0, "z": 0}, {"0": 0, "1": 0, "x": 1, "z": 0},
                        {"0": 0, "1": 0, "x": 0, "z": 1})
                histories = (reader._load_value_changes(signal, states, begin, end) for states in maps)
                rows = []
                for value, xmask, zmask in zip(*histories, strict=True):
                    tick = int(value[0])
                    if tick != int(xmask[0]) or tick != int(zmask[0]) or int(xmask[1]) & int(zmask[1]):
                        raise ValueError(f"Inconsistent digital waveform states for {signal.full_name}")
                    bits = "".join("x" if int(xmask[1]) & bit else "z" if int(zmask[1]) & bit else str(int(bool(int(value[1]) & bit)))
                                   for bit in (1 << shift for shift in reversed(range(signal.width))))
                    rows.append((tick, bits))
                return rows

            return _decode_digital(args, int(reader.begin_time), int(reader.end_time), signals, load)

    try:
        from pywellen import Waveform
    except ImportError as error:
        raise _WaveformUnavailable("Waveform analysis is unavailable; ask the operator to repair the tool runtime") from error
    # The catalog needs declarations, not decoded signal histories.
    reader = Waveform(str(path), stream_only=args.signal_groups is None)
    first, last = (_time_bounds(path, reader.file_format) if revision is None
                   else _inspect_time_bounds(path, reader.file_format, revision))

    def signals(stem, names):
        """Read declarations, pruning unrelated pywellen scope branches."""
        scopes = [reader]
        while scopes:
            scope = scopes.pop()
            for child in scope.scopes():
                prefix = child.full_name + "."
                if (names is None and (prefix.startswith(stem) or stem.startswith(prefix))
                        or names is not None and any(name.startswith(prefix) for name in names)):
                    scopes.append(child)
            for var in scope.vars():
                if var.is_bit_vector and var.bitwidth:
                    yield var.full_name, var.bitwidth, var

    return _decode_digital(args, first, last, signals, lambda var, *_: var.signal)


def _decode_digital(args, first, last, signals, load):
    """Build catalogs and bounded observations from any digital signal reader."""
    if args.signal_groups is None:
        matches = _signal_query(args.signal_query)
        stem = re.split(r"[*/{]", args.signal_query, maxsplit=1)[0]
        names = None
    else:
        stem = None
        begin, end = args.begin_time, args.end_time
        if begin is None or end is None or begin >= end:
            raise ValueError("Observations require begin_time < end_time and explicit signal_groups")
        if begin < first or end > last + 1:
            raise ValueError(f"Requested window is outside the waveform: {first}..{last}")
        groups = args.signal_groups.model_dump()
        names = [name for entries in groups.values() for name in entries]
        unique = set(names)
        if len(names) > 32 or len(names) != len(unique) or any(not name.strip() for name in names):
            raise ValueError("Choose 1..32 distinct, exact signal paths, each in one role")
        matches = unique.__contains__

    variables = {}
    for name, width, var in signals(stem, names):
        if matches(name):
            if name in variables:
                raise ValueError(f"Ambiguous digital signal path: {name}; narrow the signal selection")
            variables[name] = (width, var)
    if names is None:
        page = sorted(variables)[args.signal_offset:args.signal_offset + args.signal_limit]
        return {"begin_time": first, "end_time": last, "total": len(variables),
                "signals": [{"name": name, "width": variables[name][0]} for name in page],
                "note": "Catalog inspection is not final waveform evidence."}

    changes = {begin: {}}
    for name in names:
        if name not in variables:
            raise ValueError(f"Unknown digital signal {name!r}; use an exact name from the signal catalog")
        width, var = variables[name]
        rows = load(var, begin, end)
        # Binary search the native indexed trace rather than copying it. Include
        # the last state at/before begin, even when no event occurs in the window.
        index = bisect_right(rows, begin, key=itemgetter(0)) - 1
        if index < 0:
            raise ValueError(f"{name} is uninitialized at {begin}; choose a later window")
        for i in range(index, len(rows)):
            time, raw = rows[i]
            if time >= end:
                break
            time = max(time, begin)
            event = changes.setdefault(time, {})
            if len(changes) > 512:
                raise ValueError("Window exceeds 512 signal events; narrow the window or signal selection, then retry WaveInfo")
            bits = format(raw, "b") if type(raw) is int else raw
            if not isinstance(bits, str) or not re.fullmatch("[01xz]+", bits) or len(bits) > width:
                raise ValueError(f"Invalid digital value for {name} at {time}")
            event[name] = bits.rjust(width, bits[0] if bits[0] in "xz" else "0")
    timeline, state = [], {}
    for time, update in sorted(changes.items()):
        state.update(update)
        timeline.append({"time": time, "values": state.copy()})
    return {"schema_version": 1, "signal_groups": groups, "begin_time": begin, "end_time": end,
            "timeline": timeline,
            "note": "Justify the root-cause interpretation against the independent requirement."}


def read_waveform_capture(path, query, *, revision=None, cache_metadata=True):
    """Decode a caller-validated physical recording without advancing simulation."""
    revision = file_revision(path) if revision is None else revision
    try:
        result = _decode(path, query, revision=revision if cache_metadata else None)
    except BaseException as error:
        # PyO3's PanicException is not an Exception and is not importable. Never
        # suppress cancellation or interrupts while translating native parse errors.
        if ((type(error).__module__, type(error).__name__) == ("pyo3_runtime", "PanicException")
                or isinstance(error, (RuntimeError, IndexError, OverflowError, OSError, EOFError))):
            raise ValueError(f"Cannot decode recorded waveform {path.name}; verify the capture and retry") from error
        raise
    if file_revision(path) != revision:
        raise ValueError("Waveform identity changed during analysis; retry after the run has finished")
    return result


def _inspect_checked(workspace, project, dut, checked, args, *, inspection=False):
    """Bind a decoded observation to its signed run and exact executed node."""
    relative = _selected_waveform(workspace, project, dut, checked, args)
    record = checked["record"]
    root = local_path(workspace, project, allow_root=True).resolve()
    resolved, revision = waveform_revision(root, record, relative)
    result = read_waveform_capture(resolved, args, revision=revision, cache_metadata=inspection)
    if Path(root, relative).resolve(strict=True) != resolved:
        raise ValueError("Waveform identity changed during analysis; retry after the run has finished")
    if args.signal_groups is not None:
        result["nodeid"] = args.test_case_name
    response = {"ok": True, "dut": dut, "project": project, "run": record["run"],
                "run_signature": record["signature"], "waveform": relative, "test_case_name": args.test_case_name, **result}
    expected = record["waveforms"][relative]
    if isinstance(expected, str):
        response["waveform_sha256"] = expected
    return response


def inspect_waveform(workspace, project, dut, args):
    """Return a catalog page or a bounded timeline from the requested signed run."""
    checked = (current_run(workspace, project, dut, nodeid=args.test_case_name) if args.run is None
               else archived_run(workspace, project, args.run))
    result = _inspect_checked(workspace, project, dut, checked, args, inspection=True)
    if attempt := checked.get("case_attempt"):
        result["latest_case_attempt"] = {key: attempt[key] for key in ("run", "status", "seed")}
    return result


def validate_waveform_evidence(workspace, project, dut, checked, nodeids, entries):
    """Replay each claimed failing-node observation against its supplied checked run."""
    if not isinstance(entries, list) or not nodeids or len(entries) != len(nodeids):
        raise ValueError("RTL classification needs waveform_evidence for every exact failing node; call WaveInfo")
    seen = set()
    fields = {"nodeid", "waveform", "at_time", "signal_groups", "values", "analysis"}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() != fields:
            raise ValueError("Each waveform_evidence entry needs exactly nodeid, waveform, at_time, signal_groups, values and analysis")
        node, time = entry["nodeid"], entry["at_time"]
        if not isinstance(node, str) or node not in nodeids or node in seen:
            raise ValueError("waveform_evidence must name each failing node exactly once")
        if checked["cases"]["cases"].get(node, {}).get("status") != "FAIL":
            raise ValueError(f"waveform_evidence requires an actual failing node: {node}")
        seen.add(node)
        if not isinstance(entry["analysis"], str) or not entry["analysis"].strip():
            raise ValueError(f"Explain the root-cause analysis for {node} at the observed timestamp")
        if (type(time) is not int or time < 0 or not isinstance(entry["waveform"], str)
                or not entry["waveform"].strip() or not isinstance(entry["signal_groups"], dict)):
            raise ValueError(f"Give the recorded waveform, exact signal_groups and integer at_time for {node}")
        groups = SignalGroups.model_validate(entry["signal_groups"], strict=True)
        args = WaveArgs(test_case_name=node, waveform=entry["waveform"], signal_groups=groups,
                        begin_time=time, end_time=time + 1)
        result = _inspect_checked(workspace, project, dut, checked, args)
        observed = result["timeline"][0]["values"]
        if not isinstance(entry["values"], dict) or entry["values"].keys() != observed.keys():
            raise ValueError(f"waveform_evidence values must name exactly the selected signals for {node} at {time}")
        for name, bits in observed.items():
            if entry["values"][name] != bits:
                raise ValueError(f"waveform_evidence mismatch for {node} at {time}: {name} is {bits}; copy the exact WaveInfo values")


class WaveInfo(UCTool):
    """Expose actual signal catalogs and run-bound waveform observations."""

    name: str = "WaveInfo"
    description: str = "Inspect the waveform recorded for an exact executed DUT node, optionally from an exact signed archive for current inputs. Omit signal_groups to discover signals. Supply relevant signal_groups and an explicit timestamp window to obtain run-bound evidence for Bug review. This tool never runs tests or advances the DUT."
    args_schema: type[BaseModel] = WaveArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, test_case_name, waveform=None, signal_query="**", signal_offset=0, signal_limit=100,
             signal_groups=None, begin_time=None, end_time=None, run_manager=None, run=None):
        """Validate a read-only request and return a bounded result or actionable diagnostic."""
        try:
            args = WaveArgs(test_case_name=test_case_name, waveform=waveform, signal_query=signal_query,
                            signal_offset=signal_offset, signal_limit=signal_limit, signal_groups=signal_groups,
                            begin_time=begin_time, end_time=end_time, run=run)
            return inspect_waveform(self.workspace, self.project, self.dut, args)
        except (_WaveformUnavailable, ImportError):
            return {"ok": False, "error_code": "UT_WAVEFORM_UNAVAILABLE",
                    "error": "Waveform analysis is unavailable in the current tool runtime.",
                    "next_action": "Preserve the actual failure and ask the operator to repair the waveform tool before retrying WaveInfo."}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            return {"ok": False, "error_code": "UT_WAVEFORM_INVALID", "error": str(error)[:1800],
                    "next_action": "Use the exact executed node and recorded waveform. Inspect the catalog, then request a bounded signal window using guide_doc/ut_waveform.md. Ask the operator if the waveform reader is unavailable."}
