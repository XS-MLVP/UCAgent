"""Resolve digital declarations and HDL selections independently of the value decoder."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from operator import itemgetter
import os
import re


SELECTION = re.compile(r'(.+)\[(-?\d+)(?::(-?\d+))?\]')


@dataclass(frozen=True)
class Signal:
    """A stable query name, native handle, and optional projection onto a declared vector."""

    name: str
    width: int
    handle: object
    indices: tuple[int, int] | None = None
    projection: slice | None = None

    def select(self, name, left, right):
        """Map HDL indices, including ascending and negative ranges, to string offsets."""
        if self.indices is None:
            raise ValueError(f'无法核对 {self.name} 的声明范围，请查询完整信号。')
        start, stop = self.indices
        step = 1 if start <= stop else -1
        first, last = (left - start) * step, (right - start) * step
        if not 0 <= first <= last < self.width:
            raise ValueError(f'{name} 超出声明范围或方向不符，请按 {self.name}[{start}:{stop}] 选取位片。')
        return Signal(name, last - first + 1, self.handle, self.indices, slice(first, last + 1))

    def bits(self, raw):
        """Validate and extend a native four-state value before applying a selection."""
        width = self.width if self.projection is None else abs(self.indices[0] - self.indices[1]) + 1
        bits = format(raw, 'b') if type(raw) is int else raw.lower() if isinstance(raw, str) else None
        if not isinstance(bits, str) or len(bits) > width or not re.fullmatch('[01xz]+', bits):
            raise ValueError(f'信号 {self.name} 的取值格式无效。')
        bits = bits.rjust(width, bits[0] if bits[0] in 'xz' else '0')
        return bits if self.projection is None else bits[self.projection]

    def describe(self, metadata):
        """Expose declaration details only when the source actually supplies them."""
        result = {'name': self.name, 'width': self.width}
        if metadata:
            if self.indices is not None:
                result['declared_indices'] = list(self.indices)
            for key in ('direction', 'var_type', 'enum_type'):
                value = getattr(self.handle, key, None)
                if value is not None:
                    result[key] = value
        return result


@dataclass(frozen=True)
class Trace:
    """Query a selected signal without copying a complete native indexed history."""

    signal: Signal
    rows: object

    def at(self, time):
        """Sample the last state at or before a timestamp, including held intervals."""
        index = bisect_right(self.rows, time, key=itemgetter(0)) - 1
        if index < 0:
            raise ValueError(f'信号 {self.signal.name} 在时间 {time} 还没有初始值，请选择更晚的窗口。')
        return self.signal.bits(self.rows[index][1])

    def changes(self, begin, end):
        """Yield real transitions, coalescing same-tick writes and ignoring initialisation."""
        rows = self.rows
        index = bisect_left(rows, begin, key=itemgetter(0))
        before = self.signal.bits(rows[index - 1][1]) if index else None
        while index < len(rows):
            time, raw = rows[index]
            if time >= end:
                break
            index += 1
            while index < len(rows) and rows[index][0] == time:
                raw = rows[index][1]
                index += 1
            after = self.signal.bits(raw)
            if before is not None and before != after:
                yield time, before, after
            before = after


def declaration(scope, reference, width, array_scope=False):
    """Separate a packed range from an unpacked element and its actual parent scope."""
    base = re.sub(r'\s+(?=\[)', '', reference)
    indices = None
    match = SELECTION.fullmatch(base)
    if match and (match[3] is not None or width == 1):
        base = match[1]
        indices = int(match[2]), int(match[3] or match[2])
        if abs(indices[0] - indices[1]) + 1 != width:
            raise ValueError(f'{scope}.{reference} 的声明与位宽不一致。')
    # Wellen represents unpacked dimensions as child scopes. A native FST
    # array scope already contributes its identifier, unlike an ordinary module.
    element = re.fullmatch(r'(.+?)((?:\[-?\d+\])+)', base)
    if element:
        head = element[1]
        if array_scope and head == scope.rpartition('.')[2]:
            head = ''
        base = (head + element[2].replace('[', '.[')).lstrip('.')
    return f'{scope}.{base}' if scope else base, indices


def fst_declarations(handle):
    """Walk declaration metadata without touching any facility's value history."""
    import pylibfst as fst

    lib = fst.lib
    lib.fstReaderIterateHierRewind(handle)
    scopes, array = [], False
    while True:
        header = lib.fstReaderIterateHier(handle)
        if header == fst.ffi.NULL:
            break
        if header.htyp == lib.FST_HT_ATTRBEGIN:
            array |= header.u.attr.typ == lib.FST_AT_ARRAY
        elif header.htyp == lib.FST_HT_SCOPE:
            scopes.append((fst.string(header.u.scope.name), array))
            array = False
        elif header.htyp == lib.FST_HT_UPSCOPE:
            scopes.pop()
        elif header.htyp == lib.FST_HT_VAR:
            var = header.u.var
            yield ('.'.join(name for name, _ in scopes), fst.string(var.name), int(var.length),
                   bool(scopes and scopes[-1][1]))
            array = False


def packed_ranges(path):
    """Read HDL bounds omitted by the indexed decoder, only for metadata or slicing."""
    declared = defaultdict(list)
    if path.suffix.lower() == '.fst':
        import pylibfst as fst

        handle = fst.lib.fstReaderOpen(os.fsencode(path))
        if handle == fst.ffi.NULL:
            raise ValueError(f'无法核对 {path.name} 的声明。')
        try:
            for scope, reference, width, array in fst_declarations(handle):
                name, indices = declaration(scope, reference, width, array)
                declared[name].append(indices)
        finally:
            fst.lib.fstReaderClose(handle)
    else:
        with path.open('rb') as stream:
            tokens = (token for line in stream for token in line.split())
            scopes = []
            for directive in tokens:
                if directive == b'$enddefinitions':
                    break
                fields = []
                for token in tokens:
                    if token == b'$end':
                        break
                    if directive in {b'$scope', b'$var'}:
                        fields.append(token.decode())
                if directive == b'$scope':
                    scopes.append(fields[1])
                elif directive == b'$upscope':
                    scopes.pop()
                elif directive == b'$var':
                    name, indices = declaration('.'.join(scopes), ''.join(fields[3:]), int(fields[1]))
                    declared[name].append(indices)
    ranges = {}
    for name, items in declared.items():
        ranges[name] = items[0] if len(items) == 1 else scalar_bounds(name, items)
    return ranges


def scalar_bounds(name, items):
    """Wellen merges contiguous individual bit declarations in descending index order."""
    positions = {pair[0] for pair in items if pair and pair[0] == pair[1]}
    if len(positions) != len(items) or max(positions) - min(positions) + 1 != len(items):
        raise ValueError(f'{name} 的声明重叠或索引不连续，无法唯一定位。')
    return max(positions), min(positions)
