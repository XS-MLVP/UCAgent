"""Stage DUT inputs for the UVM verification workflow."""


def prepare_uvm_workspace(ctx):
    """Keep workspace layouts intact and place raw sources under the DUT name."""
    source = ctx.source
    prepared = (
        (source / ctx.dut_name).is_dir()
        or (source / f"{ctx.dut_name}_RTL").is_dir()
        or (source / ".ucagent/runtime_config.json").is_file()
        or (source / "uvm_project/testplan.yaml").is_file()
        or (source / "uvm_project/testbench.yaml").is_file()
    )
    ctx.progress("Preserving existing UVM workspace" if prepared else "Staging DUT source inputs")
    ctx.copy(source, ctx.workspace if prepared else ctx.workspace / ctx.dut_name)
