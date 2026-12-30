"""The extractor must bind the invoked definition, not a line from an old report."""
import hashlib
import json

import pytest

from rca.claim_review.call_arguments import call_arguments


TEST = 'tests/test_demo.py'
API = 'tests/demo_api.py'


def inputs(root, text, lib=None, extras=None):
    signed = {}
    sources = {TEST: text, **(extras or {})}
    if lib is not None:
        sources[API] = lib
    for name, body in sources.items():
        p = root / 'ut' / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
        signed[name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return signed


def analyze(root, signed, fn='test_one'):
    report = call_arguments(root, 'ut', TEST + '::' + fn, signed)
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    return report


@pytest.mark.parametrize('statement,callee', [
    ('from demo_api import *', 'invalidate'),
    ('from demo_api import invalidate as issue', 'issue'),
    ('from .demo_api import invalidate as issue', 'issue'),
    ('from . import demo_api as wire', 'wire.invalidate'),
    ('import demo_api as wire', 'wire.invalidate'),
])
def test_real_span_and_defaults_from_signed_definition(tmp_path, statement, callee):
    signed = inputs(tmp_path,
                    f'{statement}\nraise RuntimeError("no import")\ndef test_one(env):\n'
                    f'    addr = 0x5000\n    {callee}(env, max_cycles=1)\n',
                    '\n' * 300 + 'def invalidate(env, addr=0, any_asid=False, *, max_cycles=8):\n'
                    '    env.step()\n\ndef redirect(env): pass\n')
    report = analyze(tmp_path, signed)
    site, = report['calls']
    assert not report['diagnostics']
    assert site['depth'] == 1 and site['via'] == []
    assert site['caller']['line'] == 5
    assert site['caller']['quote'] == f'{callee}(env, max_cycles=1)'
    d = site['callee']
    assert (d['path'], d['name'], d['start'], d['end']) == ('ut/' + API, 'invalidate', 301, 302)
    assert d['sha256'] == signed[API]
    assert 'env.step()' in d['excerpt'] and 'redirect' not in d['excerpt']
    args = site['arguments']
    assert args['addr']['value'] == 0 and args['addr']['known'] and args['addr']['source'] == 'default'
    assert args['addr']['line'] == 301 and args['addr']['path'] == d['path']
    assert args['any_asid']['value'] is False
    assert args['max_cycles']['source'] == 'keyword' and args['max_cycles']['value'] == 1
    assert site['unresolved'] == ['env']


def test_local_nested_and_cross_module_forwarding(tmp_path):
    signed = inputs(tmp_path,
                    'import demo_api as m\n'
                    'def test_one():\n'
                    '    def send(token): m.wrapper(token)\n'
                    '    def unused(): m.wrapper(42)\n'
                    '    x = 0x33\n'
                    '    send(x)\n',
                    'from .helper import pulse as go\n'
                    'def wrapper(word): go(key=word)\n',
                    {'tests/helper.py': 'def pulse(key=100): pass\n'})
    first, middle, last = analyze(tmp_path, signed)['calls']
    assert [s['callee']['name'] for s in (first, middle, last)] == ['send', 'wrapper', 'pulse']
    assert first['arguments']['token']['origin']['line'] == 5
    assert middle['arguments']['word']['value'] == 0x33
    assert last['arguments']['key']['value'] == 0x33
    assert last['via'] == [0, 1]


@pytest.mark.parametrize('case,expected', [('tag::A', 0), ('tag:B', 1), ('unknown', None)])
def test_param_id_binds_one_row_without_splitting_embedded_colons(tmp_path, case, expected):
    signed = inputs(tmp_path, '''from demo_api import *
@pytest.mark.parametrize("mask,addr", [pytest.param(0, 0x5000, id="tag::A"), pytest.param(1,0,id="tag:B")])
def test_one(env, mask, addr):
    invalidate(env, mask, addr=addr)
''', 'def invalidate(env, mask=9, addr=1): pass\n')
    report = analyze(tmp_path, signed, f'test_one[{case}]')
    args = report['calls'][0]['arguments']
    if expected is None:
        assert not args['mask']['known'] and not args['addr']['known']
        assert report['diagnostics']
    else:
        assert args['mask']['origin']['source'] == 'parametrize'
        assert args['mask']['value'] == expected and args['addr']['value'] == (0 if expected else 0x5000)


def test_class_parameter_id_and_method(tmp_path):
    signed = inputs(tmp_path, '''class Other:
    def drive(self, pulse=8): pass
class Selected:
    def drive(self, pulse=9): pass
    @pytest.mark.parametrize('value', [0, 1])
    def test_one(self, value):
        self.drive(value)
''')
    site, = analyze(tmp_path, signed, 'Selected::test_one[0]')['calls']
    assert site['callee']['start'] == 4
    assert site['arguments']['pulse']['value'] == 0
    assert site['arguments']['self']['source'] == 'receiver'


def test_multiple_explicit_calls_stay_separate_and_dynamic_unpack_blocks_defaults(tmp_path):
    signed = inputs(tmp_path, '''from demo_api import *
def test_one(env):
    issue(env, 0x3, flag=1)
    issue(env, **{"flag": 0})
    issue(env, **env.arguments())
    issue(env, *env.args, flag=2)
''', 'def issue(env, target=0, flag=4): pass\n')
    a, b, c, d = analyze(tmp_path, signed)['calls']
    assert a['arguments']['target']['value'] == 3
    assert b['arguments']['flag']['value'] == 0 and b['arguments']['target']['value'] == 0
    assert c['arguments']['flag']['source'] == 'dynamic_unpack'
    assert not c['arguments']['target']['known'] and not d['arguments']['target']['known']
    assert d['arguments']['flag']['value'] == 2


def test_conditional_or_shadowed_callee_is_not_guessed(tmp_path):
    signed = inputs(tmp_path, '''from demo_api import *
def test_one(env):
    if env.issued: addr = 0
    else: addr = 1
    issue(env, addr)
    invalidate = env.method
    invalidate(env)
''', 'def issue(env, target=0): pass\ndef invalidate(env, target=1): pass\n')
    report = analyze(tmp_path, signed)
    only, = report['calls']
    assert not only['arguments']['target']['known']
    assert 'target' in only['unresolved']
    assert any('invalidate' in err for err in report['diagnostics'])


def test_star_shadowing_and_explicit_exports(tmp_path):
    signed = inputs(tmp_path, 'from demo_api import *\nfrom other import *\ndef test_one(): send()\n',
                    'def send(bit=1): pass\n', {'tests/other.py': 'def send(bit=0): pass\n'})
    report = analyze(tmp_path, signed)
    assert not report['calls'] and any('Ambiguous' in err for err in report['diagnostics'])
    signed.update(inputs(tmp_path, (tmp_path/'ut'/TEST).read_text(), extras={
        'tests/other.py': '__all__=[]\ndef send(bit=0): pass\n'}))
    site, = analyze(tmp_path, signed)['calls']
    assert site['arguments']['bit']['value'] == 1


def test_unevaluated_defaults_and_nontrivial_expressions_are_unknown(tmp_path):
    side_effect = tmp_path / 'executed'
    signed = inputs(tmp_path, 'from demo_api import pulse\ndef test_one(env): pulse(env.counter())\n',
                    f'def pulse(a, *, b=open({str(side_effect)!r}, "w"), c=None): pass\n')
    entry, = analyze(tmp_path, signed)['calls']
    assert entry['unresolved'] == ['a', 'b']
    assert entry['arguments']['c']['known'] and entry['arguments']['c']['value'] is None
    assert not side_effect.exists()


@pytest.mark.parametrize('invalid', ['bad_hash', 'missing', 'alias', 'duplicate', 'outside', 'hardlink'])
def test_no_unverified_helper_excerpts(tmp_path, invalid):
    text = 'from demo_api import *\ndef test_one(): emit()\n'
    if invalid == 'outside':
        text = text.replace('demo_api', '...demo_api')
    helper = 'def emit(x="DO_NOT_DISCLOSE"): pass\n'
    signed = inputs(tmp_path, text, helper)
    secret = tmp_path / 'hidden.py'
    secret.write_text(helper)
    f = tmp_path / 'ut' / API
    if invalid == 'bad_hash':
        signed[API] = 'b' * 64
    if invalid == 'duplicate':
        signed.update(inputs(tmp_path, text, extras={'demo_api.py': helper}))
    if invalid in ('missing', 'alias', 'hardlink'):
        f.unlink()
    if invalid == 'alias':
        f.symlink_to(secret)
    if invalid == 'hardlink':
        f.hardlink_to(secret)
    out = analyze(tmp_path, signed)
    assert not out['calls'] and out['diagnostics']
    assert 'DO_NOT_DISCLOSE' not in str(out)


def test_no_static_execution_claim_for_untrusted_or_ambiguous_target(tmp_path):
    signed = inputs(tmp_path, 'def test_one(): pass\ndef test_one(): pass\n')
    report = analyze(tmp_path, signed)
    assert report['definition'] is None and report['diagnostics'] and not report['calls']
    assert call_arguments(tmp_path, 'ut', '../x.py::test_demo', signed)['definition'] is None


def test_later_wildcard_prevents_false_positive_binding(tmp_path):
    signed = inputs(tmp_path, 'def send(bit=1): pass\nfrom demo_api import *\ndef test_one(): send()\n',
                    'def send(bit=0): pass\n')
    result = analyze(tmp_path, signed)
    assert not result['calls'] and any('Wildcard' in err for err in result['diagnostics'])


def test_recursive_chain_is_bounded(tmp_path):
    signed = inputs(tmp_path, 'def a(): b()\ndef b(): a()\ndef test_one(): a()\n')
    result = analyze(tmp_path, signed)
    assert [(s['callee']['name'], s['depth']) for s in result['calls']] == [('a', 1), ('b', 2), ('a', 3)]
