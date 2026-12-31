"""Register the focused CrossVerify cross-module audit workflow and read-only waveform inspection tool."""

from pathlib import Path

from ucagent import Plugin, PluginWorkflow
from ucagent.util.persistence import atomic_json

from ._distribution import REQUIRES_UCAGENT, __version__
from .audit import (
    AUDIT_BUNDLES,
    AUDIT_OPTIONAL_INPUTS,
    SUPPLEMENT_PATHS,
    AuditPreparation,
)
from .checkers import CrossVerifyChecker
from .waveform_tool import InspectCrossWaveform


def prepare_context(cfg, context):
    """Keep artifact names fixed for the downstream acceptance contract."""
    if context["OUT"] != "output":
        raise ValueError("CrossVerify requires --output output")
    return {}


def stage_cross_workspace(ctx):
    """Copy RTL sources and persist validated preparation options without running external tools."""
    ctx.copy(ctx.source, ctx.workspace)
    if isinstance(ctx.options, AuditPreparation):
        atomic_json(ctx.workspace / ".ucagent/cross-verify-prep.json", ctx.options.model_dump())


def get_plugin():
    root = Path(__file__).resolve().parent

    return Plugin(
        name="cross-verify",
        root=root,
        version=__version__,
        requires_ucagent=REQUIRES_UCAGENT,
        python_requirements=("pyslang>=9.1,<10", "pydantic>=2.7,<3"),
        description="Pre-integration cross-module audit: blind-spot discovery, top-level structural defects, and failure triage",
        default_workflow="audit",
        workflows=(
            PluginWorkflow(
                name="audit",
                config_file=root / "workflows/audit.yaml",
                purpose=(
                    "Audit one connected instance pair using accepted UT bundles (specs, env/mocks, tests, "
                    "input_snapshot, failures, and on-demand FST waveform queries) plus optional upstream "
                    "inputs/topology.json (with internal pyslang elaboration fallback), producing verified "
                    "three-pillar findings (missed blind spots, top-level structural defects, baseline failure "
                    "triage), prioritized minimal IT checklist, and per-target verification_supplement Markdown "
                    "files for generic toffee-ut:incremental."
                ),
                manual_launch=False,
                optional_inputs=AUDIT_OPTIONAL_INPUTS,
                input_bundles=AUDIT_BUNDLES,
                outputs={
                    "output/topology.json": "Verified multi-module structural topology (from inputs/topology.json or internal pyslang fallback)",
                    "output/audit.json": "Verified three-pillar cross-module audit, baseline alignment, replayed waveforms, top_structural_defects, and prioritized minimal IT checklist",
                    SUPPLEMENT_PATHS["peer_a"]: "Per-target verification_supplement Markdown for peer_a (pass to toffee-ut:incremental inputs/extra_spec.md)",
                    SUPPLEMENT_PATHS["peer_b"]: "Per-target verification_supplement Markdown for peer_b (pass to toffee-ut:incremental inputs/extra_spec.md)",
                },
                prepare_workspace=stage_cross_workspace,
                preparation_schema=AuditPreparation,
                guide_doc_paths=(root / "guide_doc",),
                template_context_factory=prepare_context,
            ),
        ),
        checkers=(CrossVerifyChecker,),
        manager_tools=(InspectCrossWaveform,),
    )
