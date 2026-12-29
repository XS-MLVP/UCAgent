"""Stage only the selected design and verify the identity of resumed evidence."""

from pathlib import Path
import subprocess

from ucagent import read_workspace_identity
from ucagent.util.functions import load_ucagent_info

from .documents import require_clean_output
from .evidence import local_path, source_state, validate_evidence
from .generic_evidence import generic_input_preflight, validate_generic_evidence


def prepare_inputs(ctx, kind):
    """Keep the selected design layout, with a separate Git checkout for XiangShan."""
    if kind == "generic":
        relative = Path("inputs") / ctx.dut_name
        source = ctx.source / relative
        if not source.is_dir():
            raise ValueError(f"Missing Generic RTL input directory: {source}")
        ctx.copy(source, ctx.workspace / relative)
        generic_input_preflight(ctx.workspace, ctx.dut_name)
        return

    project = Path("third_party/XiangShan")
    source = local_path(ctx.source, project)
    target = ctx.workspace / project
    state = source_state(ctx.source)
    # Only already checked-out local submodules are needed. Do not fetch remote URLs.
    roots = [Path(".")]
    if state["submodules"]:
        modules = subprocess.run(["git", "-C", str(source), "submodule", "foreach", "--quiet", "--recursive",
                                  'printf "%s\\0" "$displaypath"'], check=True, capture_output=True, text=True, timeout=30)
        roots.extend(Path(name) for name in modules.stdout.split("\0") if name)
    for relative in roots:
        ctx.check_cancelled()
        current = local_path(source, relative)
        destination = local_path(target, relative)
        ctx.run_command(["git", "clone", "--local", "--no-hardlinks", "--quiet", str(current), str(destination)])
        if (destination / ".gitmodules").is_file():
            ctx.run_command(["git", "-C", str(destination), "submodule", "init"])
    if source_state(ctx.workspace)["commit"] != state["commit"]:
        raise ValueError("XiangShan HEAD changed during preparation. Confirm the intended checkout and retry.")
    for name in ("fm_agent", ".codegraph"):
        if (source / name).is_dir() and not (target / name).exists():
            ctx.copy(source / name, target / name)


def prepare_xiangshan(ctx):
    """Copy the complete clean local source checkout required for XiangShan evidence."""
    prepare_inputs(ctx, "xiangshan")


def check_generation_output(cfg, context, kind):
    """Accept prior output only for an unfinished numbered task with matching evidence."""
    root, module, output = Path(context["WORKSPACE"]), context["DUT"], context["OUT"]
    try:
        require_clean_output(root, output)
    except FileExistsError:
        project = read_workspace_identity(root)
        if not project or project.get("agent_mode") != "single" or not project.get("prepared"):
            raise
        info = load_ucagent_info(str(root))
        ref = f"rtl2spec:{kind}-design-document"
        if (project["dut"] != module or project["workflow"] != ref or project.get("launch", {}).get("output") != output
                or info.get("dut_name") != module or info.get("workflow_ref") != ref
                or info.get("all_completed") is not False or not info.get("stages_info")):
            raise
        if kind == "generic":
            validate_generic_evidence(root, module, cfg.get_value("template_overwrite.GENERIC_CONFIG"), output)
        else:
            validate_evidence(root, module, cfg.get_value("template_overwrite.XS_CONFIG"), output)
