"""Inspect run-bound waveforms and replay observations against their original bytes."""

from bisect import bisect_right
from contextlib import ExitStack
from functools import lru_cache
import gzip
from operator import itemgetter
from pathlib import Path
import re
from pydantic import BaseModel, ConfigDict, Field

from ..workspace.layout import project_layout
from ..workspace.paths import file_revision, local_path
from .build_receipts import selected_wrapper
from .pytest_runner import archived_run, current_run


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
    """Check the recorded local file version without scanning waveform bytes."""
    name = local_path(root, relative)
    path = name.resolve(strict=True)
    run = local_path(root, record["run"]).resolve()
    expected = record["waveforms"].get(relative)
    if not path.is_relative_to(run) or not name.is_relative_to(run) or expected is None:
        raise ValueError(f"Waveform is outside its recorded run: {relative}")
    revision = file_revision(path)
    if list(revision) != expected:
        raise ValueError(f"波形文件 {relative} 在录制后被改动，请重试或重新运行。")
    return path, revision


def _selected_waveform(workspace, project, dut, checked, args):
    """Bind a physical file to its recorded run, executed case and registered native DUT."""
    record = checked["record"]
    if record["dut"] != dut:
        raise ValueError("这次运行属于另一个 DUT，不能给当前 DUT 作波形证据。")
    case = checked["cases"]["cases"].get(args.test_case_name)
    if not case or case["selftest"]:
        raise ValueError("请选择实际执行过的 DUT 用例，不要使用自检或未知节点。")
    wrapper = selected_wrapper(project_layout(workspace, dut, project))
    instances = [identity for identity in case['native_duts'] if wrapper.items() <= identity.items()]
    waves = [row for row in case.get('waveforms', []) if row['native_dut'] in instances]
    if len(instances) > 1 and not waves:
        raise ValueError(f"Multiple DUT instances for {args.test_case_name}; no attributable waveform. "
                         "Preserve the original result and rerun this node with one independent DUT instance "
                         f"per package per case. Capture errors: {case.get('waveform_errors', [])[:3]}")
    if args.waveform is None and len(instances) > 1:
        raise ValueError(f"Multiple DUT instances. Specify waveform for the intended instance: "
                         f"{[row['path'] for row in waves][:12]}. Capture errors: {case.get('waveform_errors', [])[:3]}")
    if args.waveform is not None:
        waves = [row for row in waves if row["path"] == args.waveform]
    if len(waves) != 1:
        raise ValueError(f"Select one recorded waveform for this case: {[row['path'] for row in waves]}; "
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
                raise ValueError("波形文件头不完整，缺少完整的 25 字节 FST 头。")
            first, last = int.from_bytes(header[9:17], 'big'), int.from_bytes(header[17:25], 'big')
            if first > last:
                raise ValueError("波形的起始时间晚于结束时间。")
            return first, last
        if file_format != "VCD":
            raise ValueError("不支持的波形内容，请使用本次运行的原始录制。")
        # Identifier codes (including '#123') and comments are not timestamps;
        # multiple records can share a physical line. Retain no signal histories.
        tokens = (token for line in stream for token in line.split())
        for token in tokens:
            if token == b"$enddefinitions":
                if next(tokens, None) != b"$end":
                    raise ValueError("$enddefinitions 之后缺少 $end，波形声明不完整。")
                break
            if not token.startswith(b"$") or b"$end" not in tokens:
                raise ValueError("$enddefinitions 之后缺少 $end，波形声明不完整。")
        else:
            raise ValueError("波形缺少 $enddefinitions 声明。")
        first = last = None
        for token in tokens:
            if token == b"$comment":
                if b"$end" not in tokens:
                    raise ValueError("$comment 缺少对应的 $end。")
            elif token.startswith(b"#"):
                if not token[1:].isdigit():
                    raise ValueError("波形时间戳格式无效。")
                time = int(token[1:])
                if last is not None and time < last:
                    raise ValueError("波形时间戳出现倒退，无法按时间顺序读取。")
                first, last = time if first is None else first, time
            elif not token.startswith(b"$"):
                if first is None:  # An initial dump before an explicit time is at zero.
                    first = last = 0
                if token[:1] in b"bBrRsS" and next(tokens, None) is None:
                    raise ValueError("波形值缺少结束标记。")
        if first is None:
            raise ValueError("波形没有记录任何时间戳或信号值。")
        return first, last


def _signal_query(query):
    """Compile dotted paths with literal HDL indices, hierarchy globs, braces and /regex/."""
    if not query.strip():
        raise ValueError("signal_query 不能为空。")
    parts = []
    globs = {"**.": r"(?:[^.]+\.)*", "**": ".*", "*": "[^.]*"}
    for token in re.findall(r"\*\*\.|\*\*|\*|\{[^{}]*\}|/(?:\\.|[^/\\])*/|.", query, re.DOTALL):
        if token in globs:
            parts.append(globs[token])
        elif token in {"{", "}", "/"}:
            raise ValueError("signal_query 的 { } 或 /regex/ 没有闭合。")
        elif token.startswith("{"):
            body = token[1:-1]
            span = re.fullmatch(r"(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?", body)
            if span:
                start, end = map(int, span.groups()[:2])
                step = int(span[3]) if span[3] else (1 if start <= end else -1)
                if step == 0 or abs(end - start) > 10000 or (end - start) * step < 0:
                    raise ValueError("signal_query 的范围无效或过大，单次最多展开 10000 个取值。")
                choices = map(str, range(start, end + (1 if step > 0 else -1), step))
            else:
                choices = body.split(",")
                if not all(choices):
                    raise ValueError("signal_query 中存在空的候选值。")
            parts.append("(?:" + "|".join(map(re.escape, choices)) + ")")
        elif token.startswith("/"):
            parts.append("(?:" + token[1:-1] + ")")
        else:
            parts.append(re.escape(token))
    try:
        return re.compile("".join(parts)).fullmatch
    except re.error as error:
        raise ValueError(f"signal_query 无法解析：{error}") from error


@lru_cache(maxsize=128)
def _inspect_time_bounds(path, file_format, revision):
    """Reuse the time bounds only for a verified unchanged recording."""
    bounds = _time_bounds(path, file_format)
    if file_revision(path) != revision:
        raise ValueError("读取时间范围时，波形文件发生了变化，请重试。")
    return bounds


def _decode(path, args, *, revision=None):
    """Read a supported native recording with the same exact-time contract."""
    with ExitStack() as stack:
        if path.suffix.lower() == ".usdb":
            from .usdb import UsdbReader, UsdbUnavailable

            try:
                reader = stack.enter_context(UsdbReader(path))
                return _decode_digital(args, reader.begin_time, reader.end_time,
                                       lambda *_: ((var.full_name, var.width, var) for var in reader.signals.values()),
                                       reader.raw_changes)
            except UsdbUnavailable as error:
                raise _WaveformUnavailable("Waveform analysis is unavailable; ask the operator to repair the tool runtime") from error
        if path.suffix.lower() == ".fsdb":
            try:
                from wavekit import FsdbReader
                from wavekit.readers.hierarchy import Signal
                reader = stack.enter_context(FsdbReader(str(path)))
            except (ImportError, RuntimeError, OSError) as error:
                # Wavekit wraps both library startup and capture-open failures.
                if str(error.__cause__ or error).startswith('Failed to open fsdb file'):
                    raise ValueError(f'Cannot open recorded waveform {path.name}; verify the capture and retry') from error
                raise _WaveformUnavailable("Waveform analysis is unavailable; ask the operator to repair the tool runtime") from error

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
                        raise ValueError(f"信号 {signal.full_name} 的 0/1/x/z 波形状态互相矛盾。")
                    bits = "".join("x" if int(xmask[1]) & bit else "z" if int(zmask[1]) & bit else str(int(bool(int(value[1]) & bit)))
                                   for bit in (1 << shift for shift in reversed(range(signal.width))))
                    rows.append((tick, bits))
                return rows

            return _decode_digital(args, int(reader.begin_time), int(reader.end_time), signals, load)

    try:
        from pywellen import Waveform
    except ImportError as error:
        raise _WaveformUnavailable("当前环境无法分析波形，请让操作者修复波形工具的运行环境。") from error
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
            raise ValueError("观察波形要求 begin_time 小于 end_time，并明确给出 signal_groups。")
        if begin < first or end > last + 1:
            raise ValueError(f"请求的时间窗口不在波形范围内：{first} 到 {last}。")
        groups = args.signal_groups.model_dump()
        names = [name for entries in groups.values() for name in entries]
        unique = set(names)
        if len(names) > 32 or len(names) != len(unique) or any(not name.strip() for name in names):
            raise ValueError("请选择 1 到 32 个互不重复的精确信号路径，且每个信号只归入一个角色。")
        matches = unique.__contains__

    variables = {}
    for name, width, var in signals(stem, names):
        if matches(name):
            if name in variables:
                raise ValueError(f"信号路径 {name} 不唯一，请缩小 signal_query 或改用精确路径。")
            variables[name] = (width, var)
    if names is None:
        page = sorted(variables)[args.signal_offset:args.signal_offset + args.signal_limit]
        return {"begin_time": first, "end_time": last, "total": len(variables),
                "signals": [{"name": name, "width": variables[name][0]} for name in page],
                "note": "Catalog inspection is not final waveform evidence."}

    changes = {begin: {}}
    for name in names:
        if name not in variables:
            raise ValueError(f"波形中没有信号 {name!r}，请从信号目录复制精确名称。")
        width, var = variables[name]
        rows = load(var, begin, end)
        # Binary search the native indexed trace rather than copying it. Include
        # the last state at/before begin, even when no event occurs in the window.
        index = bisect_right(rows, begin, key=itemgetter(0)) - 1
        if index < 0:
            raise ValueError(f"信号 {name} 在时间 {begin} 还没有初始值，请选择更晚的窗口。")
        for i in range(index, len(rows)):
            time, raw = rows[i]
            if time >= end:
                break
            time = max(time, begin)
            event = changes.setdefault(time, {})
            if len(changes) > 512:
                raise ValueError("时间窗口超过 512 个信号事件，请缩小窗口或减少信号后重试 WaveInfo。")
            bits = format(raw, "b") if type(raw) is int else raw
            if not isinstance(bits, str) or not re.fullmatch("[01xz]+", bits) or len(bits) > width:
                raise ValueError(f"信号 {name} 在时间 {time} 的取值格式无效。")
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
            raise ValueError(f"无法读取波形 {path.name}；请确认录制文件完整后重试。") from error
        raise
    if file_revision(path) != revision:
        raise ValueError("分析期间波形文件发生了变化，请等运行结束后重试。")
    return result


def _inspect_checked(workspace, project, dut, checked, args, *, inspection=False):
    """Bind a decoded observation to its recorded run and exact executed node."""
    relative = _selected_waveform(workspace, project, dut, checked, args)
    record = checked["record"]
    root = local_path(workspace, project, allow_root=True).resolve()
    resolved, revision = waveform_revision(root, record, relative)
    result = read_waveform_capture(resolved, args, revision=revision, cache_metadata=inspection)
    if Path(root, relative).resolve(strict=True) != resolved:
        raise ValueError("分析期间波形文件发生了变化，请等运行结束后重试。")
    if args.signal_groups is not None:
        result["nodeid"] = args.test_case_name
    return {"ok": True, "dut": dut, "project": project, "run": record["run"],
            "waveform": relative, "test_case_name": args.test_case_name, **result}


def inspect_waveform(workspace, project, dut, args):
    """Return a catalog page or a bounded timeline from the requested run."""
    checked = (current_run(workspace, project, dut, nodeid=args.test_case_name) if args.run is None
               else archived_run(workspace, project, args.run))
    result = _inspect_checked(workspace, project, dut, checked, args, inspection=True)
    if attempt := checked.get("case_attempt"):
        result["latest_case_attempt"] = {key: attempt[key] for key in ("run", "status", "seed")}
    return result


def validate_waveform_evidence(workspace, project, dut, checked, nodeids, entries):
    """Replay each claimed failing-node observation against its supplied checked run."""
    if not isinstance(entries, list) or not nodeids or len(entries) != len(nodeids):
        expected = len(nodeids) if nodeids else 0
        supplied = len(entries) if isinstance(entries, list) else type(entries).__name__
        raise ValueError(f"RTL 定性需要为每个精确失败节点提供 waveform_evidence（失败节点 {expected} 个，"
                         f"证据 {supplied} 条）；请对每个 nodeid 调用 WaveInfo 取样后重试。")
    seen = set()
    fields = {"nodeid", "waveform", "at_time", "signal_groups", "values", "analysis"}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() != fields:
            actual = list(entry) if isinstance(entry, dict) else type(entry).__name__
            raise ValueError("每个 waveform_evidence 条目必须恰好包含 nodeid、waveform、at_time、"
                             f"signal_groups、values 和 analysis 这些字段；当前条目字段为 {actual}，"
                             "请按 WaveInfo 结果补齐或删除多余字段。")
        node, time = entry["nodeid"], entry["at_time"]
        if not isinstance(node, str) or node not in nodeids or node in seen:
            raise ValueError(f"waveform_evidence 必须让每个失败 nodeid 恰好出现一次；"
                             f"当前条目 nodeid={node!r} 未知或重复，已覆盖 {sorted(seen)}。")
        if checked["cases"]["cases"].get(node, {}).get("status") != "FAIL":
            status = checked["cases"]["cases"].get(node, {}).get("status")
            raise ValueError(f"waveform_evidence 只接受实际失败的节点：{node} 的当前状态是 {status!r}，"
                             "不是 FAIL；请改用真实 FAIL 的 nodeid。")
        seen.add(node)
        if not isinstance(entry["analysis"], str) or not entry["analysis"].strip():
            raise ValueError(f"请在 waveform_evidence 的 analysis 中说明 {node} 在观测时间点的根因分析，不能为空。")
        if (type(time) is not int or time < 0 or not isinstance(entry["waveform"], str)
                or not entry["waveform"].strip() or not isinstance(entry["signal_groups"], dict)):
            raise ValueError(f"请为 {node} 提供已记录的 waveform、精确的 signal_groups 和非负整数 at_time；"
                             f"当前 at_time={time!r}、waveform={entry['waveform']!r}、"
                             f"signal_groups 类型={type(entry['signal_groups']).__name__}。")
        groups = SignalGroups.model_validate(entry["signal_groups"], strict=True)
        args = WaveArgs(test_case_name=node, waveform=entry["waveform"], signal_groups=groups,
                        begin_time=time, end_time=time + 1)
        result = _inspect_checked(workspace, project, dut, checked, args)
        observed = result["timeline"][0]["values"]
        if not isinstance(entry["values"], dict) or entry["values"].keys() != observed.keys():
            supplied = (list(entry["values"]) if isinstance(entry["values"], dict)
                        else type(entry["values"]).__name__)
            raise ValueError(f"waveform_evidence 的 values 必须恰好列出 {node} 在 {time} 选中的信号，"
                             f"不能多也不能少；当前提供 {supplied}，期望 {sorted(observed)}。")
        for name, bits in observed.items():
            if entry["values"][name] != bits:
                raise ValueError(f"waveform_evidence 的波形值不一致：{node} 在 {time} 的 {name} "
                                 f"实际为 {bits}，提交的 values 为 {entry['values'][name]!r}；"
                                 "请复制 WaveInfo 返回的精确值。")
