"""UCAgent application entry point. ToffeeUT owns all simulation and builds."""

from pathlib import Path

from ucagent import Plugin, PluginWorkflow

from ._distribution import REQUIRES_UCAGENT, __version__
from .indexed import IndexedGroupChecker
from .review import RCAReviewChecker

WORKFLOWS = {
    "review": "Split a report, collect independent A/B/C votes, investigate, challenge and group.",
    "group": "Review an indexed group with independent native investigation and reconciliation.",
    "panel": "Review the indexed claims using the original sources.",
    "investigate": "Investigate missing evidence through registered UCAgent tools.",
    "counter": "Test an alternative explanation against the original evidence.",
    "merge": "Compare driver, obligation, trigger and reachable consumer for each member.",
    "collect": "Collect incremental evidence for a frozen claim.",
    "capture": "Capture RTL2Spec implementation evidence without inferring design intent.",
    "explore": "Explore an independent implementation hypothesis.",
    "reproduce": "Reproduce a selected native test and inspect its waveform.",
    "predict": "Register two falsifiable RTL interventions before editing.",
    "edit": "Change one registered assignment in an isolated candidate.",
    "trial": "Build an isolated DUT and execute the full and targeted regressions.",
    "replay": "Replay the fixed selection on a verified existing build.",
    "challenge": "Independently challenge the predicted RTL effects and controls.",
}


PRESERVE = {"group", "review", "panel", "investigate", "counter", "merge", "trial", "replay", "reproduce"}


def preserve_runs(cfg, context):
    """RCA observations may never expire another registered run."""
    from inspect import signature
    from toffee_ut.simulation.pytest_runner import run_tests

    if "preserve_runs" not in signature(run_tests).parameters:
        raise ValueError("Install the matching ToffeeUT with run retention before starting RCA")
    if cfg.get_value("runtime_options.ut_preserve_runs", None) is not True:
        raise ValueError("RCA requires runtime_options.ut_preserve_runs=true in an isolated workspace")
    return {}


def create_tools(context):
    """Expose the selected evidence task and optional native waveform reader."""
    if context.cfg.get_value("runtime_options.ut_evidence_mode", "") not in {"audit", "validate-fix"}:
        return []
    from .evidence_workflows import InitialEvidence, InspectEvidence, ReviewEvidence
    from toffee_ut.tools.wave_info import WaveInfo

    values = dict(
        workspace=str(context.workspace), project=context.output_dir, dut=context.dut_name, cfg=context.cfg
    )
    tools = [ReviewEvidence(**values)]
    if context.cfg.get_value("runtime_options.ut_evidence_mode") == "audit":
        tools.extend([InitialEvidence(**values), InspectEvidence(**values)])
    selections = context.cfg.get_value("applications", []) or []
    if "WaveInfo" in context.cfg.get_value("tools.selected_tools", []) and "toffee-ut" not in selections:
        tools.append(WaveInfo(**values))
    return tools


def get_plugin():
    """Resolve the bundled sibling for installed entry points as well as source projects."""
    from .evidence_workflows import RCAEvidenceChecker, prepare_audit, prepare_validation

    root = Path(__file__).resolve().parent
    return Plugin(
        name="rca",
        default_workflow="review",
        version=__version__,
        root=root,
        requires_ucagent=REQUIRES_UCAGENT,
        description="RCA v1 · 缺陷复核、物理根因分析与反事实修复验证",
        python_requirements=("uc-toffee[runner]>=2.5,<3", "pywellen>=0.25.7,<0.26", "pydantic>=2.7,<3"),
        tool_factories=(create_tools,),
        checkers=(RCAEvidenceChecker, IndexedGroupChecker, RCAReviewChecker),
        workflows=(
            PluginWorkflow(
                name="audit",
                config_file=root / "workflows/audit.yaml",
                purpose="Review claims, independent specifications and native CASE evidence.",
                guide_doc_paths=(root / "guide_doc",),
                template_context_factory=prepare_audit,
            ),
            PluginWorkflow(
                name="validate-fix",
                config_file=root / "workflows/validate_fix.yaml",
                purpose="Validate an authorized compiled RTL fix against controls and the full suite.",
                guide_doc_paths=(root / "guide_doc",),
                template_context_factory=prepare_validation,
            ),
            *(
                PluginWorkflow(
                    name=name,
                    config_file=root / "workflows" / (name + ".yaml"),
                    purpose=purpose,
                    template_context_factory=preserve_runs if name in PRESERVE else None,
                )
                for name, purpose in WORKFLOWS.items()
            ),
        ),
    )
