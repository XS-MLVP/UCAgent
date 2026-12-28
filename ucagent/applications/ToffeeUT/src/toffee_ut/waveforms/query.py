"""Query a caller-validated capture. No run selection, simulation or report side effects."""

from contextlib import contextmanager
import re

from pydantic import BaseModel, ConfigDict, Field

from ..workspace.paths import file_revision
from .events import CycleQuery, WaveEvent, find_events
from .predicates import CycleSearchQuery, search_cycles
from .readers import WaveformUnavailable, open_capture
from .signals import SELECTION, Trace


class SignalGroups(BaseModel):
    """Declare the signal roles needed to reason about a real DUT response."""

    model_config = ConfigDict(extra='forbid')
    clocks: list[str] = Field(default_factory=list, description='Exact DUT clock signals; empty for combinational analysis.')
    inputs: list[str] = Field(min_length=1, description='Exact relevant DUT input signals.')
    outputs: list[str] = Field(min_length=1, description='Exact relevant DUT output signals.')
    internal: list[str] = Field(default_factory=list, description='Exact internal signals distinguishing hypotheses.')


class WaveQuery(BaseModel):
    """Choose a catalog, transition or cycle search, or a bounded observation."""

    model_config = ConfigDict(extra='forbid')
    signal_query: str = Field(default='**', description='Catalog pattern, exact signal, or declared HDL bit or slice.')
    signal_offset: int = Field(default=0, ge=0, description='Catalog result offset.')
    signal_limit: int = Field(default=100, ge=1, le=200, description='Maximum catalog entries.')
    signal_metadata: bool = Field(default=False, strict=True, description='Include available declaration details on this catalog page.')
    signal_groups: SignalGroups | None = Field(default=None, description='Exact clocks, inputs, outputs and internal signals for observations or search context.')
    begin_time: int | None = Field(default=None, ge=0, strict=True, description='Inclusive timestamp, not a log cycle count.')
    end_time: int | None = Field(default=None, ge=1, strict=True, description='Exclusive timestamp; observations require an explicit window.')
    events: list[WaveEvent] | None = Field(default=None, min_length=1, max_length=32, description='Find any matching transition; omit for a final observation.')
    cycle: CycleQuery | None = Field(default=None, description='Find candidate clock edges, optionally requiring a matching event at that exact tick.')
    cycle_search: CycleSearchQuery | None = Field(default=None, description='Search sampled levels by cycle. Add signal_groups for context. Use separate calls for catalog, events, cycle or timestamp windows.')
    event_limit: int = Field(default=64, ge=1, le=100, description='Maximum search timestamps; continue at next_begin_time.')
    statistics: bool = Field(default=False, strict=True, description='Include transition and X/Z state counts for an explicit observation window.')


def _signal_query(query):
    """Compile dotted paths with literal HDL indices, hierarchy globs, braces and /regex/."""
    if not query.strip():
        raise ValueError('signal_query 不能为空。')
    parts = []
    globs = {'**.': r'(?:[^.]+\.)*', '**': '.*', '*': '[^.]*'}
    for token in re.findall(r'\*\*\.|\*\*|\*|\{[^{}]*\}|/(?:\\.|[^/\\])*/|.', query, re.DOTALL):
        if token in globs:
            parts.append(globs[token])
        elif token in {'{', '}', '/'}:
            raise ValueError('signal_query 的 { } 或 /regex/ 没有闭合。')
        elif token.startswith('{'):
            body = token[1:-1]
            span = re.fullmatch(r'(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?', body)
            if span:
                start, end = map(int, span.groups()[:2])
                step = int(span[3]) if span[3] else (1 if start <= end else -1)
                if step == 0 or abs(end - start) > 10000 or (end - start) * step < 0:
                    raise ValueError('signal_query 的范围无效或过大，单次最多展开 10000 个取值。')
                choices = map(str, range(start, end + (1 if step > 0 else -1), step))
            else:
                choices = body.split(',')
                if not all(choices):
                    raise ValueError('signal_query 中存在空的候选值。')
            parts.append('(?:' + '|'.join(map(re.escape, choices)) + ')')
        elif token.startswith('/'):
            parts.append('(?:' + token[1:-1] + ')')
        else:
            parts.append(re.escape(token))
    try:
        return re.compile(''.join(parts)).fullmatch
    except re.error as error:
        raise ValueError(f'signal_query 无法解析：{error}') from error


@contextmanager
def open_signals(path, names, *, revision, catalog_query=None):
    """Resolve exact names and declared selections while their recording is open."""
    catalog = catalog_query is not None
    matches = _signal_query(catalog_query.signal_query) if catalog else names.__contains__
    stem = re.split(r'[*/{]', catalog_query.signal_query, maxsplit=1)[0] if catalog else ''
    requests = [stem] if catalog and stem == catalog_query.signal_query else names
    slices = {name: match for name in requests if (match := SELECTION.fullmatch(name)) and not match[1].endswith('.')}
    bases = {match[1] for match in slices.values()}

    def relevant(scope):
        """Restrict native hierarchy traversal without filtering exact leaf selections."""
        if catalog:
            return scope.startswith(stem) or stem.startswith(scope)
        return any(name.startswith(scope) for name in names)

    with open_capture(path, catalog=catalog, need_ranges=bool(slices or (catalog and catalog_query.signal_metadata)),
                      relevant=relevant, revision=revision) as (first, last, declarations, load):
        variables = {}
        for signal in declarations:
            if matches(signal.name) or signal.name in bases:
                if signal.name in variables:
                    raise ValueError(f'信号路径 {signal.name} 不唯一，请核对声明。')
                variables[signal.name] = signal
        for name, selection in slices.items():
            base = variables.get(selection[1])
            if base and name in variables:
                raise ValueError(f'{name} 同时匹配信号与位片，无法唯一定位。')
            if base:
                variables[name] = base.select(name, int(selection[2]), int(selection[3] or selection[2]))
        if catalog and bases:
            variables = {name: signal for name, signal in variables.items() if matches(name)}
        yield first, last, variables, load


def load_traces(names, variables, load, first, begin, end, cycle=None):
    """Share each selected history across its distinct projections."""
    if missing := names.keys() - variables.keys():
        raise ValueError(f'波形中没有信号 {sorted(missing)[:3]}，请从信号目录复制精确名称。')
    traces, histories, selections = {}, {}, set()
    for name in names:
        signal = variables[name]
        key = id(signal.handle)
        offset = signal.projection.start if signal.projection else 0
        if (key, offset, signal.width) in selections:
            raise ValueError(f'{name} 与已选信号重复，请只使用一个名称。')
        selections.add((key, offset, signal.width))
        if key not in histories:
            # Include the predecessor even if there is a change exactly at begin.
            start = first if cycle and signal.handle is variables[cycle.clock_signal].handle else max(first, begin - 1)
            histories[key] = load(signal.handle, start, end)
        traces[name] = Trace(signal, histories[key])
    return traces


def _decode(path, args, *, revision=None):
    """Resolve exact identities once and project catalogs, event candidates or window rows."""
    if args.cycle_search and (args.events or args.cycle or args.begin_time is not None or args.end_time is not None
                              or args.statistics or args.event_limit != 64):
        raise ValueError('使用 cycle_search 时可附加 signal_groups，请移除事件、时间窗口和统计参数。')
    search = bool(args.events or args.cycle or args.cycle_search)
    catalog = args.signal_groups is None and not search
    if catalog and (args.begin_time is not None or args.end_time is not None):
        raise ValueError('观察时间窗口需要 signal_groups；查找事件请提供 events 或 cycle。')
    if not catalog and (args.signal_query != '**' or args.signal_offset or args.signal_limit != 100 or args.signal_metadata):
        raise ValueError('请单独查询信号目录，再按精确路径查询事件或窗口。')
    if args.statistics and (search or catalog):
        raise ValueError('statistics 需要明确的 signal_groups 和时间窗口。')
    groups = args.signal_groups.model_dump() if args.signal_groups else {}
    group_names = [name for entries in groups.values() for name in entries]
    names = dict.fromkeys(group_names)
    names.update((event.signal, None) for event in args.events or ())
    if args.cycle:
        names[args.cycle.clock_signal] = None
    if args.cycle_search:
        names.update(dict.fromkeys(args.cycle_search.signal_names()))
    if len(names) > 32 or len(set(group_names)) != len(group_names) or any(not name.strip() for name in names):
        raise ValueError('最多选择 32 个精确信号路径，每个信号只归入一个角色。')
    with open_signals(path, names, revision=revision, catalog_query=args if catalog else None) as selection:
        first, last, variables, load = selection
        if catalog:
            matched = sorted(variables)
            page = matched[args.signal_offset:args.signal_offset + args.signal_limit]
            return {'begin_time': first, 'end_time': last, 'total': len(matched),
                    'signals': [variables[name].describe(args.signal_metadata) for name in page],
                    'note': 'Catalog inspection is not final waveform evidence.'}

        begin, end = args.begin_time, args.end_time
        if search:
            begin = first if begin is None else begin
            end = last + 1 if end is None else end
        if begin is None or end is None or begin >= end:
            raise ValueError('观察波形要求 begin_time 小于 end_time，并明确给出 signal_groups。')
        if begin < first or end > last + 1:
            raise ValueError(f'请求的时间窗口不在波形范围内：{first} 到 {last}。')
        traces = load_traces(names, variables, load, first, begin, end, args.cycle)
        if args.cycle_search:
            return search_cycles(traces, args.cycle_search, first=first, last=last)
        if search:
            return find_events(traces, begin, end, args.events or [], args.cycle, args.event_limit, first)

        changes = {begin: {}}
        statistics = {}
        for name, trace in traces.items():
            initial = changes[begin][name] = trace.at(begin)
            count, unknown = 0, int(bool({'x', 'z'}.intersection(initial)))
            for time, _, after in trace.changes(begin, end):
                changes.setdefault(time, {})[name] = after
                if len(changes) > 512:
                    raise ValueError('时间窗口超过 512 个信号事件，请缩小窗口或减少信号后重试 WaveInfo。')
                if args.statistics:
                    count += 1
                    unknown += int(time != begin and bool({'x', 'z'}.intersection(after)))
            if args.statistics:
                statistics[name] = {'changes': count, 'unknown_states': unknown}
        timeline, state = [], {}
        for time, update in sorted(changes.items()):
            state.update(update)
            timeline.append({'time': time, 'values': state.copy()})
        return {'schema_version': 1, 'signal_groups': groups, 'begin_time': begin, 'end_time': end,
                'timeline': timeline, **({'statistics': statistics} if args.statistics else {}),
                'note': 'Justify the root-cause interpretation against the independent requirement.'}


@contextmanager
def verified_read(path, revision):
    """Reject concurrent replacement and translate native parse failures at the file boundary."""
    revision = file_revision(path) if revision is None else revision
    try:
        yield revision
    except ImportError as error:
        raise WaveformUnavailable('当前环境无法分析波形，请让操作者修复波形工具的运行环境。') from error
    except BaseException as error:
        # Native PyO3 parse panics bypass Exception; preserve cancellation and interrupts.
        if ((type(error).__module__, type(error).__name__) == ('pyo3_runtime', 'PanicException')
                or type(error) is Exception or isinstance(error, (AssertionError, RuntimeError, IndexError,
                                                                 OverflowError, OSError, EOFError))):
            raise ValueError(f'无法读取波形 {path.name}；请确认录制文件完整后重试。') from error
        raise
    if file_revision(path) != revision:
        raise ValueError('分析期间波形文件发生了变化，请等运行结束后重试。')


def read_waveform_capture(path, query, *, revision=None, cache_metadata=True):
    """Read a single query against a stable capture revision."""
    with verified_read(path, revision) as checked:
        return _decode(path, query, revision=checked if cache_metadata else None)
