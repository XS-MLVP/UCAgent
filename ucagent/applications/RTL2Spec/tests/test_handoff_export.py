"""Exercise real launch selection, byte-preserving export and expert bundle publication."""

import json
import os
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from conftest import complete_review, draft
from rtl2spec import verification
from rtl2spec.checkers import RTL2SpecArtifactsChecker
from rtl2spec.documents import artifact_paths, scaffold_documents, update_metadata
from rtl2spec.fmagent_workflow import FMAgentAnalysisSettings
from rtl2spec.launch import main
from rtl2spec.tools import RTL2SpecCommand
from test_expert_review import check_offline_bundle
from test_verification import documents, fake_picker, launch_config


@pytest.mark.parametrize('mode,export,downstream', [('run', True, True), ('reuse', True, True),
                                                  ('reuse', True, False), ('reuse', False, True)])
def test_analysis_launch_hands_off_only_two_documents(tmp_path, monkeypatch, mode, export, downstream):
    """Use the actual launch entry while replacing the mission and external hardware processes."""
    root = tmp_path / 'workspace'
    source = root / 'outputs' if mode == 'run' else tmp_path / 'saved'
    documents(source, config="DefaultConfig", specs=mode == 'reuse')
    settings = launch_config(tmp_path, rtl2spec={'workspace': 'workspace', 'module': 'Block',
        'workflow': 'xiangshan-fmagent-analysis', 'mode': mode, 'source': 'saved', 'export_docs': export},
        toffee_ut={'enabled': downstream}, template_overwrite={'XS_CONFIG': 'DefaultConfig'},
        fmagent={'enabled': True, 'mode': 'reuse'})
    calls = []

    def completed(command, **kwargs):
        """Publish a fake current completion result without starting the upstream agent."""
        calls.append(command)
        state = root / '.ucagent/ucagent_info.json'
        state.parent.mkdir()
        state.write_text(json.dumps({'all_completed': True, 'dut_name': 'Block', 'stages_info': [True]}))
        return SimpleNamespace(returncode=0)

    execs = []
    built = []
    monkeypatch.setattr(verification.subprocess, 'run', completed)
    monkeypatch.setattr(verification, 'prepare_hardware', lambda *args, **kwargs: built.append(kwargs))
    monkeypatch.setattr(os, 'execv', lambda executable, command: execs.append(command))
    assert main(['--config', str(settings)]) == 0
    assert bool(calls) == (mode == 'run')
    assert bool(built) == bool(execs) == downstream
    if mode == 'run':
        assert calls[0][calls[0].index('--application') + 1] == 'rtl2spec:xiangshan-fmagent-analysis'
        assert not (source / 'specs').exists()
    if downstream:
        assert execs[0][execs[0].index('--application') + 1] == 'toffee-ut:ut'
    expected = {path.name: path.read_bytes() for path in source.glob('Block_*.*')}
    for parent, enabled in ((root, export), (root / 'verification', downstream)):
        output = parent / 'Block_Doc'
        assert output.exists() == enabled
        if enabled:
            assert {path.name: path.read_bytes() for path in output.iterdir()} == expected


@pytest.mark.parametrize('missing', ['design_document', 'verification_plan'])
def test_analysis_reuse_stops_before_hardware_for_missing_body(tmp_path, monkeypatch, missing):
    """Missing either authored body prevents downstream hardware work."""
    source = tmp_path / 'saved'
    documents(source, config="DefaultConfig")
    (source / f'Block_{missing}_zh.md').unlink()
    settings = launch_config(tmp_path, rtl2spec={'workspace': 'workspace', 'module': 'Block',
        'workflow': 'xiangshan-fmagent-analysis', 'mode': 'reuse', 'source': 'saved', 'export_docs': False})
    monkeypatch.setattr(verification, 'prepare_hardware', lambda *args, **kwargs: pytest.fail('hardware started'))
    with pytest.raises(SystemExit) as exc:
        main(['--config', str(settings)])
    assert exc.value.code == 2
    assert not (tmp_path / 'workspace').exists()


def test_analysis_document_reuse_with_existing_hardware_ignores_capture_settings(tmp_path, monkeypatch):
    """Reuse existing RTL through hardware preparation and reach the downstream entrypoint."""
    root = tmp_path / 'workspace'
    rtl = root / '.cache/current/split/Block.sv'
    rtl.parent.mkdir(parents=True)
    rtl.write_text('module Block; endmodule\n')
    (rtl.parent / 'filelist.f').write_text('Block.sv\n')
    (root / '.cache/generation-Block.json').write_text(json.dumps({
        'rtl': str(rtl), 'command': 'generator --config DefaultConfig',
    }))
    source = tmp_path / 'saved'
    documents(source, config="DefaultConfig")
    settings = launch_config(tmp_path, rtl2spec={'workspace': 'workspace', 'module': 'Block',
        'workflow': 'xiangshan-fmagent-analysis', 'mode': 'reuse', 'source': 'saved'},
        template_overwrite={'XS_CONFIG': 'DefaultConfig'}, fmagent={'analysis': {'max_depth': 'unused', 'scala_map': 'unused'}})
    calls = fake_picker(monkeypatch)
    execs = []
    monkeypatch.setattr(os, 'execv', lambda executable, command: execs.append(command))
    assert main(['--config', str(settings)]) == 0
    assert [command[0] for command, _ in calls] == ['picker']
    assert len(execs) == 1 and execs[0][execs[0].index('--application') + 1] == 'toffee-ut:ut'
    for directory in (root, root / 'verification'):
        assert {p.name: p.read_bytes() for p in (directory / 'Block_Doc').iterdir()} == {
            p.name: p.read_bytes() for p in source.glob('Block_*.*')}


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
