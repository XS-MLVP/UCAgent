"""Normalize DUT RTL and documentation for a fresh Formal task."""
from pathlib import Path

from ucagent.core.workspace.preparation import rtl_source
from ucagent.util.persistence import atomic_json

from .skills.lib.inputs import SELECTION, formal_inputs, rtl_dependencies, selected_files


def validate_formal_source(*, source, dut_name, categories, output, cfg=None):
    """Require the selected top-level filename to match the requested DUT."""
    selected_files(Path(source), dut_name, categories)


def formal_context(cfg, context):
    """Make read obligations follow the same source selection as the generated proof."""
    dut = context["DUT"]
    main, extra, docs = formal_inputs(context["WORKSPACE"], dut)
    inputs = docs + ([main] if main else []) + extra
    out = context["OUT"]
    return {
        "FORMAL_INPUTS": inputs,
        "FORMAL_BASIC_INPUTS": ["guide_doc/basic_info.md", *inputs],
        "FORMAL_SPEC_INPUTS": [*docs, f"{out}/02_{dut}_basic_info.md", f"{out}/01_{dut}_verification_needs_and_plan.md"],
    }


def prepare_formal(ctx):
    """Use original RTL inputs and exclude prior simulator and verification outputs."""
    target = ctx.workspace / ctx.dut_name
    target.mkdir()
    ctx.progress("Preparing Formal RTL and documentation")
    if ctx.selected_paths is not None:
        validate_formal_source(source=ctx.source, dut_name=ctx.dut_name, categories=ctx.source_categories, output=None)
        # Flattening only the main file's parent breaks sibling includes and can overwrite other inputs.
        for name in ctx.selected_paths:
            ctx.copy(ctx.source / name, target / name)
        files = {ctx.copied[name].relative_to(ctx.workspace).as_posix(): role
                 for name, role in ctx.source_categories.items() if role not in {"misc", "config"}}
        atomic_json(ctx.workspace / SELECTION, {"dut": ctx.dut_name, "files": files})
        return
    root = rtl_source(ctx.source, ctx.dut_name)
    for path in sorted(root.iterdir()):
        if path.name.startswith('.') or path.name in {"__pycache__", "ut_project", "uc_test_report", "formal_test", ctx.dut_name}:
            continue
        if path.is_dir() or path.suffix in {".v", ".sv", ".vh", ".svh", ".txt", ".md", ".tcl", ".sdc"}:
            ctx.copy(path, target / path.name)
    # Top-level include files can have arbitrary suffixes. Preserve their paths
    # without copying unrelated files or treating them as compilation units.
    units = [path for path in root.iterdir() if path.suffix in {".v", ".sv"} and (target / path.name).is_file()]
    headers, images = rtl_dependencies(root, units)
    for path in sorted(headers | images):
        relative = path.relative_to(root)
        if not (target / relative).is_file():
            ctx.copy(path, target / relative)
    docs = ctx.source / f"{ctx.dut_name}_Doc"
    if docs.is_dir():
        ctx.copy(docs, target / "Doc")
