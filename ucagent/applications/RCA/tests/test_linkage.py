import pytest
from rca.claim_review.linkage import reconcile_nodes

CASES = {'a.py::test_exact': {'status': 'FAIL'}, 'a.py::test_other': {'status': 'FAIL'},
         'a.py::test_param[0]': {'status': 'PASS'}, 'a.py::test_param[1]': {'status': 'FAIL'},
         'a.py::test_self': {'selftest': True, 'status': 'PASS'}}
ROW = dict(section='s', text='验证test_exact，test_param，x_test_other test_self', nodes=[])


def test_exact_leads():
    result = reconcile_nodes(CASES, [ROW], lambda node: {'name': node})
    row = result['sections']['s']
    assert row['additional'] == ['a.py::test_exact']
    assert row['unresolved'] == ['test_self']
    assert row['ambiguous'] == {'test_param': ['a.py::test_param[0]', 'a.py::test_param[1]']}
    assert result['unlinked'] == ['a.py::test_other', 'a.py::test_param[1]']
    assert len(result['unselected']) == 3
    unsigned = reconcile_nodes(CASES, [ROW], lambda node: None)
    assert unsigned['unlinked'] == unsigned['failures']
    row = dict(ROW, nodes=['a.py::test_other'])
    assert 'a.py::test_other' not in reconcile_nodes(CASES, [row], lambda node: None)['unselected']


@pytest.mark.parametrize('bad', [[], [ROW, ROW], ['s'], [dict(ROW, nodes=['bad'])],
                                 [dict(ROW, nodes=['a.py::test_self'])], [dict(ROW, text=' ')],
                                 [dict(ROW, nodes=['a.py::test_other']*2)]])
def test_bad_request(bad):
    with pytest.raises(ValueError):
        reconcile_nodes(CASES, bad, lambda node: None)


@pytest.mark.parametrize('expr,hit', [
    ('env.fc_cover["FG-X"].mark_function("FC-Y", test_exact, [])', True),
    ('env.fc_cover["FG-X"].mark_function("FC-Y", other, [])', False),
    ('env.fc_cover["FG-Z"].mark_function("FC-Y", test_exact, [])', False),
    ('env.fc_cover["FG-X"].mark_function("FC-Y2", test_exact, [])', False),
    ('env.fc_cover["FG-X"].mark_function(code, test_exact, [])', False),
    ('# fake\n    pass', False),
])
def test_marks(expr, hit):
    def definition(n):
        if n == 'a.py::test_exact':
            return dict(name='test_exact', excerpt='def test_exact(env):\n    ' + expr)

    row = dict(ROW, text='FG-X/FC-Y/CK-BASIC')
    result = reconcile_nodes(CASES, [row], definition)
    assert bool(result['sections']['s']['additional']) == hit
    assert ('a.py::test_exact' not in result['unlinked']) == hit
