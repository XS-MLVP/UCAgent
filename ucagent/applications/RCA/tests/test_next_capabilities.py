"""Exercise structural, semantic and isolated-oracle acceptance boundaries."""
import pytest

from rca.claim_review.rtl_trace import drivers, trace
from rca.claim_review.semantics import split_claims, test_context as context
from rca.validation.expectation import isolated_expectation


def test_cross_module_registered_control_path():
    """Preserve clocked boundaries and branch dependencies across module ports."""
    code = '''module Stage(input logic clk, en, d, output logic q);
 always_ff @(posedge clk) if (en) q <= d;
endmodule
module Top(input logic clk,en,d, output logic y);
 logic mid;
 Stage s(clk,en,d,mid);
 always_ff @(posedge clk) y <= mid;
endmodule'''
    graph = drivers('Top', {'top.sv': code})
    route = trace(graph, 'Top.y', 'Top.s.q', 'top.sv', 2)
    assert route['register_boundaries'] == 2
    assert 'Top.s.en' in route['path'][0]['control']
    assert any(edge['kind'] == 'output' for edge in route['path'])
    with pytest.raises(ValueError):
        trace(graph, 'Top.d', 'q', 'top.sv', 2)


@pytest.mark.parametrize('code', ['module Broken(', '`include "outside.sv"',
                                     'module Other; endmodule'])
def test_invalid_elaboration(code):
    """Require an explicit elaboratable pinned top with a closed source set."""
    with pytest.raises(ValueError):
        drivers('Top', {'top.sv': code})


def test_same_line_sentence_identity_and_fences():
    """Keep decimal and parameterized identifiers intact and exclude fenced examples."""
    rows = split_claims(['Value 2.3 fails。Second test_a[x::y] fails!', '```', 'Ignore.', '```'])
    assert len(rows) == 2
    assert rows[0]['title'] == 'Value 2.3 fails。'
    assert rows[1]['column'] == 17


@pytest.mark.parametrize('old,new,expected', [
    ('word.bit_count() % 2', '(word ^ 0) & 1', True),
    ('word + 1', 'word - 1', True),
    ('word + 1', 'observed', False),
    ('word + 1', 'word.to_bytes()', False),
    ('word + 1', 'external(word)', False),
    ('word + 1', 'word.bit_count(side_effect())', False),
    ('word + 1', '1.0', False),
])
def test_oracle_expression_boundaries(tmp_path, old, new, expected):
    """Permit pure operand changes while preserving every other test operation."""
    left, right = tmp_path/'left.py', tmp_path/'right.py'
    left.write_text(f'def test(word, observed):\n    expected = {old}\n    assert observed == expected\n')
    right.write_text(left.read_text().replace(old, new))
    assert isolated_expectation(left, right, line=3) is expected
    right.write_text(right.read_text() + 'side_effect()\n')
    assert not isolated_expectation(left, right, line=3)


def test_private_reference_isolation(tmp_path):
    """Keep reference inputs and the calling assertion unchanged."""
    left, right = tmp_path/'left.py', tmp_path/'right.py'
    left.write_text('def reference(word):\n    return word.bit_count() % 2\ndef test(word, observed):\n    assert observed == reference(word)\n')
    right.write_text(left.read_text().replace('word.bit_count() % 2', 'word & 1'))
    assert isolated_expectation(left, right, line=4)
    right.write_text(right.read_text().replace('reference(word)\n', 'reference(observed)\n'))
    assert not isolated_expectation(left, right, line=4)


def test_observed_alias_is_semantic_gap(tmp_path):
    """Reject a local expected value copied directly from the observation."""
    project = tmp_path/'ut_project'
    project.mkdir()
    (project/'test_a.py').write_text('def test():\n    expected = observed\n    assert observed == expected\n')
    result = context(tmp_path, 'ut_project', {'ut_project/test_a.py': {}},
                     {'nodeid': 'test_a.py::test', 'location': ['test_a.py', 3]})
    assert 'gap' in result
