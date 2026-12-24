# -*- coding: utf-8 -*-
"""Formal registers as a standalone local workflow plugin."""

from pathlib import Path
import sys

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucagent.core.plugins import (
    create_plugin_checker_registry,
    load_plugin,
    resolve_workflow_ref,
)
from ucagent.util.config import get_config, load_yaml_with_env_vars

REPO_ROOT = Path(__file__).resolve().parents[4]
PLUGIN_PATH = Path(__file__).resolve().parents[1]
WORKFLOW_CONFIG = PLUGIN_PATH / "src" / "formal" / "workflows" / "formal.yaml"
CHECKER_NAMES = (
    "PlanningStructureChecker",
    "BasicInfoStructureChecker",
    "FormalSpecJsonChecker",
    "PropertyStructureChecker",
    "ScriptGenerationChecker",
    "EnvironmentAnalysisChecker",
    "CoverageAnalysisChecker",
    "CounterexampleTestgenChecker",
    "BugReportConsistencyChecker",
    "FormalSummaryChecker",
    "StaticFormalBugLinkageChecker",
)


def test_formal_loads_and_declares_workflow():
    loaded = load_plugin(str(PLUGIN_PATH))
    assert loaded.plugin.name == "formal"
    assert tuple(checker.__name__ for checker in loaded.plugin.checkers) == (
        CHECKER_NAMES
    )

    (workflow,) = loaded.plugin.workflows
    assert workflow.name == "formal"
    assert workflow.config_file == WORKFLOW_CONFIG.resolve()
    assert workflow.template_dir == (
        PLUGIN_PATH / "src" / "formal" / "templates" / "formal_test"
    ).resolve()
    assert workflow.skill_paths == (
        (PLUGIN_PATH / "src" / "formal" / "skills").resolve(),
    )
    assert workflow.guide_doc_paths == (
        (PLUGIN_PATH / "src" / "formal" / "guide_doc").resolve(),
    )
    for path in (
        (workflow.config_file, workflow.template_dir)
        + workflow.skill_paths
        + workflow.guide_doc_paths
    ):
        assert path.exists(), path


def test_formal_checker_short_names_resolve_in_plugin_registry():
    loaded = load_plugin(str(PLUGIN_PATH))
    registry = create_plugin_checker_registry([loaded])
    for name in CHECKER_NAMES:
        assert name in registry, name


def test_formal_workflow_resolves_all_checker_and_skill_declarations():
    """Resolve nested stage declarations against the active plugin resources."""
    loaded = load_plugin(str(PLUGIN_PATH))
    registry = create_plugin_checker_registry([loaded])
    workflow, = loaded.plugin.workflows
    pending = list(load_yaml_with_env_vars(workflow.config_file)["stage"])
    checkers, skills = set(), set()
    while pending:
        stage = pending.pop()
        pending.extend(stage.get("stage", []))
        checkers.update(item["clss"] for item in stage.get("checker", []))
        skills.update(stage.get("skill_list", []))
    assert checkers == set(CHECKER_NAMES) <= registry.keys()
    assert skills
    for skill in skills:
        prefix, plugin, name = skill.split("/")
        assert (prefix, plugin) == ("ext", loaded.plugin.name)
        assert any((root / name / "SKILL.md").is_file() for root in workflow.skill_paths)


def test_formal_skills_match_directory_names():
    skills = PLUGIN_PATH / "src" / "formal" / "skills"
    # Skip bytecode caches: importing the plugin pulls in formal.skills,
    # so __pycache__ appears next to the real skill directories at runtime.
    skill_dirs = sorted(
        path.name
        for path in skills.iterdir()
        if path.is_dir() and not path.name.startswith("__")
    )
    assert "lib" in skill_dirs
    for name in skill_dirs:
        metadata = (skills / name / "SKILL.md").read_text(encoding="utf-8")
        assert f"name: {name}\n" in metadata, name


def test_formal_workflow_mission_appends_to_framework_layer(tmp_path, monkeypatch):
    """As the task-workflow baseline the formal mission extends the framework
    prompts and leaves the framework skill-system text in charge."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = get_config(workflow_config_file=str(WORKFLOW_CONFIG))
    system = cfg.get_value("mission.prompt.system")
    assert "本提示词说明任务框架" in system
    assert "形式化验证架构师" in system
    assert "技能系统" in cfg.get_value("mission.prompt.skill_system")
    assert cfg.get_value("template") == "formal_test"
    assert cfg.get_value("skill.use_skill") is True
    import re

    guide = PLUGIN_PATH / "src/formal/guide_doc/basic_info.md"
    text = guide.read_text(encoding="utf-8")
    snippet = re.search(r"```yaml\n(.*?)\n```", text, re.DOTALL)
    assert snippet
    contract = yaml.safe_load(snippet.group(1))["basic_info"]
    assert set(contract) == {"module_type", "is_top", "design_type", "ports", "parameters",
                             "core_functions", "correctness_requirements", "clock_reset", "architecture",
                             "parameter_impact", "special_units", "env_config_notes", "conclusion"}
    assert ("guide_doc/basic_info.md" in WORKFLOW_CONFIG.read_text(encoding="utf-8"))


@pytest.mark.parametrize("skills", [False, True])
def test_formal_stage_tasks_and_planning_without_script_dependency(tmp_path, monkeypatch, skills):
    """Render every stage and exercise real planning validation and completion gates."""
    from ucagent import VerifyAgent
    from ucagent.runtime.host import RuntimeHost

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("UCAGENT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("OUT", "formal_test")
    monkeypatch.setenv("CEX_CHECK", "false")
    (tmp_path / "Block").mkdir()
    (tmp_path / "Block/README.md").write_text("Invert a to produce b.\n")
    (tmp_path / "Block/Block.sv").write_text("module Block(input a, output b); assign b=~a; endmodule\n")
    agent = VerifyAgent(workspace=str(tmp_path), dut_name="Block", output="formal_test",
        plugins=[load_plugin(str(PLUGIN_PATH))], applications=["formal:formal"],
        cfg_override=[{"common.agent.backend.key_name": "langchain"}, {"skill.use_skill": skills},
                      {"common.agent.langfuse.enable": False},
                      {"vmanager.llm_suggestion.check_fail_refinement.enable": False},
                      {"vmanager.llm_suggestion.check_pass_refinement.enable": False}],
        no_embed_tools=True, no_history=True)
    try:
        manager = agent.stage_manager
        stage = manager.get_current_stage()
        assert (tmp_path / ".ucagent/skills").exists() == skills
        assert ("skill_list" in stage.task_info()) == skills
        assert bool(agent.tool_skill) == skills
        tasks = {item.name: str(item.task_info()) for item in manager.stages}
        assert "spec.function_groups" in tasks["check_point_design"]
        assert all(key in tasks["dut_function_grouping"] for key in ("spec.parameters", "spec.whitebox_signals"))
        assert all(key in tasks["dut_function_understanding"] for key in ("architecture", "special_units", "env_config_notes"))
        assert "guide_doc/env_analysis.md" in tasks["environment_debugging_iteration"]
        assert "formal_test/tests/test_Block_counterexample.py" in tasks["counterexample_python_testgen"]
        assert "planning.project_overview" in tasks[stage.name]
        if not skills:
            for token in ("ext/formal", "RunSkillScript", "update_", "首要行动", "{OUT}", "{DUT}"):
                assert token not in str(tasks)
        passed, diagnostic = stage.checker[0].do_check()
        assert not passed and "ReplaceStringInFile" in diagnostic["suggestion"]
        path = tmp_path / "formal_test/.formal_records.yaml"
        records = yaml.safe_load(path.read_text())
        records["planning"] = dict(project_overview="One-bit inverter", design_spec_analysis={},
            complexity={"state_space": "combinational"}, verification_scope={"included": ["b == ~a"]},
            strategy=["Prove both polarities"], deliverables=["SVA"],
            risks=[{"risk": "Vacuity", "mitigation": "Cover each input"}])
        edited = agent.get_tool_by_name("EditTextFile").invoke({
            "path": "formal_test/.formal_records.yaml", "content": yaml.safe_dump(records)})
        assert yaml.safe_load(path.read_text()) == records, edited
        manager.set_current_stage_journal("Planned inverter checks for both input values.")
        assert stage.checker[0].do_check()[0]
        assert "One-bit inverter" in (path.parent / "01_Block_verification_needs_and_plan.md").read_text()
        stage.refresh_reference_files()
        for name in stage.reference_files:
            agent.tool_read_text._run(path=name)
        assert all(stage.reference_files.values()), stage.reference_files
        result = manager.complete(timeout=20)
        if skills:
            assert not result.get("complete") and "SetSkillUsage" in str(result)
        else:
            assert result.get("complete"), str(result)
            stage = manager.get_current_stage()
            assert stage.name == "dut_function_understanding"
            for name in stage.reference_files:
                agent.tool_read_text._run(path=name)
            manager.set_current_stage_journal("Reviewed combinational inverter interface and architecture.")
            report = path.parent / "02_Block_basic_info.md"
            placeholder = report.read_bytes()
            basic = records["basic_info"] = dict(module_type="inverter", design_type="combinational", is_top=True,
                conclusion="The output is the inverse of the input.", parameters=[], parameter_impact=[],
                ports={"inputs": [dict(name="a", width=1, signal_type="data", desc="input")],
                       "outputs": [dict(name="b", width=1, signal_type="data", desc="inverse")]},
                clock_reset={"clock_count": 0, "clock_signal": "", "clock_type": "none", "cdc_note": "none",
                             "reset_signal": "", "reset_type": "none", "reset_init_state": "not applicable"},
                core_functions=["invert a"], correctness_requirements=["b == ~a"],
                special_units={"arithmetic": [], "storage": []},
                env_config_notes={"clock_constraints": [], "reset_sequence": "none", "input_constraints": []})
            path.write_text(yaml.safe_dump(records))
            result = manager.complete(timeout=20)
            assert not result.get("complete") and "basic_info.architecture" in str(result), result
            assert report.read_bytes() == placeholder
            from formal.skills.lib import formal_tools
            render = formal_tools._render_to_file
            monkeypatch.setattr(formal_tools, "_render_to_file", lambda *args: False)
            basic["architecture"] = {"ascii_diagram": "a -> NOT -> b", "datapath": "inverter", "control_logic": "none"}
            for invalid in (None, ["WIDTH"], [{"name": "WIDTH"}]):
                basic["parameters"] = invalid
                path.write_text(yaml.safe_dump(records))
                ok, diagnostic = stage.checker[0].do_check()
                assert not ok and "parameters" in str(diagnostic), diagnostic
            basic["parameters"] = [dict(name="WIDTH", default=1, range="1-8", desc="Width of the data path")]
            basic["clock_reset"]["clock_signal"] = "a"
            path.write_text(yaml.safe_dump(records))
            ok, diagnostic = stage.checker[0].do_check()
            assert not ok and "clock_count" in str(diagnostic)
            basic["clock_reset"]["clock_signal"] = ""
            path.write_text(yaml.safe_dump(records))
            report.write_text("old successful report")
            result = manager.complete(timeout=20)
            assert not result.get("complete") and "Could not render" in str(result), result
            monkeypatch.setattr(formal_tools, "_render_to_file", render)
            path.write_text(yaml.safe_dump(records))
            result = manager.complete(timeout=20)
            assert result.get("complete"), result
            assert "a -> NOT -> b" in report.read_text()
            assert "WIDTH" in report.read_text()
            assert not (tmp_path / ".ucagent/skills").exists()
    finally:
        host = RuntimeHost(agent)
        host.start()
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"


@pytest.mark.parametrize("level", ["fg", "fc", "ck"])
def test_spec_stages_require_both_exact_group_ids(tmp_path, monkeypatch, level):
    """Check mandatory groups on each live read, including edits after grouping."""
    from formal.checkers import FormalSpecJsonChecker

    monkeypatch.setenv("UCAGENT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("OUT", "formal_test")
    checker = FormalSpecJsonChecker("Block", check_level=level)
    path = tmp_path / "formal_test/.formal_records.yaml"
    path.parent.mkdir()
    groups = [dict(id=f"FG-{name}", functions=[dict(id=f"FC-{name}", check_points=[
        dict(id=f"CK-{name}", description="Legal input", style=style)])])
        for name, style in (("API", "Assume"), ("COVERAGE", "Cover"), ("LOGIC", "Comb"))]
    for group in groups[:2]:
        original = group["id"]
        group["id"] += "-OTHER"
        path.write_text(yaml.safe_dump(dict(dut="Block", spec=dict(function_groups=groups))))
        passed, result = checker.do_check()
        assert not passed and original in result["details"]
        group["id"] = original
    path.write_text(yaml.safe_dump(dict(dut="Block", spec=dict(function_groups=groups))))
    assert checker.do_check()[0]
    if level == "ck":
        assert "<FG-COVERAGE>" in Path(checker.paths.spec).read_text()


def test_formal_stages_render_from_installed_resources(tmp_path, monkeypatch):
    """Render actual SV and TCL before invoking a controlled proof boundary, rejecting stale outputs."""
    from formal.checkers import PropertyStructureChecker, ScriptGenerationChecker
    from formal.skills.lib import formal_tools

    monkeypatch.setenv('UCAGENT_WORKSPACE', str(tmp_path))
    monkeypatch.setenv('OUT', 'formal_test')
    rtl = tmp_path / 'Block/Block.sv'
    rtl.parent.mkdir()
    rtl.write_text('module Block(input logic a, output logic b); assign b = ~a; endmodule\n')
    properties = PropertyStructureChecker('Block')
    script = ScriptGenerationChecker('Block')
    paths = properties.paths
    records = Path(paths.records_yaml)
    records.parent.mkdir()
    groups = []
    records.write_text(yaml.safe_dump(dict(dut='Block', spec=dict(function_groups=groups))))
    assert not properties.do_check()[0]
    groups.append(dict(id='FG-INV', functions=[dict(id='FC-INV', check_points=[dict(
        id='CK-INV', description='Check inversion', style='Comb', sva_body='b == ~a;')])]))
    records.write_text(yaml.safe_dump(dict(dut='Block', spec=dict(function_groups=groups))))
    passed, diagnostic = properties.do_check()
    assert passed, diagnostic
    assert 'b == ~a;' in Path(paths.checker).read_text()
    assert '.b(b)' in Path(paths.wrapper).read_text()
    Path(paths.tcl).unlink()

    def stop_before_proof(tcl, *args, **kwargs):
        """Observe the generated script without claiming proof from a simulator."""
        assert 'read_design -top Block_wrapper' in Path(tcl).read_text()
        return {'success': False, 'error': 'proof not run'}

    monkeypatch.setattr('formal.checkers.formal.run_formal_verification', stop_before_proof)
    passed, diagnostic = script.do_check()
    assert not passed and 'proof not run' in diagnostic['details']
    render = formal_tools._render_to_file
    for failing in ('tests/checker.sv', 'tests/wrapper.sv', 'tests/formal.tcl'):
        monkeypatch.setattr(formal_tools, '_render_to_file',
                            lambda name, *args: name != failing and render(name, *args))
        for checker in (properties, script):
            passed, diagnostic = checker.do_check()
            assert not passed and 'Could not render' in diagnostic['error']
    rtl.unlink()
    assert 'module header' in properties.do_check()[1]['error']
