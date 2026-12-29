"""Compare physical recordings and enforce the public WaveDiff selection contract."""

import json
import sys
from types import SimpleNamespace

import pytest

from ucagent import Config, to_mcp_tool
from toffee_ut.simulation import waveform
from toffee_ut.tools import WaveDiff, WaveDiffArgs, create_tools
from toffee_ut.waveforms.diff import WaveDiffQuery, diff_waveforms


def capture(path, values, *, scope='A', period=10):
    """Drive data just before each rising edge and rewrite a flag on the edge."""
    header = f"""$timescale 1ns $end
$scope module {scope} $end
$var wire 1 ! clk $end
$var wire 2 # data [1:0] $end
$var wire 1 % flag $end
$upscope $end
$enddefinitions $end
#0
0!
0%
"""
    rows = []
    for i, bits in enumerate(values):
        tick = i * period + 2
        rows.append(f'#{tick - 1}\nb{bits} #\n#{tick}\n1!\n{bits[-1]}%\n#{tick + 1}\n0!\n')
    path.write_text(header + ''.join(rows))
    return path


def test_first_divergence_context_and_pagination(tmp_path):
    """Keep the first neighborhood even when later mismatches exceed the page."""
    base = capture(tmp_path / 'a.vcd', ['00', '01', '0x', '10', '00', '00'])
    target = capture(tmp_path / 'b.vcd', ['00', '01', '0z', '11', '00', '11'], scope='B', period=6)
    query = WaveDiffQuery(clock_signal='A.clk', target_clock_signal='B.clk', max_divergences=1,
                          signals=[{'baseline': 'A.data', 'target': 'B.data'},
                                   {'baseline': 'A.flag', 'target': 'B.flag'}], ignore_signals=['A.flag'])
    result = diff_waveforms(base, target, query)
    first = result['first_divergence']
    assert result['status'] == 'diverged' and result['compared_cycles'] == 6
    assert first == {'cycle': 2, 'baseline_time': 22, 'target_time': 14, 'changed_signals': ['A.data'],
                     'baseline_values': {'A.data': '0x', 'A.flag': '1'},
                     'target_values': {'A.data': '0z', 'A.flag': '1'}}
    assert result['divergences'] == [first] and result['total_diverging_cycles'] == 3
    assert result['next_start_cycle'] == 3
    assert [row['cycle'] for row in result['context_window']] == [0, 1, 2, 3, 4]
    assert result['context_window'][3]['changed_signals'] == ['A.data']
    assert result['context_window'][3]['target_values']['A.flag'] == 'z'
    page = diff_waveforms(base, target, query.model_copy(update={'start_cycle': 3, 'context_cycles': 0}))
    assert page['context_window'] == [page['first_divergence']] and page['next_start_cycle'] == 5


def test_length_and_origins(tmp_path):
    """A matching prefix cannot prove equality beyond the shorter recording."""
    base = capture(tmp_path / 'a.vcd', ['00', '00', '01'])
    target = capture(tmp_path / 'b.vcd', ['00', '00'])
    query = WaveDiffQuery(clock_signal='A.clk', signals=['A.data'])
    result = diff_waveforms(base, target, query)
    assert result['status'] == 'length_mismatch' and result['first_divergence'] is None
    assert (result['baseline_cycles'], result['target_cycles'], result['compared_cycles']) == (3, 2, 2)
    assert diff_waveforms(base, target, query.model_copy(update={'start_cycle': 0, 'end_cycle': 2}))['status'] == 'identical'
    assert diff_waveforms(base, base, query.model_copy(update={'end_cycle': 4}))['status'] == 'length_mismatch'
    assert diff_waveforms(base, target, query.model_copy(update={'start_cycle': 3}))['status'] == 'length_mismatch'
    delayed = capture(tmp_path / 'delayed.vcd', ['11', '00', '00', '01'])
    aligned = query.model_copy(update={'cycle_origin_target': 1})
    result = diff_waveforms(base, delayed, aligned)
    assert result['status'] == 'identical' and result['baseline_cycles'] == result['target_cycles'] == 3
    assert result['compared_cycles'] == 3 and result['divergences'] == []
    assert diff_waveforms(base, delayed, query)['status'] == 'diverged'


def test_default_start_with_negative_origins(tmp_path):
    """Omitting the start still requests cycle zero when both recordings begin at cycle two."""
    base = capture(tmp_path / 'a.vcd', ['00', '01', '10'])
    target = capture(tmp_path / 'b.vcd', ['00', '01', '10'])
    query = WaveDiffQuery(clock_signal='A.clk', signals=['A.data'], cycle_origin_baseline=-2,
                          cycle_origin_target=-2, end_cycle=4)
    result = diff_waveforms(base, target, query)
    assert result == diff_waveforms(base, target, query.model_copy(update={'start_cycle': 0}))
    assert result['status'] == 'length_mismatch'
    assert (result['baseline_cycles'], result['target_cycles'], result['compared_cycles']) == (2, 2, 2)
    assert diff_waveforms(base, target, query.model_copy(update={'start_cycle': 2}))['status'] == 'identical'


def test_negative_cycles_in_comparison_range(tmp_path):
    """Count the requested edges before cycle zero on both sides."""
    base = capture(tmp_path / 'a.vcd', ['00', '01', '10'])
    target = capture(tmp_path / 'b.vcd', ['00', '01', '10'])
    query = WaveDiffQuery(clock_signal='A.clk', signals=['A.data'], cycle_origin_baseline=2,
                          cycle_origin_target=2, start_cycle=-2, end_cycle=1)
    result = diff_waveforms(base, target, query)
    assert result['status'] == 'identical'
    assert (result['baseline_cycles'], result['target_cycles'], result['compared_cycles']) == (3, 3, 3)


def test_same_tick_diff_and_ignored_context(tmp_path):
    """The last edge write is observable only after the edge."""
    base = capture(tmp_path / 'a.vcd', ['00', '00'])
    target = capture(tmp_path / 'b.vcd', ['00', '01'])
    query = WaveDiffQuery(clock_signal='A.clk', signals=['A.data', 'A.flag'], ignore_signals=['A.data'])
    assert diff_waveforms(base, target, query)['status'] == 'identical'
    result = diff_waveforms(base, target, query.model_copy(update={'sample_phase': 'post_edge'}))
    assert result['first_divergence']['changed_signals'] == ['A.flag']
    assert result['first_divergence']['target_values'] == {'A.data': '01', 'A.flag': '1'}


@pytest.mark.parametrize('options', [
    {'signals': ['A.data', {'baseline': 'A.data', 'target': 'B.data'}]},
    {'signals': ['A.data'], 'ignore_signals': ['A.flag']},
    {'signals': ['A.data'], 'ignore_signals': ['A.data']},
    {'signals': ['A.data'], 'ignore_signals': ['A.data', 'A.data']},
    {'signals': ['A.flag'], 'start_cycle': 2, 'end_cycle': 2},
    {'signals': ['']}, {'signals': ['A.data'], 'context_cycles': 9},
])
def test_invalid_diff_query(options):
    """Reject ambiguous or out-of-bounds comparison requests."""
    with pytest.raises(ValueError):
        WaveDiffQuery(clock_signal='A.clk', **options)


@pytest.mark.parametrize('options,reason', [
    ({'signals': [{'baseline': 'A.data', 'target': 'A.flag'}]}, '位宽'),
    ({'clock_signal': 'A.data'}, '1-bit'), ({'target_clock_signal': 'A.data'}, '1-bit'),
    ({'target_clock_signal': 'A.absent'}, 'absent'),
])
def test_declaration_validation(tmp_path, options, reason):
    """Both clocks and every paired width must be valid before comparison."""
    base = capture(tmp_path / 'a.vcd', ['00'])
    query = WaveDiffQuery(**{'clock_signal': 'A.clk', 'signals': ['A.flag'], **options})
    with pytest.raises(ValueError, match=reason):
        diff_waveforms(base, base, query)


@pytest.fixture
def comparison(project, waveform_input):
    """Pair an explicit archive with the seed-selected run of another executed node."""
    checked, sample = waveform_input
    cfg = Config({'runtime_options': {'ut_run_seed': 17}, 'write_dirs': []})
    context = SimpleNamespace(workspace=project, output_dir='ut_project', dut_name='Block', cfg=cfg)
    tool = next(tool for tool in create_tools(context) if tool.name == 'WaveDiff')
    args = {'baseline': {'test_case_name': sample['nodeid'], 'run': checked['record']['run']},
            'target': {'test_case_name': sample['nodeid'] + '[other]'}, 'clock_signal': 'TOP.clk',
            'signals': ['TOP.request', {'baseline': 'TOP.response', 'target': 'TOP.response'}]}
    return tool, args


def test_wavediff_tool_and_schema(comparison):
    """The published tool accepts both signal forms and resolves both exact nodes."""
    tool, args = comparison
    assert isinstance(tool, WaveDiff) and tool.args_schema is WaveDiffArgs
    for schema in (WaveDiffQuery.model_json_schema(), WaveDiffArgs.model_json_schema(), to_mcp_tool(tool).parameters):
        parameters = json.loads(json.dumps(schema))
        assert parameters['additionalProperties'] is False
        assert len(parameters['properties']['signals']['items']['anyOf']) == 2
    result = tool.invoke(args)
    assert result['ok'] and result['status'] == 'identical' and result['compared_cycles'] == 2
    assert result['baseline']['run'] == result['target']['run'] == args['baseline']['run']
    assert result['baseline']['waveform'] != result['target']['waveform']
    mismatch = tool.invoke({**args, 'signals': [{'baseline': 'TOP.request', 'target': 'TOP.response[0]'}]})
    assert mismatch['status'] == 'diverged' and mismatch['first_divergence']['cycle'] == 1
    for side in ('baseline', 'target'):
        for bad in ({'test_case_name': 'missing'}, {'run': '../foreign'},
                    {'waveform': result['target' if side == 'baseline' else 'baseline']['waveform']}):
            rejected = tool.invoke({**args, side: {**args[side], **bad}})
            assert rejected['error_code'] == 'UT_WAVEFORM_INVALID' and side in rejected['error']
    tool.cfg.set_value('runtime_options.ut_run_seed', 18)
    assert tool.invoke(args)['error_code'] == 'UT_WAVEFORM_INVALID'


@pytest.mark.parametrize('side', ['baseline', 'target'])
def test_wavediff_revision_recheck(project, comparison, monkeypatch, side):
    """Reject edits on either side even after decoding and before returning results."""
    tool, args = comparison
    path = project / 'ut_project' / tool.invoke(args)[side]['waveform']
    original = waveform.diff_waveforms

    def change_after_read(*args, **kwargs):
        """Simulate concurrent replacement after both selected histories were read."""
        result = original(*args, **kwargs)
        path.write_bytes(path.read_bytes() + b'\n')
        return result

    monkeypatch.setattr(waveform, 'diff_waveforms', change_after_read)
    for _ in range(2):
        rejected = tool.invoke(args)
        assert rejected['error_code'] == 'UT_WAVEFORM_INVALID' and '被改动' in rejected['error']


def test_wavediff_unavailable(comparison, monkeypatch):
    """Unavailable analysis has an operator recovery action without import diagnostics."""
    tool, args = comparison
    for name in ('pywellen', 'wavekit'):
        monkeypatch.setitem(sys.modules, name, None)
    result = tool.invoke(args)
    assert result['error_code'] == 'UT_WAVEFORM_UNAVAILABLE' and 'operator' in result['next_action']
    assert 'pywellen' not in str(result) and 'wavekit' not in str(result)
