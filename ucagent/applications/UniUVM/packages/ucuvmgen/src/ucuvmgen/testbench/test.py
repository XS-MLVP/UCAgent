"""Generate a Test and Virtual Sequence for each case in a test plan."""

from dataclasses import dataclass
from functools import partial
from pathlib import Path
import re

from ..component import (
    Fill, load_description, load_fill, load_fill_as_include, load_nonempty_fill, relative_input_path,
    render_fill, validate_fields,
)
from .env import EnvPlan, plan_env


@dataclass(frozen=True)
class TestPlan:
    sources: dict[Path, str]
    input_files: tuple[Path, ...]
    fill_paths: tuple[Path, ...]


def _cases_from_plan(description: Path, *, allow_incomplete: bool = False) -> dict[str, tuple[dict, dict]]:
    plan = load_description(description)
    testpoints = plan.get("testpoints") if isinstance(plan, dict) else None
    if allow_incomplete and testpoints in (None, []):
        return {}
    if not isinstance(testpoints, list) or not testpoints:
        raise ValueError(f"{description}: testpoints must be a nonempty list")
    entries = {}
    for point_index, testpoint in enumerate(testpoints):
        location = f"testpoints[{point_index}].cases"
        cases = testpoint.get("cases") if isinstance(testpoint, dict) else None
        if allow_incomplete and isinstance(testpoint, dict) and cases in (None, []):
            continue
        if not isinstance(cases, list) or not cases:
            raise ValueError(f"{description}: {location} must be a nonempty list")
        for case_index, case in enumerate(cases):
            case_id = case.get("id") if isinstance(case, dict) else None
            if not isinstance(case_id, str) or re.fullmatch(r"[a-z][a-z0-9_]*", case_id) is None:
                raise ValueError(f"{description}: {location}[{case_index}].id must use lower_snake_case")
            if case_id in entries:
                raise ValueError(f"{description}: Duplicate case ID in the test plan: {case_id}")
            entries[case_id] = (testpoint, case)
    return entries


def case_ids_from_plan(description: Path) -> list[str]:
    return list(_cases_from_plan(description))


def validate_test_paths(bench: Path, value: object) -> None:
    if value == {}:
        return
    validate_fields(bench, "tests", value, {"hierarchical_sequences": None}, groups=("cases",))
    if not isinstance(value["cases"], dict):
        raise ValueError(f"{bench}: tests.cases must map case IDs to body fill paths")
    paths = [relative_input_path(bench, "tests.hierarchical_sequences", value["hierarchical_sequences"])]
    for case_id, filename in value["cases"].items():
        if re.fullmatch(r"[a-z][a-z0-9_]*", case_id) is None:
            raise ValueError(f"{bench}: tests.cases contains an invalid case ID: {case_id}")
        paths.append(relative_input_path(bench, f"tests.cases.{case_id}", filename))
    if len({(bench.parent / path).resolve() for path in paths}) != len(paths):
        raise ValueError(f"{bench}: Multiple test fills refer to the same file")


def sync_test_paths(bench: Path, plan: Path, current: dict, root: Path) -> dict:
    validate_test_paths(bench, current)
    existing = current.get("cases", {})
    directory = root / "fills/tests"
    return {
        "cases": {
            case_id: existing.get(case_id, (directory / f"{case_id}_body.svh").as_posix())
            for case_id in case_ids_from_plan(plan)
        },
        "hierarchical_sequences": current.get(
            "hierarchical_sequences", (directory / "hierarchical_sequences.svh").as_posix()
        ),
    }


def _render_plan_comments(testpoint: dict, case: dict) -> str:
    fields = (
        ("Testpoint", testpoint.get("name")),
        ("Objective", testpoint.get("desc")),
        ("Test case", case.get("name")),
        ("Stimulus", case.get("stimulus")),
        ("Check", case.get("check")),
    )
    lines = []
    for label, value in fields:
        if isinstance(value, str) and value.strip():
            first, *rest = value.strip().splitlines()
            lines.append(f"// {label} {first}")
            lines.extend(f"//   {line}" if line else "//" for line in rest)
    return "\n".join(lines) + "\n\n" if lines else ""


def _render_vseq_base(env: EnvPlan) -> str:
    base_name = f"{env.name}_vseq_base"
    lines = [
        f"virtual class {base_name} extends uc_agent_base_pkg::uc_sequence_base #(uvm_sequence_item);",
        f"  `uvm_declare_p_sequencer({env.name}_env_pkg::{env.name}_vseqr)",
        "",
        f'  function new(string name = "{base_name}");',
        "    super.new(name);",
        "  endfunction",
    ]
    for agent in env.agents:
        interface_type = agent.plan.interface_type
        bus_name = agent.bus_name
        lines.extend([
            "",
            f"  protected function virtual {interface_type} get_{agent.name}_vif();",
            f"    virtual {interface_type} vif;",
            "    uvm_component env_scope;",
            "",
            "    env_scope = p_sequencer == null ? null : p_sequencer.get_parent();",
            "    if (env_scope == null) begin",
            f'      `uvm_fatal("VSEQ_NO_ENV", "Start the virtual sequence on the Env vseqr before looking up {bus_name}")',
            "      return null;",
            "    end",
            f'    if (!uvm_config_db #(virtual {interface_type})::get(env_scope, "", "{bus_name}", vif) || vif == null) begin',
            f'      `uvm_fatal("VSEQ_NO_VIF", $sformatf("Missing virtual interface {bus_name} in %s", env_scope.get_full_name()))',
            "    end",
            "    return vif;",
            "  endfunction",
        ])
    lines.extend(["endclass", ""])
    return "\n".join(lines)


def _render_vseq(case_id: str, env_name: str, body: Fill) -> str:
    return f"""class {case_id}_vseq extends {env_name}_vseq_base;
  `uvm_object_utils({case_id}_vseq)

  function new(string name = "{case_id}_vseq");
    super.new(name);
  endfunction

  virtual task body();
{render_fill(body, f"test.{case_id}.body", "    ")}
  endtask
endclass
"""


def _render_test(case_id: str, env_name: str, *, has_reset: bool) -> str:
    reset = "    env.vseqr.clk_rst_vif.apply_reset();\n" if has_reset else ""
    return f"""class {case_id}_test extends uvm_test;
  `uvm_component_utils({case_id}_test)

  {env_name}_env_pkg::{env_name}_env env;

  function new(string name, uvm_component parent);
    super.new(name, parent);
  endfunction

  virtual function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    env = {env_name}_env_pkg::{env_name}_env::type_id::create("env", this);
  endfunction

  virtual task run_phase(uvm_phase phase);
    {case_id}_vseq seq;

    phase.raise_objection(this);
    `uvm_info("TEST_START", $sformatf("Starting %s", get_type_name()), UVM_LOW)
{reset}    seq = {case_id}_vseq::type_id::create("seq");
    seq.start(env.vseqr);
    phase.drop_objection(this);
  endtask

  virtual function void report_phase(uvm_phase phase);
    super.report_phase(phase);
    `uvm_info("TEST_END", $sformatf("Finished %s", get_type_name()), UVM_LOW)
  endfunction
endclass
"""


def _render_test_package(package_name: str, headers: list[Path], hierarchical: Fill | None) -> str:
    members = [f'  `include "{path.as_posix()}"' for path in headers]
    if hierarchical is not None:
        members.insert(0, render_fill(hierarchical, "tests.hierarchical_sequences", "  "))
    body = "\n".join(members)
    return f"""package {package_name};
  import uvm_pkg::*;
  `include "uvm_macros.svh"

{body}
endpackage
"""


def plan_tests(description: Path, *, env: Path | None = None) -> TestPlan:
    """Validate registered case fills and render the implemented tests."""
    description = description.resolve()
    bench = env.resolve() if env is not None else description.with_name("testbench.yaml")
    document = load_description(bench)
    env_plan = plan_env(bench, testplan=description)
    return plan_test_sources(description, bench, env_plan, document.get("tests", {}))


def plan_test_sources(
    description: Path | None, bench: Path, env_plan: EnvPlan, config: dict, *,
    draft: bool = False, allow_incomplete: bool = False,
) -> TestPlan:
    validate_test_paths(bench, config)
    registered = config.get("cases", {})
    read_plan = description is not None and (not allow_incomplete or bool(registered and description.is_file()))
    if allow_incomplete:
        planned = {}
        if read_plan and description is not None:
            planned = _cases_from_plan(description, allow_incomplete=True)
        cases = {case_id: planned.get(case_id, ({}, {})) for case_id in registered}
    else:
        if description is None:
            raise ValueError(f"{bench}: Generating all planned tests requires a test plan")
        cases = _cases_from_plan(description)
        if registered.keys() != cases.keys():
            raise ValueError(f"{bench}: tests.cases does not match testplan.yaml. Generate the test templates first.")

    read_include = partial(load_fill_as_include, relative_to=bench.parent, allow_missing=True)
    read_body = read_include if draft else load_nonempty_fill
    bodies = {
        case_id: read_body(bench, f"tests.cases.{case_id}", registered[case_id])
        for case_id in cases
    }
    read_shared = read_include if draft else load_fill
    shared_path = config.get("hierarchical_sequences")
    hierarchical = read_shared(bench, "tests.hierarchical_sequences", shared_path) if shared_path else None
    fills = [*bodies.values()]
    if hierarchical is not None:
        fills.append(hierarchical)
    fill_paths = tuple((bench.parent / fill.path).resolve() for fill in fills)
    if overlap := set(fill_paths).intersection(env_plan.input_files):
        names = ", ".join(str(path) for path in sorted(overlap))
        raise ValueError(f"{bench}: Test fills overlap environment files: {names}")
    plan_inputs = (description,) if read_plan and description is not None else ()
    inputs = (*plan_inputs, bench, *env_plan.input_files, *fill_paths)
    test_dir = Path("tests")
    base = test_dir / "base" / f"{env_plan.name}_vseq_base.svh"
    sources = {base: _render_vseq_base(env_plan)}
    has_reset = env_plan.clock_reset is not None and env_plan.clock_reset.reset is not None
    for case_id, body in bodies.items():
        vseq = _render_vseq(case_id, env_plan.name, body)
        test = _render_test(case_id, env_plan.name, has_reset=has_reset)
        comments = _render_plan_comments(*cases[case_id])
        path = test_dir / f"{case_id}.svh"
        sources[path] = f"{comments}{vseq}\n{test}"
    package_name = env_plan.test_package_name
    sources[test_dir / f"{package_name}.sv"] = _render_test_package(package_name, list(sources), hierarchical)
    return TestPlan(sources, inputs, fill_paths)
