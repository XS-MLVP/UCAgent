import pytest

from rca.claim_review.samples import Observation, compare_samples
from rca.validation import fingerprint


def trace(value=1):
    c = dict(schema=1, scope='TOP.dut', clock='clk', start=3, times=[7, 9], edges=2,
             widths={'v': 1}, directions={'v': 'Output'}, io_delta={'v': [[3, 0, value]]},
             wave_sha256='a'*64, provenance=dict(nodeid='node', run_signature='b'*64))
    return dict(c, context_sha256=fingerprint(c))


def request(**changes):
    sample = dict(cycle=3, pin='v', phase='settled', value=1)
    return dict(node='node', signature='b'*64, wave_sha256='a'*64, clock='clk',
                samples=[dict(sample, **changes)])


@pytest.mark.parametrize('change,status', [
    ({}, 'match'), ({'cycle': 4}, 'match'), ({'phase': 'before'}, 'conflict'),
    ({'value': 0}, 'conflict'), ({'pin': 'absent'}, 'incomplete'), ({'cycle': 2}, 'incomplete'),
])
def test_sample(change, status):
    assert compare_samples(trace(), Observation(**request(**change)))['status'] == status


@pytest.mark.parametrize('field,value', [('signature', 'c'*64), ('clock', 'other'),
                                         ('wave_sha256', 'c'*64), ('node', 'other')])
def test_source(field, value):
    with pytest.raises(ValueError):
        compare_samples(trace(), Observation(**dict(request(), **{field: value})))


@pytest.mark.parametrize('value', [None, 'x', 'z'])
def test_unknown(value):
    assert compare_samples(trace(value), Observation(**request(value=0)))['status'] == 'incomplete'


@pytest.mark.parametrize('bad', [{'cycle': True}, {'cycle': -1}, {'phase': 'after'},
                                 {'value': True}, {'value': -1}, {'value': 2}, {'pin': ' '}])
def test_bad(bad):
    with pytest.raises(ValueError):
        compare_samples(trace(), Observation(**request(**bad)))


def test_duplicate_and_modified():
    q = request()
    with pytest.raises(ValueError):
        Observation(**dict(q, samples=q['samples']*2))
    with pytest.raises(ValueError):
        compare_samples(dict(trace(), times=[9, 11]), Observation(**q))


@pytest.mark.parametrize('change,status', [
    ({}, 'verified'), ({'value': 0}, 'blocked'), ({'pin': 'missing'}, 'blocked'),
])
def test_panel_gate(change, status):
    from rca.claim_review.citations import inspect_panel
    material = dict(sources={}, run_signature='b'*64, native=[dict(node='node', clock_data=trace())])
    opinion = dict(spec_refs=[], rtl_refs=[], test_refs=[])
    legacy = inspect_panel(material, opinion)
    assert legacy['status'] == 'verified' and 'observations' not in legacy
    opinion.update(observations=[request(**change)])
    assert inspect_panel(material, opinion)['status'] == status
    for bad in ([], [request(), request()], [dict(request(), node='other')]):
        with pytest.raises(ValueError):
            inspect_panel(material, dict(opinion, observations=bad))


@pytest.mark.parametrize('change', [{}, {'cycle': 4}, {'node': 'other'}, {'phase': 'before'}, {'pin': 'other'}])
def test_required_sites(change):
    from rca.claim_review.citations import inspect_panel
    required = dict(node='node', cycle=3, pin='v', phase='settled')
    material = dict(sources={}, run_signature='b'*64, native=[dict(node='node', clock_data=trace())],
                    required_samples=[dict(required, **change)])
    opinion = dict(spec_refs=[], rtl_refs=[], test_refs=[])
    assert inspect_panel(material, opinion)['status'] == 'blocked'
    opinion['observations'] = [request()]
    assert inspect_panel(material, opinion)['status'] == ('blocked' if change else 'verified')
    with pytest.raises(ValueError):
        inspect_panel(dict(material, required_samples=[dict(required, value=1)]), opinion)


@pytest.mark.parametrize('change', [{'cycle': 5}, {'cycle': 2}, {'pin': 'n'}, {'node': 'n'}, {'value': 0}])
def test_bind_sites(change):
    from rca.claim_review.samples import bind_sites
    material = dict(native=[dict(node='node', clock_data=trace())])
    site = dict(node='node', cycle=3, pin='v', phase='settled')
    assert bind_sites(material, [site])['required_samples'] == [site]
    assert 'required_samples' not in material
    for bad in ([], [site, site], [dict(site, **change)]):
        with pytest.raises(ValueError):
            bind_sites(material, bad)
