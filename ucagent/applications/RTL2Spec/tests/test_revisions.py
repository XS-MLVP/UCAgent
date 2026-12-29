"""Exercise the downstream correction API with actual capture, projection and acceptance gates."""

import shutil

import pytest
import yaml

from conftest import complete_review
from dvspec.checkers import DVSpecRevisionChecker
from dvspec.model_views import seal_document
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.package import authored_body, load_package
from dvspec.revision import Revision, RevisionReview, revision_impact
from rtl2spec import generate_documents, launch, revise_documents
from rtl2spec.delivery import delivery_files
from rtl2spec.evidence import digest
from rtl2spec.revisions import DocumentRevision
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.interfaces.cli.arguments import get_args


def proposal(folder, source, changes):
    """Use a local trace as feedback, distinct from design evidence and execution status."""
    feedback = folder / 'trace.txt'
    feedback.write_text('Synthetic observation: io_result follows io_data without a clock edge.\n')
    base = load_package(source, 'Sbuffer')
    request = Revision(base_sha256=base.sha256, producer='verification', observation='Combinational path',
                       reason='Clarify the sampling point', changes=changes,
                       evidence=[dict(path=feedback.name, sha256=digest(feedback))])
    return DocumentRevision(source, 'Sbuffer', request, folder)


def test_revision_rejects_invalid_handoffs_before_task_allocation(artifacts, monkeypatch):
    """Never start an agent for a stale parent, missing evidence or unsafe release path."""
    assert generate_documents is launch.generate_documents
    source = artifacts / 'outputs'
    request = proposal(artifacts, source, []).request
    options = dict(source=source, workspace=artifacts, request=request)
    monkeypatch.setattr(launch, '_prepare_task', lambda *args: pytest.fail('unexpected task'))
    with pytest.raises(ValueError, match='stale package'):
        revise_documents(**dict(options, request=request.model_copy(update={'base_sha256': '0' * 64})))
    with pytest.raises(ValueError, match='new release'):
        revise_documents(**options, destination=source)
    with pytest.raises(ValueError, match='outside the base'):
        revise_documents(**options, destination=source / 'new')
    with pytest.raises(ValueError, match='destination'):
        revise_documents(**options, approve=lambda review: None)
    config = artifacts / 'launch.yaml'
    settings = {'workspace': '.', 'module': 'Sbuffer', 'workflow': 'xiangshan-design-document'}
    for overrides, message in [({'rtl2spec': dict(settings, module='OtherModule')}, 'original module'),
                               ({'runtime_options': None}, 'YAML mapping'),
                               ({'template_overwrite': {'XS_CONFIG': 'OtherConfig'}}, 'original configuration')]:
        config.write_text(yaml.safe_dump({'rtl2spec': settings, **overrides}))
        with pytest.raises(ValueError, match=message):
            revise_documents(**options, config_file=config)
    (artifacts / 'trace.txt').write_text('different observation')
    with pytest.raises(ValueError, match='feedback evidence'):
        revise_documents(**options)


@pytest.mark.parametrize('workflow,enabled', [('xiangshan-design-document', False),
                                               ('xiangshan-design-document', True),
                                               ('xiangshan-fmagent-analysis', True)])
def test_revision_routes_xiangshan_and_stops_after_worker_failure(artifacts, monkeypatch, workflow, enabled):
    """Compose the real task, including both FM-Agent stage orderings, without running a backend."""
    source = artifacts / 'outputs'
    request = proposal(artifacts, source, []).request
    config_file = artifacts / 'revision.yaml'
    config_file.write_text(yaml.safe_dump({'rtl2spec': {'mode': 'run', 'module': 'Sbuffer', 'workspace': '.',
                                                       'workflow': workflow}, 'fmagent': {'enabled': enabled}}))
    destination = artifacts / 'revised'
    monkeypatch.setenv('HOME', str(artifacts.parent / 'home'))

    def worker(task, module, command):
        args = get_args(command[4:])
        selector = workflow + ('-fmagent' if enabled and workflow.endswith('document') else '')
        assert args.applications == [f'rtl2spec:{selector}']
        cfg = resolve_task_configuration(args.workspace, args.dut, config_file=args.config,
                                         cfg_override=args.override, applications=args.applications).cfg
        stages = cfg.stage
        model = stages[-4]
        assert model.name == 'author_verification_model'
        assert model.checker[-1].args.revision_sha256 == digest(task / 'revision-input/Sbuffer_model.yaml')
        capture = next(stage for stage in stages if stage.name == 'inspect_and_generate_evidence')
        assert 'revision-input/request.yaml' in capture.reference_files
        assert 'revision-input/request.yaml' in stages[-2].reference_files
        assert '修订' in stages[-3].task[0]
        assert '修订正文' in (task / 'revision-input/Sbuffer_design_document_zh.md').read_text()
        raise RuntimeError('worker interrupted')

    monkeypatch.setattr(launch, '_run_task', worker)
    with pytest.raises(RuntimeError, match='worker interrupted'):
        revise_documents(source=source, workspace=artifacts, request=request, destination=destination,
                         design='修订正文', config_file=config_file, approve=lambda review: pytest.fail('not reviewed'))
    assert not destination.exists()
    assert load_package(source, 'Sbuffer').sha256 == request.base_sha256


def test_publish_only_a_rechecked_revision(artifacts, command):
    """Keep the original immutable, reject stale approvals and bind evidence to a fresh handoff."""
    source, work = artifacts / 'original', artifacts / 'outputs'
    work.rename(source)
    old = load_package(source, 'Sbuffer')
    change = dict(op='replace', path=['testpoints', 'TP-DATA', 'goal'], value='组合稳定后核对输出')
    revision = proposal(artifacts, source, [change])
    assert command._run('evidence', 'Sbuffer')['ok']
    draft = revision.prepare()
    assert draft.sha256 != old.sha256 and draft.model.testpoints['TP-DATA'].goal == change['value']
    assert authored_body(draft.design) == authored_body(old.design)
    assert load_package(work, 'Sbuffer').sha256 == draft.sha256
    with pytest.raises(ValueError, match='final acceptance'):
        revision.review()
    report = 'Sbuffer_document_quality_review.md'
    shutil.copyfile(source / report, work / report)
    assert command._run('metadata', 'Sbuffer')['ok']
    complete_review(artifacts)
    result = command._run('finalize', 'Sbuffer')
    assert result['ok'], result
    review = revision.review()
    assert review['affected_testpoints'] == ['TP-DATA']
    assert review['delivery']['status'] == 'ready_for_review'
    assert review['delivery']['directory'] == str(work)
    assert review['impact']['scope'] == 'targeted'
    assert review['impact']['objects'] == [dict(kind='testpoints', id='TP-DATA', change='modified',
                                             testpoints=['TP-DATA'])]
    assert review['impact']['bindings'] == []
    release = artifacts / 'release'
    decision = dict(reviewer='design-team', conclusion='Confirmed continuous assignment against RTL')
    with pytest.raises(ValueError, match='Stale review'):
        revision.publish(release, review_sha256='f' * 64, **decision)
    assert not release.exists()
    receipt = revision.publish(release, review_sha256=review['review_sha256'], **decision)
    path = release / 'revision.yaml'
    published = load_yaml_record(path.read_text())
    assert published == {key: value for key, value in receipt.items() if key != 'delivery'}
    assert receipt['delivery'] == dict(review['delivery'], status='published', directory=str(release))
    assert receipt['impact'] == review['impact']
    assert receipt['impact']['changed_files'] == sorted(old.file_sha256)
    assert receipt['delivery']['file_sha256'] == {name: digest(release / name) for name in old.file_sha256}
    assert load_package(release, 'Sbuffer').sha256 == review['package_sha256']
    assert (release / 'diagrams/01.svg').is_file() and not (release / 'validation.json').exists()
    checker = DVSpecRevisionChecker('Sbuffer', 'release', 'original').set_workspace(artifacts)
    passed, result = checker.do_check()
    assert passed and result['affected_testpoints'] == ['TP-DATA'] and result['scope'] == 'targeted'
    assert result['changed_objects'] == 1 and result['changed_bindings'] == 0
    assert result['base_sha256'] == old.sha256 and result['artifact'] == 'release/revision.yaml'
    delivery_files(release, 'Sbuffer').copy_to(artifacts / 'export')
    assert DVSpecRevisionChecker('Sbuffer', 'export', 'original').set_workspace(artifacts).do_check()[0]
    original = path.read_bytes()
    published['impact']['objects'] = []
    path.write_text(dump_model(published))
    assert 'stale review digest' in checker.do_check()[1]['error']
    fields = {key: published[key] for key in RevisionReview.model_fields}
    published['review_sha256'] = RevisionReview(**fields).checksum()
    path.write_text(dump_model(published))
    assert 'impact report' in checker.do_check()[1]['error']
    path.write_bytes(original)
    (release / 'diagrams/01.svg').write_text('changed')
    with pytest.raises(ValueError, match='linked assets'):
        delivery_files(release, 'Sbuffer')
    passed, diagnostic = checker.do_check()
    assert not passed and diagnostic['error_code'] == 'DVSPEC_REVISION_INVALID'
    assert load_package(source, 'Sbuffer').sha256 == old.sha256
    with pytest.raises(ValueError, match='new release'):
        revision.publish(release, review_sha256=review['review_sha256'], **decision)
    (artifacts / 'trace.txt').write_text('unrelated observation')
    with pytest.raises(ValueError, match='feedback evidence'):
        revision.publish(artifacts / 'other', review_sha256=review['review_sha256'], **decision)
    assert not (artifacts / 'other').exists()


def test_design_only_revision_reports_no_fictitious_model_edits(artifacts):
    """A prose correction has no YAML edits but cannot assume that prior obligations are unaffected."""
    source = artifacts / 'original'
    (artifacts / 'outputs').rename(source)
    old = load_package(source, 'Sbuffer')
    revision = proposal(artifacts, source, [])
    draft = revision.prepare(design=old.design.replace('上游提供数据', '上游改变输入数据'))
    report = revision_impact(old, draft)
    assert report.scope == 'all' and report.fallback_reasons == ['design_body']
    assert report.changed_files == ['Sbuffer_design_document_zh.md']
    assert not report.objects and not report.bindings and not report.global_fields
    assert report.targets(old.model, draft.model) == sorted(old.model.testpoints)


def test_design_edit_requires_prose_and_updated_navigation(artifacts):
    """Do not silently rebind old prose after editing design rules, or substitute a design preview."""
    source = artifacts / 'original'
    (artifacts / 'outputs').rename(source)
    change = dict(op='replace', path=['overview'], value='输入变化后，输出随组合路径更新。')
    revision = proposal(artifacts, source, [change])
    with pytest.raises(ValueError, match='design prose'):
        revision.prepare()
    old = load_package(source, 'Sbuffer')
    draft = revision.prepare(design=old.design.replace('上游提供数据', '上游改变输入数据'))
    path = artifacts / 'outputs/Sbuffer_design_document_zh.md'
    assert '上游改变输入数据' in draft.design
    path.write_text(draft.design.replace('上游改变输入数据', 'unreviewed'))
    with pytest.raises(ValueError, match='refresh'):
        load_package(path.parent, 'Sbuffer')
    with pytest.raises(ValueError, match='conflict'):
        revision.prepare(design=draft.design)
    broken = authored_body(draft.design).replace('<a id="BEH-FORWARD"></a>', '')
    path.write_text(seal_document(broken, 'Sbuffer', draft.raw))
    with pytest.raises(ValueError, match='BEH-FORWARD'):
        load_package(path.parent, 'Sbuffer')


def test_revision_preserves_overlap_and_evidence_boundaries(artifacts):
    """Reject in-place writes, linked evidence and no-op proposals before staging any file."""
    source = artifacts / 'outputs'
    with pytest.raises(ValueError, match='separate'):
        proposal(artifacts, source, []).prepare()
    source.rename(artifacts / 'original')
    revision = proposal(artifacts, artifacts / 'original', [])
    with pytest.raises(ValueError, match='No design'):
        revision.prepare()
    path = artifacts / 'trace.txt'
    path.rename(artifacts / 'real.txt')
    path.symlink_to(artifacts / 'real.txt')
    with pytest.raises(ValueError, match='symlinks'):
        revision.prepare()
    assert not source.exists()
