"""Validate and search bounded combinations of four-state cycle conditions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .cycles import CycleSampler


class SignalPredicate(BaseModel):
    """Compare a sampled state with a literal, another signal, or its knownness."""

    model_config = ConfigDict(extra='forbid')
    op: Literal['equals', 'not_equals', 'signal_eq', 'signal_neq', 'has_xz', 'known'] = Field(
        description='Compare exact four-state bits or test for unknown or undriven bits.')
    signal: str = Field(min_length=1, description='Exact signal or HDL selection.')
    value: str | None = Field(default=None, pattern='^[01xz]+$', description='Full-width bits for equals or not_equals only.')
    other_signal: str | None = Field(default=None, min_length=1, description='Equal-width signal for signal_eq or signal_neq only.')

    @model_validator(mode='after')
    def validate_operands(self):
        """Require exactly the operand used by the selected operator."""
        if (self.op in ('equals', 'not_equals')) != (self.value is not None):
            raise ValueError('仅 equals 和 not_equals 需要填写等宽 value。')
        if (self.op in ('signal_eq', 'signal_neq')) != (self.other_signal is not None):
            raise ValueError('仅 signal_eq 和 signal_neq 需要填写 other_signal。')
        return self

    def matches(self, values):
        """Treat x and z as distinct bits, including for signal comparisons."""
        bits = values[self.signal]
        if self.op in ('has_xz', 'known'):
            has_xz = 'x' in bits or 'z' in bits
            return has_xz if self.op == 'has_xz' else not has_xz
        other = values[self.other_signal] if self.other_signal else self.value
        return bits == other if self.op in ('equals', 'signal_eq') else bits != other


class _ConditionGroup(BaseModel):
    """Combine predicates and nested groups at one sampling instant."""

    model_config = ConfigDict(extra='forbid')
    logic: Literal['all', 'any'] = Field(default='all', description='Require all clauses or at least one.')

    def predicates(self, depth=1):
        """Visit every leaf, including branches that might short-circuit during sampling."""
        if depth > 4:
            raise ValueError('where 最多嵌套 4 层条件组。')
        for clause in self.clauses:
            if isinstance(clause, SignalPredicate):
                yield clause
            else:
                yield from clause.predicates(depth + 1)

    @model_validator(mode='after')
    def validate_size(self):
        """Bound work per sample before opening the recording."""
        if sum(1 for _ in self.predicates()) > 16:
            raise ValueError('where 最多包含 16 个原子条件。')
        return self

    def matches(self, values):
        """Evaluate a group at one common sampling instant."""
        combine = all if self.logic == 'all' else any
        return combine(clause.matches(values) for clause in self.clauses)


class LeafConditionGroup(_ConditionGroup):
    """Combine signal predicates at the deepest allowed level."""

    clauses: list[SignalPredicate] = Field(min_length=1, max_length=16, description='Signal predicates.')


class Level3Condition(_ConditionGroup):
    """Combine predicates with up to one more level of groups."""

    clauses: list[SignalPredicate | LeafConditionGroup] = Field(
        min_length=1, max_length=16, description='Signal predicates or nested groups.')


class Level2Condition(_ConditionGroup):
    """Combine predicates with up to two more levels of groups."""

    clauses: list[SignalPredicate | Level3Condition] = Field(
        min_length=1, max_length=16, description='Signal predicates or nested groups.')


class CompoundCondition(_ConditionGroup):
    """Combine up to 16 predicates across at most four levels of groups."""

    clauses: list[SignalPredicate | Level2Condition] = Field(
        min_length=1, max_length=16, description='Signal predicates or nested groups.')

    @model_validator(mode='before')
    @classmethod
    def validate_limits(cls, data):
        """Report group limits before individual clause types are validated."""
        def check_group(group, depth):
            """Check raw groups and leave malformed clauses to field validation."""
            if not isinstance(group, dict) or not isinstance(group.get('clauses'), (list, tuple)):
                return
            if depth > 4:
                raise ValueError('where 最多嵌套 4 层条件组。')
            if len(group['clauses']) > 16:
                raise ValueError('where 最多包含 16 个原子条件。')
            for clause in group['clauses']:
                check_group(clause, depth + 1)

        check_group(data, 1)
        return data


class CycleSearchQuery(BaseModel):
    """Find cycles whose sampled levels satisfy a joint condition."""

    model_config = ConfigDict(extra='forbid', strict=True)
    clock_signal: str = Field(min_length=1, description='Exact one-bit clock.')
    clock_edge: Literal['rising', 'falling'] = Field(default='rising', description='Edge counted from recording start.')
    sample_phase: Literal['pre_edge', 'post_edge'] = Field(default='pre_edge', description='Sample strictly before the edge or after all changes at its timestamp.')
    cycle_origin: int = Field(default=0, description='Zero-based edge index for cycle zero.')
    start_cycle: int | None = Field(default=None, description='Inclusive first cycle.')
    end_cycle: int | None = Field(default=None, description='Exclusive cycle bound.')
    where: CompoundCondition | None = Field(default=None, description='Joint condition. Omit to return every sampled cycle.')
    match_mode: Literal['each_sample', 'enter', 'change'] = Field(
        default='each_sample',
        description='Report every matching cycle, only False-to-True entries, or every True/False transition.')
    limit: int = Field(default=64, ge=1, le=100, description='Maximum returned matches. Resume at next_start_cycle.')
    include_total: bool = Field(default=True, description='Count all matches in the window beyond the returned page.')

    @model_validator(mode='after')
    def validate_window(self):
        """Require a nonempty interval and a condition for transition searches."""
        if self.start_cycle is not None and self.end_cycle is not None and self.start_cycle >= self.end_cycle:
            raise ValueError('start_cycle 必须小于 end_cycle。')
        if self.where is None and self.match_mode != 'each_sample':
            raise ValueError('使用 enter 或 change 模式时必须提供 where 条件。')
        return self

    def signal_names(self):
        """Include both operands of every comparison and the sampling clock."""
        yield self.clock_signal
        if self.where:
            for predicate in self.where.predicates():
                yield predicate.signal
                if predicate.other_signal:
                    yield predicate.other_signal


def search_cycles(traces, query, *, first=None, last=None):
    """Validate the full condition before scanning and retain only one result page."""
    if missing := set(query.signal_names()) - traces.keys():
        raise ValueError(f'波形中没有信号 {sorted(missing)[:3]}，请从信号目录复制精确名称。')
    if len(traces) > 32:
        raise ValueError('时钟、条件和上下文合计最多 32 个信号。')
    if query.where:
        for predicate in query.where.predicates():
            width = traces[predicate.signal].signal.width
            if predicate.value is not None and len(predicate.value) != width:
                raise ValueError(f'{predicate.signal} 的 value 必须为 {width} 位。')
            if predicate.other_signal and traces[predicate.other_signal].signal.width != width:
                raise ValueError(f'{predicate.signal} 与 {predicate.other_signal} 位宽不同，请选择等宽信号。')

    clock = query.model_dump(include={'clock_signal', 'clock_edge', 'sample_phase', 'cycle_origin'})
    sampler = CycleSampler(traces, **clock, first=first, last=last)
    previous = False
    # Context signals only need values inside the requested window.
    if query.match_mode != 'each_sample' and query.start_cycle is not None and query.start_cycle + query.cycle_origin > 0:
        predicate_traces = {name: traces[name] for name in dict.fromkeys(query.signal_names())}
        priming_sampler = CycleSampler(predicate_traces, **clock, first=first, last=last)
        try:
            prev_row = next(priming_sampler.samples(query.start_cycle - 1, query.start_cycle), None)
        except ValueError:
            prev_row = None  # The preceding edge may lack an initial value.
        if prev_row is not None:
            previous = query.where.matches(prev_row['values'])

    matches = []
    scanned = total = 0
    next_start = None
    for row in sampler.samples(query.start_cycle, query.end_cycle):
        scanned += 1
        if query.where is None:
            emit = True
        else:
            current = query.where.matches(row['values'])
            if query.match_mode == 'each_sample':
                emit = current
            elif query.match_mode == 'enter':
                emit = current and not previous
            else:
                emit = current != previous
            previous = current
        if not emit:
            continue
        total += 1
        if len(matches) < query.limit:
            matches.append({**row, 'matched': current} if query.match_mode == 'change' else row)
        elif next_start is None:
            next_start = row['cycle']
            if not query.include_total:
                break
    return {'status': 'matches_found' if matches else 'no_match', **clock, 'match_mode': query.match_mode,
            'scanned_cycles': scanned, 'total_matches': total if query.include_total else None, 'matches': matches,
            'next_start_cycle': next_start, 'confirmed': False,
            'note': 'Verify the transaction and sample a WaveInfo signal_groups window before citing evidence.'}
