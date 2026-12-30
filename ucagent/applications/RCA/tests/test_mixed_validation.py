"""Pin a companion by signed source. Preserve all cases and original trigger semantics."""
from copy import deepcopy
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from rca.validation import compare_runs, fingerprint, trusted_helper
from rca.validation import attempts
from rca.validation.exchange import export_record, validate_entry
from rca.validation.native import NativeValidation, outcomes
from rca.case_review import _companion_registration

SHA = 'b00beefbd739e71c786b1c92516b9a6c5ceac1103ac1c6a091532479392aed98'
HELPER = {'source': 'tests/helpers.py', 'class': 'MockDUT', 'sha256': SHA}
TRIGGER, CONTROL, MIXED = 'test_bug', 'test_control', 'test_helper'
REQUIRED = [TRIGGER, CONTROL]
SUITE = [*REQUIRED, MIXED]


def summary():
    statuses = {TRIGGER: 'FAIL', CONTROL: 'PASS', MIXED: 'PASS'}
    return dict(native_bound={TRIGGER: True, CONTROL: True, MIXED: False},
                native_helpers={MIXED: HELPER.copy()}, statuses=statuses,
                failures={TRIGGER: 'E    assert 1 == 0\ntest_dut.py:7: AssertionError', CONTROL: '', MIXED: ''},
                phases={k: dict(setup='passed', call='failed' if v == 'FAIL' else 'passed', teardown='passed')
                        for k, v in statuses.items()}, seed=37, native_seeds=dict.fromkeys(statuses, 37))


def classify(data, selected=REQUIRED):
    return outcomes(data, {k: {'selftest': False} for k in data['statuses']}, selected)


def test_role_map_uses_attested_bytes(tmp_path):
    # Historical Apache-2.0 UnitTest helper. Treat it as bytes, never as executable code.
    src = Path(__file__).parent / 'fixtures/unit_test_helper.py.txt'
    assert hashlib.sha256(src.read_bytes()).hexdigest() == SHA
    target = tmp_path / HELPER['source']
    target.parent.mkdir()
    target.write_bytes(src.read_bytes())
    signed = {HELPER['source']: SHA}
    dut = {'class': 'DUTDemo', 'source': str(tmp_path / 'dut/Demo/__init__.py')}
    helper = {'class': 'MockDUT', 'source': str(target)}
    pair = {'native_duts': [helper, dut]}
    assert _companion_registration(pair, dut, True, tmp_path, signed) == HELPER
    for rows in [[helper], [dut, helper, helper], [dut, dut], [{'class': 'Other'}, helper]]:
        with pytest.raises(ValueError):
            _companion_registration({'native_duts': rows}, dut, True, tmp_path, signed)
    with pytest.raises(ValueError):
        _companion_registration(pair, dut, False, tmp_path, signed)
    with pytest.raises(ValueError):
        _companion_registration(pair, dut, True, tmp_path, {})
    target.write_text('class MockDUT: pass\n')
    with pytest.raises(ValueError):
        _companion_registration(pair, dut, True, tmp_path, signed)
    spoof = _companion_registration(pair, dut, True, tmp_path, {HELPER['source']: hashlib.sha256(target.read_bytes()).hexdigest()})
    assert not trusted_helper(spoof)


@pytest.mark.parametrize('change', ['helper_class', 'source_hash', 'seed', 'missing', 'escape', 'double_role'])
def test_helper_cannot_bypass_binding(change):
    data = summary()
    helper = data['native_helpers'][MIXED]
    if change == 'helper_class':
        helper['class'] = 'Unknown'
    elif change == 'source_hash':
        helper['sha256'] = 'a' * 64
    elif change == 'seed':
        data['native_seeds'][MIXED] = 1
    elif change == 'escape':
        helper['source'] = '../outside.py'
    elif change == 'double_role':
        data['native_bound'][MIXED] = True
    else:
        data['native_helpers'].clear()
    with pytest.raises(ValueError):
        classify(data)


@pytest.mark.parametrize('selection', [[TRIGGER, MIXED], [MIXED, CONTROL]])
def test_mixed_forbidden_in_target_and_controls(selection):
    with pytest.raises(ValueError, match='Mixed helper'):
        classify(summary(), selection)


def test_regression_and_scope_are_checked_for_helpers():
    clean = classify(summary())
    assert clean[MIXED] == dict(role='mixed_helper', helper=HELPER, status='passed', detail='')
    assert clean[TRIGGER]['role'] == clean[CONTROL]['role'] == 'native'
    patched = deepcopy(clean)
    patched[TRIGGER] = dict(role='native', status='passed', detail='')
    def compare():
        return compare_runs(clean, patched, [TRIGGER], [CONTROL], SUITE)
    assert compare()['confirmation_eligible']
    patched[MIXED].update(status='failure', detail='new')
    assert compare()['new_failures'] == [MIXED]
    assert not compare()['confirmation_eligible']
    patched[MIXED] = dict(role='native', status='passed', detail='')
    assert compare()['status'] == 'inconclusive_environment'
    patched[MIXED] = deepcopy(clean[MIXED])
    patched[MIXED]['helper']['source'] = 'tests/another.py'
    assert not compare()['confirmation_eligible']
    patched.pop(MIXED)
    assert compare()['missing_cases'] == [MIXED]


def test_probe_intent_is_not_chosen_after_the_patch():
    native = SimpleNamespace(scope={'probe_only': True}, plan={'validation_contract': {}})
    attempts.require_intent(native, 5)
    for contract in [{}, {'probe_only': False}, {'probe_only': 'true'}]:
        native.plan['validation_contract'] = contract
        with pytest.raises(ValueError, match='pre-edit'):
            attempts.require_intent(native, 6)
    native.plan['validation_contract'] = {'probe_only': True}
    attempts.require_intent(native, 6)
    native.scope.clear()
    with pytest.raises(ValueError, match='pre-edit'):
        attempts.require_intent(native, 6)


@pytest.mark.parametrize('phase', ['full_clean', 'full_patched'])
def test_phase_cannot_change_original_role(tmp_path, monkeypatch, phase):
    from rca.validation import native as native_module
    data = summary()
    original = classify(data)
    test = SimpleNamespace(phase_plan=lambda _: {}, original=original, sources={'clean': {}, 'patched': {}},
                           nodes={n: {'selftest': False} for n in SUITE}, required=REQUIRED)
    monkeypatch.setattr(native_module, '_inspect', lambda *a, **kw: (data, {}))
    data['native_helpers'].clear()
    data['native_bound'][MIXED] = True
    with pytest.raises(ValueError, match='role'):
        NativeValidation.inspect(test, tmp_path, phase, 'example-run')


def test_missing_mixed_seed_or_mock_only_blocked():
    for seed in (None, True, 37.0):
        data = summary()
        data['native_seeds'][MIXED] = seed
        with pytest.raises(ValueError, match='seed'):
            classify(data)


def test_mock_only_explicit_selftest_keeps_own_role():
    data = summary()
    data['selftest_helpers'] = data['native_helpers'].copy()
    data['native_helpers'].clear()
    data['native_seeds'][MIXED] = None
    nodes = {k: {'selftest': k == MIXED} for k in data['statuses']}
    rows = outcomes(data, nodes, REQUIRED)
    assert rows[MIXED] == dict(role='selftest', status='passed', detail='', helper=HELPER)
    for invalid in ([TRIGGER, MIXED], [MIXED, CONTROL]):
        with pytest.raises(ValueError, match='Self-test'):
            outcomes(data, nodes, invalid)
    with pytest.raises(ValueError, match='Invalid self-test'):
        classify(data)
    patched = deepcopy(rows)
    patched[TRIGGER] = dict(role='native', status='passed', detail='')
    assert compare_runs(rows, patched, [TRIGGER], [CONTROL], SUITE)['confirmation_eligible']
    patched[MIXED].pop('helper')
    assert not compare_runs(rows, patched, [TRIGGER], [CONTROL], SUITE)['confirmation_eligible']
    data['selftest_helpers'][MIXED]['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='Invalid self-test'):
        outcomes(data, nodes, REQUIRED)


@pytest.mark.parametrize('version', [4, 5, 6])
def test_reconstruct_and_exchange(tmp_path, monkeypatch, version):
    original = classify(summary())
    mixed = version >= 6
    if not mixed:
        original.pop(MIXED)
    scope = dict(triggers=[TRIGGER], controls=[CONTROL], suite=list(original), dut='Demo', task_id='task',
                 cases={'case': dict(nodeid=TRIGGER, first_failure=original[TRIGGER]['detail'])},
                 identity_kind='review_root', repair_subject_id='R1', source_scope_id='src', original='base', seed=37)
    if mixed:
        scope['mixed_helpers'] = {MIXED: HELPER.copy()}
        original['fixture_check'] = dict(role='selftest', helper=HELPER.copy(), status='passed', detail='')
        scope['suite'].append('fixture_check')
        scope['selftest_helpers'] = {'fixture_check': HELPER.copy()}
    binding = dict(scope=scope, patch_sha256='p', candidate_signature='candidate', build={'sha256': 'b'})
    start = dict(schema=version, binding=fingerprint(binding), attempt='000001')
    def inspect(folder, phase, run):
        rows = deepcopy(original)
        if phase.startswith('targeted'):
            rows.pop(MIXED, None)
            rows.pop('fixture_check', None)
        if phase.endswith('patched'):
            rows[TRIGGER] = dict(role='native', status='passed', detail='')
        return dict(path='run', signature='sig', rows=rows)
    native = SimpleNamespace(workspace=tmp_path, binding=binding, scope=scope,
                             inspect=inspect, required=REQUIRED, original=original,
                             request=SimpleNamespace(controls=[CONTROL]))
    native.compare = lambda runs, stage: NativeValidation.compare(native, runs, stage)
    monkeypatch.setattr(attempts, 'read', lambda w, p: dict(attempt=fingerprint(start), phase=p.stem,
                        folder=p.stem + '-1', run='run', run_signature='sig'))
    record = attempts.reconstruct(native, tmp_path, start)
    assert record['confirmation_eligible']
    item, = export_record(record)['entries']
    real = item['runs']['full_clean']['rows'][TRIGGER]
    assert ('role' in real) == mixed
    assert ('first_failure' in real) == (version >= 5)
    assert ('mixed_helpers' in item) == mixed
    if mixed:
        altered = deepcopy(item)
        altered['runs']['full_patched']['rows']['fixture_check'].pop('helper')
        with pytest.raises(ValueError, match='Portable self-test'):
            validate_entry(altered)
        item['runs']['full_patched']['rows'][MIXED] = dict(role='native', status='passed', detail='')
        with pytest.raises(ValueError, match='Portable helper'):
            validate_entry(item)
