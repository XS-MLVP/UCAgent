"""Render Driver, Monitor, and Sequencer classes for a VIP Agent."""

from dataclasses import dataclass
from pathlib import Path

from ..component import Fill, FillLoader, item_type_arguments, load_fill, render_fill


@dataclass(frozen=True)
class TransactorSpec:
    class_name: str
    item_type: str
    interface_type: str
    implementation: Fill


def transactor_spec(
    path: Path, kind: str, component: dict[str, str], hook: str, *, read_fill: FillLoader = load_fill
) -> TransactorSpec:
    implementation = read_fill(path, f"{kind}.{hook}", component[hook])

    return TransactorSpec(
        class_name=component["class_name"],
        item_type=component["item_type"],
        interface_type=component["interface_type"],
        implementation=implementation,
    )


def render_transactor(
    spec: TransactorSpec, kind: str, hook: str, parameters: str = "", *, response_type: str | None = None
) -> str:
    body = render_fill(spec.implementation, f"{kind}.{hook}", "    ")
    response_parameter = ""
    response_alias = ""
    if response_type is not None:
        if response_type != spec.item_type:
            response_parameter = f",\n    .RSP_T({response_type})"
        response_alias = f"\n  typedef {response_type} response_t;"
    return f"""class {spec.class_name} extends uc_agent_base_pkg::uc_{kind}_base #(
    .ITEM_T({spec.item_type}),
    .VIF_T(virtual {spec.interface_type}){response_parameter}
  );
  `uvm_component_utils({spec.class_name})

  typedef {spec.item_type} item_t;{response_alias}

  function new(string name, uvm_pkg::uvm_component parent);
    super.new(name, parent);
  endfunction

  protected virtual task {hook}({parameters});
{body}
  endtask
endclass
"""


def render_driver(spec: TransactorSpec, response_type: str | None = None) -> str:
    return render_transactor(
        spec, "driver", "drive_trans", "item_t item, output response_t response",
        response_type=response_type or spec.item_type,
    )


def render_monitor(spec: TransactorSpec) -> str:
    return render_transactor(spec, "monitor", "collect_trans")


def render_seqr(class_name: str, item_type: str, response_type: str | None = None) -> str:
    items = item_type_arguments(item_type, response_type)
    return f"""class {class_name} extends uc_agent_base_pkg::uc_sequencer_base #({items});
  `uvm_component_utils({class_name})

  function new(string name, uvm_pkg::uvm_component parent);
    super.new(name, parent);
  endfunction
endclass
"""
