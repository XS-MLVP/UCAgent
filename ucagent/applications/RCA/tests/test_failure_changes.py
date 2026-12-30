"""First-failure accounting for native and historical counterfactual runs."""
from copy import deepcopy
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from rca.review_reporting import render
from rca.validation import compare_runs, fingerprint, junit_id
from rca.validation import attempts
from rca.validation.exchange import export_record
from rca.validation.junit import compare_junit
from rca.validation.native import NativeValidation, outcomes


TRIGGER = 'tests/test_dut.py::test_query[a::b]'
CONTROL = 'tests/test_dut.py::test_guard'
OLD = 'E   assert 1 == 0\nE    + where 1 = <bus.Signal at 0xa>.value\ntests/test_dut.py:7: AssertionError'
TIMEOUT = ('>   wait_for_response()\n/tmp/build/tests/test_dut.py:10: \n'
           'E   TimeoutError: no response\n/tmp/build/tests/api.py:40: TimeoutError')


def test_scope_probe_is_not_a_qualified_repair():
    from rca.validation import validation_status
    passed = dict(status='regression_confirmed', confirmation_eligible=True)
    failed = dict(status='repair_retry', confirmation_eligible=False)
    assert validation_status(passed, passed) == 'regression_confirmed'
    assert validation_status(passed, passed, probe_only=True) == 'regression_requires_adjudication'
    assert validation_status(failed, passed, probe_only=True) == 'repair_retry'
    assert validation_status(passed, failed, probe_only=True) == 'repair_retry'


def native_rows(failure):
    nodes = {node: {'selftest': False} for node in [TRIGGER, CONTROL]}
    summary = dict(seed=7, statuses={TRIGGER: 'FAIL', CONTROL: 'PASS'},
                   native_seeds=dict.fromkeys(nodes, 7), native_bound=dict.fromkeys(nodes, True),
                   failures={TRIGGER: failure, CONTROL: ''},
                   phases={node: dict(setup='passed', call='failed' if node == TRIGGER else 'passed',
                                      teardown='passed') for node in nodes})
    return outcomes(summary, nodes, nodes)


@pytest.mark.parametrize('after,kind', [
    (OLD.replace('0xa', '0xf'), 'unchanged'),
    (OLD.replace('1 == 0', '2 == 0'), 'changed'),
    (OLD.replace(':7:', ':8:'), 'moved'),
    (TIMEOUT, 'moved_to_timeout'),
    ('', 'insufficient'),
])
def test_native_and_junit_classify_same_failing_trigger(tmp_path, after, kind):
    for name, failure in [('clean', OLD), ('candidate', after)]:
        suite = ET.Element('testsuite')
        for node in [TRIGGER, CONTROL]:
            owner, case = junit_id(node).split('::', 1)
            item = ET.SubElement(suite, 'testcase', classname=owner, name=case)
            if node == TRIGGER:
                ET.SubElement(item, 'failure').text = failure
        ET.ElementTree(suite).write(tmp_path / name)
    historical = compare_junit(tmp_path/'clean', tmp_path/'candidate', triggers=[TRIGGER], controls=[CONTROL])
    native = compare_runs(native_rows(OLD), native_rows(after), [TRIGGER], [CONTROL], [TRIGGER, CONTROL])
    for delta, node in [(historical['comparison'], junit_id(TRIGGER)), (native, TRIGGER)]:
        assert delta['first_failure_changes'][node]['kind'] == kind
        assert delta['adjudication_required'] == [node]
        assert not delta['confirmation_eligible'] and not delta['fixed_failures']
        assert delta['status'] == 'regression_requires_adjudication'
    if after == TIMEOUT:
        info = native['first_failure_changes'][TRIGGER]['after']
        assert info['exception'] == 'TimeoutError' and info['message'] == 'TimeoutError: no response'
        assert info['location'] == 'tests/api.py:40' and info['caller'] == 'tests/test_dut.py:10'


def test_line_shift_alone_does_not_prove_a_new_diagnostic():
    message = '>   assert data == 0\n' + OLD
    delta = compare_runs(native_rows(message), native_rows(message.replace(':7:', ':8:')),
                         [TRIGGER], [CONTROL], [TRIGGER, CONTROL])
    change = delta['first_failure_changes'][TRIGGER]
    assert change['kind'] == 'moved'
    assert change['same_statement_excerpt'] and change['same_diagnostic']
    assert not delta['confirmation_eligible']


def test_different_caller_of_same_helper_is_not_a_retained_failure():
    original, candidate = native_rows(OLD), native_rows(OLD)
    candidate[TRIGGER] = dict(status='passed', detail='')
    original['other'] = native_rows(TIMEOUT)[TRIGGER]
    candidate['other'] = native_rows(TIMEOUT.replace(':10:', ':11:'))[TRIGGER]
    assert original['other']['detail'] == candidate['other']['detail']
    diff = compare_runs(original, candidate, [TRIGGER], [CONTROL], list(original))
    assert diff['first_failure_changes']['other']['kind'] == 'moved'
    assert diff['adjudication_required'] == ['other']
    assert not diff['confirmation_eligible']


@pytest.mark.parametrize('status', ['skipped', 'xfail', 'failure', 'error'])
def test_control_regression_blocks_confirmation(status):
    candidate = {TRIGGER: dict(status='passed', detail=''), CONTROL: dict(status=status)}
    delta = compare_runs(native_rows(OLD), candidate, [TRIGGER], [CONTROL], list(candidate))
    assert delta['control_regressions'] == [CONTROL]
    assert not delta['confirmation_eligible']


@pytest.mark.parametrize('version', [4, 5])
def test_rebuild_and_export_respect_publication_schema(tmp_path, monkeypatch, version):
    original = native_rows(OLD)
    scope = dict(triggers=[TRIGGER], controls=[CONTROL], suite=list(original),
                 cases={'case': dict(nodeid=TRIGGER, first_failure=original[TRIGGER]['detail'])},
                 dut='chip', task_id='task', identity_kind='review_root', repair_subject_id='R1',
                 source_scope_id='src', original='base', seed=7)
    binding = dict(scope=scope, patch_sha256='abc', candidate_signature='candidate', build={'sha256': 'build'})
    start = dict(schema=version, binding=fingerprint(binding), attempt='000001')

    def read_stage(workspace, path):
        return dict(attempt=fingerprint(start), phase=path.stem, folder=path.stem + '-1',
                    run='run', run_signature='sig')

    def inspect(folder, phase, run):
        failure = TIMEOUT.replace('no response', '/private/project/no response') if phase.endswith('patched') else OLD
        return dict(path='run', signature='sig', rows=native_rows(failure))

    native = SimpleNamespace(workspace=tmp_path, binding=binding, scope=scope, inspect=inspect,
                             request=SimpleNamespace(controls=[CONTROL]), required=list(original), original=original)
    native.compare = lambda runs, stage: NativeValidation.compare(native, runs, stage)
    monkeypatch.setattr(attempts, 'read', read_stage)
    record = attempts.reconstruct(native, tmp_path, start)
    record['lifecycle'] = record['status']
    assert not record['confirmation_eligible']
    page = render(record, tmp_path / 'report', tmp_path)
    saved = deepcopy(record)
    assert '/private/project' not in str(export_record(record))
    assert record == saved
    assert ('首错迁移至超时' in page) == (version == 5)
    for stage in ('targeted', 'full'):
        assert ('first_failure_changes' in record[stage]) == (version == 5)
        assert ('control_regressions' in record[stage]) == (version == 5)
        assert ('first_failure' in record['runs'][stage + '_patched']['rows'][TRIGGER]) == (version == 5)
