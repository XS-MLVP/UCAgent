"""Exercise real UCAgent configuration, resources, tools and skill-independent stage gates."""

from importlib import import_module
from importlib.resources import files
from pathlib import Path
import re
import json
import site
import subprocess
import sys
import tomllib

import pytest
import yaml
from packaging.requirements import Requirement

from toffee_ut.verification_report.summary import summarize
from toffee_ut.simulation.native_coverage import configured_thresholds
from toffee_ut.plugin import get_plugin
from toffee_ut.tools import BuildToffeeDUT, CoverageInfo, RunToffee, UTProject, UTBatchWrite
from toffee_ut.tools.wave_info import WaveInfo
from toffee_ut.workspace.spec_sources import capture_source_documents, record_source_documents
from ucagent import VerifyAgent
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin, load_plugin, validate_plugin
from ucagent.core.tools.skill import _scan_skills
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.runtime.host import RuntimeHost
from ucagent.util.config import Config, _merge_config_file


ROOT = Path(__file__).resolve().parents[1]


def test_offline_cli_loads_rules_independently_of_ucagent_checkers(tmp_path):
    """Reading the audit catalog must not load agent adapters until a caller asks for a Checker."""
    script = """
import sys
sys.path.insert(0, sys.argv[1])
import toffee_ut.cli
from toffee_ut import checkers
from toffee_ut.checkers.project_audit import StageCheckContext
from toffee_ut.checkers.rules import stage_rule
assert callable(stage_rule('plan'))
from ucagent.util.config import Config
for cfg in (None, Config({'runtime_options': {}})):
    StageCheckContext.from_config('.', 'project', 'Block', 'fixture', cfg)
    assert 'toffee_ut.tools' not in sys.modules
assert 'toffee_ut.checkers.phases' not in sys.modules
assert 'ucagent.core.checkers.base' not in sys.modules
assert set(checkers.__all__) <= set(dir(checkers))
from toffee_ut.checkers import ToffeeUTChecker
from toffee_ut.checkers.phases import ToffeeUTChecker as defined_checker
assert ToffeeUTChecker is defined_checker
"""
    subprocess.run([sys.executable, '-B', '-c', script, str(ROOT / 'src')], cwd=tmp_path, check=True)


def test_bundled_plugin_accepts_the_installed_v3_host(monkeypatch):
    """The wheel must load its own default workflow after the breaking API release."""
    from ucagent.core.plugins import PluginError

    monkeypatch.setattr("ucagent.core.plugins.SOURCE_TREE_RUNTIME", False)
    monkeypatch.setattr("ucagent.core.plugins.__version__", "3.0.0")
    validate_plugin(get_plugin(), check_dependencies=False)
    monkeypatch.setattr("ucagent.core.plugins.__version__", "4.0.0")
    with pytest.raises(PluginError, match="requires UCAgent"):
        validate_plugin(get_plugin(), check_dependencies=False)


def test_workflow_selectors_resolve_to_their_own_entry_and_stage_file():
    """Keep every selectable workflow paired with its own preparation, stages and resources."""
    from toffee_ut.incremental.lifecycle import stage_incremental_sources
    from toffee_ut.workflows.bug_review import prepare_review_workspace, validate_review_source
    from toffee_ut.workspace.launch_inputs import validate_launch_source
    from toffee_ut.workspace.source_staging import prepare_toffee_workspace

    plugin = validate_plugin(get_plugin())
    assert plugin.default_workflow_name == 'ut'
    assert [w.name for w in plugin.workflows] == ['ut', 'review', 'fix', 'adopt', 'bug_review',
                                                 'incremental']
    preparation = {'ut': prepare_toffee_workspace, 'bug_review': prepare_review_workspace,
                   'incremental': stage_incremental_sources}
    validators = {'ut': validate_launch_source, 'bug_review': validate_review_source}
    for workflow in plugin.workflows:
        entry = import_module(f'toffee_ut.workflows.{workflow.name}')
        assert workflow.template_context_factory is entry.prepare_context
        assert workflow.config_file == Path(entry.__file__).with_suffix('.yaml')
        assert workflow.guide_doc_paths == (plugin.root / 'guide_doc',)
        assert workflow.skill_paths == ((plugin.root / 'skills',) if workflow.name in {'ut', 'adopt'} else ())
        assert workflow.prepare_workspace is preparation.get(workflow.name)
        assert workflow.validate_launch_source is validators.get(workflow.name)


def test_descriptor_manifest_packaging_and_mcp_contracts(tmp_path):
    """Local/installed discovery use one public descriptor and Pydantic tool schemas."""
    plugin = validate_plugin(get_plugin())
    assert load_plugin(str(ROOT)).plugin.name == plugin.name == "toffee-ut"
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    manifest = tomllib.loads((ROOT / "ucagent-plugin.toml").read_text())
    assert metadata["entry-points"]["ucagent.plugins"][plugin.name] == manifest["entry"]
    assert metadata["version"] == plugin.version
    from toffee_ut.waveforms.readers import READER_VERSIONS
    required = {item.name for item in map(Requirement, [*metadata['dependencies'], *plugin.python_requirements])}
    assert required.isdisjoint(READER_VERSIONS)
    installed = {item.name: item.specifier for item in map(Requirement, (ROOT / 'requirements.txt').read_text().splitlines())}
    for name, version in READER_VERSIONS.items():
        extra = {item.name: item.specifier for item in map(Requirement, metadata['optional-dependencies'][name])}
        assert installed[name] == extra[name] == version
    cfg = Config({"runtime_options": {}, "write_dirs": ["ut_project"], "un_write_dirs": []})
    for cls in (UTProject, BuildToffeeDUT, WaveInfo, CoverageInfo, UTBatchWrite):
        tool = cls(workspace=str(tmp_path), project="ut_project", dut="Block", cfg=cfg)
        schema = to_mcp_tool(tool).parameters
        assert schema["additionalProperties"] is False
    assert to_mcp_tool(RunToffee()).parameters["additionalProperties"] is False


def test_precompiled_simulator_requires_unambiguous_selection(tmp_path, monkeypatch):
    """Never default a supplied unclassified package to Verilator or import it."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    package = tmp_path / 'compiled'
    package.mkdir()
    entry = package / '__init__.py'
    entry.write_text("raise AssertionError()\nclass Other:\n    SIMULATOR = 'vcs'\nclass DUTBlock: pass\n")
    options = {'runtime_options.ut_dut_package': 'compiled'}
    def resolve():
        """Resolve the real workflow with the staged native package."""
        return resolve_task_configuration(str(tmp_path), 'Block', plugins=[LoadedPlugin(get_plugin(), 'toffee-ut', 'test')],
                                          applications=['toffee-ut:ut'], cfg_override=[options])
    with pytest.raises(ValueError, match='ut_simulator'):
        resolve()
    options['runtime_options.ut_native_build_recipe'] = {'source_file': 'inputs/Block.sv'}
    with pytest.raises(ValueError, match='ut_simulator'):
        resolve()
    options['runtime_options.ut_native_build_recipe']['simulator'] = 'vcs'
    assert resolve().cfg.runtime_options.ut_simulator == 'vcs'
    del options['runtime_options.ut_native_build_recipe']
    options['runtime_options.ut_simulator'] = 'uvs'
    result = resolve()
    assert '已提供' in result.template_context['UT_NATIVE_BUILD_GUIDANCE']
    assert result.cfg.runtime_options.ut_line_coverage is False
    entry.write_text("class DUTBlock:\n    SIMULATOR: str = 'gsim'\n")
    with pytest.raises(ValueError, match='disagree'):
        resolve()
    del options['runtime_options.ut_simulator']
    assert resolve().cfg.runtime_options.ut_simulator == 'gsim'


@pytest.mark.parametrize("documents", [True, False])
@pytest.mark.parametrize("skills", [True, False])
def test_document_route_and_skill_toggle_render_one_common_workflow(tmp_path, monkeypatch, documents, skills):
    """Both input modes retain every original top-level stage and separate substage."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    if documents:
        path = tmp_path / "Block_Doc/spec.md"
        path.parent.mkdir()
        path.write_text("Independent supplied contract\n")
    loaded = LoadedPlugin(get_plugin(), "toffee-ut", "test")
    result = resolve_task_configuration(str(tmp_path), "Block", plugins=[loaded], applications=["toffee-ut:ut"],
                                        cfg_override=[{"skill.enabled": skills}])
    stages = {stage.name: stage for stage in result.cfg.stage}
    available = {f"ext/toffee-ut/{path.parent.name}" for path in (ROOT / "src/toffee_ut/skills").rglob("SKILL.md")}
    available.add('ext/toffee-ut/toffee')
    assert set(result.cfg.skill.general_skill_list) == available
    original = [
        "requirement_analysis_and_planning", "dut_function_understanding",
        "functional_specification_analysis", "functional_specification_refine",
        "static_bug_analysis", "dut_wrapper_implementation",
        "coverage_model_implementation", "test_environment_implementation",
        "basic_api_implementation", "reference_model_implementation",
        "reference_model_fixture_imp", "basic_api_functional_test",
        "create_test_case_templates", "comprehensive_verification_and_bug_analysis",
        "refine_test_cases_based_on_functional_points", "static_bug_validation",
        "generate_random_test_cases", "line_coverage_analysis_and_improvement",
        "verification_review_and_summary", "record_and_report_bugs",
    ]
    assert list(stages) == original + ['follow_up_failed_cases']
    assert stages['follow_up_failed_cases'].skip
    workflow = _merge_config_file(
        Config(), ROOT / "src/toffee_ut/workflows/ut.yaml", []
    ).as_dict()
    def stage_names(items):
        """Yield every nested name to detect missing or silently merged stages."""
        for item in items:
            yield item.name
            yield from stage_names(item.get_value("stage", []))
    def declared_names(items):
        """Yield the current workflow's declared IDs in order."""
        for item in items:
            yield item["name"]
            yield from declared_names(item.get("stage", []))
    assert list(stage_names(result.cfg.stage)) == list(declared_names(workflow["stage"]))
    assert result.cfg.get_value("runtime_options.ut_document_mode") == ("provided" if documents else "derive")
    assert result.template_context["DESIGN_SPEC"] == "ut_project/docs/spec/design/Block.md"
    assert result.cfg.manager_tools == ["RunToffee"]
    assert result.cfg.runtime_options.ut_line_coverage is True
    assert configured_thresholds(result.cfg) == "default"
    assert not stages["line_coverage_analysis_and_improvement"].skip
    prompt = result.cfg.mission.prompt.system
    assert "新增、删除、修改及受影响依赖" in prompt
    assert "预期变化、不得退化项和仍未知的范围" in prompt
    assert 'UTProject(action="runs")' in prompt and "定向更新 delta" in prompt
    assert 'UTProject(action="api", symbols=' in prompt
    assert 'UTProject(action="api", topic="index")' in prompt
    assert 'guide_doc/ut_environment.md' in prompt and 'guide_doc/ut_coverage.md' in prompt
    assert "同一证据引用同一原件" in prompt
    assert "不逐轮另存副本" in prompt
    assert "失败证据和已交付报告不可覆盖或删除" in prompt
    assert "保留旧报告和旧审阅的历史副本" not in prompt
    def all_stages(items):
        """Yield all configured stage nodes for scoped Skill and checker assertions."""
        for item in items:
            yield item
            yield from all_stages(item.get_value("stage", []))
    from toffee_ut.checkers import ToffeeUTBatchChecker, ToffeeUTChecker
    from toffee_ut.checkers.rules import PHASE_MODULE, stage_rule
    from toffee_ut.tools import ProjectArgs
    registered = {cls.__name__: cls for cls in loaded.plugin.checkers}
    assert set(ProjectArgs.model_json_schema()['properties']['phase']['enum']) == set(PHASE_MODULE)
    for stage in all_stages(result.cfg.stage):
        if stage.name in {'bundle_wrapper_design', 'env_fixture_implementation', 'basic_api_implementation',
                          'basic_api_functional_test', 'coverage_group_creation', 'coverage_point_implementation'}:
            assert stage.skill_list[0] == 'ext/toffee-ut/toffee'
        checkers = stage.checker if stage.has_attr("checker") else []
        for row in checkers:
            if row.clss == "HumanChecker":
                continue
            cls = registered[row.clss]
            if issubclass(cls, ToffeeUTChecker):
                assert cls is not ToffeeUTChecker
                assert row.args.phase in cls.accepted_phases
                assert callable(stage_rule(row.args.phase))
                if issubclass(cls, ToffeeUTBatchChecker):
                    action, guide = cls.phase_actions[row.args.phase]
                    assert action and guide in stage.reference_files
        if stage.has_attr("skill_list"):
            assert stage.force_use_skill is False
            assert set(stage.skill_list) <= available
    assert not (tmp_path / "ut_project").exists()


@pytest.mark.parametrize("key,value", [("ut_workers", False), ("ut_timeout", 0), ("ut_timeout", 3601), ("ut_documents", "spec.md"),
                                      ("ut_rtl_dirs", [1]), ("ut_document_mode", "guess"), ("ut_dut_package", 1),
                                      ("ut_run_seed", 0), ("ut_run_seed", 2147483648), ("ut_run_seed", True),
                                      ("ut_waveform_readers", {"vcd": []}),
                                      ("ut_waveform_readers", {"fst": ["wavekit", "wavekit"]}),
                                      ("ut_native_coverage_thresholds", {"line": True}),
                                      ("ut_native_coverage_thresholds", {"line": 101}),
                                      ("ut_native_coverage_thresholds", {"toggle": "98"}),
                                      ("ut_native_coverage_thresholds", {"functional": 90})])
def test_invalid_runtime_options_fail_before_agent_construction(tmp_path, monkeypatch, key, value):
    """Bad positive-int/path/routing options fail at the workflow boundary, not mid-run."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    loaded = LoadedPlugin(get_plugin(), "toffee-ut", "test")
    # Core template validation rejects non-string list members before the
    # workflow factory runs; other invalid options reach the plugin's gate.
    with pytest.raises((ValueError, AssertionError)):
        resolve_task_configuration(str(tmp_path), "Block", plugins=[loaded], applications=["toffee-ut:ut"],
                                    cfg_override=[{f"runtime_options.{key}": value}])


@pytest.mark.parametrize("seed, native, thresholds", [
    (None, True, None), (1, False, "default"),
    (2147483647, True, {"line": 95.5, "branch": 90, "toggle": 0}),
])
def test_valid_run_options_are_preserved(tmp_path, monkeypatch, seed, native, thresholds):
    """Resolve seed bounds and optional native coverage targets through the normal workflow loader."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    loaded = LoadedPlugin(get_plugin(), "toffee-ut", "test")
    result = resolve_task_configuration(str(tmp_path), "Block", plugins=[loaded], applications=["toffee-ut:ut"],
                                        cfg_override=[{"runtime_options.ut_run_seed": seed,
                                                       "runtime_options.ut_waveform_readers": {"fst": ["wavekit"]},
                                                       "runtime_options.ut_line_coverage": native,
                                                       "runtime_options.ut_native_coverage_thresholds": thresholds}])
    assert result.cfg.runtime_options.ut_run_seed == seed
    assert result.cfg.runtime_options.ut_waveform_readers.as_dict() == {'fst': ['wavekit']}
    expected = (thresholds or {}) if native else {}
    assert configured_thresholds(result.cfg) == expected


def test_reopened_workflow_does_not_map_its_own_design_spec(tmp_path, monkeypatch):
    """A previously inventoried, filled-in design contract does not enable source line mapping."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    design = tmp_path / "ut_project/docs/spec/design/Block.md"
    design.parent.mkdir(parents=True)
    design.write_text("# Maintained design specification\n")
    inventory = tmp_path / "ut_project/results/input_inventory.json"
    inventory.parent.mkdir()
    from toffee_ut.workspace.project_setup import inspect_inputs
    saved = json.dumps(inspect_inputs(tmp_path, "Block", documents=[design.relative_to(tmp_path).as_posix()]))
    inventory.write_text(saved)
    loaded = LoadedPlugin(get_plugin(), "toffee-ut", "test")
    result = resolve_task_configuration(str(tmp_path), "Block", plugins=[loaded], applications=["toffee-ut:ut"])
    specification = next(stage for stage in result.cfg.stage if stage.name == "functional_specification_analysis")
    review = next(stage for stage in specification.stage if stage.name == "functional_source_review")
    mapping, checks = review.stage
    assert mapping.skip and checks.checker[0].args.phase == "specification_review"
    assert result.cfg.runtime_options.ut_document_mode == "derive"
    assert inventory.read_text() == saved


@pytest.mark.parametrize("skills", [True, False])
def test_model_free_agent_requires_real_stage_artifacts_with_or_without_skills(
        project, checked_evidence, monkeypatch, skills, contract_writer):
    """Stage traversal rejects synthetic PASS when behavior-group evidence is absent."""
    monkeypatch.chdir(project)
    # Isolate UCAgent config, not the interpreter's existing user installation.
    if site.ENABLE_USER_SITE and site.USER_BASE:
        monkeypatch.setenv("PYTHONUSERBASE", site.USER_BASE)
    monkeypatch.setenv("HOME", str(project / "home"))
    agent = VerifyAgent(workspace=str(project), dut_name="Block", output="ut_project",
        plugins=[LoadedPlugin(get_plugin(), "toffee-ut", "test")], applications=["toffee-ut:ut"],
        cfg_override=[{"common.agent.backend.key_name": "langchain"}, {"skill.enabled": skills}, {"common.agent.langfuse.enable": False},
                      {"runtime_options.ut_rtl_dirs": ["inputs/Block.sv"]},
                      {"runtime_options.ut_simulator": "verilator"},
                      {"runtime_options.ut_documents": ["inputs/interface.md"]},
                      {"vmanager.llm_suggestion.check_fail_refinement.enable": False},
                      {"vmanager.llm_suggestion.check_pass_refinement.enable": False}],
        no_embed_tools=True, no_history=True)
    try:
        stages = {stage.name: stage for stage in agent.stage_manager.stages}
        coverage_tasks = "\n".join(stages["line_coverage_analysis_and_improvement"].task_info()["description"])
        assert 'lemma_view="all"' in coverage_tasks
        assert 'lemma + target' in '\n'.join(stages['check_point_design'].task())
        assert 'lemma_view="all"' in '\n'.join(stages['refine_test_cases_based_on_functional_points'].task())
        assert '解码前' in '\n'.join(stages['evaluate_env_fixture'].task())
        assert '@pytest.mark.parametrize' in '\n'.join(stages['create_test_case_templates'].task())
        batch = '\n'.join(stages['test_case_implementation_in_batch'].task())
        assert '最终入参' in batch and '同一次响应快照' in batch
        random_tasks = '\n'.join(stages['generate_random_test_cases'].task())
        assert '独立随机向量' in random_tasks and '一例一条序列' in random_tasks
        assert '单偏差反例' in '\n'.join(stages['refine_test_cases_based_on_functional_points'].task())
        assert "同类缺口合批" in coverage_tasks
        assert "划定涉及的构建和 RTL 行范围" in coverage_tasks
        assert "补用例默认用 RunToffee(targets=[精确节点])" in coverage_tasks
        assert 'CoverageInfo(view="delta", run=...)' in coverage_tasks
        assert "VCS 用 RunToffee() 获取新全量" in coverage_tasks
        assert "继续处理必验缺口及未达目标的指标" in coverage_tasks
        assert "不必等覆盖或审阅阶段先通过" in coverage_tasks
        assert "可选提交 coverage_batch" in coverage_tasks
        assert "不阻止全量运行" in coverage_tasks
        assert "审阅只复核变动和受影响条目" in coverage_tasks
        assert "{OUT}" not in coverage_tasks and "{DUT}" not in coverage_tasks
        full_tasks = "\n".join(stages["comprehensive_verification_and_bug_analysis"].task())
        assert "完整选择" in full_tasks and "复用已有的完整运行" in full_tasks
        assert (project / "guide_doc/ut_contracts.md").is_file()
        assert (project / "guide_doc/ut_methods.md").is_file()
        skill_root = project / ".ucagent/skills"
        available = {f"ext/toffee-ut/{path.parent.name}" for path in (ROOT / "src/toffee_ut/skills").rglob("SKILL.md")}
        if skills:
            available.add('ext/toffee-ut/toffee')
            official = skill_root / 'ext/toffee-ut/toffee/SKILL.md'
            assert official.read_bytes() == (files('toffee') / 'skills/toffee/SKILL.md').read_bytes()
            assert not (official.parent / 'references').exists()
            assert 'ext/toffee-ut/toffee/SKILL.md' in agent.get_tool_by_name('ListSkill').invoke({})
            assert {entry["name"] for entry in _scan_skills(str(project))} == available
            source = ROOT / "src/toffee_ut/skills"
            for path in source.rglob("*"):
                if path.is_file():
                    assert (skill_root / "ext/toffee-ut" / path.relative_to(source)).read_bytes() == path.read_bytes()
        else:
            assert not skill_root.exists()
        assert [tool.name for tool in agent.stage_manager.plugin_manager_tools] == ["RunToffee"]
        full_index = agent.get_tool_by_name('UTProject').invoke({'action': 'lemmas', 'lemma_view': 'all'})
        assert 'L-FSM-SAFE-RECOV-01' in full_index['lemma_ids']
        api = agent.get_tool_by_name("UTProject").invoke({"action": "api", "symbols": ["Bundle.sample"]})
        assert api["ok"] and "BundleValue" in api["signatures"]["Bundle.sample"]["signature"]
        if "index" in api["references"]:
            official = agent.get_tool_by_name("UTProject").invoke({"action": "api", "topic": "index"})
            assert official["ok"] and official["source"] == "skills/toffee/SKILL.md"
            assert official["sources"]["ports"] == "docs/zh/guides/data.md"
            assert "CombStable" in official["content"]
        inspected = agent.get_tool_by_name("UTProject")._run("inspect")
        assert inspected["ok"], inspected
        assert agent.get_tool_by_name("UTProject")._run("scaffold")["ok"]
        assert (project / "guide_doc/ut_batch_writing.md").is_file()
        batch = agent.get_tool_by_name("UTBatchWrite")
        request = {"kind": "stage_evidence", "updates": [{"section": "reviews.review", "fields": {
            "source": "inputs/interface.md", "observation": "Authoring test only; no hardware acceptance",
            "next_action": "Continue stage validation"}}]}
        preview = batch.invoke(request)
        assert preview["ok"], preview
        written = batch.invoke({**request, "action": "apply", "expected_sha256": preview["current_sha256"]})
        assert written["ok"] and written["written"], written
        if not skills:
            assert not skill_root.exists()
        # This real tool call still runs pure Python only. Typed native audit
        # inputs above are separate and never become claimed simulation output.
        run = agent.get_tool_by_name("RunToffee")._run(seed=23)
        assert run["ok"] and run["tests"] == {"PASS": 1}, run
        summarize(project, "Block", "ut_project")
        completed = []
        for _ in range(2):
            stage = agent.stage_manager.get_current_stage()
            assert all("{DESIGN_SPEC}" not in task and "{TB}" not in task for task in stage.task())
            if not skills:
                assert "skill_list" not in stage.task_info()
                assert not skill_root.exists()
            else:
                listing = agent.get_tool_by_name("ListSkill")._run()
                listed = set(re.findall(r"Skill Name: ([^\s]+)", listing))
                assert listed == available
                assert "pending/" not in listing
            stage.set_reference_file_status({name: "Readed" for name in stage.reference_files})
            agent.stage_manager.set_current_stage_journal("Typed fixture contract gate verified; no hardware run claimed.")
            result = agent.stage_manager.complete(timeout=20)
            assert result.get("complete"), result
            completed.append(stage.name)
        assert completed == ["requirement_analysis_and_planning", "dut_function_understanding"]
        from toffee_ut.workspace.specifications import read_spec
        path = project / 'ut_project/docs/spec/design/Block.md'
        design = read_spec(path, 'design', 'Block')
        del design['behavior_groups']
        contract_writer(path, design)
        stage = agent.stage_manager.get_current_stage()
        assert stage.name == "dut_function_grouping"
        stage.set_reference_file_status({name: "Readed" for name in stage.reference_files})
        agent.stage_manager.set_current_stage_journal("Synthetic execution is not behavior group evidence.")
        failed = agent.stage_manager.complete(timeout=20)
        assert not failed.get("complete") and "behavior_groups" in str(failed)
    finally:
        host = RuntimeHost(agent)
        host.start()
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"


def test_runtime_markdown_heading_spacing_and_skill_metadata():
    """Guides, rendered template text and optional method files obey the maintained format."""
    package = ROOT / "src/toffee_ut"
    files = [*(package / "guide_doc").glob("*.md"), *(package / "skills").rglob("*.md"),
             *(package / "templates").rglob("*.md.j2")]
    for path in files:
        lines = path.read_text().splitlines()
        for index, line in enumerate(lines):
            if re.match(r"^#{1,6} ", line):
                assert index and not lines[index - 1].strip(), (path, index + 1)
                assert index + 1 < len(lines) and not lines[index + 1].strip(), (path, index + 1)
        if path.name == "SKILL.md":
            meta = yaml.safe_load(path.read_text().split("---", 2)[1])
            assert meta["name"] == path.parent.name and meta["description"]


def test_root_project_can_be_scaffolded_without_a_root_template_target(tmp_path, monkeypatch):
    """Explicit --output . uses per-file automation and a bounded root write footprint."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    loaded = LoadedPlugin(get_plugin(), "toffee-ut", "test")
    prepared = resolve_task_configuration(str(tmp_path), "Block", output=".", plugins=[loaded],
                                          applications=["toffee-ut:ut"])
    tool = UTProject(workspace=str(tmp_path), project=".", dut="Block", cfg=prepared.cfg)
    assert prepared.template_dir is None
    assert tool._run("scaffold")["ok"]
    assert (tmp_path / "toffee.toml").is_file() and (tmp_path / 'tests').is_dir()
    assert not (tmp_path / 'conftest.py').exists()
    assert not (tmp_path / "ut_project").exists()
    assert ".ucagent" not in prepared.cfg.write_dirs and "inputs" not in prepared.cfg.write_dirs


def test_guide_examples_obey_the_actual_contract_parser(tmp_path, checked_evidence, project):
    """Complete maintained guide examples are executable contract fixtures rather than fragments."""
    from toffee_ut.workspace.specifications import read_spec, validate_lemma_dispositions
    from toffee_ut.checkers.project_audit import audit_project
    from toffee_ut.failure_review.report_documents import parse_case_submission, validate_case_links
    from toffee_ut.workspace.project_setup import scaffold
    package = ROOT / "src/toffee_ut"
    guide = (package / "guide_doc/ut_contracts.md").read_text()
    extended = read_spec(package / 'guide_doc/ut_contracts.md', 'design', 'QueueExt')
    assert validate_lemma_dispositions(extended)['WAIVED'] == 1
    examples = re.findall(r"````markdown\n(.*?)^````$", guide, re.M | re.S)
    assert len(examples) == 2
    workspace = tmp_path / "guide_workspace"
    (workspace / "inputs").mkdir(parents=True)
    (workspace / "inputs/queue-interface.md").write_text("Independent interface contract input for example parsing.\n")
    scaffold(workspace, "Queue")
    (workspace / "ut_project/docs/spec/design/Queue.md").write_text(examples[0])
    (workspace / "ut_project/docs/spec/verification/Queue.md").write_text(examples[1])
    record_source_documents(workspace, "Queue", "ut_project", capture_source_documents(
        workspace, "Queue", "ut_project", ["inputs/queue-interface.md"]))
    assert audit_project(workspace, "Queue", phase="plan")["ok"]
    assert audit_project(workspace, 'Queue', phase='refine')['ok']
    results = (package / "guide_doc/ut_results.md").read_text()
    issue, report = re.findall(r"````markdown\n(.*?)^````$", results, re.M | re.S)
    reader, binding = parse_case_submission(issue)
    assert binding['classification'] == 'unconfirmed' and '## 机器关联' not in reader
    validate_case_links(reader, {'report.md', 'original.log'}, 'original.log')
    wave_guide = (package / "guide_doc/ut_waveform.md").read_text()
    confirmed, = re.findall(r"````markdown\n(.*?)^````$", wave_guide, re.M | re.S)
    reader, rtl = parse_case_submission(confirmed)
    validate_case_links(reader, {'report.md', 'original.log', 'waveform-BUG-002-CASE-001-恢复出队时重复交付旧条目.fst'}, 'original.log')
    observation, = rtl["waveform_evidence"]
    assert rtl["classification"] == "rtl" and rtl["nodeids"] == [observation["nodeid"]]
    assert set(observation) == {"nodeid", "waveform", "begin_time", "end_time", "at_time", "signal_groups", "values", "analysis"}
    assert observation['begin_time'] <= observation['at_time'] < observation['end_time']
    assert {name for group in observation["signal_groups"].values() for name in group} == set(observation["values"])
    assert all(isinstance(bits, str) and re.fullmatch("[01xz]+", bits) for bits in observation["values"].values())
    data = summarize(project, "Block", "ut_project")
    assert "(delivery-summary.json)" in report and "```json" not in report
    assert json.loads((project / "ut_project/docs/delivery-summary.json").read_text()) == data
