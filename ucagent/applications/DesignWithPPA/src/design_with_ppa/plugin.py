"""UCAgent plugin provider for DesignWithPPA."""

from pathlib import Path

from ucagent import (
    CommandRequirement,
    Plugin,
    PluginContext,
    PluginWorkflow,
)
from . import __version__
from .managed_testing import RunDesignTests, toffee_backend
from .ppa import AnalyzePPA, resolve_ppa_config
from .consistency import RunDesignConsistency
from .rtl import build_rtl_template_context
from .repo.checkers import RepoModuleChecker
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


def create_tools(context: PluginContext) -> list[object]:
    """Create the plugin's analysis and full-consistency tools for one workspace."""

    try:
        repo_enabled = context.cfg.get_value("design_with_ppa.repo.enabled", False)
    except AttributeError:
        repo_enabled = False
    if repo_enabled is True:
        return [RunRepoValidation(workspace=str(context.workspace), cfg=context.cfg)]
    toffee_backend()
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
        InspectDesignWaveform(workspace=str(context.workspace), test_dir=f"{context.output_dir}/tests"),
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
        requires_ucagent=">=2.0.0,<3.0.0",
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
