"""Generate a top module that connects DUT ports to the Env's interfaces."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
import re

from ..component import (
    Fill,
    SV_IDENTIFIER,
    load_description,
    load_fill,
    load_fill_as_include,
    relative_input_path,
    render_fill,
)
from ..output import is_generated_file, write_components
from ._filelist import render_filelist
from ._layout import TB_DIR
from .coverage import load_covergroups
from .dut import DutPlan, PortConnection, plan_dut, resolve_dut_ports
from .env import EnvPlan, plan_project_env
from .test import TestPlan, plan_test_sources


def render_tb_top(
    env: EnvPlan,
    *,
    dut_module: str | None = None,
    ports: dict[str, PortConnection] | None = None,
    top_fill: Fill | None = None,
    include_tests: bool = False,
) -> str:
    lines = ["module tb_top;", "  import uvm_pkg::*;"]
    if include_tests:
        lines.append(f"  import {env.test_package_name}::*;")
    lines.append("")

    clock_reset = env.clock_reset
    if clock_reset is not None:
        lines.append("  uc_clk_rst_if clk_rst();")
    interfaces = {agent.bus_name: agent.plan.interface_type for agent in env.agents}

    for instance, interface_type in interfaces.items():
        lines.append(f"  {interface_type} {instance}();")
    if interfaces:
        lines.append("")

    if ports:
        for port, connection in ports.items():
            packed = f"[{connection.width - 1}:0] " if connection.width > 1 else ""
            lines.append(f"  logic {packed}dut_{port};")
        lines.append("")

    if dut_module is None:
        lines.append("  // DUT instantiation and wiring are pending. See tb.dut in testbench.yaml.")
    elif ports:
        connections = ",\n".join(f"    .{port}(dut_{port})" for port in ports)
        lines.extend([f"  {dut_module} dut (", connections, "  );"])
    else:
        lines.append(f"  {dut_module} dut();")

    agents = {agent.name: agent for agent in env.agents}
    assignments = []
    if clock_reset is not None and ports is not None:
        assignments.append(f"  assign dut_{clock_reset.clock_port} = clk_rst.clk;")
        if clock_reset.reset is not None:
            assignments.append(f"  assign dut_{clock_reset.reset.port} = clk_rst.rst;")
    for port, connection in (ports or {}).items():
        for endpoint in connection.endpoints:
            instance, signal = endpoint.split(".", 1)
            agent = agents[instance]
            agent_signal = f"{agent.bus_name}.{signal}"
            dut_signal = f"dut_{port}"
            if agent.mode == "active" and signal in agent.plan.driven_signals:
                assignments.append(f"  assign {dut_signal} = {agent_signal};")
            else:
                assignments.append(f"  assign {agent_signal} = {dut_signal};")
    if assignments:
        lines.extend(["", *assignments])

    if dut_module is not None:
        lines.extend([
            "",
            "`ifdef UC_DUMP_VCD",
            "  initial begin",
            '    $dumpfile("wave.vcd");',
            "    $dumpvars(0, dut);",
            "  end",
            "`endif",
        ])

    if top_fill is not None:
        lines.extend(["", render_fill(top_fill, "tb.top_fill", "  ")])

    lines.extend(["", "  initial begin"])
    if clock_reset is not None:
        reset = clock_reset.reset
        has_reset = "1'b1" if reset is not None else "1'b0"
        reset_active = "1'b0" if reset is not None and reset.active_low else "1'b1"
        reset_cycles = reset.cycles if reset is not None else 0
        lines.extend([
            f"    clk_rst.configure({clock_reset.period_ns}, {has_reset}, {reset_active}, {reset_cycles});",
            '    uvm_config_db #(virtual uc_clk_rst_if)::set(null, "uvm_test_top.env", "clk_rst_vif", clk_rst);',
        ])
    for instance, interface_type in interfaces.items():
        lines.append(
            f'    uvm_config_db #(virtual {interface_type})::set(null, "uvm_test_top.env", "{instance}", {instance});'
        )
    lines.extend(["    run_test();", "  end", "endmodule", ""])
    return "\n".join(lines)


_DUT_WIRING_START = re.compile(
    rf"^  (?:logic (?:\[\d+:\d+\] )?dut_{SV_IDENTIFIER};|{SV_IDENTIFIER} dut ?\(|// DUT instantiation and wiring are pending)"
)


def tb_top_skeleton(source: str) -> tuple[str, str] | None:
    """Compare the generated declarations and UVM setup independently of DUT wiring."""
    header, setup_start, setup = source.rpartition("\n  initial begin\n")
    if not setup_start:
        return None

    # The renderer emits the DUT wiring and the top fill between the interface declarations and the final setup.
    declarations = []
    for line in header.splitlines():
        if _DUT_WIRING_START.match(line):
            break
        if not line.startswith("// Pending DUT wiring:"):
            declarations.append(line)
    else:
        return None

    uvm_setup = [line for line in setup.splitlines() if not line.startswith("    clk_rst.configure(")]
    return "\n".join(declarations).rstrip(), "\n".join(uvm_setup)


@dataclass(frozen=True)
class TestbenchPlan:
    sources: dict[Path, str]
    input_files: tuple[Path, ...]
    obsolete: tuple[Path, ...]
    project: Path | None = None


def _read_path_as_draft(description: Path, path: Path, field: str, filename: str) -> Fill:
    return load_fill_as_include(
        path, field, filename, relative_to=description.parent, allow_missing=path == description,
    )


def plan_tb(
    description: Path, *, draft: bool = False,
    require_plan: bool = False, testplan: Path | None = None,
) -> TestbenchPlan:
    description = description.resolve()
    document = load_description(description)
    plan_file = _resolve_plan_file(description, testplan)
    use_plan = require_plan or plan_file.is_file()
    env = plan_project_env(
        description, document,
        read_fill=partial(_read_path_as_draft, description) if draft else load_fill,
        draft=draft, testplan=plan_file,
    )
    if not draft and use_plan and (require_plan or "coverage" in document["env"]):
        planned_groups = {group["id"] for group in load_covergroups(plan_file)}
        registered_groups = document["env"].get("coverage", {}).get("groups", {}).keys()
        if planned_groups != registered_groups:
            raise ValueError(
                f"{description}: Coverage group paths do not match testplan.yaml. Run ucuvmgen testbench coverage with --testplan."
            )

    dut = plan_dut(description, document["tb"], env.agents)
    ports = resolve_dut_ports(description, dut, env.agents)
    top_fill = load_fill(description, "tb.top_fill", dut.top_fill.as_posix()) if dut.top_fill is not None else None
    tests = None
    if require_plan or "tests" in document:
        tests = plan_test_sources(
            plan_file, description, env, document.get("tests", {}), draft=draft, allow_incomplete=draft or not use_plan,
        )
    if draft:
        # Preview headers use includes. Require the referenced fills to exist before publishing them.
        test_fills = tests.fill_paths if tests else ()
        for path in (*env.coverage_fills, *test_fills):
            if not path.is_file():
                raise ValueError(f"Missing fill: {path}. Sync coverage or tests with --testplan.")
        for config in document["env"]["scoreboards"].values():
            path = (description.parent / config["checks"]).resolve()
            if not path.is_file():
                raise ValueError(f"Missing Scoreboard fill: {path}")
    return _assemble_testbench(description, env, tests, dut, ports, top_fill, complete=not draft)


def _assemble_testbench(
    description: Path, env: EnvPlan, tests: TestPlan | None, dut: DutPlan | None,
    ports: dict[str, PortConnection] | None, top_fill: Fill | None,
    *, pending: tuple[str, ...] = (), complete: bool = False,
) -> TestbenchPlan:
    sources = dict(env.sources)
    sources[Path("tb_top.sv")] = "".join(f"// {note}\n" for note in pending) + render_tb_top(
        env, dut_module=dut.module if dut else None, ports=ports, top_fill=top_fill, include_tests=tests is not None,
    )
    inputs = env.input_files
    if tests is not None:
        sources.update(tests.sources)
        inputs = tests.input_files
    if dut is not None:
        sources[Path("rtl.f")] = f'-F "{dut.filelist}"\n'
        inputs += (dut.filelist.resolve(),)
    if top_fill is not None:
        top_path = (description.parent / top_fill.path).resolve()
        if tests is not None and top_path in tests.fill_paths:
            raise ValueError(f"{description}: A test fill and tb.top_fill reference the same file")
        inputs += (top_path,)
    return TestbenchPlan(sources, inputs, env.obsolete, description.parent if complete else None)


def _resolve_plan_file(description: Path, testplan: Path | None) -> Path:
    if testplan is None:
        return description.with_name("testplan.yaml")
    plan_file = testplan.resolve()
    if not plan_file.is_file():
        raise ValueError(f"Test plan does not exist: {plan_file}")
    return plan_file


def plan_tb_preview(
    description: Path, project: dict, *, testplan: Path | None = None, discover_plan: bool = True,
) -> TestbenchPlan:
    """Render the configured structure before the Agents, RTL, and fills are complete."""
    description = description.resolve()
    plan_file = _resolve_plan_file(description, testplan) if discover_plan or testplan is not None else None
    read_fill = partial(load_fill_as_include, relative_to=description.parent, allow_missing=True)
    env = plan_project_env(
        description, project, read_fill=read_fill, draft=True, allow_incomplete=True, testplan=plan_file,
    )
    tests = None
    if "tests" in project:
        tests = plan_test_sources(
            plan_file, description, env, project["tests"], draft=True, allow_incomplete=True,
        )
    tb = project["tb"]
    config = tb.get("dut") if isinstance(tb, dict) else None
    if not isinstance(config, dict):
        raise ValueError(f"{description}: tb.dut must be a mapping")

    dut = None
    ports = None
    pending = [f"Pending Agent for {agent.name}: {agent.spec.as_posix()}" for agent in env.pending_agents]
    if config.get("module") and config.get("filelist"):
        dut = plan_dut(description, tb, [*env.agents, *env.pending_agents], allow_pending_ports=True)
        if not env.pending_agents and dut.ports is not None:
            try:
                ports = resolve_dut_ports(description, dut, env.agents, require_vif_connections=False)
            except (OSError, ValueError) as error:
                pending.extend(f"Pending DUT wiring: {line}" for line in str(error).splitlines())

    top_fill = None
    if "top_fill" in tb:
        filename = relative_input_path(description, "tb.top_fill", tb["top_fill"])
        loader = load_fill if (description.parent / filename).is_file() else read_fill
        top_fill = loader(description, "tb.top_fill", filename.as_posix())
    return _assemble_testbench(description, env, tests, dut, ports, top_fill, pending=tuple(pending))


def obsolete_tb_outputs(plan: TestbenchPlan, output: Path) -> tuple[Path, ...]:
    """Find stale managed sources while preserving handwritten files."""
    candidates = {
        *(output / path for path in plan.obsolete),
        *(output / name for name in ("tb_top.sv", "rtl.f", "uc_clk_rst_if.sv")),
    }
    if plan.project is not None:
        candidates.add(output / "source_index.json")
    for folder in ("agents", "env", "tests"):
        directory = output / folder
        if not directory.is_symlink():
            candidates.update(directory.rglob("*"))
    return tuple(sorted(
        path for path in candidates
        if path.relative_to(output) not in plan.sources
        and path.resolve() not in plan.input_files
        and is_generated_file(path)
    ))


def write_tb_plan(
    plan: TestbenchPlan, output: Path, *, check_path: Callable[[Path], None] | None = None,
) -> list[Path]:
    sources = {output / path: source for path, source in plan.sources.items()}
    obsolete = obsolete_tb_outputs(plan, output)
    if plan.project is not None:
        sources[output / "filelist.f"] = render_filelist(plan.project, output, plan.sources)
    if check_path is not None:
        for path in (*sources, *obsolete):
            check_path(path)
    return write_components(sources, input_files=plan.input_files, obsolete=obsolete)


def generate_tb(
    description: Path, output: Path | None = None, *, testplan: Path | None = None,
) -> list[Path]:
    plan = plan_tb(description, testplan=testplan)
    directory = output if output is not None else description.resolve().parent / TB_DIR
    return write_tb_plan(plan, directory)
