"""Stage raw ToffeeUT inputs while preserving existing verification project layouts."""

from .project_setup import has_layout


def prepare_toffee_workspace(ctx):
    """Place a raw DUT source tree under its name; copy established workspaces unchanged.

    Native compilation remains BuildToffeeDUT's checked workflow operation. This
    hook only prepares inputs, preserving relative includes and supplemental files.
    """
    source = ctx.source
    prepared = (has_layout(source) or (source / ctx.dut_name).is_dir()
                or (source / f"{ctx.dut_name}_RTL").is_dir()
                or (source / ".ucagent/runtime_config.json").is_file()
                or any((child / marker).is_file() for child in source.iterdir() if child.is_dir()
                       for marker in ("workspace.json", "toffee.toml", "ucv.json")))
    destination = ctx.workspace if prepared else ctx.workspace / ctx.dut_name
    ctx.progress("Preserving existing verification workspace" if prepared else "Staging DUT source inputs")
    ctx.copy(source, destination)
