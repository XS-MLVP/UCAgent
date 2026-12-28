"""Project selected Web Launch files onto RTL2Spec's generic input layout."""

from pathlib import Path

from .generic_evidence import GENERIC_INPUT_ROOT, HDL_SUFFIXES, generic_input_preflight
from .tools import RTL2SpecCommandArgs
from .verilog import compilation_config


def _selection(module, categories):
    """Accept either a raw module directory or an existing inputs/<module> tree."""
    RTL2SpecCommandArgs(action="generic_preflight", module=module)
    project = Path(GENERIC_INPUT_ROOT) / module
    hdl = [Path(name) for name in categories if Path(name).suffix.lower() in HDL_SUFFIXES]
    if not hdl:
        raise ValueError(f"Select Verilog or SystemVerilog sources for {module}")
    if any(path.parts[0] == GENERIC_INPUT_ROOT for path in hdl):
        if any(not path.is_relative_to(project) for path in hdl):
            raise ValueError(f"Select one module directory or keep all HDL files under {project}/")
        prefix = project
    else:
        prefix = Path()
    if any(Path(name).name == "rtl2spec.json" and Path(name).parent != prefix for name in categories):
        raise ValueError(f"Select the compilation manifest at {prefix / 'rtl2spec.json'}")
    main = [Path(name) for name, role in categories.items() if role == "main_verilog"]
    if len(main) > 1 or (main and main[0] not in hdl):
        raise ValueError(f"Mark at most one HDL file declaring {module} as Main RTL")
    return prefix, main[0] if main else None


def validate_generic_source(*, source, dut_name, categories, output, cfg=None):
    """Check manifest entries against the selected files before queuing preparation."""
    prefix, _ = _selection(dut_name, categories)
    if output and Path(output).is_relative_to(GENERIC_INPUT_ROOT):
        raise ValueError("Choose an output directory outside the read-only inputs/ directory")
    if (prefix / "rtl2spec.json").as_posix() in categories:
        compilation = compilation_config(Path(source) / prefix, None)
        for name in compilation["files"]:
            selected = (prefix / name).as_posix()
            if selected not in categories:
                raise ValueError(f"Select {selected} required by rtl2spec.json")


def prepare_generic_workspace(ctx):
    """Use the exact selected compilation and reject a mismatched Main RTL tag."""
    if not ctx.source_categories:
        from .preparation import prepare_inputs

        return prepare_inputs(ctx, "generic")
    prefix, main = _selection(ctx.dut_name, ctx.source_categories)
    project = ctx.workspace / GENERIC_INPUT_ROOT / ctx.dut_name
    for name in ctx.selected_paths:
        path = Path(name)
        config = ctx.source_categories[name] == "config" and path.name != "rtl2spec.json"
        destination = ctx.workspace if prefix.parts or config else project
        ctx.copy(ctx.source / name, destination / path)
    ctx.progress(f"Checking selected RTL and compilation settings for {ctx.dut_name}")
    actual = generic_input_preflight(ctx.workspace, ctx.dut_name)["rtl"]
    if main and actual != project / main.relative_to(prefix):
        raise ValueError(f"Main RTL {main} does not declare {ctx.dut_name} in the selected compilation. "
                         f"Select {prefix / actual.relative_to(project)} as Main RTL or correct rtl2spec.json.")
