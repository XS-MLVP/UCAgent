"""Verify the analysis workflow through the real UCAgent loader and stage manager."""

import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from conftest import complete_review, draft
from rtl2spec import fmagent_checker, fmagent_workflow, tools
from rtl2spec.documents import artifact_paths, signal_port_rows
from rtl2spec.evidence import validate_evidence
from rtl2spec.fmagent_workflow import ANALYSIS_WORKFLOW
from rtl2spec.launch import build_command, main as launch_main
from rtl2spec.tools import RTL2SpecCommandArgs
from rtl2spec.plugin import get_plugin
from rtl2spec.validation import validate
from ucagent import VerifyAgent, load_runtime_config
from ucagent.core.plugins import LoadedPlugin
from ucagent.util.functions import save_ucagent_info

SELECTOR = f"rtl2spec:{ANALYSIS_WORKFLOW}"


@pytest.fixture(autouse=True)
def offline_home(tmp_path, monkeypatch):
    """Use isolated config and reject any unplanned FM-Agent probe or launch."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tools, "probe_analysis_version", lambda: pytest.fail("unexpected chip probe"))
    monkeypatch.setattr(fmagent_workflow.fmagent_config, "resolve_paths", lambda: pytest.fail("unexpected FM-Agent binding"))


def launch(root, *, workflow=SELECTOR, skill=False, config=(), **options):
    """Assemble a blank agent with the selected plugin's real resources and checker registry."""
    loaded = LoadedPlugin(get_plugin(), "rtl2spec", "test")
    return VerifyAgent(
        workspace=str(root), dut_name="Sbuffer", output="outputs",
        applications=[workflow], plugins=[loaded], no_embed_tools=True,
        cfg_override=[{"common.agent.backend.key_name": "langchain"}, {"common.agent.langfuse.enable": False},
                      {"skill.enabled": skill}, *config], **options,
    )


def seed_native(root, *, snapshot=None):
    """Create native analysis references and an optional exact handoff snapshot."""
    runtime = root / "third_party/XiangShan/fm_agent"
    files = {
        "chip/mode.json": '{"mode": "analysis"}',
        "spec_prompts/domain_context/engine_overview.txt": "overview",
        "spec_prompts/domain_context/phase_01_types.txt": "types",
        "extracted_functions/Sbuffer_analysis.md": "card",
        "extracted_functions/Sbuffer_constraints.md": "constraints",
    }
    for relative, text in files.items():
        path = runtime / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if snapshot is not None:
        path = runtime / "chip_analysis/handoff_snapshot.json"
        path.parent.mkdir()
        path.write_bytes(snapshot)
    return [f"outputs-fmagent/fm_agent/{name}" for name in files if not name.endswith(".json")]


@pytest.mark.parametrize("skill", [False, True])
def test_analysis_evidence_reuse_and_downstream_references(hierarchy_workspace, capture_evidence, skill):
    """Complete the first two real stages and scaffold both documents plus the report."""
    import shutil
    root = hierarchy_workspace
    capture_evidence("earlier", fmagent_workflow.FMAgentAnalysisSettings())
    previous = (root / "earlier/evidence/fmagent_handoff.json").read_bytes()
    references = seed_native(root, snapshot=previous)
    export_figures = bool(skill and shutil.which("dot"))
    agent = launch(root, skill=skill, no_history=True, config=[
        {"fmagent.mode": "reuse"}, {"runtime_options.rtl2spec_export_figures": export_figures},
    ])
    manager = agent.stage_manager
    stages = manager.stages
    assert load_runtime_config(str(root))["launch_context"]["workflow_ref"] == SELECTOR
    assert tuple(stage.name for stage in stages) == fmagent_checker.ANALYSIS_STAGES
    assert (root / ".ucagent/skills").exists() is skill
    assert {"ListSkill", "SetSkillUsage"} <= set(agent.cfg.tools.selected_tools)
    assert len(stages[0].skill_list) == int(skill)
    assert len(stages[2].skill_list) == len(stages[3].skill_list) == int(skill)
    assert agent.cfg.stage[0].force_use_skill is False
    assert agent.cfg.stage[3].force_use_skill is False
    assert '架构图' in agent.cfg.stage[0].task[0]
    drafting = '\n'.join(agent.cfg.stage[3].task)
    assert '面向新手' in drafting and 'xiangshan-arch' in drafting
    assert 'guide_doc/xiangshan_input_guide.md' in agent.cfg.stage[3].reference_files
    assert all(term in drafting for term in ('术语与缩写', '微架构与分工', '接口概述', '本地 SVG',
                                              '功能和特性描述', '接口和数据流', '四级 BEH-*', '行为依据', '附录', 'fill_ports', '以本次 RTL 为准'))
    assert len(agent.cfg.stage[3].output_files) == 2
    assert len(agent.cfg.stage[5].output_files) == 9
    review_inputs = agent.cfg.stage[4].reference_files
    assert any(name.endswith("_design_document_zh.md") for name in review_inputs)
    assert any(name.endswith("_verification_plan_zh.md") for name in review_inputs)
    assert "guide_doc/fmagent_analysis_guide.md" in agent.cfg.stage[3].reference_files
    assert "guide_doc/fmagent_analysis_guide.md" in review_inputs
    tool = next(tool for tool in agent.test_tools if tool.name == "RTL2SpecCommand")
    assert set(tool.args_schema.model_json_schema()['properties']['action']['enum']) - set(
        RTL2SpecCommandArgs.model_json_schema()['properties']['action']['enum']) == {'fill_ports'}
    evidence = tool._run("evidence", "Sbuffer")
    assert evidence["ok"], evidence
    assert tool._run("ports", "Sbuffer")["ok"]
    handoff = root / "outputs/evidence/fmagent_handoff.json"
    assert handoff.read_bytes() == previous
    for stage in stages[:2]:
        for name in stage.reference_files:
            agent.tool_read_text.invoke({"path": name})
        stage.meta_set_journal("Verified fixture inputs and outputs")
        stage.need_pass_llm_suggestion = False
        result = manager.complete(30)
        assert result.get("complete"), result
    for stage in stages[2:]:
        assert set(references) <= set(stage.reference_files)
    scaffold = tool._run("scaffold", "Sbuffer")
    assert scaffold["ok"], scaffold
    for path in agent.cfg.stage[3].output_files:
        assert (root / path).is_file()
    draft(root)
    design, _, _ = artifact_paths(root, 'Sbuffer')
    text = design.read_text()
    mappings = {}
    for row in signal_port_rows(text):
        cells = [cell.strip('`') for cell in row['cells']]
        mappings[cells[0]] = dict(logical_interface=cells[1], description=cells[2], clock_domain=cells[6])
    (root / 'outputs/port_mapping.json').write_text(json.dumps({'rules': [], 'overrides': mappings}))
    for action in ('fill_ports', 'metadata'):
        result = tool._run(action, 'Sbuffer')
        assert result['ok'], result
    if not skill:
        text = design.read_text()
        design.write_text(text.replace('| `组合` |', '| `N/A` |'))
        result = validate(root, 'Sbuffer', 'DefaultConfig', 'draft', analysis=True)
        assert any(issue['rule'] == 'PORT_FIELDS' for issue in result['observed']), result
        design.write_text(text)
    for index, stage in enumerate(stages[2:], 2):
        if index == 4:
            result = tool._run('review', 'Sbuffer')
            assert result['ok'] and 'reset_observation' in result, result
            complete_review(root, analysis=fmagent_workflow.FMAgentAnalysisSettings())
        elif index == 5:
            result = tool._run('finalize', 'Sbuffer')
            assert result['ok'], result
        for name in stage.reference_files:
            agent.tool_read_text.invoke({'path': name})
        stage.meta_set_journal('Verified fixture documents and records')
        stage.need_pass_llm_suggestion = False
        result = manager.complete(30)
        assert result.get('complete'), result
    assert not (root / "outputs/specs").exists()
    with ZipFile(root / 'outputs/Sbuffer_ExpertReview.zip') as bundle:
        figures = {name for name in bundle.namelist() if name.startswith('figures/')}
        assert figures == ({'figures/README.md', 'figures/FIG-FORWARD.svg', 'figures/FIG-FORWARD.mmd'} if export_figures else set())


@pytest.mark.parametrize("scenario", ["skip-evidence", "skip-analysis", "force", "negative-force", "saved", "rewind", "saved-skip", "other-workflow"])
def test_manager_rejects_bypassing_prerequisites(hierarchy_workspace, monkeypatch, scenario):
    """Reject restored, skipped and explicitly rewound prerequisites before any work."""
    root = hierarchy_workspace
    monkeypatch.setattr(fmagent_checker, "run_analysis", lambda *args: pytest.fail("unexpected analysis"))
    options = {}
    if scenario.startswith("skip-"):
        options["stage_skip_list"] = [int(scenario == "skip-analysis")]
    elif scenario == "force":
        options["force_stage_index"] = 2
    elif scenario == "negative-force":
        options["force_stage_index"] = -1
    else:
        from ucagent.core.agent.configuration import resolve_task_configuration
        from ucagent.core.agent.settings import resolve_agent_config
        from ucagent.core.agent.stages import stage_plan_digest
        prepared = resolve_task_configuration(
            str(root), "Sbuffer", "outputs", applications=[SELECTOR],
            plugins=[LoadedPlugin(get_plugin(), "rtl2spec", "test")],
            cfg_override=[{"common.agent.backend.key_name": "langchain"},
                          {"common.agent.langfuse.enable": False}, {"skill.enabled": False}],
        )
        stage_names = ("inspect_and_generate_evidence", "run_fmagent_analysis",
                       "author_verification_model", "draft_design_document",
                       "review_source_semantics", "validate_and_finalize")
        stages_info = {str(i): {"name": name, "is_skipped": False, "is_completed": False}
                       for i, name in enumerate(stage_names)}
        info = {"dut_name": "Sbuffer", "workflow_ref": SELECTOR, "stage_index": 2,
                "stage_plan_digest": stage_plan_digest(resolve_agent_config(prepared.cfg)), "stages_info": stages_info}
        if scenario == "saved-skip":
            stages_info["1"]["is_skipped"] = True
            info["stage_index"] = 0
        if scenario == "other-workflow":
            info["workflow_ref"] = "rtl2spec:xiangshan-design-document"
        save_ucagent_info(str(root), info)
        if scenario == "rewind":
            options["force_stage_index"] = 0
    assert not (root / "outputs").exists()
    with pytest.raises(ValueError, match="Workspace progress belongs|force_stage_index must identify|cannot be bypassed"):
        launch(root, **options)
    assert not (root / ".cache/compiler-calls").exists()


@pytest.mark.parametrize("selected", ["xiangshan-design-document", "xiangshan-design-document-fmagent",
                                       "generic-design-document", "generic-design-document-fmagent"])
def test_direct_entry_rejects_explicit_analysis_partition(workspace, selected):
    """Even an empty analysis mapping is explicit and tied to the selected workflow."""
    with pytest.raises(ValueError, match=rf"{selected} conflicts with fmagent\.analysis"):
        launch(workspace, workflow=f"rtl2spec:{selected}", config=[{"fmagent": {"analysis": {}}}])


@pytest.mark.parametrize("fmagent", [{"mode": "reuse"}, {"mode": "reuse", "enabled": False}])
def test_analysis_launcher_validates_resolved_fmagent_settings(workspace, tmp_path, monkeypatch, fmagent):
    """Use the workflow default and reject an explicit false after resolving the same YAML."""
    from ucagent.interfaces.cli.arguments import get_args

    config = tmp_path / "analysis.yaml"
    config.write_text(yaml.safe_dump({
        "rtl2spec": {"workspace": str(workspace), "module": "Sbuffer", "workflow": ANALYSIS_WORKFLOW,
                     "export_docs": False},
        "fmagent": fmagent,
    }))
    calls = []
    monkeypatch.setattr("rtl2spec.launch.os.execv", lambda executable, command: calls.append(command))
    assert launch_main(["--config", str(config)]) == 0
    (command,) = calls
    args = get_args(command[4:])
    assert args.applications == [SELECTOR]
    if fmagent.get("enabled") is False:
        with pytest.raises(ValueError, match="requires fmagent.enabled: true"):
            launch(workspace, workflow=args.applications[0], config_file=args.config, no_history=False)
    else:
        agent = launch(workspace, workflow=args.applications[0], config_file=args.config, no_history=False)
        settings = fmagent_workflow.settings_from_cfg(agent.cfg, SELECTOR)
        assert (settings.enabled, settings.mode, settings.submodule) == (True, "reuse", ".")


@pytest.mark.parametrize('entry', ['yaml', 'option'])
def test_run_probes_on_first_evidence(hierarchy_workspace, tmp_path, monkeypatch, entry):
    """Send no external requests until the evidence action and stop before compile on a bad version."""
    from ucagent.interfaces.cli.arguments import get_args

    root = hierarchy_workspace
    calls = []
    monkeypatch.setattr(tools, "probe_analysis_version", lambda: calls.append("probe") or {"ok": False, "error": "old chip"})
    if entry == 'yaml':
        config = tmp_path / 'analysis.yaml'
        assert launch_main(['--init', ANALYSIS_WORKFLOW, '--config', str(config)]) == 0
        data = yaml.safe_load(config.read_text())
        data['rtl2spec']['workspace'] = str(root)
        config.write_text(yaml.safe_dump(data))
        argv = build_command(config)[4:]
    else:
        argv = ['run', str(root), '--dut', 'Sbuffer', '--app', SELECTOR]
    args = get_args(argv)
    assert args.applications == [SELECTOR]
    agent = launch(root, workflow=args.applications[0], config_file=args.config, force_stage_index=0)
    assert load_runtime_config(str(root))['launch_context']['workflow_ref'] == SELECTOR
    assert not calls
    tool = next(tool for tool in agent.test_tools if tool.name == "RTL2SpecCommand")
    assert tool.args_schema is tools.RTL2SpecAnalysisCommandArgs
    assert tool.analysis == fmagent_workflow.FMAgentAnalysisSettings()
    for _ in range(2):
        assert tool._run("evidence", "Sbuffer")["error"] == "old chip"
    assert calls == ["probe"]
    assert not (root / ".cache/compiler-calls").exists()


@pytest.mark.parametrize('selector', [SELECTOR, 'rtl2spec:xiangshan-design-document',
    'rtl2spec:generic-design-document', 'rtl2spec:xiangshan-design-document-fmagent',
    'rtl2spec:generic-design-document-fmagent'])
def test_invalid_figure_option_fails_before_work(workspace, selector):
    """Validate figure export during preparation for every workflow."""
    with pytest.raises(ValueError, match='rtl2spec_export_figures.*boolean'):
        launch(workspace, workflow=selector, config=[{'runtime_options.rtl2spec_export_figures': 'true'}])


def test_reuse_rejects_different_handoff_before_migration(hierarchy_workspace, capture_evidence):
    """Refuse a mismatched saved analysis without resolving an interpreter."""
    root = hierarchy_workspace
    capture_evidence(settings=fmagent_workflow.FMAgentAnalysisSettings())
    seed_native(root, snapshot=b"{}\n")
    settings = fmagent_workflow.FMAgentSettings(enabled=True, mode="reuse")
    with pytest.raises(ValueError, match="saved handoff differs"):
        fmagent_workflow.run_analysis(root, "Sbuffer", "DefaultConfig", "outputs", settings)
    assert (root / "third_party/XiangShan/fm_agent").is_dir()
    assert not (root / "outputs-fmagent").exists()


@pytest.mark.parametrize('selector', ['xiangshan-design-document', 'xiangshan-design-document-fmagent'])
def test_xiangshan_schema_two_expands_simple_functions(workspace, monkeypatch, selector):
    """Both schema 2 selectors capture raw RTL and analyze the expanded assignment."""
    enabled = selector.endswith('-fmagent')
    if enabled:
        (workspace / 'third_party/XiangShan/fm_agent').mkdir()
    monkeypatch.setenv('RTL2SPEC_TEST_FUNCTION_MACRO', '1')
    agent = launch(workspace, workflow=f'rtl2spec:{selector}', no_history=True,
                   config=[{'fmagent': {'enabled': enabled, 'mode': 'reuse'}}])
    tool = next(tool for tool in agent.test_tools if tool.name == 'RTL2SpecCommand')
    result = tool._run('evidence', 'Sbuffer')
    assert result['ok'], result
    manifest, ports = validate_evidence(workspace, 'Sbuffer', 'DefaultConfig', expected_schema=2)
    view = (workspace / 'outputs/evidence/Sbuffer.preprocessed.sv').read_text()
    assert 'assign io_result = io_data;' in view and '`PASS' not in view
    assert set(manifest['port_counts']) == {'input', 'output', 'inout'}
    assert next(port for port in ports if port['name'] == 'io_data')['width'] == 8


@pytest.mark.parametrize("selector", ["xiangshan-design-document", "xiangshan-design-document-fmagent",
                                      "generic-design-document", "generic-design-document-fmagent"])
def test_existing_tool_factory_keeps_original_schema(workspace, selector, monkeypatch):
    """Verify guarded asynchronous reset without enabling extended wire analysis."""
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', '1')
    generic = selector.startswith('generic')
    if selector.startswith("generic"):
        (workspace / "inputs/Sbuffer").mkdir(parents=True)
        from conftest import STATE_RTL

        (workspace / 'inputs/Sbuffer/Sbuffer.sv').write_text(STATE_RTL)
    enabled = selector.endswith("-fmagent")
    if enabled:
        project = workspace / ("inputs/Sbuffer" if selector.startswith("generic") else "third_party/XiangShan")
        (project / "fm_agent").mkdir()
    agent = launch(workspace, workflow=f"rtl2spec:{selector}", no_history=True,
                   config=[{"fmagent": {"enabled": enabled, "mode": "reuse"}}])
    tool = next(tool for tool in agent.test_tools if tool.name == "RTL2SpecCommand")
    assert tool.args_schema is RTL2SpecCommandArgs
    assert tool.analysis is None and not tool.probe_fmagent_analysis
    assert tool.args_schema.model_json_schema() == RTL2SpecCommandArgs.model_json_schema()
    assert tool._run('fill_ports', 'Sbuffer')['error_code'] == 'INVALID_ARGUMENTS'
    if snapshot := os.environ.get('RTL2SPEC_TEST_BASELINE_SNAPSHOT'):
        assert tool.args_schema.model_json_schema() == json.loads(Path(snapshot).read_bytes())['tool_args_schema']
    prefix = 'generic_' if generic else ''
    result = tool._run(prefix + 'evidence', 'Sbuffer')
    assert result['ok'], result
    draft(workspace)
    result = tool._run(prefix + 'review', 'Sbuffer')
    assert result['ok'] and 'reset_observation' not in result and 'next_action' not in result, result
    baseline = json.loads((workspace / 'outputs/semantic_review.json').read_bytes())['baseline']
    path = 'outputs/evidence/Sbuffer.sv'
    lines = (workspace / path).read_text().splitlines()
    from rtl2spec.review import validate_behavior_facts

    for source, lhs, rhs, process, operator, event, guards in (
        ('if (reset)', 'ready_q', "1'b0", 'always_ff', '<=', '@(posedge clock or posedge reset)',
         [{'condition': 'reset', 'branch': 'then'}]),
        ('wire flag', 'flag', 'ready_q | status_q', 'continuous', '=', None, []),
    ):
        line = next(i for i, row in enumerate(lines, 1) if source in row)
        fact = dict(kind='assignment', supports=['data'], lhs=lhs, rhs=rhs, process=process, operator=operator, event=event,
                    guards=guards, evidence=[dict(path=path, start_line=line, end_line=line)])
        args = (workspace, [dict(id='BEH-FORWARD', fact_status='asserted', facts=[fact])],
                baseline, workspace / 'outputs/semantic_review.json')
        if event:
            validate_behavior_facts(*args)
        else:
            with pytest.raises(ValueError, match='assignment, guard or event contradicts the cited RTL'):
                validate_behavior_facts(*args)
