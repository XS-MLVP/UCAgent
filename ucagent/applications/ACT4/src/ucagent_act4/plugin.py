"""UCAgent plugin provider for ACT4 generation, extension review, and target handoff."""

from pathlib import Path

from ucagent import Plugin, PluginWorkflow

from . import __version__
from .checkers.act4_ai_review_checker import ACT4AIReviewChecker
from .checkers.act4_design_review_checker import ACT4DesignReviewChecker
from .checkers.act4_asset_checker import ACT4AssetChecker
from .checkers.act4_file_manifest_checker import ACT4FileManifestChecker
from .checkers.act4_final_report_checker import ACT4FinalReportChecker
from .checkers.act4_switch_capability_checker import ACT4SwitchCapabilityChecker
from .checkers.act4_test_asset_checker import ACT4TestAssetChecker
from .checkers.act4_review_checker import ACT4ReviewChecker
from .checkers.act4_generation_review_checker import ACT4GenerationReviewChecker
from .checkers.act4_xiangshan_checker import ACT4XiangShanChecker
from .checkers.act4_environment_checker import ACT4EnvironmentChecker
from .workspace import validate_input_paths, validate_xiangshan_paths
from .review_tools import create_review_tools
from .resource_tools import create_resource_tools
from .run_status import GenerationActivity
from .checkers.act4_resource_checker import ACT4ResourceChecker
from .checkers.act4_generation_inputs_checker import ACT4GenerationInputsChecker
from .checkers.act4_native_assets_checker import ACT4NativeAssetsChecker
from .checkers.act4_native_validation_checker import ACT4NativeValidationChecker
from .checkers.act4_mutation_checker import ACT4MutationChecker
from .checkers.act4_generation_completion_checker import ACT4GenerationCompletionChecker
from .checkers.act4_asset_checklist_checker import ACT4AssetChecklistChecker
from .checkers.act4_generation_run_checker import ACT4GenerationRunChecker
from .checkers.act4_review_package_checker import ACT4ReviewPackageChecker


def get_plugin() -> Plugin:
    """Return the ACT4 plugin descriptor and its independent workflows."""

    root = Path(__file__).resolve().parent
    return Plugin(
        name="act4",
        version=__version__,
        description=(
            "Evidence-driven generation, review, validation, and XiangShan handoff of RISC-V ACT4 test assets."
        ),
        root=root,
        config_sections=("act4_run",),
        tool_factories=(create_review_tools, create_resource_tools),
        runtime_hooks=(GenerationActivity,),
        checkers=(
            ACT4AIReviewChecker,
            ACT4DesignReviewChecker,
            ACT4AssetChecker,
            ACT4FileManifestChecker,
            ACT4FinalReportChecker,
            ACT4SwitchCapabilityChecker,
            ACT4TestAssetChecker,
            ACT4ReviewChecker,
            ACT4GenerationReviewChecker,
            ACT4XiangShanChecker,
            ACT4EnvironmentChecker,
            ACT4ResourceChecker,
            ACT4GenerationInputsChecker,
            ACT4NativeAssetsChecker,
            ACT4NativeValidationChecker,
            ACT4MutationChecker,
            ACT4GenerationCompletionChecker,
            ACT4AssetChecklistChecker,
            ACT4GenerationRunChecker,
            ACT4ReviewPackageChecker,
        ),
        workflows=(
            PluginWorkflow(
                name="privileged-suite-generation",
                manual_launch=False,
                purpose="Generate and validate scenario-driven ACT4 assets for stateful, trap and privilege behavior.",
                config_file=root / "workflows" / "privileged_suite_generation.yaml",
                skill_paths=(root / "skills",),
                guide_doc_paths=(root / "guide_doc",),
                template_context_factory=validate_input_paths,
            ),
            PluginWorkflow(
                name="xiangshan-v3-handoff",
                launch_source_help="Select a resource configuration or local assets. Use external paths for Git checkouts. For an empty source, start via the CLI.",
                purpose="Select and adapt ACT4 test sources and ELFs for a XiangShan V3 module.",
                config_file=root / "workflows" / "xiangshan_v3_handoff.yaml",
                guide_doc_paths=(root / "guide_doc",),
                template_context_factory=validate_xiangshan_paths,
            ),
            PluginWorkflow(
                name="unprivileged-suite-generation",
                manual_launch=False,
                purpose="Generate and validate table-driven ACT4 instruction tests from an ISA test plan.",
                config_file=root / "workflows" / "unprivileged_suite_generation.yaml",
                skill_paths=(root / "skills",),
                template_dir=root / "templates" / "instruction_design",
                template_target="{OUT}/intermediate/{DUT}/reports",
                guide_doc_paths=(root / "guide_doc",),
                template_context_factory=validate_input_paths,
            ),
        ),
        requires_ucagent=">=2.6.0,<4.0.0",
        python_requirements=("PyYAML>=6,<7", "jsonschema>=4.18,<5", "markdown-it-py>=3,<5"),
    )
