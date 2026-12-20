"""Stage raw ToffeeUT inputs while preserving existing verification project layouts."""

from .launch_inputs import save_launch_inputs
from .project_setup import has_layout


def prepare_toffee_workspace(ctx):
    """Place a raw DUT source tree under its name; copy established workspaces unchanged.

    Native compilation remains BuildToffeeDUT's checked workflow operation. This
    hook only prepares inputs, preserving relative includes and supplemental files.
    """
    source = ctx.source
    prepared = (has_layout(source, includes=ctx.includes)
                or any(ctx.includes(path) and path.is_dir()
                       for path in (source / ctx.dut_name, source / f"{ctx.dut_name}_RTL"))
                or (ctx.includes(source / ".ucagent/runtime_config.json")
                    and (source / ".ucagent/runtime_config.json").is_file())
                or any(ctx.includes(child / marker) and (child / marker).is_file()
                       for child in source.iterdir() if ctx.includes(child) and child.is_dir()
                       for marker in ("workspace.json", "toffee.toml", "ucv.json")))
    destination = ctx.workspace if prepared else ctx.workspace / ctx.dut_name
    ctx.progress("Preserving existing verification workspace" if prepared else "Staging DUT source inputs")
    ctx.copy(source, destination)
    if not any(path.is_file() for path in destination.rglob("*")
               if ".ucagent" not in path.relative_to(destination).parts):
        raise ValueError("No ToffeeUT inputs to stage. Select DUT sources or an existing verification project.")
    save_launch_inputs(ctx)
