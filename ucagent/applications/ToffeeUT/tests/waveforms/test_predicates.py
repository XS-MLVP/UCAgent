"""Search sampled levels through both the cycle engine and real WaveInfo invocations."""

import json

import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool

from ucagent import Config, to_mcp_tool
from toffee_ut.tools.wave_info import WaveInfo
from toffee_ut.waveforms.predicates import CompoundCondition, CycleSearchQuery, SignalPredicate, search_cycles
from toffee_ut.waveforms.signals import Signal, Trace


@pytest.fixture
def traces():
    """Hold a request over five rising edges with known, unknown and undriven data."""
    return {
        'clk': Trace(Signal('clk', 1, object()), [(t, t % 2) for t in range(10)]),
        'req': Trace(Signal('req', 1, object()), [(0, 1)]),
        'a': Trace(Signal('a', 2, object()), [(0, '00'), (2, '0x'), (4, '0z'), (6, '11')]),
        'b': Trace(Signal('b', 2, object()), [(0, '00'), (2, '0x'), (6, '00')]),
    }


@pytest.mark.parametrize('include_total', [True, False])
def test_held_level_and_pagination(traces, include_total):
    """Resume at the first unseen hit, with optional full counting."""
    where = {'clauses': [{'signal': 'req', 'op': 'equals', 'value': '1'}]}
    query = CycleSearchQuery(clock_signal='clk', where=where, limit=2, include_total=include_total)
    result = search_cycles(traces, query)
    assert result['status'] == 'matches_found' and result['confirmed'] is False
    assert result['match_mode'] == 'each_sample'
    assert result['total_matches'] == (5 if include_total else None)
    assert result['scanned_cycles'] == (5 if include_total else 3)
    assert [row['cycle'] for row in result['matches']] == [0, 1]
    assert result['next_start_cycle'] == 2
    page = search_cycles(traces, query.model_copy(update={'start_cycle': 2, 'end_cycle': 4}))
    assert [row['cycle'] for row in page['matches']] == [2, 3]
    assert page['next_start_cycle'] is None


def test_enter_held_request(traces):
    """Count an initially true request once, even when a new window starts mid-burst."""
    where = {'clauses': [{'signal': 'req', 'op': 'equals', 'value': '1'}]}
    query = CycleSearchQuery(clock_signal='clk', where=where, match_mode='enter')
    result = search_cycles(traces, query)
    assert [row['cycle'] for row in result['matches']] == [0]
    assert set(result['matches'][0]) == {'cycle', 'time', 'values'}
    window = search_cycles(traces, query.model_copy(update={'start_cycle': 0, 'cycle_origin': 1}))
    assert window['matches'] == [] and window['scanned_cycles'] == 4


def test_enter_with_late_context(traces):
    """A missing context value at the preceding edge cannot create a new entry."""
    traces = {'clk': Trace(traces['clk'].signal, [(i * 5, i % 2) for i in range(6)]), 'req': traces['req']}
    where = {'clauses': [{'signal': 'req', 'op': 'equals', 'value': '1'}]}
    query = CycleSearchQuery(clock_signal='clk', where=where, match_mode='enter', start_cycle=1, sample_phase='pre_edge')
    assert search_cycles(traces, query)['matches'] == []
    traces['data'] = Trace(Signal('data', 1, object()), [(6, 1)])
    result = search_cycles(traces, query)
    assert result['matches'] == [] and result['scanned_cycles'] == 2


def test_waveinfo_enter_with_late_context(project, checked_evidence, attach_wave, monkeypatch):
    """WaveInfo primes a held request independently of the requested signal groups."""
    node = next(iter(checked_evidence['cases']['cases']))
    attach_wave(node, trace='''$timescale 1ns $end
$scope module TOP $end
$var wire 1 ! clk $end
$var wire 1 " req $end
$var wire 1 # data $end
$upscope $end
$enddefinitions $end
#0
0!
1"
#5
1!
#6
1#
#10
0!
#15
1!
#20
0!
#25
1!
''')
    monkeypatch.setattr('toffee_ut.simulation.waveform.current_run', lambda *args, **kwargs: checked_evidence)
    tool = WaveInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    search = {'clock_signal': 'TOP.clk', 'match_mode': 'enter', 'start_cycle': 1, 'sample_phase': 'pre_edge',
              'where': {'clauses': [{'signal': 'TOP.req', 'op': 'equals', 'value': '1'}]}}
    groups = {'inputs': ['TOP.req'], 'outputs': ['TOP.data']}
    args = {'test_case_name': node, 'cycle_search': search, 'signal_groups': groups}
    result = tool.invoke(args)
    assert result['ok'] and result['matches'] == [] and result['scanned_cycles'] == 2
    search['where'] = {'clauses': [{'signal': 'TOP.data', 'op': 'equals', 'value': '1'}]}
    assert tool.invoke(args)['matches'] == [{'cycle': 1, 'time': 15, 'values': {
        'TOP.clk': '0', 'TOP.req': '1', 'TOP.data': '1'}}]


@pytest.mark.parametrize('mode', ['enter', 'change'])
def test_transition_pagination(traces, mode):
    """Resuming one hit at a time preserves entries and, for change, exits."""
    traces['req'] = Trace(traces['req'].signal, [(0, 1), (4, 0), (6, 1)])
    where = {'clauses': [{'signal': 'req', 'op': 'equals', 'value': '1'}]}
    query = CycleSearchQuery(clock_signal='clk', where=where, match_mode=mode)
    result = search_cycles(traces, query)
    assert result['match_mode'] == mode
    if mode == 'change':
        assert [(row['cycle'], row['matched']) for row in result['matches']] == [(0, True), (2, False), (3, True)]
    else:
        assert [row['cycle'] for row in result['matches']] == [0, 3]

    matches = []
    start = None
    for _ in result['matches']:
        page = search_cycles(traces, query.model_copy(update={'limit': 1, 'start_cycle': start, 'include_total': False}))
        assert len(page['matches']) == 1
        matches.extend(page['matches'])
        start = page['next_start_cycle']
    assert start is None and matches == result['matches']


@pytest.mark.parametrize('mode', ['enter', 'change'])
def test_missing_pre_edge_predecessor(traces, mode):
    """Treat a predecessor without an initial value as false."""
    traces['req'] = Trace(traces['req'].signal, [(1, 1)])
    where = {'clauses': [{'signal': 'req', 'op': 'equals', 'value': '1'}]}
    query = CycleSearchQuery(clock_signal='clk', where=where, match_mode=mode, start_cycle=1)
    assert [row['cycle'] for row in search_cycles(traces, query)['matches']] == [1]


@pytest.mark.parametrize('mode', ['enter', 'change'])
def test_transition_requires_where(mode):
    """Transition modes need a condition to track."""
    with pytest.raises(ValueError, match='使用 enter 或 change 模式时必须提供 where 条件。'):
        CycleSearchQuery(clock_signal='clk', match_mode=mode)


@pytest.mark.parametrize('condition,cycles', [
    ({'op': 'signal_eq', 'other_signal': 'b'}, [0, 1]),
    ({'op': 'signal_neq', 'other_signal': 'b'}, [2, 3, 4]),
    ({'op': 'has_xz'}, [1, 2]),
    ({'op': 'known'}, [0, 3, 4]),
    ({'op': 'equals', 'value': '0z'}, [2]),
    ({'op': 'not_equals', 'value': '00'}, [1, 2, 3, 4]),
    ({'op': 'equals', 'value': '01'}, []),
])
def test_four_state_conditions(traces, condition, cycles):
    """Exact comparisons distinguish zero, x and z even when both operands are unknown."""
    where = {'clauses': [{'signal': 'a', **condition}]}
    result = search_cycles(traces, CycleSearchQuery(clock_signal='clk', where=where))
    assert [row['cycle'] for row in result['matches']] == cycles
    assert result['status'] == ('matches_found' if cycles else 'no_match')
    assert result['total_matches'] == len(cycles)


@pytest.mark.parametrize('condition', [
    {'op': 'equals'}, {'op': 'not_equals', 'value': '0X'}, {'op': 'known', 'value': '0'},
    {'op': 'has_xz', 'other_signal': 'b'}, {'op': 'signal_neq'}, {'op': 'known', 'unused': 1},
])
def test_invalid_operands(condition):
    """Reject missing, extraneous and malformed operands."""
    with pytest.raises(ValueError):
        SignalPredicate(signal='a', **condition)


def test_compound_limits():
    """Accept four nested groups with sixteen leaves and reject either extra level or leaf."""
    leaf = {'op': 'known', 'signal': 'a'}
    group = {'clauses': [leaf] * 16}
    for _ in range(3):
        group = {'clauses': [group]}
    CompoundCondition.model_validate(group)
    with pytest.raises(ValueError, match='4 层'):
        CompoundCondition(clauses=[group])
    with pytest.raises(ValueError, match='16 个'):
        CompoundCondition(clauses=[{'clauses': [leaf] * 16}, leaf])
    with pytest.raises(ValueError, match='16 个'):
        CompoundCondition(clauses=[leaf] * 17)
    with pytest.raises(ValueError):
        CompoundCondition(clauses=[3])


@pytest.mark.parametrize('bad', [
    {'op': 'equals', 'value': '0'}, {'op': 'signal_eq', 'other_signal': 'clk'},
    {'op': 'signal_neq', 'other_signal': 'missing'},
])
def test_reject_invalid_short_circuited_operand(traces, bad):
    """Every reference must exist and have the right width even in an unused branch."""
    where = {'logic': 'any', 'clauses': [{'signal': 'req', 'op': 'known'}, {'signal': 'a', **bad}]}
    with pytest.raises(ValueError, match='位|missing'):
        search_cycles(traces, CycleSearchQuery(clock_signal='clk', where=where))


def test_waveinfo_condition_schemas(project):
    """Both tool schemas describe every nested clause down to the fourth group."""
    def assert_populated(node):
        """Reject empty schemas at any depth, including alternatives and list items."""
        if isinstance(node, dict):
            assert node
            for value in node.values():
                assert_populated(value)
        elif isinstance(node, list):
            for value in node:
                assert_populated(value)

    tool = WaveInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    schema = to_mcp_tool(tool).parameters
    assert_populated(schema['properties']['cycle_search'])
    for name in ('CycleSearchQuery', 'CompoundCondition', 'Level2Condition', 'Level3Condition',
                 'LeafConditionGroup', 'SignalPredicate'):
        assert_populated(schema['$defs'][name])
    parameters = convert_to_openai_tool(tool)['function']['parameters']
    assert_populated(parameters['properties']['cycle_search'])


def test_waveinfo_joint_search(project, waveform_input):
    """Resolve projected operands and shared context and keep matches separate from observations."""
    checked, sample = waveform_input
    tool = WaveInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    schema = json.loads(json.dumps(to_mcp_tool(tool).parameters))
    assert 'cycle_search' in schema['properties'] and 'CompoundCondition' in schema['$defs']
    assert 'match_mode' in schema['$defs']['CycleSearchQuery']['properties']
    search = {'clock_signal': 'TOP.clk', 'where': {'logic': 'all', 'clauses': [
        {'signal': 'TOP.request', 'op': 'equals', 'value': '1'},
        {'logic': 'any', 'clauses': [{'signal': 'TOP.response', 'op': 'known'},
                                     {'signal': 'TOP.response[3]', 'op': 'signal_eq', 'other_signal': 'TOP.request'}]},
    ]}}
    args = {'test_case_name': sample['nodeid'], 'cycle_search': search, 'signal_groups': sample['signal_groups']}
    result = tool.invoke(args)
    assert result['ok'] and result['run'] == checked['record']['run']
    assert result['matches'] == [{'cycle': 1, 'time': 15, 'values': {
        'TOP.clk': '0', 'TOP.request': '1', 'TOP.response': '10xz', 'TOP.response[3]': '1'}}]
    assert 'observation_id' not in result and 'timeline' not in result
    assert tool.invoke({'test_case_name': sample['nodeid'], 'cycle_search': {'clock_signal': 'TOP.clk'}})['total_matches'] == 2
    for conflict in ({'cycle': {'clock_signal': 'TOP.clk', 'logged_cycle': 0}}, {'begin_time': 0}, {'end_time': 6},
                     {'events': [{'signal': 'TOP.clk', 'event': 'change'}]}, {'statistics': True}, {'at_time': 5},
                     {'signal_query': 'TOP.*'}, {'signal_offset': 1}, {'signal_limit': 2}, {'signal_metadata': True}):
        assert tool.invoke({**args, **conflict})['error_code'] == 'UT_WAVEFORM_INVALID'
    groups = {'inputs': [f'i{i}' for i in range(29)], 'outputs': ['TOP.response']}
    assert '32' in tool.invoke({**args, 'signal_groups': groups})['error']
