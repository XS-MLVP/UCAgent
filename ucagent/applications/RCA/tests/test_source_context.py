"""Regression tests for signed source navigation adapted from UCAgent bug_review (Apache-2.0)."""
import hashlib
from pathlib import Path

import pytest

from rca.claim_review.source_context import source_context


TEST = 'tests/test_demo.py'


def write(root, name, text):
    path = root / 'ut_project' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize('module_import', ['import monitor as m', 'from . import monitor as m'])
def test_exact_method_and_helpers_without_execution(tmp_path, module_import):
    text = f'''from .api import drive as issue
{module_import}
raise RuntimeError("do not execute")
class Other:
    def test_case(self): pass
class Selected:
    def helper(self):
        return issue()
    @pytest.mark.parametrize("i", [1, 2])
    async def test_case(self, i):
        self.helper()
        assert m.sample() == i
'''
    signed = {TEST: write(tmp_path, TEST, text),
              'tests/api.py': write(tmp_path, 'tests/api.py', 'raise Exception()\ndef drive():\n    pass\n'),
              'tests/monitor.py': write(tmp_path, 'tests/monitor.py', 'def sample(): return 3\n')}
    node = TEST + '::Selected::test_case[value::part]'
    context = source_context(tmp_path, 'ut_project', node, signed)
    assert context['diagnostics'] == []
    assert context['definition'] == dict(path='ut_project/'+TEST, name='Selected::test_case', start=9, end=12)
    assert context['helper_refs'] == [
        dict(path='ut_project/'+TEST, name='helper', start=7, end=8),
        dict(path='ut_project/tests/api.py', name='issue', start=2, end=3),
        dict(path='ut_project/tests/monitor.py', name='sample', start=1, end=1)]


def test_wildcard_and_recursive_helpers_have_bounded_scope(tmp_path):
    text = '''from api import *
from unrelated import other
def local():
    local()
    drive()
def test_case():
    local()
    local()
    def not_called():
        other()
'''
    signed = {TEST: write(tmp_path, TEST, text),
              'tests/api.py': write(tmp_path, 'tests/api.py', 'def drive(): pass\ndef unused(): pass\n'),
              'tests/unrelated.py': write(tmp_path, 'tests/unrelated.py', 'bad source @')}
    result = source_context(tmp_path, 'ut_project', TEST+'::test_case', signed)
    assert not result['diagnostics']
    assert [r['name'] for r in result['helper_refs']] == ['local', 'drive']


def test_imported_helper_locates_nested_timeout_without_crossing_modules(tmp_path):
    source = 'from .api import execute as issue\ndef test_case(): issue()\n'
    api = '''from unrelated import drive
def execute():
    _wait()
    _wait()
def _wait():
    execute()
    drive()
    _sample()
    raise TimeoutError("request not observed")
def _sample():
    _too_deep()
def _too_deep(): pass
'''
    signed = {TEST: write(tmp_path, TEST, source),
              'tests/api.py': write(tmp_path, 'tests/api.py', api),
              'tests/unrelated.py': write(tmp_path, 'tests/unrelated.py', 'def drive(): pass\n')}
    context = source_context(tmp_path, 'ut_project', TEST+'::test_case', signed)
    assert not context['diagnostics']
    assert context['helper_refs'] == [
        dict(path='ut_project/tests/api.py', name='issue', start=2, end=4),
        dict(path='ut_project/tests/api.py', name='_wait', start=5, end=9),
        dict(path='ut_project/tests/api.py', name='_sample', start=10, end=11)]


def test_local_wrapper_does_not_reset_imported_call_depth(tmp_path):
    source = 'from api import *\ndef start(): execute()\ndef test_case(): start()\n'
    api = 'def execute(): wait()\ndef wait(): sample()\ndef sample(): pass\n'
    signed = {TEST: write(tmp_path, TEST, source),
              'tests/api.py': write(tmp_path, 'tests/api.py', api)}
    context = source_context(tmp_path, 'ut_project', TEST+'::test_case', signed)
    assert [r['name'] for r in context['helper_refs']] == ['start', 'execute', 'wait']


@pytest.mark.parametrize('defect', ['missing', 'tampered', 'unsigned', 'bad_syntax', 'wrong_method', 'ambiguous'])
def test_unavailable_test_is_a_diagnostic(tmp_path, defect):
    source = 'def test_case(): pass\n'
    if defect == 'bad_syntax':
        source = 'def test_case(:\n'
    if defect == 'ambiguous':
        source *= 2
    signed = {TEST: write(tmp_path, TEST, source)}
    node = TEST+'::test_case'
    if defect == 'missing':
        (tmp_path/'ut_project'/TEST).unlink()
    if defect == 'tampered':
        write(tmp_path, TEST, 'def test_case(): return 7\n')
    if defect == 'unsigned':
        signed.clear()
    if defect == 'wrong_method':
        node = TEST+'::Other::test_case'
    result = source_context(tmp_path, 'ut_project', node, signed)
    assert result['definition'] is None and not result['helper_refs']
    assert result['diagnostics']


@pytest.mark.parametrize('defect', ['symlink', 'hardlink', 'unsigned', 'tampered', 'parent'])
def test_invalid_helper_does_not_expose_source(tmp_path, monkeypatch, defect):
    source = 'from .api import drive\ndef test_case(): drive()\n'
    if defect == 'parent':
        source = source.replace('.api', '...api')
    signed = {TEST: write(tmp_path, TEST, source)}
    private = tmp_path/'private.py'
    private.write_text('def drive(): return "sensitive"')
    path = tmp_path/'ut_project/tests/api.py'
    if defect == 'symlink':
        path.symlink_to(private)
    elif defect == 'hardlink':
        path.hardlink_to(private)
    else:
        path.write_bytes(private.read_bytes())
    if defect != 'unsigned':
        signed['tests/api.py'] = hashlib.sha256(private.read_bytes()).hexdigest()
    if defect == 'tampered':
        path.write_text('def drive(): return "changed"')
    old = Path.read_bytes
    def checked(p):
        if defect != 'tampered':
            assert p.name == 'test_demo.py'
        return old(p)
    monkeypatch.setattr(Path, 'read_bytes', checked)
    result = source_context(tmp_path, 'ut_project', TEST+'::test_case', signed)
    assert result['definition'] and not result['helper_refs']
    assert result['diagnostics'] and 'sensitive' not in str(result)


def test_reject_escape_and_limit_navigation(tmp_path):
    relative = '../outside.py'
    outside = tmp_path/'outside.py'
    outside.write_text('def test_case(): pass')
    signed = {relative: hashlib.sha256(outside.read_bytes()).hexdigest()}
    result = source_context(tmp_path, 'ut_project', relative+'::test_case', signed)
    assert result['definition'] is None and result['diagnostics']
    text = ''.join(f'def f{i}(): pass\n' for i in range(38))
    text += 'def test_case():\n'+''.join(f'    f{i}()\n' for i in range(38))
    signed = {TEST: write(tmp_path, TEST, text)}
    result = source_context(tmp_path, 'ut_project', TEST+'::test_case', signed)
    assert len(result['helper_refs']) == 32 and result['diagnostics']
