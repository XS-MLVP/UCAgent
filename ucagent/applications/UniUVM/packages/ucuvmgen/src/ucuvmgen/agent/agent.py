"""Generate all classes of an Agent from one structural description."""

from dataclasses import dataclass
from pathlib import Path
import re

from ..component import (
    FillLoader,
    SV_IDENTIFIER,
    SV_QUALIFIED_IDENTIFIER,
    load_description,
    load_fill,
    validate_fields,
)
from ..output import write_components
from ._agent_components import render_driver, render_monitor, render_seqr, transactor_spec
from .interface import render_interface
from .sequence import load_sequences, render_sequence_package
from .transaction import render_transaction, transaction_spec


@dataclass(frozen=True)
class AgentPlan:
    name: str
    item_type: str
    response_type: str
    interface_type: str
    driven_signals: frozenset[str]
    sources: dict[str, str]
    input_files: tuple[Path, ...]
    obsolete: tuple[str, ...]


def plan_agent(
    description: Path, *, read_fill: FillLoader = load_fill, document: object | None = None,
) -> AgentPlan:
    """Validate and render an Agent without writing any files."""
    description = description.resolve()
    if document is None:
        document = load_description(description)
    if not isinstance(document, dict) or "agent" not in document:
        raise ValueError(f"{description}: Expected a top-level agent mapping")
    agent = document["agent"]
    validate_fields(description, "agent", agent, {}, groups=("driver", "monitor"))
    if ("item_type" in document) == ("transaction" in document):
        raise ValueError(f"{description}: The root must declare exactly one of transaction and item_type")

    groups = ("agent", "interface")
    groups += tuple(field for field in ("sequences", "response_transaction") if field in document)
    fields = {"name": SV_IDENTIFIER}
    if "transaction" in document:
        groups += ("transaction",)
    else:
        fields["item_type"] = SV_QUALIFIED_IDENTIFIER
    validate_fields(description, "Agent description root", document, fields, groups=groups)

    interface = document["interface"]
    validate_fields(description, "interface", interface, {"declarations": None}, groups=("drives",))
    drives = interface["drives"]
    if not isinstance(drives, list) or not all(
        isinstance(signal, str) and re.fullmatch(SV_IDENTIFIER, signal) for signal in drives
    ):
        raise ValueError(f"{description}: interface.drives must be a list of valid interface signal names and may be empty")
    driven_signals = frozenset(drives)
    if len(driven_signals) != len(drives):
        raise ValueError(f"{description}: interface.drives contains duplicate signals")
    validate_fields(description, "agent.driver", agent["driver"], {"drive_trans": None})
    validate_fields(description, "agent.monitor", agent["monitor"], {"collect_trans": None})

    name = document["name"]
    class_name = f"{name}_agent"
    seqr_type = f"{name}_seqr"
    transaction = (
        transaction_spec(description, name, document["transaction"], read_fill=read_fill)
        if "transaction" in document else None
    )
    item_type = transaction.item_type if transaction else document["item_type"]
    response_type = item_type
    response_transaction = None
    if "response_transaction" in document:
        response = document["response_transaction"]
        if isinstance(response, dict) and "item_type" in response:
            validate_fields(description, "response_transaction", response, {"item_type": SV_QUALIFIED_IDENTIFIER})
            response_type = response["item_type"]
        else:
            response_transaction = transaction_spec(description, name, response, response=True, read_fill=read_fill)
            response_type = response_transaction.item_type

    sequences = load_sequences(description, document.get("sequences", {}), read_fill=read_fill)
    interface_type = f"{name}_if"
    declarations = read_fill(description, "interface.declarations", interface["declarations"])
    shared = {"item_type": item_type, "interface_type": interface_type}
    driver = transactor_spec(
        description,
        "agent.driver",
        {**shared, "class_name": f"{name}_driver", **agent["driver"]},
        "drive_trans",
        read_fill=read_fill,
    )
    monitor = transactor_spec(
        description,
        "agent.monitor",
        {**shared, "class_name": f"{name}_monitor", **agent["monitor"]},
        "collect_trans",
        read_fill=read_fill,
    )

    response_parameter = f",\n    .RSP_T({response_type})" if response_type != item_type else ""
    source = f"""class {class_name} extends uc_agent_base_pkg::uc_agent_base #(
    .ITEM_T({item_type}),
    .VIF_T(virtual {interface_type}),
    .DRIVER_T({driver.class_name}),
    .MONITOR_T({monitor.class_name}){response_parameter}
  );
  `uvm_component_utils({class_name})

  function new(string name, uvm_pkg::uvm_component parent);
    super.new(name, parent);
  endfunction

  protected virtual function sequencer_t create_sequencer();
    return {seqr_type}::type_id::create("seqr", this);
  endfunction
endclass
"""
    inputs = [
        description,
        (description.parent / declarations.path).resolve(),
        (description.parent / driver.implementation.path).resolve(),
        (description.parent / monitor.implementation.path).resolve(),
    ]
    outputs = {f"{interface_type}.sv": render_interface(interface_type, declarations)}
    for definition in (transaction, response_transaction):
        if definition is not None:
            outputs[f"{definition.package_name}.sv"] = render_transaction(definition)
            inputs.append((description.parent / definition.definition.path).resolve())
    sequence_pkg = f"sequence/{name}_seq_pkg.sv"
    if sequences:
        outputs[sequence_pkg] = render_sequence_package(name, item_type, response_type, sequences)
        inputs.extend((description.parent / fill.path).resolve() for fill in sequences.values())
    outputs.update({
        f"{driver.class_name}.svh": render_driver(driver, response_type),
        f"{monitor.class_name}.svh": render_monitor(monitor),
        f"{seqr_type}.svh": render_seqr(seqr_type, item_type, response_type),
        f"{class_name}.svh": source,
        f"{name}_agent_pkg.sv": render_agent_package(name),
    })
    obsolete = () if sequences else (sequence_pkg,)
    return AgentPlan(name, item_type, response_type, interface_type, driven_signals, outputs, tuple(inputs), obsolete)


def render_agent_package(name: str) -> str:
    headers = "\n".join(
        f'  `include "{name}_{role}.svh"' for role in ("driver", "monitor", "seqr", "agent")
    )
    return f"""package {name}_agent_pkg;
  import uvm_pkg::*;
  `include "uvm_macros.svh"

{headers}
endpackage
"""


def write_agent_plan(plan: AgentPlan, directory: Path) -> list[Path]:
    return write_components(
        {directory / name: source for name, source in plan.sources.items()},
        input_files=plan.input_files, obsolete=tuple(directory / path for path in plan.obsolete),
    )


def generate_agent(description: Path, output: Path | None = None) -> list[Path]:
    plan = plan_agent(description)
    directory = output if output is not None else description.resolve().parent / "generated"
    return write_agent_plan(plan, directory)
