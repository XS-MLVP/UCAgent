"""Declare the RTL2Spec UCAgent plugin."""

from functools import partial
from pathlib import Path

from ucagent import CommandRequirement, Plugin, PluginWorkflow

from ._distribution import REQUIRES_UCAGENT, __version__
from .checkers import RTL2SpecArtifactsChecker, RTL2SpecGenericArtifactsChecker
from .documents import require_clean_output
from .figures import export_enabled
from .preparation import check_generation_output, prepare_xiangshan
from .fmagent_checker import (
    RTL2SpecFMAgentAnalysisChecker,
    RTL2SpecFMAgentExportChecker,
    RTL2SpecFMAgentPrepareChecker,
)
from .fmagent_workflow import ANALYSIS_REF, ANALYSIS_WORKFLOW, settings_from_cfg, workflow_paths
from .model_workflow import RTL2SpecModelChecker
from .specifications import INDEX, STAGE, RTL2SpecInitialSpecChecker
from .tools import RTL2SpecCommandArgs, create_tools
from .web_launch import prepare_generic_workspace, validate_generic_source


def prepare_generation(cfg, context: dict) -> dict:
    """Check output before workflow initialization can expose tools or resume saved stages."""
    validate_fmagent_selection(cfg, context, "xiangshan", False)
    module = context["DUT"]
    RTL2SpecCommandArgs(action="preflight", module=module)
    check_generation_output(cfg, context, "xiangshan")
    return {}


def validate_fmagent_settings(cfg, *, enabled):
    """Check the selected variant before staging files or initializing the workflow."""
    settings = settings_from_cfg(cfg)
    if settings.enabled != enabled:
        raise ValueError("fmagent.enabled must match the selected -fmagent workflow; use the original workflow when disabled")


def validate_initial_inputs(cfg, context):
    export_enabled(cfg)
    if cfg.get_value('rtl2spec.specifications', []) or (Path(context['WORKSPACE']) / INDEX).exists():
        if cfg.stage[0].name != STAGE:
            raise ValueError('Use rtl2spec --config or generate_documents() to stage initial specifications in a fresh task')


def validate_fmagent_selection(cfg, context: dict, kind: str, enabled: bool) -> None:
    """Enforce explicit workflow selection and protect native outputs only when enabled."""
    validate_initial_inputs(cfg, context)
    selector = f"rtl2spec:{kind}-design-document" + ("-fmagent" if enabled else "")
    settings = settings_from_cfg(cfg, selector)
    if settings.enabled != enabled:
        raise ValueError("fmagent.enabled must match the selected workflow; select the matching -fmagent variant")
    if enabled:
        workflow_paths(Path(context["WORKSPACE"]), context["DUT"], context["OUT"], kind)


def prepare_fmagent_generation(cfg, context: dict) -> dict:
    """Protect enabled XiangShan outputs before runtime initialization."""
    validate_fmagent_selection(cfg, context, "xiangshan", True)
    RTL2SpecCommandArgs(action="preflight", module=context["DUT"])
    require_clean_output(Path(context["WORKSPACE"]), context["OUT"])
    return {}


def prepare_analysis_generation(cfg, context: dict) -> dict:
    """Protect XiangShan analysis outputs before workflow initialization."""
    validate_initial_inputs(cfg, context)
    settings_from_cfg(cfg, ANALYSIS_REF)
    module = context["DUT"]
    RTL2SpecCommandArgs(action="preflight", module=module)
    root = Path(context["WORKSPACE"])
    workflow_paths(root, module, context["OUT"], "xiangshan")
    require_clean_output(root, context["OUT"])
    return {}


def prepare_generic_fmagent_generation(cfg, context: dict) -> dict:
    """Protect enabled generic outputs before runtime initialization."""
    validate_fmagent_selection(cfg, context, "generic", True)
    RTL2SpecCommandArgs(action="generic_preflight", module=context["DUT"])
    require_clean_output(Path(context["WORKSPACE"]), context["OUT"])
    return {}


def prepare_generic_generation(cfg, context: dict) -> dict:
    """Protect generic module outputs before workflow resources are copied."""

    validate_fmagent_selection(cfg, context, "generic", False)
    module = context["DUT"]
    RTL2SpecCommandArgs(action="generic_preflight", module=module)
    check_generation_output(cfg, context, "generic")
    return {}


def get_plugin() -> Plugin:
    """Return the validated plugin descriptor and its bundled workflow."""
    from dataclasses import replace

    root = Path(__file__).resolve().parent
    plugin = Plugin(
        config_sections=("rtl2spec", "fmagent"),
        name="rtl2spec",
        version=__version__,
        description=(
            "Evidence-backed XiangShan or user-supplied generic RTL "
            "design-document generation with auditable source evidence."
        ),
        root=root,
        requires_ucagent=REQUIRES_UCAGENT,
        python_requirements=("markdown-it-py>=3,<5", "pyslang>=9.1,<10"),
        tool_factories=(create_tools,),
        checkers=(RTL2SpecArtifactsChecker, RTL2SpecGenericArtifactsChecker,
                  RTL2SpecFMAgentPrepareChecker, RTL2SpecFMAgentExportChecker,
                  RTL2SpecFMAgentAnalysisChecker, RTL2SpecModelChecker, RTL2SpecInitialSpecChecker),
        assets=(root / "scripts", root / "templates", root / "assets"),
        workflows=(
            PluginWorkflow(
                name="xiangshan-design-document",
                manual_launch=False,
                config_file=root / "workflows" / "xiangshan_design_document.yaml",
                purpose="Generate an evidence-backed XiangShan design and functional-checkpoint document.",
                guide_doc_paths=(root / "guide_doc",),
                skill_paths=(root / "skills",),
                template_context_factory=prepare_generation,
                prepare_workspace=prepare_xiangshan,
                command_requirements=(
                    CommandRequirement(
                        name="Bash", alternatives=("bash",), version_args=("--version",)
                    ),
                    CommandRequirement(
                        name="Git", alternatives=("git",), version_args=("--version",)
                    ),
                    CommandRequirement(
                        name="Curl", alternatives=("curl",), version_args=("--version",)
                    ),
                    CommandRequirement(
                        name="GNU Make",
                        alternatives=("make",),
                        version_args=("--version",),
                    ),
                ),
            ),
            PluginWorkflow(
                name="generic-design-document",
                prepare_workspace=prepare_generic_workspace,
                validate_launch_source=validate_generic_source,
                source_categories={"main_verilog": "Main RTL", "rtl_extra": "HDL dependency", "spec": "Reference"},
                source_suffixes={"rtl_extra": (".v", ".sv", ".vh", ".svh"), "spec": (".md",)},
                validate_launch_settings=partial(validate_fmagent_settings, enabled=False),
                launch_source_help="Select a module directory or inputs/<DUT>/, including rtl2spec.json and dependencies "
                                   "when present. Main RTL must declare the requested top module.",
                config_file=root / "workflows" / "generic_design_document.yaml",
                purpose="Generate a design and functional-checkpoint document for a configured RTL project.",
                guide_doc_paths=(root / "guide_doc",),
                skill_paths=(root / "skills",),
                template_context_factory=prepare_generic_generation,
            ),
        ),
    )
    enabled = tuple(replace(workflow, name=workflow.name + "-fmagent",
                            validate_launch_settings=partial(validate_fmagent_settings, enabled=True),
                            resume_blocker="FM-Agent requires a new task with empty outputs. Preserve the existing artifacts.",
                            launch_source_help=(workflow.launch_source_help +
                                " Set fmagent.enabled: true in Config Path. Bind FM-Agent or provide fm_agent/ for reuse."
                                if workflow.manual_launch else ""),
                            config_file=workflow.config_file.with_name(workflow.config_file.stem + "_fmagent.yaml"),
                            template_context_factory=(prepare_generic_fmagent_generation if workflow.name.startswith("generic")
                                                      else prepare_fmagent_generation))
                    for workflow in plugin.workflows)
    analysis = replace(
        plugin.workflows[0],
        name=ANALYSIS_WORKFLOW,
        config_file=root / "workflows" / "xiangshan_fmagent_analysis.yaml",
        purpose="Use FM-Agent module analysis to inform the XiangShan design document and verification plan.",
        template_context_factory=prepare_analysis_generation,
    )
    return replace(
        plugin,
        workflows=plugin.workflows + enabled + (analysis,),
        default_workflow="xiangshan-design-document-fmagent",
    )
