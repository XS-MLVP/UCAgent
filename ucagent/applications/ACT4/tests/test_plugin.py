"""Focused tests for the ACT4 plugin descriptor and its independent workflows."""

from dataclasses import replace
import importlib.metadata
from pathlib import Path
import tomllib

import pytest

from workflow_support import read_workflow

from ucagent_act4.checkers.act4_generation_completion_checker import ACT4GenerationCompletionChecker
from ucagent_act4.plugin import get_plugin
from ucagent_act4.run_config import resolve_run_config
from ucagent.core.plugins import (
    LoadedPlugin,
    collect_plugin_resources,
    configured_plugin_search_paths,
    create_plugin_checker_registry,
    load_plugin,
    PluginError,
    validate_plugin,
    validate_workflow_dependencies,
)
from ucagent import Config
from ucagent import VerifyAgent
from ucagent.interfaces.server.api_mcp import _collect_mcp_tools


def test_plugin_descriptor_and_resources_validate() -> None:
    """Validate the opt-in workflow and locate every declared resource root."""
    plugin = validate_plugin(get_plugin(), check_dependencies=False)
    assert plugin.name == "act4"
    assert plugin.workflows[0].name == "privileged-suite-generation"
    assert [w.name for w in plugin.workflows if w.manual_launch] == ["xiangshan-v3-handoff"]
    assert plugin.workflows[0].config_file.is_file()
    assert plugin.workflows[0].guide_doc_paths[0].is_dir()
    assert (plugin.workflows[0].guide_doc_paths[0] / "act4_privileged_suite_workflow_guide.md").is_file()

    loaded = LoadedPlugin(plugin, plugin.name, "test")
    assert collect_plugin_resources([loaded]) == ([], [])
    docs, skills = collect_plugin_resources([loaded], (loaded, plugin.workflows[0]))
    assert skills == [(plugin.name, plugin.root / 'skills')]
    assert docs == [plugin.workflows[0].guide_doc_paths[0]]
    handoff = next(item for item in plugin.workflows if item.name == 'xiangshan-v3-handoff')
    assert not collect_plugin_resources([loaded], (loaded, handoff))[1] and handoff.template_dir is None


def test_workflow_checker_arguments_construct_with_plugin_registry() -> None:
    """Construct all stage gates through the plugin's registered short names."""
    plugin = validate_plugin(get_plugin(), check_dependencies=False)
    workflow = plugin.workflows[0]
    config = read_workflow(workflow.config_file)
    registry = create_plugin_checker_registry(
        [LoadedPlugin(plugin, plugin.name, "test")]
    )

    assert len(config["stage"]) == 18
    assert config["stage"][0]["name"] == "prepare_resources"
    assert config["stage"][-1]["name"] == "generate_final_human_report"
    for stage in config["stage"]:
        for checker in stage["checker"]:
            checker_class = registry[checker["clss"]]
            checker_class(**{key: value.replace("{DUT}", "ExampleSuite") if isinstance(value, str) else value for key, value in checker["args"].items()}, cfg=config)


def test_workflow_checker_names_are_plugin_short_names() -> None:
    """Keep the workflow independent of file-based checker import paths."""
    workflow = Path(get_plugin().workflows[0].config_file)
    config = read_workflow(workflow)
    classes = {
        checker["clss"]
        for stage in config["stage"]
        for checker in stage["checker"]
    }
    assert classes == {
        "ACT4ReviewChecker",
        "ACT4GenerationReviewChecker",
        "ACT4GenerationRunChecker",
        "ACT4ReviewPackageChecker",
        "ACT4AIReviewChecker",
        "ACT4AssetChecker",
        "ACT4GenerationInputsChecker",
        "ACT4GenerationCompletionChecker",
        "ACT4AssetChecklistChecker",
        "ACT4NativeAssetsChecker",
        "ACT4NativeValidationChecker",
        "ACT4MutationChecker",
        "ACT4FileManifestChecker",
        "ACT4FinalReportChecker",
        "ACT4SwitchCapabilityChecker",
        "ACT4TestAssetChecker",
        "ACT4EnvironmentChecker",
        "ACT4ResourceChecker",
    }


def test_stages_reference_bundled_contracts() -> None:
    """Expose each gate's rules and the current artifact template before generation."""
    plugin = get_plugin()
    workflow = read_workflow(plugin.workflows[0].config_file)
    templates = [
        "privileged_coverpoints.md",
        "privileged_coverpoints.md",
        "privileged_vm_resource.md",
        "privileged_test_generator.md",
        "privileged_validation_handoff.md",
        "privileged_validation_handoff.md",
        "privileged_validation_handoff.md",
    ]
    asset_stages = [stage for stage in workflow["stage"][3:]
                    if stage["name"] not in {"prepare_environment", "prepare_generation_inputs", "review_audit", "review_repair", "validate_native_contribution", "validate_pr_mutations", "plan_missing_capabilities", "verify_completed_capabilities"}]
    for stage, template in zip(asset_stages, templates, strict=True):
        references = stage["reference_files"]
        assert f"guide_doc/design/{template}" in references
        for gate in stage["checker"]:
            checker = next(entry for entry in plugin.checkers if entry.__name__ == gate['clss'])
            guide_name = checker.__module__.rsplit('.', 1)[-1]
            assert f"guide_doc/act4_checker_guide/{guide_name}.md" in references
        for reference in references:
            if reference.startswith("guide_doc/"):
                assert (plugin.root / reference).is_file(), reference


@pytest.mark.parametrize("parent_search", [True, False])
def test_configured_search_path_finds_plugin(monkeypatch, parent_search) -> None:
    """Discover the actual manifest by ID from either a plugin root or its parent."""
    project_root = Path(__file__).resolve().parents[1]
    search_root = project_root.parent if parent_search else project_root
    config = Config({"plugin": {"search_paths": [str(search_root)]}})
    monkeypatch.setattr("ucagent.core.plugins._entry_points", lambda: ())
    loaded = load_plugin(
        "act4",
        search_paths=configured_plugin_search_paths(config),
    )
    assert Path(loaded.source) == project_root / "ucagent-plugin.toml"
    assert loaded.plugin.name == "act4"


@pytest.mark.parametrize("checker_class", get_plugin().checkers, ids=lambda item: item.__name__)
def test_registry_rejects_conflicts_without_global_mutation(monkeypatch, checker_class) -> None:
    """Keep every checker local and reject collisions with plugins and core exports."""
    import ucagent.core.checkers as core_checkers

    plugin = get_plugin()
    loaded = LoadedPlugin(plugin, plugin.name, "test")
    name = checker_class.__name__
    assert not hasattr(core_checkers, name)
    assert create_plugin_checker_registry([loaded])[name] is checker_class
    assert not hasattr(core_checkers, name)
    other = LoadedPlugin(replace(plugin, name="another-plugin"), "another-plugin", "test")
    with pytest.raises(PluginError, match="Duplicate plugin Checker name"):
        create_plugin_checker_registry([loaded, other])
    monkeypatch.setattr(core_checkers, name, checker_class, raising=False)
    with pytest.raises(PluginError, match="conflicts with a core Checker"):
        create_plugin_checker_registry([loaded])


@pytest.mark.parametrize(
    "version,compatible",
    [("0.9.1", False), ("3.0.0", True), ("4.0.0", False), ("2.0.0", False), ("2.5.0", False), ("2.6.0", True)],
)
def test_ucagent_compatibility_matches_verified_baseline(monkeypatch, version, compatible) -> None:
    """Require the core release exercised by the plugin's lifecycle tests."""
    monkeypatch.setattr("ucagent.core.plugins.__version__", version)
    monkeypatch.setattr("ucagent.core.plugins.SOURCE_TREE_RUNTIME", False)
    if compatible:
        validate_plugin(get_plugin(), check_dependencies=False)
    else:
        with pytest.raises(PluginError, match="requires UCAgent"):
            validate_plugin(get_plugin(), check_dependencies=False)


@pytest.mark.parametrize("dependency", ["PyYAML", "jsonschema"])
def test_missing_dependency_reports_requirement(monkeypatch, dependency) -> None:
    """Diagnose missing distribution metadata before activating checkers."""
    real_version = importlib.metadata.version

    def installed_version(name):
        """Hide one required distribution while keeping the rest of the environment available."""
        if name == dependency:
            raise importlib.metadata.PackageNotFoundError(name)
        return real_version(name)

    monkeypatch.setattr(importlib.metadata, "version", installed_version)
    with pytest.raises(PluginError, match=f"requires Python package {dependency}"):
        validate_plugin(get_plugin(), check_dependencies=True)


def test_workflow_startup_allows_environment_stage_to_prepare_tools(monkeypatch) -> None:
    """Do not reject workflows before their own preparation stage can inspect missing tools."""
    monkeypatch.setattr("ucagent.core.plugins.shutil.which", lambda executable: None)
    validate_plugin(get_plugin(), check_dependencies=True)
    plugin = get_plugin()
    for workflow in plugin.workflows:
        validate_workflow_dependencies(plugin.name, workflow)
        config = read_workflow(workflow.config_file)
        preparation_index = 2 if workflow.name == "xiangshan-v3-handoff" else 3
        assert config["stage"][preparation_index]["name"] == "prepare_environment"


def test_distribution_and_source_manifest_share_plugin_identity() -> None:
    """Require source loading and installed entry points to select one provider."""
    project_root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((project_root / "pyproject.toml").read_text())["project"]
    manifest = tomllib.loads((project_root / "ucagent-plugin.toml").read_text())
    plugin = get_plugin()
    assert plugin.name == manifest["name"]
    assert project["name"] == "ucagent-act4"
    assert manifest["entry"] == "ucagent_act4.plugin:get_plugin"
    assert plugin.root.name == "ucagent_act4"
    assert (plugin.root / "scripts/check_assets.py").is_file()
    assert (plugin.root / "scripts/handoff.py").is_file()
    assert project["entry-points"]["ucagent.plugins"][plugin.name] == manifest["entry"]
    assert project["version"] == plugin.version
    assert f"UCAgent{plugin.requires_ucagent}" in project["dependencies"]
    assert set(plugin.python_requirements) <= set(project["dependencies"])


@pytest.mark.parametrize("skill_enabled", [True, False])
@pytest.mark.parametrize("manual_setting", ["default", "environment", "override"])
@pytest.mark.parametrize("workflow_name", ["privileged-suite-generation", "unprivileged-suite-generation"])
def test_agent_starts_with_complete_workflow(
    tmp_path, monkeypatch, skill_enabled, manual_setting, workflow_name
) -> None:
    """Initialize actual stages with both Skill settings and resolved manual paths."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ACT4_MANUAL_ROOT", raising=False)
    loaded = load_plugin(str(Path(__file__).resolve().parents[1]))
    workflow = next(item for item in loaded.plugin.workflows if item.name == workflow_name)
    table = workflow_name == "unprivileged-suite-generation"
    suite = "Zba" if table else "Sstc"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    expected_manual = "riscv-isa-manual"
    overrides = [
        {"common.agent.backend.key_name": "blank"},
        {"skill.use_skill": skill_enabled},
        {"common.agent.langfuse.enable": False},
    ]
    if manual_setting != "default":
        monkeypatch.setenv("ACT4_MANUAL_ROOT", str(tmp_path / "external manual"))
        expected_manual = "riscv-isa-manual"
    if manual_setting == "override":
        expected_manual = str(tmp_path / "override manual")
    settings = resolve_run_config({"schema_version": 1, "suite": suite, "workflow": workflow_name,
        "workspace": str(workspace), "upstream": {"manual_root": expected_manual}}, tmp_path)
    overrides.append({"act4_run": settings})
    options = dict(
        workspace=str(workspace),
        dut_name=suite,
        output="act4_assets",
        workflow_config_file=str(workflow.config_file),
        applications=[f"{loaded.plugin.name}:{workflow.name}"],
        plugins=[loaded],
        template_context_factory=workflow.template_context_factory,
        plugin_guide_doc_paths=[str(path) for path in workflow.guide_doc_paths],
        cfg_override=overrides,
        no_embed_tools=True,
        no_history=True,
    )
    agent = VerifyAgent(**options)
    try:
        stages = agent.stage_manager.stages
        review_gates = [checker for stage in stages for checker in stage.checker
                        if type(checker).__name__ == 'ACT4GenerationReviewChecker']
        assert [checker.phase for checker in review_gates] == ['audit', 'repair', 'final']
        expected_stages, expected_checkers = (15, 27) if table else (18, 49)
        assert type(stages[-2].checker[0]).__name__ == 'ACT4MutationChecker'
        assert stages[-1].checker[-1].__class__.__name__ == 'ACT4ReviewPackageChecker'
        gates = [(type(item).__name__, getattr(item, 'phase', None)) for item in stages[-1].checker]
        assert gates.index(('ACT4GenerationRunChecker', 'final')) < gates.index(('ACT4ReviewPackageChecker', 'prepare'))
        assert gates.index(('ACT4ReviewPackageChecker', 'prepare')) < gates.index(('ACT4FinalReportChecker', None))
        assert gates[-1] == ('ACT4ReviewPackageChecker', 'publish')
        assert f'act4_assets/{suite}-expert-review.zip' in stages[-1].output_files
        assert len(stages) == expected_stages
        assert len([checker for stage in stages for checker in stage.checker]) == expected_checkers
        assert [checker.phase for stage in stages for checker in stage.checker if isinstance(checker, ACT4GenerationCompletionChecker)] == ["plan", "generated", "verify", "verify"]
        for stage in stages:
            for checker in stage.checker:
                assert isinstance(checker._cb_list, dict)
                assert checker.stage is stage
                assert checker.workspace == str(workspace)
                checker.on_init()
        manual_checker = next(stage.checker[0] for stage in stages if stage.name == "prepare_generation_inputs")
        assert manual_checker.manual_root == expected_manual
        assert agent.cfg.un_write_dirs == ["guide_doc", "act4-inputs", "act4-inputs-dependencies"]
        assert agent.cfg.write_dirs == ["act4_assets", "riscv-arch-test", "capabilities"]
        with pytest.raises(ValueError, match='Required workflow MCP tools.*EditTextFile'):
            _collect_mcp_tools(agent, no_file_ops=True)
        exposed = {tool.name: tool for tool in _collect_mcp_tools(agent, no_file_ops=False)}
        plan = f'act4_assets/intermediate/{suite}/review/isa-plan.yaml'
        (workspace / plan).parent.mkdir(parents=True, exist_ok=True)
        status_args = {'action': 'status', 'document': 'isa-plan'}
        assert 'EditTextFile' in exposed['ACT4ReviewDocument'].invoke(status_args)['next_action']
        early_update = exposed['ACT4ReviewDocument'].invoke({'action': 'update', 'document': 'isa-plan'})
        assert not early_update['ok'] and 'EditTextFile' in early_update['next_action']
        exposed['EditTextFile'].invoke({'path': plan, 'content': f'suite: {suite}\n'})
        assert (workspace / plan).read_text() == f'suite: {suite}\n'
        assert 'Call Check' in exposed['ACT4ReviewDocument'].invoke(status_args)['next_action']
        protected = 'act4-inputs/isa-plan.yaml'
        (workspace / protected).parent.mkdir(exist_ok=True)
        exposed['EditTextFile'].invoke({'path': protected, 'content': 'suite: Sstc\n'})
        assert not (workspace / protected).exists()
        assert agent.cfg.template == ("instruction_design" if table else "")
        assert [tool.name for tool in agent.tool_list_plugin] == ["ACT4ReviewDocument", "ACT4DeliveryPreflight", "ACT4Resources"]
        assert all(tool.generation for tool in agent.tool_list_plugin if tool.name == "ACT4Resources")
        assert f'"test_suite": "{suite}"' in agent.workflow_template_context["ACT4_SUITE_SCOPE"]
        assert "{ACT4_SUITE_SCOPE}" not in agent.cfg.mission.prompt.system
        assert f'"test_suite": "{suite}"' in agent.cfg.mission.prompt.system
        guide = workspace / "guide_doc"
        assert (guide / "act4_privileged_suite_workflow_guide.md").is_file()
        assert (guide / "design/README.md").is_file()
        assert (guide / "act4_asset_authoring_guide.md").is_file()
        assert (guide / "design/native_asset_design_example.md").is_file()
        for stage in agent.cfg.stage:
            for reference in stage.reference_files:
                if reference.startswith("guide_doc/"):
                    assert (workspace / reference).is_file(), reference
        assert not (guide / "dut_fixture.md").exists()
        assert not (workspace / "act4_assets/tests").exists()
        assert agent.cfg.skill.use_skill is skill_enabled
        assert agent.cfg.single.direct.max_stalled_rounds == 3
        input_task = "\n".join(next(stage.task for stage in agent.cfg.stage if stage.name == "prepare_generation_inputs"))
        assert "discover" in input_task and "extend" in input_task and "manual_exclusions" in input_task
        assert "Skill" not in input_task and ".ucagent/skills" not in input_task
        skill = 'ext/act4/rule-to-coverpoint'
        assert (workspace / '.ucagent/skills' / skill / 'SKILL.md').is_file() is skill_enabled
        assert [stage.name for stage in stages if skill in stage.skill_list] == (
            [('instruction_plan' if table else 'coverpoints file generation and testplan optimization')] if skill_enabled else [])
        if not skill_enabled:
            assert not (workspace / ".ucagent/skills").exists()
        report = workspace / f'act4_assets/intermediate/{suite}/reports/design_review.md'
        assert report.is_file() is table
        if table:
            assert f'# {suite} native asset design record' in report.read_text()
            gates = [checker for stage in stages for checker in stage.checker if type(checker).__name__ == 'ACT4DesignReviewChecker']
            assert len(gates) == 2 and all(not gate.do_check(is_complete=True)[0] for gate in gates)
            completed = (guide / 'design/native_asset_design_example.md').read_text()
            report.write_text(completed)
            assert all(gate.do_check(is_complete=True)[0] for gate in gates)
    finally:
        agent._startup_cleanup.close()
    if table and manual_setting == 'default':
        resumed = VerifyAgent(**options)
        try:
            assert report.read_text() == completed
        finally:
            resumed._startup_cleanup.close()


def configured_generation(workspace, output="act4_assets", manual="riscv-isa-manual"):
    """Create the same strict configuration consumed by the generation template hook."""
    settings = resolve_run_config({"schema_version": 1, "suite": "Sstc", "workflow": "privileged-suite-generation",
        "workspace": str(workspace), "output": output, "upstream": {"manual_root": manual}}, workspace.parent)
    return Config({"act4_run": settings, "template_overwrite": {"PROJECT": "act4_priv_suite_generate"}})


@pytest.mark.parametrize("manual", ["act4_assets/manual", "riscv-arch-test", "riscv-arch-test/spec", ".", ""])
def test_manual_cannot_overlap_generated_assets(tmp_path, manual) -> None:
    """Reject manual sources inside the writable generation workspace."""
    with pytest.raises((PluginError, ValueError)):
        configured_generation(tmp_path, manual=str(tmp_path / manual) if manual else "")


@pytest.mark.parametrize("output", ["../outside", ".", "", "/tmp/act4-output", "riscv-arch-test", "riscv-arch-test/out"])
def test_output_must_stay_inside_workspace(tmp_path, output) -> None:
    """Reject outputs that escape or replace the task workspace."""
    with pytest.raises((PluginError, ValueError)):
        configured_generation(tmp_path, output=output)


@pytest.mark.parametrize("target", ["output", "act4"])
def test_writable_directory_symlinks_cannot_escape_workspace(tmp_path, target) -> None:
    """Validate resolved destinations before copying guides or generating files."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    name = "act4_assets" if target == "output" else "riscv-arch-test"
    (workspace / name).symlink_to(outside, target_is_directory=True)
    with pytest.raises((PluginError, ValueError)):
        config = configured_generation(workspace)
        get_plugin().workflows[0].template_context_factory(config, {"WORKSPACE": str(workspace), "OUT": "act4_assets", "DUT": "Sstc"})


@pytest.mark.parametrize("manual", ["riscv-isa-manual", "external manual"])
def test_separate_output_and_readonly_manual_are_allowed(tmp_path, manual) -> None:
    """Keep nested outputs and external read-only specification inputs supported."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    setting = str(tmp_path / manual) if manual == "external manual" else manual
    config = configured_generation(workspace, "generated/act4_assets", setting)
    context = get_plugin().workflows[0].template_context_factory(config, {"WORKSPACE": str(workspace), "OUT": "generated/act4_assets", "DUT": "Sstc"})
    assert '"test_suite": "Sstc"' in context["ACT4_SUITE_SCOPE"]
