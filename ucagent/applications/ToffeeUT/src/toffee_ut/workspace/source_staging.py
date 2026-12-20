"""Stage raw ToffeeUT inputs while preserving existing verification project layouts."""

from .launch_inputs import save_launch_inputs
from .layout import preserve_source_layout


def prepare_toffee_workspace(ctx):
    """Place a raw DUT source tree under its name; copy established workspaces unchanged.

    Native compilation remains BuildToffeeDUT's checked workflow operation. This
    hook only prepares inputs, preserving relative includes and supplemental files.
    """
    source = ctx.source
    prepared = preserve_source_layout(source, ctx.dut_name, ctx.includes)
    destination = ctx.workspace if prepared else ctx.workspace / ctx.dut_name
    ctx.progress("Preserving existing verification workspace" if prepared else "Staging DUT source inputs")
    ctx.copy(source, destination)
    if not any(path.is_file() for path in destination.rglob("*")
               if ".ucagent" not in path.relative_to(destination).parts):
        raise ValueError("No ToffeeUT inputs to stage. Select DUT sources or an existing verification project.")
    save_launch_inputs(ctx)
