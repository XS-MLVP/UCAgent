"""Sample four-state signals at definite clock edges in recording order."""

from .signals import Trace


class CycleSampler:
    """Index the clock once and advance each signal history monotonically per scan."""

    def __init__(self, traces: dict[str, Trace], clock_signal: str, *, clock_edge='rising',
                 sample_phase='pre_edge', cycle_origin=0, first=None, last=None):
        """Count edges from the capture start, including an edge on its last tick."""
        if clock_signal not in traces:
            raise ValueError(f'找不到 clock_signal {clock_signal}，请从信号目录复制精确路径。')
        clock = traces[clock_signal]
        if clock.signal.width != 1:
            raise ValueError(f'clock_signal {clock_signal} 必须为 1-bit 时钟。')
        if clock_edge not in ('rising', 'falling') or sample_phase not in ('pre_edge', 'post_edge'):
            raise ValueError('clock_edge 请选择 rising 或 falling，sample_phase 请选择 pre_edge 或 post_edge。')
        self.traces = traces
        self.clock_signal = clock_signal
        self.origin = cycle_origin
        self.phase = sample_phase
        edge = '01' if clock_edge == 'rising' else '10'
        self.clock_value = edge[0] if sample_phase == 'pre_edge' else edge[1]
        begin = 0 if first is None else first
        end = float('inf') if last is None else last + 1
        self.edges = [time for time, before, after in clock.changes(begin, end) if before + after == edge]

    def samples(self, start_cycle=None, end_cycle=None):
        """Yield snapshots in the half-open cycle window, preserving held states."""
        start = 0 if start_cycle is None else max(0, start_cycle + self.origin)
        stop = len(self.edges) if end_cycle is None else min(len(self.edges), end_cycle + self.origin)
        # The edge itself already proves the clock value on either side of the tick.
        data = {name: trace for name, trace in self.traces.items() if name != self.clock_signal}
        cursors = dict.fromkeys(data, 0)
        values = {self.clock_signal: self.clock_value}
        for index in range(start, stop):
            time = self.edges[index]
            for name, trace in data.items():
                rows = trace.rows
                pos = cursors[name]
                while pos < len(rows):
                    tick = rows[pos][0]
                    if tick > time or (tick == time and self.phase == 'pre_edge'):
                        break
                    pos += 1
                if not pos:
                    raise ValueError(f'{name} 在 {self.phase} 采样时刻 {time} 没有初始值，请选择更晚的 start_cycle。')
                if pos != cursors[name]:
                    values[name] = trace.signal.bits(rows[pos - 1][1])
                    cursors[name] = pos
            yield {'cycle': index - self.origin, 'time': time, 'values': values.copy()}


def sample_cycles(traces, clock_signal, *, clock_edge='rising', sample_phase='pre_edge', cycle_origin=0,
                  start_cycle=None, end_cycle=None, first=None, last=None):
    """Iterate all requested cycles, including negative indices before log cycle zero."""
    sampler = CycleSampler(traces, clock_signal, clock_edge=clock_edge, sample_phase=sample_phase,
                           cycle_origin=cycle_origin, first=first, last=last)
    return sampler.samples(start_cycle, end_cycle)
