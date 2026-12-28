"""Compare paired signal states by aligned clock occurrence, independent of tick spacing."""

from collections import deque
from contextlib import contextmanager
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .cycles import CycleSampler
from .query import load_traces, open_signals, verified_read


class SignalPair(BaseModel):
    """Map an exact baseline signal to its counterpart in the target."""

    model_config = ConfigDict(extra='forbid')
    baseline: str = Field(min_length=1, description='Baseline path and result key.')
    target: str = Field(min_length=1, description='Equal-width target path.')


class WaveDiffQuery(BaseModel):
    """Locate the first differing cycle and its surrounding aligned samples."""

    model_config = ConfigDict(extra='forbid', strict=True)
    clock_signal: str = Field(min_length=1, description='Exact one-bit baseline clock.')
    target_clock_signal: str | None = Field(default=None, min_length=1, description='Target clock if its path differs.')
    clock_edge: Literal['rising', 'falling'] = Field(default='rising', description='Edge counted on both clocks.')
    sample_phase: Literal['pre_edge', 'post_edge'] = Field(default='pre_edge', description='Sample strictly before the edge or after all changes at its timestamp.')
    cycle_origin_baseline: int = Field(default=0, description='Zero-based baseline edge index for cycle zero.')
    cycle_origin_target: int = Field(default=0, description='Zero-based target edge index for cycle zero.')
    start_cycle: int | None = Field(default=None, description='Inclusive aligned cycle. Defaults to comparing from cycle zero.')
    end_cycle: int | None = Field(default=None, description='Exclusive aligned cycle. Omit to check both recordings through their ends.')
    signals: list[str | SignalPair] = Field(min_length=1, max_length=32, description='Shared signal paths or baseline and target pairs.')
    ignore_signals: list[str] = Field(default_factory=list, description='Baseline keys to display without testing for divergence.')
    context_cycles: int = Field(default=2, ge=0, le=8, description='Cycles on each side of the first divergence.')
    max_divergences: int = Field(default=16, ge=1, le=64, description='Maximum differing cycles to return. Resume at next_start_cycle.')

    def signal_pairs(self):
        """Use baseline names as stable keys on both sides of the comparison."""
        pairs = {}
        for item in self.signals:
            if isinstance(item, str):
                pairs[item] = item
            else:
                pairs[item.baseline] = item.target
        return pairs

    @model_validator(mode='after')
    def validate_comparison(self):
        """Require an unambiguous signal list, ignore set and cycle range."""
        pairs = self.signal_pairs()
        if len(pairs) != len(self.signals) or any(not name.strip() for name in (*pairs, *pairs.values())):
            raise ValueError('signals 请填写精确路径，baseline 键名不得重复或为空。')
        ignored = set(self.ignore_signals)
        if len(ignored) != len(self.ignore_signals) or ignored - pairs.keys():
            raise ValueError('ignore_signals 请填写 signals 中的 baseline 键名，每项只填一次。')
        if len(ignored) == len(pairs):
            raise ValueError('ignore_signals 不能忽略 signals 中的全部信号，请至少保留一个待比较信号。')
        if self.start_cycle is not None and self.end_cycle is not None and self.start_cycle >= self.end_cycle:
            raise ValueError('start_cycle 必须小于 end_cycle。')
        return self


@contextmanager
def _sampler(path, revision, names, clock, origin, query):
    """Keep selected histories alive and revision-checked for the entire paired scan."""
    selection = dict.fromkeys([clock, *names])
    with verified_read(path, revision) as checked:
        with open_signals(path, selection, revision=checked) as (first, last, variables, load):
            traces = load_traces(selection, variables, load, first, first, last + 1)
            yield CycleSampler(traces, clock, clock_edge=query.clock_edge, sample_phase=query.sample_phase,
                               cycle_origin=origin, first=first, last=last)


def diff_waveforms(baseline, target, query, *, baseline_revision=None, target_revision=None):
    """Compare the requested overlap and count every differing cycle with bounded snapshots."""
    pairs = query.signal_pairs()
    compared = [key for key in pairs if key not in query.ignore_signals]
    target_clock = query.target_clock_signal or query.clock_signal
    with (
        _sampler(baseline, baseline_revision, pairs, query.clock_signal, query.cycle_origin_baseline, query) as left,
        _sampler(target, target_revision, pairs.values(), target_clock, query.cycle_origin_target, query) as right,
    ):
        for key, name in pairs.items():
            if left.traces[key].signal.width != right.traces[name].signal.width:
                raise ValueError(f'baseline {key} 与 target {name} 位宽不同，请选择等宽信号。')

        # An explicit end limits the equality claim. An open end checks both tails.
        left_start = max(0, -left.origin)
        right_start = max(0, -right.origin)
        start = query.start_cycle if query.start_cycle is not None else min(left_start, right_start)
        left_end = len(left.edges) - left.origin
        right_end = len(right.edges) - right.origin
        end = query.end_cycle if query.end_cycle is not None else max(left_end, right_end)
        begin = max(start, -left.origin, -right.origin)
        stop = min(end, left_end, right_end)
        count = max(0, stop - begin)
        complete = count > 0 and begin == start and stop == end

        previous = deque(maxlen=query.context_cycles)
        context = []
        divergences = []
        total = 0
        next_start = None
        for base, other in zip(left.samples(begin, stop), right.samples(begin, stop), strict=True):
            cycle = base['cycle']
            changed = [key for key in compared if base['values'][key] != other['values'][pairs[key]]]
            if changed:
                total += 1
                if total == query.max_divergences + 1:
                    next_start = cycle

            # After the first neighborhood, only materialize rows for the requested page.
            on_page = bool(changed) and total <= query.max_divergences
            in_context = not divergences or cycle <= divergences[0]['cycle'] + query.context_cycles
            if not in_context and not on_page:
                continue
            row = {'cycle': cycle, 'baseline_time': base['time'], 'target_time': other['time'],
                   'changed_signals': changed, 'baseline_values': {key: base['values'][key] for key in pairs},
                   'target_values': {key: other['values'][name] for key, name in pairs.items()}}
            if on_page:
                if not divergences:
                    context.extend(previous)
                divergences.append(row)
            if not divergences:
                previous.append(row)
            elif in_context:
                context.append(row)

    return {'status': 'diverged' if total else 'identical' if complete else 'length_mismatch',
            'baseline_cycles': max(0, left_end - left_start),
            'target_cycles': max(0, right_end - right_start), 'compared_cycles': count,
            'first_divergence': divergences[0] if divergences else None, 'divergences': divergences,
            'total_diverging_cycles': total, 'context_window': context, 'next_start_cycle': next_start,
            'confirmed': False, 'note': 'Check cycle origins and transaction identity. Verify candidate differences in WaveInfo windows.'}
