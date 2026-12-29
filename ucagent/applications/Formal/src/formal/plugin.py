"""UCAgent plugin provider for the Formal (SVA) verification workflow."""

from pathlib import Path

from ucagent import Plugin, PluginWorkflow

from ._distribution import REQUIRES_UCAGENT, __version__
from .preparation import formal_context, prepare_formal, validate_formal_source

from .checkers import (
    BasicInfoStructureChecker,
    BugReportConsistencyChecker,
    CounterexampleTestgenChecker,
    CoverageAnalysisChecker,
    EnvironmentAnalysisChecker,
    FormalSpecJsonChecker,
    FormalSummaryChecker,
    PlanningStructureChecker,
    PropertyStructureChecker,
    ScriptGenerationChecker,
    StaticFormalBugLinkageChecker,
)

root = Path(__file__).resolve().parent


def get_plugin() -> Plugin:
    """Return the Formal workflow plugin descriptor."""
    return Plugin(
        name="formal",
        version=__version__,
        requires_ucagent=REQUIRES_UCAGENT,
        description="Formal (SVA) verification workflow",
        root=root,
        checkers=(
            PlanningStructureChecker,
            BasicInfoStructureChecker,
            FormalSpecJsonChecker,
            PropertyStructureChecker,
            ScriptGenerationChecker,
            EnvironmentAnalysisChecker,
            CoverageAnalysisChecker,
            CounterexampleTestgenChecker,
            BugReportConsistencyChecker,
            FormalSummaryChecker,
            StaticFormalBugLinkageChecker,
        ),
        workflows=(
            PluginWorkflow(
                name="formal", source_categories={"main_verilog": "Main RTL", "rtl_extra": "Extra RTL",
                                   "requirement": "Verification Needs", "spec": "Spec"},
                source_suffixes={"main_verilog": (".v", ".sv"), "rtl_extra": (".v", ".sv", ".vh", ".svh"),
                                 "spec": (".md", ".txt", ".rst", ".pdf")},
                required_source_categories=("main_verilog",),
                prepare_workspace=prepare_formal, validate_launch_source=validate_formal_source,
                config_file=root / "workflows" / "formal.yaml",
                purpose="Generate formal properties, scripts, coverage evidence and bug reports for RTL.",
                template_target="{OUT}",
                template_context_factory=formal_context,
                launch_source_help="Select DUT.v or DUT.sv as Main RTL. Tag dependencies as Extra RTL and optional documents as Verification Needs or Spec.",
                template_dir=root / "templates" / "formal_test",
                skill_paths=(root / "skills",),
                guide_doc_paths=(root / "guide_doc",),
            ),
        ),
    )
