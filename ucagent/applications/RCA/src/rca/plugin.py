"""Native workflows for source-grounded RTL investigation."""

from pathlib import Path

from ucagent import Plugin, PluginWorkflow, WorkspacePreparation

from .ledger import AuditChecker, configure_audit, prepare_audit
from .analysis import AnalysisChecker, configure_analysis
from .panel import prepare_analysis
from .group import GroupChecker, prepare_group, configure_group
from .extract import ExtractionChecker, prepare_extract
from .trial import TrialChecker, prepare_trial, configure_trial
from .proposal import ForecastChecker, ProposalChecker, prepare_proposal, configure_proposal
from .challenge import ChallengeChecker, prepare_challenge, configure_challenge
from .inquiry import SupplementChecker, InquiryChecker, prepare_inquiry, configure_inquiry
from .tasks import Task, install, require_multi
from .series import role_names, rounds
from ._distribution import REQUIRES_UCAGENT, __version__
from .review import AXES, ROLES, ReviewChecker, load_case, publish, snapshot


def prepare(ctx: WorkspacePreparation):
    """Copy only declared evidence, never an earlier review or the source project tree."""
    output = ctx.workspace / "rca_output"
    if output.is_symlink() or output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("Use a fresh task. Existing reviews are never imported or overwritten.")
    case, version = load_case(ctx.source, ctx.dut_name)
    for name in ("case.json", *case.sources):
        if not ctx.includes(ctx.source / name):
            raise ValueError(f"Select the declared input {name}")
        target = ctx.workspace / name
        if target.exists() or target.is_symlink():
            raise ValueError("Start a new review workspace. Existing evidence will not be replaced.")
        ctx.copy(ctx.source / name, target)
    staged, copy_version = load_case(ctx.workspace, ctx.dut_name)
    if copy_version != version:
        raise ValueError("The selected case changed during preparation")
    index, _ = snapshot(ctx.workspace, staged, copy_version)
    publish(ctx.workspace / "packet.json", index)


def configure(cfg, context):
    """Bind native task contracts to the selected files, leaving execution settings to UCAgent."""
    require_multi(cfg, context)
    case, _ = load_case(Path(context["WORKSPACE"]).resolve(), context["DUT"])
    count = rounds(cfg.get_value("runtime_options.rca_rounds", 1))
    instructions = (
        "Read case.json and packet.json, then inspect only the listed sources. "
        "Set packet to the exact packet digest and counterexample to a concrete alternative "
        "or a check that could falsify the claim. Set findings to an object with exactly these axes "
        "and required source kinds: "
        + ", ".join(f"{axis} needs {kind}: {yes}/{no}/unknown" for axis, (kind, yes, no) in AXES.items())
        + ". The first option supports the allegation, the second counters it. "
        "Use forbids if the requirement prohibits the alleged behavior, permits if it allows it. "
        "Each finding contains only state, basis (nonempty text), and refs (array). "
        "A reference has path, line (one-based integer) and quote (exact full line without outer whitespace). "
        "Choose unknown with an explicit gap and refs=[] when evidence is insufficient. "
        "Always cite at least one RTL line for driver, even if unknown. "
        "Implementation cannot establish its own obligation."
    )
    tasks = {
        role: Task(ROLES[base], instructions, ("packet", "role", "findings", "counterexample"), base)
        for n in range(1, count + 1)
        for role, base in role_names(count, n).items()
    }
    return install(cfg, {"review": (["case.json", "packet.json", *sorted(case.sources)], tasks)})


def get_plugin():
    """Register native inquiry, review and controlled intervention workflows."""
    root = Path(__file__).resolve().parent
    return Plugin(
        name="rca",
        version=__version__,
        requires_ucagent=REQUIRES_UCAGENT,
        root=root,
        description="RCA v1 · Evidence-based RTL root cause analysis",
        default_workflow="review",
        checkers=(
            ReviewChecker,
            AnalysisChecker,
            AuditChecker,
            SupplementChecker,
            InquiryChecker,
            ChallengeChecker,
            ForecastChecker,
            ProposalChecker,
            TrialChecker,
            ExtractionChecker,
            GroupChecker,
        ),
        workflows=(
            PluginWorkflow(
                name="review",
                config_file=root / "workflows/review.yaml",
                purpose="Evaluate a single RTL claim against cited source lines with independent reviewers.",
                prepare_workspace=prepare,
                template_context_factory=configure,
                launch_source_help="Provide case.json and the evidence/ files listed in it. Use --multi.",
            ),
            PluginWorkflow(
                name="group",
                config_file=root / "workflows/group.yaml",
                purpose="Compare mechanisms and independent counterevidence across indexed reports.",
                prepare_workspace=prepare_group,
                template_context_factory=configure_group,
                launch_source_help="Provide group.json and the named report directories. Use --multi.",
            ),
            PluginWorkflow(
                name="extract",
                config_file=root / "workflows/extract.yaml",
                purpose="Obtain source-mapped RTL implementation evidence.",
                prepare_workspace=prepare_extract,
                launch_source_help="Select a case packet and enable --app rtl2spec.",
            ),
            PluginWorkflow(
                name="trial",
                config_file=root / "workflows/trial.yaml",
                purpose="Run controlled ToffeeUT regression and verify rising-edge observations.",
                prepare_workspace=prepare_trial,
                template_context_factory=configure_trial,
                launch_source_help="Select an isolated trial packet and enable --app toffee-ut.",
            ),
            PluginWorkflow(
                name="propose",
                config_file=root / "workflows/propose.yaml",
                purpose="Freeze competing predictions before native editors submit independent one-line changes.",
                prepare_workspace=prepare_proposal,
                template_context_factory=configure_proposal,
                launch_source_help="Select the read-only plan export from rca.handoff. Use --multi.",
            ),
            PluginWorkflow(
                name="challenge",
                config_file=root / "workflows/challenge.yaml",
                purpose="Independently challenge two measured interventions.",
                prepare_workspace=prepare_challenge,
                template_context_factory=configure_challenge,
                launch_source_help="Select a comparison export from rca.handoff. Use --multi.",
            ),
            PluginWorkflow(
                name="investigate",
                config_file=root / "workflows/investigate.yaml",
                purpose="Investigate shared sources on demand before comparing candidate root causes.",
                prepare_workspace=prepare_inquiry,
                template_context_factory=configure_inquiry,
                launch_source_help="Provide a group packet with an optional trial.json. Enable --multi --app toffee-ut --app rtl2spec --plugin dvspec.",
            ),
            PluginWorkflow(
                name="analyze",
                config_file=root / "workflows/analyze.yaml",
                purpose="Run report splitting, independent panels, active investigation, grouping and optional RTL probes.",
                prepare_workspace=prepare_analysis,
                template_context_factory=configure_analysis,
                launch_source_help="Provide analysis.json and the listed reports and evidence. Use --multi --app toffee-ut --app rtl2spec --plugin dvspec.",
            ),
            PluginWorkflow(
                name="audit",
                config_file=root / "workflows/audit.yaml",
                purpose="Recompute decisions, follow-ups, alignments and stability from a pinned public export.",
                prepare_workspace=prepare_audit,
                template_context_factory=configure_audit,
                launch_source_help="Select archive.json and records/ with --multi. Pin runtime_options.rca_archive_sha256.",
            ),
        ),
    )
