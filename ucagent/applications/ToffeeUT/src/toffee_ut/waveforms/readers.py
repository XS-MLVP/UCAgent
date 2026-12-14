"""Open one already selected capture; expose declarations and indexed four-state histories."""

from collections import defaultdict
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from functools import lru_cache
import gzip
from importlib import metadata
import logging
import re

from packaging.specifiers import SpecifierSet

from ..workspace.paths import file_revision
from .signals import Signal, declaration, fst_declarations, packed_ranges, scalar_bounds


READER_VERSIONS = {'pywellen': SpecifierSet('>=0.25.7,<0.26'), 'wavekit': SpecifierSet('>=0.7.0,<0.8')}
DEFAULT_READERS = {'fst': ('pywellen', 'wavekit'), 'vcd': ('pywellen', 'wavekit'), 'fsdb': ('wavekit',)}
LOG = logging.getLogger(__name__)
_ORDER = ContextVar('toffee_waveform_readers', default=DEFAULT_READERS)


class WaveformUnavailable(ValueError):
    """No configured decoder is available in this execution environment."""


def configured_readers(cfg):
    """Validate an operator's per-format order without loading optional native libraries."""
    options = cfg.get_value('runtime_options.ut_waveform_readers', {}) if cfg is not None else {}
    if hasattr(options, 'as_dict'):
        options = options.as_dict()
    if not isinstance(options, dict) or options.keys() - {'fst', 'vcd'}:
        raise ValueError('runtime_options.ut_waveform_readers must map fst or vcd to an ordered list')
    for fmt, names in options.items():
        if (not isinstance(names, list) or not names or any(name not in DEFAULT_READERS[fmt] for name in names)
                or len(set(names)) != len(names)):
            raise ValueError(f'ut_waveform_readers.{fmt} requires distinct entries from {DEFAULT_READERS[fmt]}')
    return {**DEFAULT_READERS, **{fmt: tuple(names) for fmt, names in options.items()}}


@contextmanager
def reader_scope(order):
    """Bind one task's readers across nested audits without changing another task or the CLI."""
    token = _ORDER.set(order)
    try:
        yield
    finally:
        _ORDER.reset(token)


def _time_bounds(path, file_format):
    """Read container timestamps, including quiet intervals omitted by signal change lists."""
    with path.open('rb') as stream:
        if file_format == 'FST':
            header = stream.read(25)
            if header[:1] == b'\xfe':  # gzip-wrapped complete FST, after the two lengths
                stream.seek(17)
                with gzip.GzipFile(fileobj=stream) as wrapped:
                    header = wrapped.read(25)
            if len(header) != 25 or header[0] != 0:
                raise ValueError('波形文件头不完整，请检查原始录制。')
            first, last = int.from_bytes(header[9:17], 'big'), int.from_bytes(header[17:25], 'big')
            if first > last:
                raise ValueError('波形的起始时间晚于结束时间。')
            return first, last
        if file_format != 'VCD':
            raise ValueError('不支持的波形内容，请使用本次运行的原始录制。')
        # Identifier codes (including '#123') and comments are not timestamps;
        # multiple records can share a physical line. Retain no signal histories.
        tokens = (token for line in stream for token in line.split())
        for token in tokens:
            if token == b'$enddefinitions':
                if next(tokens, None) != b'$end':
                    raise ValueError('波形声明不完整。')
                break
            if not token.startswith(b'$') or b'$end' not in tokens:
                raise ValueError('波形声明不完整。')
        else:
            raise ValueError('波形缺少信号声明。')
        first = last = None
        for token in tokens:
            if token == b'$comment':
                if b'$end' not in tokens:
                    raise ValueError('波形中的注释未闭合。')
            elif token.startswith(b'#'):
                if not token[1:].isdigit():
                    raise ValueError('波形时间戳格式无效。')
                time = int(token[1:])
                if last is not None and time < last:
                    raise ValueError('波形时间戳出现倒退，无法按时间顺序读取。')
                first, last = time if first is None else first, time
            elif not token.startswith(b'$'):
                if first is None:
                    first = last = 0
                if token[:1] in b'bBrRsS' and next(tokens, None) is None:
                    raise ValueError('波形值缺少结束标记。')
        if first is None:
            raise ValueError('波形没有记录任何时间戳或信号值。')
        return first, last


@lru_cache(maxsize=128)
def _inspect_time_bounds(path, file_format, revision):
    """Reuse the time bounds only for a verified unchanged recording."""
    bounds = _time_bounds(path, file_format)
    if file_revision(path) != revision:
        raise ValueError('读取时间范围时，波形文件发生了变化，请重试。')
    return bounds


def _wellen_signals(reader, relevant, ranges):
    """Keep catalog inspection stream-only and prune unrelated hierarchy branches."""
    scopes = [reader]
    while scopes:
        scope = scopes.pop()
        scopes.extend(child for child in scope.scopes() if relevant(child.full_name))
        for var in scope.vars():
            if var.is_bit_vector and var.bitwidth:
                indices = ranges.get(var.full_name)
                if indices and abs(indices[0] - indices[1]) + 1 != var.bitwidth:
                    raise ValueError(f'{var.full_name} 的信号声明与位宽不一致。')
                yield Signal(var.full_name, var.bitwidth, var, indices)


def _wavekit_signals(reader, fmt, relevant):
    """Preserve vendor paths and resolve packed and unpacked dimensions separately."""
    from wavekit import Signal as NativeSignal

    declared = {}
    if fmt == 'fst':
        # Recover the actual declaration. A generated native_range does not prove
        # which HDL indices were present on a declaration without a range.
        for scope, reference, width, array in fst_declarations(reader.file_handle):
            if not relevant(scope):
                continue
            base = re.sub(r'\s+(?=\[)', '', reference)
            key = scope, re.sub(r'\[\d+:\d+\]$', '', base)
            if key in declared:
                raise ValueError(f'{scope}.{base} 的声明不唯一。')
            declared[key] = declaration(scope, reference, width, array)
    split = defaultdict(list)
    pending = list(reader.top_scopes)
    while pending:
        node = pending.pop()
        if isinstance(node, NativeSignal) and node.is_leaf:
            if fmt == 'fsdb':
                yield Signal(node.full_name, node.width, node)
                continue
            scope = node.parent.full_name
            if fmt == 'fst':
                name, indices = declared[scope, node.base_name]
            else:
                raw = reader.file_handle[node._ref]
                if raw.var_type in {'real', 'realtime', 'string'}:
                    continue
                name, indices = declaration(scope, node._ref.removeprefix(scope + '.'), node.width)
            if node.width == 1 and indices:
                split[name].append((indices, node))
            else:
                yield Signal(name, node.width, node, indices)
        elif relevant(node.full_name):
            pending.extend(node.children)
    for name, items in split.items():
        indices = scalar_bounds(name, [pair for pair, _ in items])
        handles = tuple(node for _, node in sorted(items, reverse=True))
        yield Signal(name, len(handles), handles[0] if len(handles) == 1 else handles, indices)


def _wavekit_rows(reader, signal, begin, end):
    """Reconstruct a four-state word without coercing ticks or wide values to floats."""
    histories = (reader._load_value_changes(signal, {bit: int(bit == state) for bit in '01xz'}, begin, end)
                 for state in '1xz')
    rows = []
    for value, xmask, zmask in zip(*histories, strict=True):
        tick, number = map(int, value)
        x, z = int(xmask[1]), int(zmask[1])
        if (tick != int(xmask[0]) or tick != int(zmask[0]) or x & z or number & (x | z)
                or (number | x | z).bit_length() > signal.width):
            raise ValueError(f'信号 {signal.full_name} 的波形状态互相矛盾。')
        if x or z:
            number = ''.join('x' if x & bit else 'z' if z & bit else str(int(bool(number & bit)))
                             for bit in (1 << shift for shift in reversed(range(signal.width))))
        rows.append((tick, number))
    return rows


@contextmanager
def open_capture(path, *, catalog, need_ranges, relevant, revision):
    """Yield bounds, declarations and a history accessor for exactly one open recording."""
    fmt = path.suffix.lower().lstrip('.')
    if fmt == 'usdb':
        from .usdb import UsdbReader, UsdbUnavailable

        try:
            with UsdbReader(path) as reader:
                yield (reader.begin_time, reader.end_time,
                       (Signal(var.full_name, var.width, var) for var in reader.signals.values()), reader.raw_changes)
        except UsdbUnavailable as error:
            raise WaveformUnavailable('Waveform analysis is unavailable; ask the operator to repair the tool runtime') from error
        return
    if fmt not in DEFAULT_READERS:
        raise ValueError(f'无法识别录制文件 {path.name}，请使用本次运行的原始录制。')
    for backend in _ORDER.get()[fmt]:
        with ExitStack() as stack:
            # Only decoder availability at open time permits fallback. In particular,
            # never retry a corrupt capture, a query error or a partial observation.
            try:
                version = metadata.version(backend)
                if version not in READER_VERSIONS[backend]:
                    raise ImportError(f'Unsupported {backend} version {version}')
                if backend == 'pywellen':
                    from pywellen import Waveform

                    reader = Waveform(str(path), stream_only=catalog)
                    ranges = packed_ranges(path) if need_ranges else {}
                    signals = _wellen_signals(reader, relevant, ranges)

                    def load(var, begin, end):
                        """Return the native indexed history for binary search."""
                        return var.signal
                else:
                    import wavekit

                    factory = getattr(wavekit, {'fst': 'FstReader', 'vcd': 'VcdReader', 'fsdb': 'FsdbReader'}[fmt])
                    try:
                        reader = stack.enter_context(factory(str(path)))
                    except (OSError, RuntimeError) as error:
                        if fmt != 'fsdb':
                            raise
                        if str(error.__cause__ or error).startswith('Failed to open fsdb file'):
                            raise ValueError(f'Cannot open recorded waveform {path.name}; verify the capture and retry') from error
                        raise WaveformUnavailable('Waveform analysis is unavailable; ask the operator to repair the tool runtime') from error
                    signals = _wavekit_signals(reader, fmt, relevant)

                    def load(var, begin, end):
                        """Use raw VCD states directly; binary formats require independent masks."""
                        if isinstance(var, tuple):
                            # A split bus has no known state until all its bits have values.
                            updates = defaultdict(dict)
                            for index, bit in enumerate(var):
                                for tick, value in load(bit, begin, end):
                                    updates[tick][index] = str(value).lower()
                            rows, state = [], {}
                            for tick, update in sorted(updates.items()):
                                state.update(update)
                                if len(state) == len(var):
                                    rows.append((tick, ''.join(state[i] for i in range(len(var)))))
                            return rows
                        if fmt == 'vcd':
                            return reader.file_handle[var._ref].tv
                        return _wavekit_rows(reader, var, begin, end)
            except ImportError as error:
                LOG.warning('Unavailable %s reader for %s: %s', backend, fmt, error)
                continue
            LOG.debug('Reading %s using %s %s', path.name, backend, version)
            if fmt == 'fsdb':
                first, last = int(reader.begin_time), int(reader.end_time)
            else:
                first, last = (_time_bounds(path, fmt.upper()) if revision is None
                               else _inspect_time_bounds(path, fmt.upper(), revision))
            yield first, last, signals, load
            return
    raise WaveformUnavailable('Waveform analysis is unavailable; ask the operator to repair the tool runtime')
