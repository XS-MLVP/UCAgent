"""UCAgent plugin provider for DesignWithPPA."""

from pathlib import Path

from ucagent import (
    CommandRequirement,
    Plugin,
    PluginContext,
    PluginWorkflow,
)
from ._distribution import REQUIRES_UCAGENT, __version__
from .managed_testing import RunDesignTests
from .ppa import AnalyzePPA, resolve_ppa_config
from .consistency import RunDesignConsistency
from .rtl import build_rtl_template_context
from .repo.checkers import RepoModuleChecker
from .repo.common import repository_source
from .repo.tools import RunRepoValidation
from .checkers import (
    DesignAllPassBatchTestsChecker,
    DesignArchitectureChecker,
    DesignCoverageGroupBatchChecker,
    DesignCoverageStructureChecker,
    DesignDocumentationSyncChecker,
    DesignFinalDeliveryChecker,
    DesignFunctionalContractChecker,
    DesignInputContractChecker,
    DesignLineMapReferenceChecker,
    DesignMarkdownFileFormatChecker,
    DesignObservationContractChecker,
    DesignObservationInstrumentationChecker,
    DesignDutApiChecker,
    DesignLabelStructureChecker,
    DesignPythonAllPassChecker,
    DesignRandomTestCasesChecker,
    DesignRefineTestCasesChecker,
    DesignLabelStructureRefineChecker,
    DesignSpecLineMapBatchChecker,
    DesignTestTemplateChecker,
    PPABaseCharacterizationChecker,
    PPABestVersionChecker,
    PPACandidateOptimizationChecker,
    PPAResultArtifactsChecker,
    PerformanceArtifactChecker,
    PerformanceContractChecker,
    PerformanceTestContractChecker,
    PythonAdapterContractChecker,
    PythonEnvFixtureContractChecker,
    PythonExecutableSpecChecker,
    PythonReferenceContractChecker,
    RTLBackendBuildChecker,
    RTLLineCoverageChecker,
    PythonReferenceRegressionChecker,
    RTLAllPassRegressionChecker,
    RTLSourceEvidenceChecker,
)


def _case_prefix(source, dut_name, selected):
    """Find the only case README among the files the operator actually selected."""
    candidates = [
        prefix for prefix in ("", f"{dut_name}/")
        if (selected is None or prefix + "README.md" in selected) and (source / prefix / "README.md").is_file()
    ]
    if len(candidates) != 1:
        raise ValueError(f"Select exactly one case README.md at the source root or under {dut_name}/")
    return candidates[0]


def _design_layout(source, dut_name, categories):
    """Map flat, explicitly labeled specifications into the case without overwriting existing files."""
    prefix = _case_prefix(source, dut_name, categories)
    layout = {}
    for name, role in categories.items():
        path = Path(name)
        if (role == "spec" and path.parent == Path(prefix) and path.name != "README.md"
                and path.suffix == ".md"):
            path = path.parent / "spec" / path.name
        if path in layout:
            raise ValueError(f"Conflicting case inputs for {path}: select only one of {layout[path]} and {name}")
        layout[path] = name
    return prefix, layout


def validate_unit_source(*, source, dut_name, categories, output, cfg=None):
    """The unit workflow starts from a specification, before RTL is written."""
    prefix, layout = _design_layout(source, dut_name, categories)
    if not any(path.is_relative_to(prefix + "spec") and path.suffix == ".md" for path in layout):
        raise ValueError(f"Select at least one Markdown specification under {prefix}spec/ "
                         "or tag a Markdown file beside README.md as Specification")


def validate_repo_source(*, source, dut_name, categories, output, cfg=None):
    """The repository workflow accepts a README with optional supplemental specifications."""
    _design_layout(source, dut_name, categories)


def prepare_design_workspace(ctx):
    """Keep case inputs under the DUT for both raw cases and already structured sources."""
    if ctx.source_categories:
        prefix, layout = _design_layout(ctx.source, ctx.dut_name, ctx.source_categories)
        root = ctx.workspace if prefix else ctx.workspace / ctx.dut_name
        for path, name in layout.items():
            ctx.copy(ctx.source / name, root / path)
    else:
        prefix = _case_prefix(ctx.source, ctx.dut_name, ctx.selected_paths)
        ctx.copy(ctx.source, ctx.workspace if prefix else ctx.workspace / ctx.dut_name)


def create_tools(context: PluginContext) -> list[object]:
    """Create the plugin's analysis and full-consistency tools for one workspace."""

    try:
        repo_enabled = context.cfg.get_value("design_with_ppa.repo.enabled", False)
    except AttributeError:
        repo_enabled = False
    if repo_enabled is True:
        return [RunRepoValidation(workspace=str(context.workspace), cfg=context.cfg)]
    from .waveform import InspectDesignWaveform

    return [
        AnalyzePPA(
            workspace=str(context.workspace),
            output_dir=context.output_dir,
            write_dirs=list(context.write_dirs),
            un_write_dirs=list(context.un_write_dirs),
            analysis_config=resolve_ppa_config(context.cfg),
        ),
        RunDesignConsistency(
            workspace=str(context.workspace),
            output_dir=context.output_dir,
            write_dirs=list(context.write_dirs),
            un_write_dirs=list(context.un_write_dirs),
            cfg=context.cfg,
        ),
        InspectDesignWaveform(workspace=str(context.workspace), test_dir=f"{context.output_dir}/tests", cfg=context.cfg),
    ]


def get_plugin() -> Plugin:
    """Return the validated UCAgent contribution descriptor for DesignWithPPA."""

    root = Path(__file__).resolve().parent
    return Plugin(
        config_sections=("design_with_ppa",),
        name="design-with-ppa",
        version=__version__,
        description=(
            "Pre-layout area, timing, and waveform-driven power analysis for "
            "RTL design iterations."
        ),
        root=root,
        tool_factories=(create_tools,),
        manager_tools=(RunDesignTests,),
        checkers=(
            RepoModuleChecker,
            RTLSourceEvidenceChecker,
            DesignAllPassBatchTestsChecker,
            DesignInputContractChecker,
            DesignMarkdownFileFormatChecker,
            DesignLabelStructureChecker,
            DesignLineMapReferenceChecker,
            DesignObservationContractChecker,
            DesignObservationInstrumentationChecker,
            DesignFunctionalContractChecker,
            DesignArchitectureChecker,
            DesignSpecLineMapBatchChecker,
            DesignLabelStructureRefineChecker,
            DesignRefineTestCasesChecker,
            DesignCoverageStructureChecker,
            DesignCoverageGroupBatchChecker,
            DesignTestTemplateChecker,
            PythonReferenceContractChecker,
            DesignDutApiChecker,
            DesignPythonAllPassChecker,
            PythonAdapterContractChecker,
            PythonEnvFixtureContractChecker,
            PythonExecutableSpecChecker,
            PythonReferenceRegressionChecker,
            RTLBackendBuildChecker,
            RTLLineCoverageChecker,
            RTLAllPassRegressionChecker,
            DesignRandomTestCasesChecker,
            PerformanceContractChecker,
            PerformanceTestContractChecker,
            PerformanceArtifactChecker,
            PPABaseCharacterizationChecker,
            PPACandidateOptimizationChecker,
            PPABestVersionChecker,
            PPAResultArtifactsChecker,
            DesignDocumentationSyncChecker,
            DesignFinalDeliveryChecker,
        ),
        workflows=(
            PluginWorkflow(
                name="unit-design-tdd",
                source_categories={"requirement": "Case README", "spec": "Specification"},
                source_suffixes={"requirement": ("README.md",), "spec": (".md",)},
                validate_launch_source=validate_unit_source,
                launch_source_help="Select README.md and spec/*.md at the root or under the DUT name. Tag flat Markdown uploads as Specification.",
                prepare_workspace=prepare_design_workspace,
                config_file=root / "workflows" / "unit_design_tdd.yaml",
                purpose="Design a unit RTL module through TDD, coverage closure and PPA optimization.",
                guide_doc_paths=(root / "guide_doc",),
                template_dir=root / "templates" / "unit_design",
                template_target="{OUT}",
                template_context_factory=build_rtl_template_context,
                skill_paths=(root / "skills",),
                command_requirements=(
                    CommandRequirement(
                        name="Picker",
                        alternatives=("picker",),
                        version_args=("--version",),
                        required_subcommands=("export",),
                    ),
                ),
                runtime_config_keys=(
                    "design_with_ppa.min_optimization_iterations",
                    "design_with_ppa.max_optimization_iterations",
                    "design_with_ppa.no_improvement_patience",
                    "design_with_ppa.no_regression_metrics",
                    "design_with_ppa.score_weights.timing",
                    "design_with_ppa.score_weights.area",
                    "design_with_ppa.score_weights.power",
                    "design_with_ppa.rtl.language",
                    "design_with_ppa.rtl.source_glob",
                    "design_with_ppa.rtl.source_template",
                    "design_with_ppa.rtl.python_dut.interface",
                    "design_with_ppa.ppa.waveform_scope",
                    "design_with_ppa.ppa.liberty_file",
                    "design_with_ppa.ppa.sdc_file",
                    "design_with_ppa.ppa.clock_port",
                    "design_with_ppa.ppa.clock_period_ns",
                    "design_with_ppa.ppa.backend",
                    "design_with_ppa.ppa.pdk.name",
                    "design_with_ppa.ppa.pdk.corner",
                    "design_with_ppa.ppa.max_timing_paths",
                    "design_with_ppa.ppa.max_power_instances",
                ),
            ),
            PluginWorkflow(
                name="repo-module-tdd",
                source_categories={"requirement": "Case README", "spec": "Specification"},
                source_suffixes={"requirement": ("README.md",), "spec": (".md",)},
                validate_launch_source=validate_repo_source,
                validate_launch_settings=repository_source,
                launch_source_help="Select README.md and optional spec/ files. Tag flat Markdown uploads as Specification. Configure the source repository separately.",
                prepare_workspace=prepare_design_workspace,
                config_file=root / "workflows" / "repo_module_tdd.yaml",
                purpose="Run repository or module TDD with snapshots, interface evolution and PPA optimization.",
                guide_doc_paths=(root / "guide_doc",),
                template_dir=root / "templates" / "repo_module",
                template_target="{OUT}",
                command_requirements=(
                    CommandRequirement(name="Git", alternatives=("git",)),
                    CommandRequirement(name="Picker", alternatives=("picker",),
                                       version_args=("--version",), required_subcommands=("export",)),
                ),
                runtime_config_keys=(
                    "design_with_ppa.repo.enabled",
                    "design_with_ppa.repo.source_path",
                    "design_with_ppa.repo.source_ref",
                    "design_with_ppa.repo.snapshot_mode",
                    "design_with_ppa.repo.mode",
                    "design_with_ppa.repo.interface_policy",
                    "design_with_ppa.repo.build_recipe",
                    "design_with_ppa.min_optimization_iterations",
                    "design_with_ppa.max_optimization_iterations",
                    "design_with_ppa.no_improvement_patience",
                    "design_with_ppa.no_regression_metrics",
                    "design_with_ppa.score_weights.timing",
                    "design_with_ppa.score_weights.area",
                    "design_with_ppa.score_weights.power",
                    "design_with_ppa.ppa.backend",
                    "design_with_ppa.ppa.pdk.name",
                    "design_with_ppa.ppa.pdk.corner",
                    "design_with_ppa.ppa.max_timing_paths",
                    "design_with_ppa.ppa.max_power_instances",
                ),
            ),
        ),
        requires_ucagent=REQUIRES_UCAGENT,
        python_requirements=(
            "uc-toffee[runner]>=2.4,<3",
            "vcdvcd>=2.3.5,<3.0.0",
            "pylibfst>=0.2.1,<0.3.0",
        ),
        assets=(
            root / "assets" / "asap7sc7p5t_28_RVT_TT_nldm_merged.lib",
            root / "assets" / "asap7sc7p5t_28_RVT_TT_nldm_merged.manifest.json",
            root / "assets" / "LICENSE-ASAP7.txt",
            root / "assets" / "NangateOpenCellLibrary_typical.lib",
            root / "assets" / "source.md",
        ),
    )
