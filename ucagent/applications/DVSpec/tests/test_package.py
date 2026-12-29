"""Check portable handoffs, stage adapters and evidence-backed batch edits."""

import shutil

import pytest

from dvspec import SPEC
from dvspec.model_views import model_files, render_views
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.package import load_package, validate_package
from dvspec.revision import Revision, apply_revision, impact, query, revision_impact
from dvspec.verification_model import parse_model
from ucagent.core.plugins import create_plugin_checker_registry, load_plugin


@pytest.fixture
def folder(tmp_path):
    """Supply only the portable documents, without a source tree or producer receipt."""
    destination = tmp_path / 'inputs'
    destination.mkdir()
    for name in model_files('GenericBlock'):
        shutil.copyfile(SPEC / 'Model/example' / name, destination / name)
    return destination


def request_for(package, *changes):
    """Construct a proposal; the document producer, not DVSpec, checks the actual feedback file."""
    return Revision(base_sha256=package.sha256, producer='verification', observation='Check the reset edge',
                    reason='Make reset priority explicit', evidence=[dict(path='results/trace.txt', sha256='a' * 64)],
                    changes=list(changes))


def revised_package(base, *changes):
    """Create a second validated snapshot from the actual model and its generated projections."""
    raw = apply_revision(base, request_for(base, *changes))
    model = parse_model(raw)
    files = {model_files(model.module)[0]: raw, **render_views(model, raw)}
    return validate_package({name: text.encode() for name, text in files.items()}, model.module)


@pytest.mark.parametrize('member', model_files('GenericBlock'))
def test_checker_reloads_actual_documents_and_detects_drift(folder, member):
    """Changing even one byte without renaming a label invalidates the handoff."""
    registry = create_plugin_checker_registry([load_plugin('dvspec')])
    settings = dict(module='GenericBlock', config='Generic', directory='inputs')
    model = registry['DVSpecModelChecker'](**settings).set_workspace(folder.parent)
    snapshot = load_package(folder, 'GenericBlock', 'Generic')
    check = registry['DVSpecPackageChecker'](**settings, expected_sha256=snapshot.sha256).set_workspace(folder.parent)
    assert check.do_check()[1]['sha256'] == snapshot.sha256
    with pytest.raises(ValueError, match='stale package'):
        load_package(folder, 'GenericBlock', expected_sha256='0' * 64)
    with pytest.raises(ValueError, match='config'):
        load_package(folder, 'GenericBlock', 'Other')
    path = folder / member
    data = path.read_bytes()
    path.write_bytes(data + b'\n')
    assert model.do_check()[0]
    passed, result = check.do_check(is_complete=True)
    assert not passed and result['error_code'] == 'DVSPEC_PACKAGE_INVALID' and result['next_action']
    assert path.read_bytes() == data + b'\n'
    path.write_bytes(data)
    assert check.do_check()[0]


def test_package_rejects_replacement_characters(folder):
    design = folder / 'GenericBlock_design_document_zh.md'
    design.write_text(design.read_text() + '\ufffd')
    with pytest.raises(ValueError, match='U[+]FFFD'):
        load_package(folder, 'GenericBlock')


def test_checker_rejects_links_and_invalid_model(folder):
    """Reject directory escapes and linked YAML, including after successful initialization."""
    checker = create_plugin_checker_registry([load_plugin('dvspec')])['DVSpecModelChecker']
    with pytest.raises(ValueError):
        checker('GenericBlock', '../outside')
    gate = checker('GenericBlock', 'inputs').set_workspace(folder.parent)
    path = folder / 'GenericBlock_model.yaml'
    path.write_text('invalid: model\n')
    assert gate.do_check()[1]['error_code'] == 'DVSPEC_MODEL_INVALID'
    path.unlink()
    path.symlink_to(SPEC / 'Model/example' / path.name)
    assert not gate.do_check()[0]
    (folder.parent / 'redirect').symlink_to(SPEC)
    assert not checker('GenericBlock', 'redirect/Model/example').set_workspace(folder.parent).do_check()[0]


def test_query_and_batched_revision_use_object_keys_and_both_graphs(folder):
    """Round-trip the request and revalidate the full model without changing the input."""
    base = load_package(folder, 'GenericBlock')
    path = ['testpoints', 'TP-RESET', 'goal']
    goal = query(base, path)
    request = request_for(base, dict(op='replace', path=path, value=goal + '；检查复位沿'))
    encoded = dump_model(request.model_dump(exclude_unset=True))
    revised = parse_model(apply_revision(base, Revision.model_validate(load_yaml_record(encoded))))
    assert impact(base.model, revised) == ['TP-RESET']
    assert query(base, path) == goal
    check = ['behaviors', 'BEH-CLEAR', 'checks', 'zero', 'implementation_hint']
    batch = request_for(base, dict(op='add', path=check, value='比较全部 32 位'),
                        dict(op='remove', path=['behaviors', 'BEH-LOAD', 'checks', 'input', 'implementation_hint']))
    changed = parse_model(apply_revision(base, batch))
    assert changed.behaviors['BEH-CLEAR'].checks['zero'].implementation_hint == '比较全部 32 位'
    assert changed.behaviors['BEH-LOAD'].checks['input'].implementation_hint is None
    assert impact(base.model, changed) == ['TP-RESET', 'TP-UPDATE']
    assert load_package(folder, 'GenericBlock').sha256 == base.sha256


@pytest.mark.parametrize('change', [
    dict(op='remove', path=['behaviors', 'BEH-CLEAR']),
    dict(op='remove', path=['testpoints', 'TP-RESET', 'bindings', '0']),
    dict(op='replace', path=['config'], value='Other'),
    dict(op='add', path=['features', 'FEAT-RESET'], value={}),
    dict(op='replace', path=['overview']),
    dict(op='remove', path=['terms'], value=None),
])
def test_invalid_edit_never_publishes_a_partial_model(folder, change):
    """Protect identity, key existence, list stability and downstream references."""
    base = load_package(folder, 'GenericBlock')
    with pytest.raises(ValueError):
        apply_revision(base, request_for(base, change))
    assert load_package(folder, 'GenericBlock').sha256 == base.sha256


def test_stale_or_ambiguous_feedback_fails_before_application(folder):
    """Reject conflicting edits and even well-formed requests for a different version."""
    base = load_package(folder, 'GenericBlock')
    edit = dict(op='replace', path=['overview'], value='New overview')
    with pytest.raises(ValueError, match='overlapping'):
        request_for(base, edit, edit)
    with pytest.raises(ValueError, match='stale package'):
        apply_revision(base, request_for(base, edit).model_copy(update={'base_sha256': 'a' * 64}))


def test_revision_impact_resolves_nested_objects_and_binding_changes(folder):
    """Distinguish changed definitions from their consumers even for whole-map replacement."""
    base = load_package(folder, 'GenericBlock')
    points = query(base, ['coverpoints'])
    points['CP-RESET']['bins']['asserted']['label'] = '复位有效'
    rows = query(base, ['testpoints', 'TP-UPDATE', 'bindings'])
    rows[0]['bins'].append('CP-SEQUENCE.first')
    current = revised_package(
        base, dict(op='replace', path=['coverpoints'], value=points),
        dict(op='replace', path=['crosses', 'CROSS-CMD', 'bins', 'both', 'label'], value='写与复位同拍'),
        dict(op='replace', path=['behaviors', 'BEH-LOAD', 'checks', 'input', 'sample'], value='上升沿后'),
        dict(op='replace', path=['testpoints', 'TP-UPDATE', 'bindings'], value=rows[::-1]),
    )
    report = revision_impact(base, current)
    assert report.scope == 'targeted' and not report.fallback_reasons
    assert report.targets(base.model, current.model) == ['TP-RESET', 'TP-UPDATE']
    changes = {(item.kind, item.id): item.testpoints for item in report.objects}
    assert changes['checks', 'BEH-LOAD.input'] == ['TP-RESET', 'TP-UPDATE']
    assert changes['bins', 'CP-RESET.asserted'] == changes['bins', 'CROSS-CMD.both'] == ['TP-RESET']
    assert changes['coverpoints', 'CP-RESET'] == ['TP-RESET', 'TP-UPDATE']
    assert ('coverpoints', 'CP-DATA') not in changes
    binding, = report.bindings
    assert binding.target == 'TP-UPDATE' and binding.before.scenario == 'SCN-PAIR'
    assert binding.after.bins == [*binding.before.bins, 'CP-SEQUENCE.first']


def test_retired_and_added_targets_and_conservative_scope(folder):
    """Preserve retired identities and explain expansion even when targeted changes coexist."""
    base = load_package(folder, 'GenericBlock')
    plans = query(base, ['testpoints'])
    plans['TP-INIT'] = plans.pop('TP-RESET')
    reviews = query(base, ['reviews'])
    for review in reviews:
        if review['plans'][0]['target'] == 'TP-RESET':
            review['plans'][0]['target'] = 'TP-INIT'
    current = revised_package(base, dict(op='replace', path=['testpoints'], value=plans),
                              dict(op='replace', path=['reviews'], value=reviews),
                              dict(op='add', path=['terms', 'DUT'], value='被测模块'))
    report = revision_impact(base, current)
    assert report.scope == 'all' and report.fallback_reasons == ['global_fields', 'unmapped_objects']
    assert report.global_fields == ['reviews']
    assert report.targets(base.model, current.model) == ['TP-INIT', 'TP-RESET', 'TP-UPDATE']
    assert [(item.id, item.change) for item in report.objects if item.kind == 'testpoints'] == [
        ('TP-INIT', 'added'), ('TP-RESET', 'removed')]
    assert len(report.bindings) == 6
    assert all(row.before is None and row.after for row in report.bindings[:3])
    assert all(row.after is None and row.before for row in report.bindings[3:])
