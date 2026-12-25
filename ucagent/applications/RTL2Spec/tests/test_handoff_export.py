"""Exercise analysis document and expert bundle publication."""

import json
from zipfile import ZipFile

from conftest import complete_review, draft
from rtl2spec.checkers import RTL2SpecArtifactsChecker
from rtl2spec.documents import artifact_paths, scaffold_documents, update_metadata
from rtl2spec.fmagent_workflow import FMAgentAnalysisSettings
from rtl2spec.tools import RTL2SpecCommand
from test_expert_review import check_offline_bundle


def test_analysis_bundle_and_final_checker(hierarchy_workspace, capture_evidence):
    """Publish exact analysis members and keep Scala referenced only by the handoff external."""
    root = hierarchy_workspace
    analysis = FMAgentAnalysisSettings()
    manifest = capture_evidence(settings=analysis)
    command = RTL2SpecCommand(workspace=str(root), write_dirs=['outputs'], analysis=analysis)
    assert command._run('scaffold', 'Sbuffer')['ok']
    design, plan, report = artifact_paths(root, 'Sbuffer')
    assert plan.name in design.read_text() and not plan.exists()
    draft(root)
    assert design.name in plan.read_text()
    before = [path.read_bytes() for path in (design, plan, report)]
    assert scaffold_documents(root, 'Sbuffer', 'DefaultConfig')['ok']
    assert before == [path.read_bytes() for path in (design, plan, report)]
    update_metadata(root, 'Sbuffer', 'DefaultConfig')
    complete_review(root, analysis=analysis)
    response = command._run('review', 'Sbuffer')
    assert response['ok'] and 'reset_observation' in response and 'public states' in response['next_action']
    result = command._run('finalize', 'Sbuffer')
    assert result['ok'], result
    members = check_offline_bundle(root, 'outputs', root / 'unpacked')
    expected = {'fmagent_handoff.json', 'fmagent_ports_summary.md', 'manifest.json', 'ports.md'}
    for item in manifest['modules']:
        expected.update({item['rtl_source'], item['ports_file'], f'{item["rtl_name"]}.preprocessed.sv'})
    assert {path.removeprefix('outputs/evidence/') for path in members if path.startswith('outputs/evidence/')} == expected
    scala = manifest['modules'][0]['scala']['path']
    assert scala not in members
    archive = root / 'outputs/Sbuffer_ExpertReview.zip'
    with ZipFile(archive) as bundle:
        guide = bundle.read('README.md').decode()
        assert scala in guide and manifest['xiangshan_commit'] in guide
        assert json.loads(bundle.read('outputs/validation.json'))['workflow'] == 'xiangshan-fmagent-analysis'
    checker = RTL2SpecArtifactsChecker('Sbuffer', phase='final', evidence_schema=4).set_workspace(str(root))
    assert checker.do_check(is_complete=True)[0]
    assert not (root / 'Sbuffer_Doc').exists() and not (root / 'outputs/specs').exists()
    (root / 'outputs/evidence/unknown.sv').write_text('module Unknown; endmodule')
    rejected = command._run('finalize', 'Sbuffer')
    assert not rejected['ok'] and 'Unexpected expert review evidence' in rejected['stdout']
    (root / 'outputs/evidence/unknown.sv').unlink()
    archive.write_bytes(b'changed')
    assert not checker.do_check(is_complete=True)[0]
