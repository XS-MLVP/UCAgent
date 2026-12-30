"""Independent trials retain historical verdicts and require matching native observations."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from rca import candidate, claim_review
from rca.validation import native


def selection(**change):
    fields = dict(admission='independent', task_id='trial-02', root_id='ingress',
                  triggers=['one', 'two'], candidate_case='two', controls=['sanity'], allowed_rtl=['DUT.sv'])
    return native.CandidatePlan(**(fields | change))


@pytest.fixture
def history(tmp_path, monkeypatch):
    diagnostic = 'E   assert 15 == 42\ntests/test_it.py:19: AssertionError'
    phases = dict(setup='passed', call='failed', teardown='passed')
    records, rows, replays = {}, {}, {}
    for case, tag in [('one', 'verification'), ('two', 'inconclusive')]:
        node = 'tests/test_it.py::' + case
        records[case] = dict(signature='orig', run='results/1', seed=37, source_after={'DUT.sv': 'original'})
        rows[node] = dict(status='FAIL', selftest=False, native_duts=[{'class': 'DUTDemo'}],
                          declared_native_seed=37, waveforms=[],
                          phases={k: dict(outcome=v, failure=diagnostic if k == 'call' else '') for k, v in phases.items()})
        execution = dict(seed=37, run_signature='replay-' + case, native_seeds={node: 37}, native_bound={node: True},
                         statuses={node: 'FAIL'}, failures={node: diagnostic}, phases={node: phases.copy()})
        replays[node] = dict(signature='publication-' + case, execution=execution,
                             decision={'verdict': tag, 'same_failure': True})

    def select(w, proj, dut, cases):
        return {'tests/test_it.py::' + k: (records[k], {'path': k + '/report.md', 'report_sha256': k})
                for k in cases}

    for module in (claim_review, native):
        monkeypatch.setattr(module, 'select_history', select)
        monkeypatch.setattr(module, 'verified_publications', lambda *args: (replays[args[-1]], None))
    monkeypatch.setattr(claim_review, 'archived_run', lambda *a, **kw: {'cases': {'cases': rows}})
    return SimpleNamespace(args=(tmp_path, 'ut', 'Demo'), replays=replays, rows=rows, records=records)


def test_same_failure_is_computed_without_relabeling(history):
    before = deepcopy(history.replays)
    facts, triggers, *_, root = native.trial_inputs(*history.args, selection())
    assert [v['verdict']['verdict'] for v in facts.values()] == ['verification', 'inconclusive']
    assert all(v['reproduced_failure'] and not v['same_native_failure'] for v in facts.values())
    assert root.name == 'rca-trial-02' and len(triggers) == 2
    with pytest.raises(ValueError, match='accepted original native replay'):
        native.trial_inputs(*history.args, selection(admission='case'))
    assert history.replays == before


@pytest.mark.parametrize('field,value', [
    ('failures', 'E   assert 1 == 42\ntests/test_it.py:19: AssertionError'),
    ('failures', 'E   assert 15 == 42\ntests/test_it.py:20: AssertionError'),
    ('native_seeds', 38), ('native_bound', False), ('statuses', 'PASS'),
    ('phases', dict(setup='failed', call='passed', teardown='passed')),
])
def test_one_unqualified_trigger_blocks_the_batch(history, field, value):
    # Deliberately modify the other trigger, not just the candidate CASE.
    node = 'tests/test_it.py::one'
    history.replays[node]['execution'][field][node] = value
    with pytest.raises(ValueError, match='accepted original native replay'):
        native.trial_inputs(*history.args, selection())


def test_missing_publication_and_mismatched_baseline(history):
    history.records['one']['signature'] = 'different'
    with pytest.raises(ValueError, match='same signed run'):
        native.trial_inputs(*history.args, selection())
    history.records['one']['signature'] = 'orig'
    history.replays['tests/test_it.py::two'] = None
    with pytest.raises(ValueError, match='accepted original native replay'):
        native.trial_inputs(*history.args, selection())


def test_binding_pins_intent_task_scope_and_replay_but_not_build_outputs(history):
    req = selection()
    facts, triggers, *_ = native.trial_inputs(*history.args, req)
    def digest(p):
        return native.trial_contract(p, facts, triggers)['replay_binding']
    before = digest(req)
    validation = native.ValidationPlan(**req.model_dump(), patch_sha256='a' * 64, candidate_run_signature='b' * 64)
    assert digest(validation) == before
    for field, value in [('probe_only', True), ('candidate_case', 'one'), ('controls', ['other']),
                         ('task_id', 'different'), ('root_id', 'changed'), ('allowed_rtl', ['another.sv'])]:
        assert digest(selection(**{field: value})) != before
    facts['one']['replay_signature'] = 'changed'
    assert digest(req) != before


@pytest.mark.parametrize('action', ['prepare', 'build', 'validate'])
def test_private_trial_actions_require_explicit_authorization(tmp_path, action):
    with pytest.raises(ValueError, match='authorize-fix'):
        candidate.candidate(tmp_path, 'ut', 'Demo', 'plan.json', action)
    assert not list(tmp_path.iterdir())


def test_no_case_route_or_implicit_admission(tmp_path):
    (tmp_path / 'p.json').write_text(selection().model_dump_json(exclude={'admission'}))
    with pytest.raises(ValueError, match='admission=independent'):
        candidate.candidate(tmp_path, 'ut', 'Demo', 'p.json', 'check')


def test_immutable_validation_destination(tmp_path):
    target = tmp_path / 'plans/validation.json'
    candidate._pin(target, {'original': 'first'})
    candidate._pin(target, {'original': 'first'})
    with pytest.raises(ValueError, match='another task_id'):
        candidate._pin(target, {'original': 'modified'})
    assert target.read_text().count('first') == 1


def test_interrupted_build_can_resume_but_pinned_or_invalid_receipts_cannot(tmp_path, monkeypatch):
    starts = tmp_path / 'starts'
    starts.mkdir()
    (starts / 'first.json').write_text('{}')
    monkeypatch.setattr(candidate, '_control', lambda *args: starts)
    calls = []

    def retry(*args, **kwargs):
        calls.append(args)
        return {'ok': True}

    def incomplete(*args, **kwargs):
        raise candidate.UnfinishedExecution('incomplete')

    def invalid(*args, **kwargs):
        raise ValueError('signature mismatch')

    monkeypatch.setattr(candidate, 'execute_review', retry)
    monkeypatch.setattr(candidate, 'verify_execution', incomplete)
    assert candidate._build(tmp_path, {}, False, 30)['ok']
    with pytest.raises(candidate.UnfinishedExecution):
        candidate._build(tmp_path, {}, True, 30)
    monkeypatch.setattr(candidate, 'verify_execution', invalid)
    with pytest.raises(ValueError, match='signature mismatch'):
        candidate._build(tmp_path, {}, False, 30)
    monkeypatch.setattr(candidate, 'verify_execution', lambda *a, **kw: {'reused': True})
    assert candidate._build(tmp_path, {}, True, 30) == {'reused': True}
    assert len(calls) == 1


def test_replay_binding_is_required_on_both_sides():
    from rca.validation.attempts import require_intent

    trial = SimpleNamespace(plan={'validation_contract': {'replay_binding': 'frozen'}}, scope={})
    with pytest.raises(ValueError, match='Independent replay'):
        require_intent(trial, 6)
    trial.scope['replay_binding'] = 'frozen'
    require_intent(trial, 6)
    trial.plan['validation_contract'].clear()
    with pytest.raises(ValueError, match='Independent replay'):
        require_intent(trial, 6)
