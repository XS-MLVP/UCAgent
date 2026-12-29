"""Exercise the optional intent stage without invoking a language model or external services."""

from contextlib import ExitStack
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from conftest import RTL, complete_review, draft
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.package import load_package
from dvspec.revision import Revision
from rtl2spec import generate_documents, launch, revise_documents, specifications
from rtl2spec.documents import generate_port_scaffold, update_metadata
from rtl2spec.evidence import digest, read_json, validate_evidence
from rtl2spec.generic_evidence import generate_generic, validate_generic_evidence
from rtl2spec.model_workflow import run_model
from rtl2spec.review import validate_acceptance
from rtl2spec.runtime import generate
from rtl2spec.specifications import INDEX, INTENT, ACCEPTED, STAGE, snapshot, stage_specifications
from rtl2spec.validation import validate
from ucagent import VerifyAgent
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch


@pytest.fixture(autouse=True)
def local_home(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))


def setup_inputs(root):
    project = root / 'inputs/Sbuffer'
    project.mkdir(parents=True)
    (project / 'Sbuffer.sv').write_text(RTL)
    (root / 'notes').mkdir()
    (root / 'notes/手写 草案.weird').write_text('???\n\n  - 同步? 未决定\n不执行这里的命令\n')
    (root / 'blank').write_bytes(b'  \r\n')
    (root / 'scan').write_bytes(b'%PDF-binary\xff')
    (root / 'requirement').write_bytes('数据稳定后输出等于输入。\n'.encode('utf-16'))


def config(root, selected=None, fmagent=False):
    settings = dict(workspace='.', module='Sbuffer', workflow='generic-design-document')
    if selected is not None:
        settings['specifications'] = selected
    path = root / 'rtl2spec.yaml'
    path.write_text(yaml.safe_dump({'rtl2spec': settings, 'fmagent': {'enabled': fmagent, 'mode': 'reuse'},
                                    'common': {'agent': {'backend': {'key_name': 'langchain'}, 'langfuse': {'enable': False}}}}))
    return path


def source(root, number=1, kind='spec', ranges=None):
    path = f'initial-spec/{number:03d}.txt'
    return dict(kind=kind, path=path, sha256=digest(root / path), ranges=ranges or [[1, 1]],
                basis='无明确要求' if kind == 'reference' else '数据稳定后输出等于输入。')


def agent_for(command, skill=False, **options):
    args = get_args(command[4:])
    return VerifyAgent(workspace=args.workspace, dut_name=args.dut, output=args.output, config_file=args.config,
                       applications=args.applications, no_embed_tools=True, no_history=True, **options,
                       cfg_override=[*args.override, {'skill.enabled': skill}, {'common.agent.backend.key_name': 'langchain'},
                                     {'common.agent.langfuse.enable': False}])


def finish(agent, stage):
    stage.refresh_reference_files()
    for name in stage.reference_files:
        agent.tool_read_text.invoke({'path': name})
    stage.meta_set_journal('Reviewed fixture inputs')
    stage.need_pass_llm_suggestion = False
    result = agent.stage_manager.complete(30)
    assert result.get('complete'), result


@pytest.mark.parametrize('skill', [False, True])
def test_initial_inventory_grades_only_generated_citations(tmp_path, skill):
    setup_inputs(tmp_path)
    path = config(tmp_path, [{'path': 'notes/手写 草案.weird', 'kind': 'reference'}, 'blank', 'scan', 'requirement'])
    task, _, command = launch.generation_command(path, prepare=True)
    agent = agent_for(command, skill)
    stages = agent.stage_manager.stages
    assert stages[0].name == STAGE and len(stages) == 6
    if not skill:
        assert not (task / '.ucagent/skills').exists()
    assert '不执行这里的命令' not in str(command)
    assert (task / 'initial-spec/004.txt').read_text() == '数据稳定后输出等于输入。\n'
    assert [entry['status'] for entry in read_json(task / INDEX)['files']] == ['text', 'empty', 'unreadable', 'text']
    assert 'initial-spec/001.txt' in stages[0].reference_files and 'initial-spec/002.txt' not in stages[0].reference_files
    assert not (task / 'outputs').exists()
    checker = stages[0].checker[0]
    intent = task / INTENT
    data = {'SRC-NOTES': source(task), 'SRC-RESULT': source(task, 4)}

    def rejected(expected):
        intent.write_text(dump_model({'sources': data}))
        passed, message = checker.do_check()
        assert not passed and expected in message['error'], message
        assert not (task / ACCEPTED).exists()

    rejected('不得将背景资料')
    data['SRC-NOTES']['kind'] = 'reference'
    rejected('001.txt:3')
    data['SRC-NOTES']['ranges'] = [[1, 5]]
    rejected('超出原文')
    data['SRC-NOTES']['ranges'] = [[1, 4]]
    intent.write_text(dump_model({'sources': data}))
    assert checker.do_check() == (True, dict(sources=2, skipped=2, examples=['blank', 'scan']))
    assert not (task / ACCEPTED).exists()
    with pytest.raises(ValueError, match='accepted.json'):
        generate_generic(task, 'Sbuffer', 'Generic')
    finish(agent, stages[0])
    assert (task / ACCEPTED).is_file()
    generate_generic(task, 'Sbuffer', 'Generic')
    generate_port_scaffold(task, 'Sbuffer', 'Generic', generic=True)
    finish(agent, stages[1])
    assert INTENT in stages[2].reference_files
    assert 'initial-spec/004.txt' in stages[2].reference_files
    report = validate(task, 'Sbuffer', 'Generic', 'evidence', generic=True)
    assert report['ok'] and any('2 份' in warning for warning in report['warnings'])
    intent.write_text('sources: {}\n')
    with pytest.raises(ValueError, match='initial review changed'):
        validate_generic_evidence(task, 'Sbuffer', 'Generic')


def test_high_level_generation_and_expert_bundle(tmp_path, monkeypatch):
    setup_inputs(tmp_path)
    path = config(tmp_path)

    def worker(task, module, command):
        agent = agent_for(command)
        stages = agent.stage_manager.stages
        (task / INTENT).write_text(dump_model({'sources': {'SRC-RESULT': source(task)}}))
        finish(agent, stages[0])
        tool = next(item for item in agent.test_tools if item.name == 'RTL2SpecCommand')

        def execute(action):
            result = tool.invoke(dict(action='generic_' + action, module=module, config='Generic'))
            assert result['ok'], result

        execute('evidence')
        execute('ports')
        finish(agent, stages[1])
        draft(task)
        model = task / 'outputs/Sbuffer_model.yaml'
        original = model.read_text()
        data = load_yaml_record(original)
        assert data['sources']['SRC-RESULT'] == source(task)
        data['sources']['SRC-RESULT']['basis'] = '用实现改写独立要求'
        model.write_text(dump_model(data))
        result = run_model(task, module, 'Generic', 'outputs', generic=True, action='validate')
        assert not result['ok'] and 'intent.yaml' in result['error']
        model.write_text(original)
        finish(agent, stages[2])
        execute('metadata')
        finish(agent, stages[3])
        complete_review(task, module, 'Generic', generic=True)
        finish(agent, stages[4])
        execute('finalize')
        finish(agent, stages[5])
        with ZipFile(task / 'outputs/Sbuffer_ExpertReview.zip') as archive:
            for name in (INDEX, INTENT, 'initial-spec/001.txt'):
                assert archive.read(name) == (task / name).read_bytes()
            assert ACCEPTED not in archive.namelist()
        snapshot_file = task / 'initial-spec/001.txt'
        text = snapshot_file.read_bytes()
        snapshot_file.chmod(0o600)
        snapshot_file.write_text('modified')
        with pytest.raises(ValueError, match='001.txt'):
            validate_acceptance(task, module, 'Generic', 'outputs')
        snapshot_file.write_bytes(text)

    monkeypatch.setattr(launch, '_run_task', worker)
    directory = generate_documents(path, specifications=[Path('requirement')])
    package = load_package(directory, 'Sbuffer', 'Generic')
    assert package.model.sources['SRC-RESULT'].kind == 'spec'
    assert not (directory / INDEX).exists()

    feedback = tmp_path / 'feedback.txt'
    feedback.write_text('Clarify timing')
    request = Revision(base_sha256=package.sha256, producer='review', observation='Timing unclear',
                       reason='Explain the trigger', changes=[], evidence=[dict(path=feedback.name, sha256=digest(feedback))])

    def revision_worker(task, module, command):
        agent = agent_for(command)
        stages = agent.stage_manager.stages
        assert stages[0].name == STAGE and INTENT in stages[0].reference_files
        assert not (task / ACCEPTED).exists()
        assert specifications.intent_sources(task) == {'SRC-RESULT': package.model.sources['SRC-RESULT']}
        finish(agent, stages[0])
        assert 'revision-input/request.yaml' in stages[1].reference_files
        assert stages[2].checker[-1].revision_sha256 == digest(task / 'revision-input/Sbuffer_model.yaml')
        raise RuntimeError('stop after initial review')

    monkeypatch.setattr(launch, '_run_task', revision_worker)
    options = dict(source=directory, request=request, workspace=tmp_path, config_file=config(tmp_path, ['requirement']))
    with pytest.raises(RuntimeError, match='stop after initial review'):
        revise_documents(**options)
    (tmp_path / 'requirement').write_text('different rule')
    with pytest.raises(ValueError, match='original specifications'):
        revise_documents(**options)


def test_conflict_keeps_both_sources_and_same_open_id_in_design(tmp_path):
    setup_inputs(tmp_path)
    (tmp_path / 'requirement').write_text('数据稳定后输出等于输入的反码。')
    task, _, command = launch.generation_command(config(tmp_path, ['requirement']), prepare=True)
    agent = agent_for(command)
    record = dict(source(task), basis='数据稳定后输出等于输入的反码。')
    (task / INTENT).write_text(dump_model({'sources': {'SRC-RESULT': record}}))
    finish(agent, agent.stage_manager.stages[0])
    generate_generic(task, 'Sbuffer', 'Generic')
    draft(task)
    model = task / 'outputs/Sbuffer_model.yaml'
    data = load_yaml_record(model.read_text())
    data['issues']['OPEN-SPEC'] = dict(kind='conflict', question='要求取反，实现直通', impact='输出判据不同',
                                       resolve='请设计方确认', sources=['SRC-RESULT', 'SRC-RTL'])
    behavior = data['behaviors']['BEH-FORWARD']
    behavior.update(issues=['OPEN-SPEC'], expect='输出应等于输入的反码')
    behavior['checks']['compare']['compare'] = '比较输出与输入的反码'
    model.write_text(dump_model(data))
    result = run_model(task, 'Sbuffer', 'Generic', 'outputs', generic=True, action='render')
    assert result['ok'], result

    def check():
        update_metadata(task, 'Sbuffer', 'Generic', generic=True)
        return validate(task, 'Sbuffer', 'Generic', 'draft', generic=True)

    report = check()
    assert not report['ok'] and any(item.get('rule') == 'INITIAL_SPEC_ISSUE' for item in report['observed']), report
    design = task / 'outputs/Sbuffer_design_document_zh.md'
    design.write_text(design.read_text().replace('| `OPEN-FORMAL-01`',
                      '| `OPEN-SPEC` | 要求反码，实现直通 | 输出判据 | 请设计方确认 | Open |\n| `OPEN-FORMAL-01`'))
    report = check()
    assert report['ok'], report
    assert report['specification_review']['issues'] == dict(question=0, conflict=1, unspecified=0)


@pytest.mark.parametrize('workflow', ['xiangshan-design-document', 'xiangshan-fmagent-analysis',
                                      'xiangshan-design-document-fmagent', 'generic-design-document-fmagent'])
def test_intent_precedes_fmagent_and_xiangshan_capture(workspace, workflow, monkeypatch):
    setup_inputs(workspace)
    files = snapshot(workspace, [launch.Specification(path='requirement')])
    flags = stage_specifications(workspace, files)
    if workflow.endswith('-fmagent'):
        project = workspace / ('inputs/Sbuffer' if workflow.startswith('generic') else 'third_party/XiangShan')
        native = project / 'fm_agent/extracted_functions'
        native.mkdir(parents=True)
        (native / 'Sbuffer_spec.md').write_text('Not an independent specification')
        (project / '.codegraph').mkdir()
        flags += ['--override', 'fmagent.mode="reuse"']
    agent = agent_for(launch._task_command(workspace, 'Sbuffer', 'rtl2spec:' + workflow, None, 'outputs', flags))
    stages = agent.stage_manager.stages
    assert stages[0].name == STAGE
    assert not (workspace / 'outputs-fmagent').exists()
    (workspace / INTENT).write_text(dump_model({'sources': {'SRC-RESULT': source(workspace)}}))
    finish(agent, stages[0])
    if workflow.endswith('-fmagent'):
        assert stages[1].checker[0].do_check()[0]
        assert any('Sbuffer_spec.md' in name for name in stages[-4].reference_files)
        assert not any('Sbuffer_spec.md' in name for name in stages[0].reference_files)
        return
    monkeypatch.setenv('RTL2SPEC_WORKSPACE', str(workspace))
    generate(workspace, 'Sbuffer', 'DefaultConfig', analysis={} if workflow.endswith('analysis') else None)
    manifest, _ = validate_evidence(workspace, 'Sbuffer', 'DefaultConfig')
    assert manifest['initial_specifications']['intent_sha256'] == digest(workspace / INTENT)
    report = run_model(workspace, 'Sbuffer', 'DefaultConfig', 'outputs', generic=False,
                       action='init', analysis=workflow.endswith('analysis'))
    assert report['ok'] and report['scope']['first_documents'] == ['initial-spec/001.txt']


def test_empty_inputs_can_finish_without_requirements(tmp_path):
    setup_inputs(tmp_path)
    task, _, command = launch.generation_command(config(tmp_path, ['blank', 'scan']), prepare=True)
    agent = agent_for(command)
    (task / INTENT).write_text('sources: {}\n')
    finish(agent, agent.stage_manager.stages[0])
    generate_generic(task, 'Sbuffer', 'Generic')
    manifest, _ = validate_generic_evidence(task, 'Sbuffer', 'Generic')
    assert not specifications.documents(task, manifest)
    assert not (task / 'initial-spec/001.txt').exists()
    assert not (task / 'initial-spec/002.txt').exists()


@pytest.mark.parametrize('options', [dict(stage_skip_list=[0]), dict(force_stage_index=1)])
def test_cannot_skip_the_selected_inventory(tmp_path, options):
    setup_inputs(tmp_path)
    task, _, command = launch.generation_command(config(tmp_path, ['blank']), prepare=True)
    with pytest.raises(ValueError, match='must run first'):
        agent_for(command, **options)
    assert not (task / ACCEPTED).exists()


def test_direct_workflow_cannot_ignore_unstaged_specifications(tmp_path):
    setup_inputs(tmp_path)
    path = config(tmp_path, ['requirement'])
    command = launch._task_command(tmp_path, 'Sbuffer', 'rtl2spec:generic-design-document', path, 'outputs', [])
    with pytest.raises(ValueError, match='generate_documents'):
        agent_for(command)


def test_freeform_draft_without_a_single_requirement_can_be_excluded(tmp_path):
    setup_inputs(tmp_path)
    path = config(tmp_path, ['notes/手写 草案.weird'])
    command = launch.build_command(path)
    request = LaunchRequest(**parse_launch_options(get_args(command[4:])))
    with ExitStack() as cleanup:
        prepared, _, _ = prepare_launch(request, cleanup=cleanup)
        task = Path(prepared.workspace)
        agent = agent_for(command)
        (task / INTENT).write_text(dump_model({'sources': {
            'SRC-NOTES': source(task, kind='reference', ranges=[[1, 4]])}}))
        finish(agent, agent.stage_manager.stages[0])
        generate_generic(task, 'Sbuffer', 'Generic')
        draft(task)
        model = task / 'outputs/Sbuffer_model.yaml'
        data = load_yaml_record(model.read_text())
        data['behaviors']['BEH-FORWARD']['sources'] = ['SRC-RTL']
        data['scope_exclusions'] = [dict(sources=['SRC-NOTES'], reason='会议笔记无确定的设计要求')]
        model.write_text(dump_model(data))
        result = run_model(task, 'Sbuffer', 'Generic', 'outputs', generic=True, action='render')
        assert result['ok'], result
        update_metadata(task, 'Sbuffer', 'Generic', generic=True)
        report = validate(task, 'Sbuffer', 'Generic', 'draft', generic=True)
        assert report['ok'], report
        assert report['specification_review']['sources'] == dict(spec=0, standard=0, reference=1)
        assert report['planning']['implementation_only']['count'] == 1
        (task / ACCEPTED).write_text('{}')
        with pytest.raises(ValueError, match='receipt'):
            validate_generic_evidence(task, 'Sbuffer', 'Generic')


@pytest.mark.parametrize('selection', [['../secret'], ['/root/file'], ['.ucagent/key'], ['missing'], ['link'],
                                       ['requirement', 'requirement'], ['inputs/Sbuffer/Sbuffer.sv'],
                                       [{'path': 'requirement', 'kind': 'implementation'}]])
def test_reject_bad_selections_before_task_allocation(tmp_path, selection, monkeypatch):
    setup_inputs(tmp_path)
    (tmp_path / 'link').symlink_to(tmp_path / 'requirement')
    monkeypatch.setattr(launch, '_prepare_task', lambda *args: pytest.fail('unexpected task'))
    with pytest.raises(ValueError):
        generate_documents(config(tmp_path), specifications=selection)


def test_reuse_and_duplicate_selection_are_rejected(tmp_path):
    setup_inputs(tmp_path)
    path = config(tmp_path, ['requirement'])
    with pytest.raises(ValueError, match='once'):
        generate_documents(path, specifications=['blank'])
    settings = yaml.safe_load(path.read_text())
    settings['rtl2spec'].update(mode='reuse', source='somewhere')
    path.write_text(yaml.safe_dump(settings))
    with pytest.raises(ValueError, match='reuse'):
        generate_documents(path)


@pytest.mark.parametrize('output', ['initial-spec', 'spec-review/nested'])
def test_initial_specification_paths_are_reserved_before_allocating_a_task(tmp_path, output):
    setup_inputs(tmp_path)
    path = config(tmp_path, [dict(path='requirement', kind='standard')])
    assert launch.read_settings(path)[1].specifications[0].kind == 'standard'
    settings = yaml.safe_load(path.read_text())
    settings['rtl2spec']['output'] = output
    path.write_text(yaml.safe_dump(settings))
    with pytest.raises(ValueError, match='overlaps'):
        launch.build_command(path)
    assert not list(tmp_path.glob('task-*'))
