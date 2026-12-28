"""Find real digital transitions and clock candidates, never infer a transaction or verdict."""

from collections import defaultdict
from heapq import merge
from itertools import groupby
from operator import itemgetter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WaveEvent(BaseModel):
    """Match a state transition on a single exact signal or HDL selection."""

    model_config = ConfigDict(extra='forbid')
    signal: str = Field(min_length=1, description='Exact signal or bit selection to monitor.')
    event: Literal['change', 'rising', 'falling', 'equals', 'unknown'] = Field(
        description='Match changes, definite single-bit edges, entering a value, or entering X/Z.')
    value: str | None = Field(default=None, pattern='^[01xz]+$', description='For equals only: full-width binary state.')

    @model_validator(mode='after')
    def validate_value(self):
        """Reject meaningless values and incomplete equality predicates."""
        if (self.event == 'equals') != (self.value is not None):
            raise ValueError('Only equals requires a full-width value.')
        return self

    def matches(self, before, after):
        """Decide a transition after joining all writes at the same native timestamp."""
        if self.event == 'change':
            return True
        if self.event == 'equals':
            return after == self.value
        if self.event == 'unknown':
            return not {'x', 'z'}.intersection(before) and bool({'x', 'z'}.intersection(after))
        return before + after == ('01' if self.event == 'rising' else '10')


class CycleQuery(BaseModel):
    """Relate a log cycle to actual clock occurrences counted from the start of the capture."""

    model_config = ConfigDict(extra='forbid', strict=True)
    clock_signal: str = Field(min_length=1, description='Exact one-bit clock.')
    logged_cycle: int = Field(ge=0, description='Cycle number from the test log.')
    clock_edge: Literal['rising', 'falling'] = Field(default='rising', description='Sampling edge.')
    cycle_origin: int = Field(default=0, description='Zero-based edge index corresponding to log cycle zero.')
    cycle_tolerance: int = Field(default=0, ge=0, le=32, description='Allowed offset in clock edges.')


def _triggers(trace, predicates, begin, end):
    """Scan once per triggered signal rather than once per predicate or per tick."""
    for time, before, after in trace.changes(begin, end):
        for predicate in predicates:
            if predicate.matches(before, after):
                yield time, {'signal': predicate.signal, 'event': predicate.event, 'before': before, 'after': after}


def find_events(traces, begin, end, events, cycle, limit, first):
    """Search beyond timeline limits; pagination never splits simultaneous triggers."""
    by_signal = defaultdict(list)
    for predicate in events:
        width = traces[predicate.signal].signal.width
        if predicate.event in ('rising', 'falling') and width != 1:
            raise ValueError(f'{predicate.signal} 为 {width} 位，请选择单 bit 查找边沿。')
        if predicate.value is not None and len(predicate.value) != width:
            raise ValueError(f'{predicate.signal} 的 value 必须为 {width} 位。')
        by_signal[predicate.signal].append(predicate)

    candidates = {}
    if cycle:
        clock = traces[cycle.clock_signal]
        if clock.signal.width != 1:
            raise ValueError('clock_signal 必须为单 bit。')
        edge = WaveEvent(signal=cycle.clock_signal, event=cycle.clock_edge)
        target = cycle.cycle_origin + cycle.logged_cycle
        for index, (time, _) in enumerate(_triggers(clock, [edge], first, end)):
            if index > target + cycle.cycle_tolerance:
                break
            if time >= begin and abs(index - target) <= cycle.cycle_tolerance:
                candidates[time] = {'clock_occurrence_index': index, 'cycle_delta': index - target}
        # Only coincident transitions constrain the clock hypothesis. Do not
        # silently associate off-edge activity with the nearest transaction.
        if candidates:
            begin, end = min(candidates), max(candidates) + 1
        else:
            end = begin

    if events:
        streams = (_triggers(traces[name], predicates, begin, end) for name, predicates in by_signal.items())
        times = groupby(merge(*streams, key=itemgetter(0)), key=itemgetter(0))
    else:
        times = ((time, ()) for time in candidates)
    matches = []
    next_begin = None
    for time, triggers in times:
        if cycle and time not in candidates:
            continue
        if len(matches) == limit:
            next_begin = time
            break
        matches.append({'time': time, 'triggers': [row for _, row in triggers], **candidates.get(time, {}),
                        'values': {name: trace.at(time) for name, trace in traces.items()}})
    status = 'events_found' if matches else 'no_match'
    if cycle:
        status = ('no_candidate' if not matches else 'candidate_selected'
                  if len(matches) == 1 and next_begin is None else 'insufficient_anchor')
    return {'matches': matches, 'status': status, 'next_begin_time': next_begin, 'confirmed': False,
            'note': 'Check the transaction and sample a signal_groups window before citing evidence.'}
