"""Exercise offline delivery, disclosure boundaries and the final workflow gate."""

import hashlib
import json
import re
import subprocess
import shutil
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZipFile

import pytest

from conftest import RTL, complete_review, draft
from rtl2spec.documents import artifact_paths, update_metadata
from rtl2spec.generic_evidence import generate_generic
from rtl2spec.review import finalize
from rtl2spec.tools import RTL2SpecCommand
from rtl2spec.validation import validate


def test_delivered_field_names_are_indexed_in_dvspec(artifacts):
    from dvspec import SPEC
    from rtl2spec.evidence import ANALYSIS_MANIFEST_FIELDS, PORT_FIELDS
    from rtl2spec.generic_evidence import GENERIC_MANIFEST_FIELDS
    from rtl2spec.review import ACCEPTANCE_FIELDS, ASPECTS, FACT_ROLES

    fields = set(ACCEPTANCE_FIELDS) | ANALYSIS_MANIFEST_FIELDS | GENERIC_MANIFEST_FIELDS
    fields.update((*PORT_FIELDS, *ASPECTS, *FACT_ROLES, 'xiangshan_commit', 'defines', 'interface_definition'))
    folder = artifacts / 'outputs'
    record = json.loads((folder / 'validation.json').read_text())
    checks = record['checks']
    review = json.loads((folder / 'semantic_review.json').read_text())
    behavior = review['behaviors'][0]
    for section in (record, checks, checks['planning'], checks['extraction'], checks['source_review'],
                    review, review['baseline'], behavior, behavior['facts'][0], behavior['facts'][0]['evidence'][0],
                    behavior['checks']['verification_plan'], behavior['checks']['verification_plan']['bindings'][0]):
        fields.update(section)
    dictionary = (SPEC / 'Extensions/delivery.md').read_text()
    assert not fields - set(re.findall(r'[a-z][a-z0-9_]*', dictionary))


def check_offline_bundle(workspace, output, destination):
    """Verify all checksums, links and accepted bytes using only the extracted delivery."""
    with ZipFile(workspace / output / 'Sbuffer_ExpertReview.zip') as bundle:
        assert bundle.testzip() is None
        members = set(bundle.namelist())
        assert len(members) == len(bundle.namelist())
        bundle.extractall(destination)
    checked = set()
    for line in (destination / 'SHA256SUMS').read_text().splitlines():
        expected, relative = line.split('  ', 1)
        assert hashlib.sha256((destination / relative).read_bytes()).hexdigest() == expected
        checked.add(relative)
    documents = {f'{output}/Sbuffer_design_document_zh.md', f'{output}/Sbuffer_verification_plan_zh.md'}
    assert {name for name in members if name.endswith('_zh.md')} == documents
    assert members == checked | {'SHA256SUMS'}
    assert f'{output}/evidence/ports.md' not in members
    assert f'{output}/evidence/ports.csv' in members
    assert {'DVSpec/Extensions/delivery.md', 'DVSpec/Model/README.md', 'DVSpec/Model/schema.yaml',
            'DVSpec/Traceability/README.md', 'DVSpec/Extensions/verification_bindings.json'} <= checked
    for page in (destination / 'DVSpec').rglob('*.md'):
        for target in re.findall(r'\]\(([^)]+)\)', page.read_text()):
            relative, _, anchor = target.partition('#')
            linked = page.parent / relative if relative else page
            assert linked.is_file(), (page, target)
            if anchor:
                assert f'<a id="{anchor}"></a>' in linked.read_text(), (page, target)
    accepted = destination / output / 'validation.json'
    assert accepted.read_bytes() == (workspace / output / 'validation.json').read_bytes()
    for relative, expected in json.loads(accepted.read_bytes())['artifact_sha256'].items():
        assert hashlib.sha256((accepted.parent / relative).read_bytes()).hexdigest() == expected
    guide = (destination / 'README.md').read_text()
    assert 'BEH-FORWARD' in guide and 'Unrun' in guide
    main, attachments = guide.split('## 评审附件')
    assert {unquote(link) for link in re.findall(r'\]\(([^)]+)\)', main)} == documents | {f'{output}/Sbuffer_model.yaml', f'{output}/Sbuffer_trace.md'}
    assert 'Sbuffer_document_quality_review.md' in attachments
    for link in re.findall(r'\]\(([^)]+)\)', guide):
        assert (destination / unquote(link)).is_file(), link
    return members


def test_enabled_figure_atlas_is_bound_to_the_review_package(artifacts, monkeypatch):
    from rtl2spec.expert_review import validate_bundle

    with ZipFile(artifacts / 'outputs/Sbuffer_ExpertReview.zip') as bundle:
        assert not any(name.startswith('figures/') for name in bundle.namelist())
        assert bundle.read('outputs/diagrams/01.svg') == (artifacts/'outputs/diagrams/01.svg').read_bytes()
    with pytest.raises(ValueError, match='figure export setting'):
        validate_bundle(artifacts, 'Sbuffer', 'outputs', export_figures=True)
    if shutil.which('dot') is None:
        pytest.skip('Graphviz is needed for the successful optional flowchart export')
    assert finalize(artifacts, 'Sbuffer', 'DefaultConfig', export_figures=True)['ok']
    validate_bundle(artifacts, 'Sbuffer', 'outputs', export_figures=True)
    dest = artifacts / 'atlas-delivery'
    members = check_offline_bundle(artifacts, 'outputs', dest)
    assert {'figures/FIG-FORWARD.svg', 'figures/FIG-FORWARD.mmd', 'figures/README.md'} <= members
    assert '(FIG-FORWARD.svg)' in (dest/'figures/README.md').read_text()
    for link in re.findall(r'\]\(([^)]+)\)', (dest/'figures/README.md').read_text()):
        relative, _, anchor = link.partition('#')
        target = dest/'figures'/unquote(relative)
        assert target.is_file()
        if anchor:
            assert anchor == '图示依据' and f'## {anchor}' in target.read_text().splitlines()
    assert (dest/'figures/FIG-FORWARD.mmd').read_text() in (dest/'outputs/Sbuffer_design_document_zh.md').read_text()
    saved = {path: path.read_bytes() for path in (artifacts/'outputs').iterdir() if path.suffix in {'.zip','.json'}}
    monkeypatch.setattr('rtl2spec.figures.shutil.which', lambda name: None)
    update_metadata(artifacts, 'Sbuffer', 'DefaultConfig')
    with pytest.raises(ValueError, match='FIG-FORWARD.*dot'):
        finalize(artifacts, 'Sbuffer', 'DefaultConfig', export_figures=True)
    assert all(path.read_bytes() == value for path,value in saved.items())


def test_check_rejects_an_altered_inline_image_and_respects_metadata_write_policy(artifacts, command):
    """Image integrity is mandatory even when there is no optional atlas."""
    path = artifacts / 'outputs/diagrams/01.svg'
    saved = path.read_bytes()
    path.write_bytes(b'<svg/>')
    result = validate(artifacts, 'Sbuffer', 'DefaultConfig', 'draft')
    assert not result['ok'] and any('diagrams/01.svg' in item.get('error', '') for item in result['observed'])
    command.un_write_dirs.append('outputs/diagrams/01.svg')
    assert command._run('metadata', 'Sbuffer')['error_code'] == 'WRITE_POLICY_DENIED'
    assert path.read_bytes() == b'<svg/>'
    command.un_write_dirs.pop()
    assert command._run('metadata', 'Sbuffer')['ok']
    assert path.read_bytes() == saved
    assert validate(artifacts, 'Sbuffer', 'DefaultConfig', 'final')['ok']


def test_default_package_includes_inline_images_and_sketch_without_atlas(artifacts, monkeypatch):
    design, _, _ = artifact_paths(artifacts, 'Sbuffer')
    sketch = '''| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 转发数据见证 | OPEN-FORMAL-01 | 静态赋值不能给出本次见证采样值 | 当前实例的属性运行轨迹 | 对齐触发和覆盖采样并附可重放记录 |

```rtl-sketch
参考草图（未核验，非实测）｜OPEN-FORMAL-01｜转发数据见证
已知：端口组合转发 [E-RTL-01] ┄?→ 待核：见证在哪次采样中触发覆盖？
```'''
    text = design.read_text().replace('# 附录', '[待核见证](#补图需求)\n\n# 附录')
    design.write_text(text.replace('## 端口明细', '## 补图需求\n\n'+sketch+'\n\n## 端口明细'))
    monkeypatch.setattr('rtl2spec.figures.shutil.which', lambda name: None)
    update_metadata(artifacts, 'Sbuffer', 'DefaultConfig')
    complete_review(artifacts)
    assert finalize(artifacts, 'Sbuffer', 'DefaultConfig', export_figures=False)['ok']
    dest = artifacts/'sketch-delivery'
    members = check_offline_bundle(artifacts, 'outputs', dest)
    name = 'figures/sketches/01-OPEN-FORMAL-01'
    assert {member for member in members if member.startswith('figures/')} == {'figures/README.md', name+'.svg', name+'.txt'}
    assert '未核验' in (dest/(name+'.svg')).read_text()
    assert (dest/'outputs/diagrams/sketch-01.svg').read_bytes() == (dest/(name+'.svg')).read_bytes()
    assert (dest/'outputs/Sbuffer_design_document_zh.md').read_bytes() == design.read_bytes()
    assert '(sketches/01-OPEN-FORMAL-01.svg)' in (dest/'figures/README.md').read_text()
    assert (dest/(name+'.txt')).read_text() in design.read_text()
    assert validate(artifacts, 'Sbuffer', 'DefaultConfig', 'final')['ok']


def test_generic_offline_bundle_with_nested_output(tmp_path):
    """Keep the actual source-map inputs, but no orphan input, private config or raw logs."""
    source = tmp_path / 'inputs/Sbuffer'
    source.mkdir(parents=True)
    (source / 'top.sv').write_text(RTL + '`include "width.svh"\n')
    (source / 'width.svh').write_text('`define WIDTH 8\n')
    (source / 'unused.sv').write_text('module Unused; endmodule\n')
    (source / 'rtl2spec.json').write_text(json.dumps({'files': ['top.sv'], 'include_dirs': [], 'defines': {}, 'parameters': {}}))
    (source / '.env').write_text('private sentinel')
    output = 'reports/review run'
    generate_generic(tmp_path, 'Sbuffer', 'Generic', output)
    draft(tmp_path, output)
    update_metadata(tmp_path, 'Sbuffer', 'Generic', generic=True, output_dir=output)
    complete_review(tmp_path, 'Sbuffer', 'Generic', generic=True, output_dir=output)
    reviewed = tmp_path / output / 'semantic_review.json'
    review = json.loads(reviewed.read_bytes())
    review['behaviors'][0].update(fact_status='no_deterministic_fact', facts=[],
                                  fact_reason='The cited raw source contains an include; see OPEN-FORMAL-01.')
    reviewed.write_text(json.dumps(review))
    result = finalize(tmp_path, 'Sbuffer', 'Generic', generic=True, output_dir=output)
    assert result['ok'], result
    assert result['expert_review_zip'] == f'{output}/Sbuffer_ExpertReview.zip'
    assert validate(tmp_path, 'Sbuffer', 'Generic', 'final', generic=True, output_dir=output)['ok']
    members = check_offline_bundle(tmp_path, output, tmp_path / 'unpacked')
    assert f'{output}/diagrams/01.svg' in members
    assert {name for name in members if name.startswith('inputs/')} == {'inputs/Sbuffer/top.sv', 'inputs/Sbuffer/width.svh'}
    assert not any('logs/' in name or '.ucagent' in name or name.endswith('.zip') for name in members)


def test_xiangshan_registered_and_cited_sources(command, workspace):
    """Include both registered modules and separately cited Scala such as the DUT itself."""
    project = Path('third_party/XiangShan')
    (workspace / project / 'LICENSE').write_text('Upstream license fixture\n')
    subprocess.run(['git', '-C', workspace / project, 'add', 'LICENSE'], check=True)
    subprocess.run(['git', '-C', workspace / project, '-c', 'user.name=Fixture', '-c',
                    'user.email=fixture@example.invalid', 'commit', '-qm', 'Add fixture license'], check=True)
    assert command._run('evidence', 'Sbuffer')['ok']
    assert command._run('related_sources', 'Sbuffer', related_modules=['DefaultConfig'])['ok']
    draft(workspace)
    design, _, _ = artifact_paths(workspace, 'Sbuffer')
    dut_source = (project / 'src/main/scala/Sbuffer.scala').as_posix()
    design.write_text(design.read_text() + f'\nDUT: `{dut_source}:1`.\n')
    update_metadata(workspace, 'Sbuffer', 'DefaultConfig')
    complete_review(workspace)
    result = command._run('finalize', 'Sbuffer')
    assert result['ok'], result
    members = check_offline_bundle(workspace, 'outputs', workspace / 'unpacked')
    assert {name for name in members if name.startswith('third_party/')} == {
        dut_source, (project / 'src/main/scala/top/Configs.scala').as_posix(), (project / 'LICENSE').as_posix()}


def test_analysis_scala_source_selection_matches_document_references(hierarchy_workspace, capture_evidence):
    """Keep handoff Scala external until a document actually cites that source."""
    from rtl2spec.expert_review import source_files
    from rtl2spec.fmagent_workflow import FMAgentAnalysisSettings

    root = hierarchy_workspace
    manifest = capture_evidence(settings=FMAgentAnalysisSettings())
    draft(root)
    path = manifest['modules'][0]['scala']['path']
    assert path and path not in source_files(root, 'Sbuffer', 'outputs', manifest)
    _, plan, _ = artifact_paths(root, 'Sbuffer')
    plan.write_text(plan.read_text() + f'\nRelated Scala `{path}:1`.\n')
    assert path in source_files(root, 'Sbuffer', 'outputs', manifest)


@pytest.mark.parametrize('defect', ['missing', 'edited', 'old_zip_and_binding', 'forged_binding'])
def test_final_gate_requires_current_expert_zip(artifacts, defect):
    """A valid document receipt alone cannot authorize a missing or substituted archive."""
    archive = artifacts / 'outputs/Sbuffer_ExpertReview.zip'
    binding = artifacts / 'outputs/expert_review.json'
    if defect == 'missing':
        archive.unlink()
    elif defect == 'old_zip_and_binding':
        saved_zip, saved_binding = archive.read_bytes(), binding.read_bytes()
        assert finalize(artifacts, 'Sbuffer', 'DefaultConfig')['ok']
        archive.write_bytes(saved_zip)
        binding.write_bytes(saved_binding)
    else:
        archive.write_bytes(b'Not the accepted ZIP')
        if defect == 'forged_binding':
            value = json.loads(binding.read_bytes())
            value['archive_sha256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
            binding.write_text(json.dumps(value))
    result = validate(artifacts, 'Sbuffer', 'DefaultConfig', 'final')
    assert not result['ok'] and result['artifact'].endswith('_ExpertReview.zip')
    assert "action='finalize'" in result['next_action']


@pytest.mark.parametrize('defect', ['extra_evidence', 'linked_member', 'linked_zip'])
def test_packaging_failure_does_not_disclose_or_replace(artifacts, defect):
    """Neither a plausible receipt nor a workspace-local symlink grants permission to export extras."""
    folder = artifacts / 'outputs'
    private = artifacts / 'private.txt'
    private.write_text('private sentinel')
    archive = folder / 'Sbuffer_ExpertReview.zip'
    previous = archive.read_bytes()
    previous_acceptance = (folder / 'validation.json').read_bytes()
    if defect == 'extra_evidence':
        (folder / 'evidence/private.txt').write_bytes(private.read_bytes())
    elif defect == 'linked_member':
        (folder / 'evidence/ports.md').unlink()
        (folder / 'evidence/ports.md').symlink_to(private)
    else:
        archive.unlink()
        archive.symlink_to(private)
    with pytest.raises(ValueError, match='review (path|evidence|requires)'):
        finalize(artifacts, 'Sbuffer', 'DefaultConfig')
    assert private.read_text() == 'private sentinel'
    assert (folder / 'validation.json').read_bytes() == previous_acceptance
    if defect != 'linked_zip':
        assert archive.read_bytes() == previous


@pytest.mark.parametrize('protected', ['outputs/*_ExpertReview.zip', 'outputs/expert_review.json'])
def test_bundle_obeys_write_policy(tmp_path, protected):
    tool = RTL2SpecCommand(workspace=str(tmp_path), write_dirs=['outputs'], un_write_dirs=[protected])
    assert tool._run('generic_finalize', 'Sbuffer')['error_code'] == 'WRITE_POLICY_DENIED'
    assert not (tmp_path / 'outputs').exists()
