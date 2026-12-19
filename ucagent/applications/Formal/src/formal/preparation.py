"""Normalize DUT RTL and documentation for a fresh Formal task."""
from pathlib import Path

from ucagent.core.workspace.preparation import rtl_source


def validate_formal_source(*, source, dut_name, categories, output):
    """Require the selected top-level filename to match the requested DUT."""
    main = next((name for name, category in categories.items() if category == "main_verilog"), "")
    if Path(main).name not in {f"{dut_name}.v", f"{dut_name}.sv"}:
        raise ValueError(f"Select {dut_name}.v or {dut_name}.sv as Main RTL")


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
        return
    root = rtl_source(ctx.source, ctx.dut_name)
    for path in sorted(root.iterdir()):
        if path.name.startswith('.') or path.name in {"__pycache__", "ut_project", "uc_test_report", "formal_test", ctx.dut_name}:
            continue
        if path.is_dir() or path.suffix in {".v", ".sv", ".vh", ".svh", ".txt", ".md", ".tcl", ".sdc"}:
            ctx.copy(path, target / path.name)
    docs = ctx.source / f"{ctx.dut_name}_Doc"
    if docs.is_dir():
        ctx.copy(docs, target / "Doc")
