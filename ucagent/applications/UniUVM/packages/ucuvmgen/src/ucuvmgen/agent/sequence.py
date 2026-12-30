"""Render transaction-typed Sequences in an independent Agent package."""

from pathlib import Path
import re

from ..component import Fill, FillLoader, SV_IDENTIFIER, item_type_arguments, load_fill, render_fill


def sequence_fill_path(agent: str, operation: str) -> Path:
    if re.fullmatch(SV_IDENTIFIER, operation) is None:
        raise ValueError(f"Sequence name must be a valid SystemVerilog identifier: {operation}")
    return Path("fills/sequences") / f"{agent}_{operation}_seq.svh"


def load_sequences(
    description: Path, definitions: object, *, read_fill: FillLoader = load_fill
) -> dict[str, Fill]:
    if not isinstance(definitions, dict):
        raise ValueError(f"{description}: sequences must be a mapping keyed by sequence name")
    sequences = {}
    for name, path in definitions.items():
        if not re.fullmatch(SV_IDENTIFIER, name):
            raise ValueError(f"{description}: sequences contains an invalid sequence name: {name}")
        field = f"sequences.{name}"
        fill = read_fill(description, field, path)
        if not fill.source.strip():
            raise ValueError(f"{description}: {field} has an empty fill file: {fill.path}")
        sequences[name] = fill
    return sequences


def _render_sequence(class_name: str, item_type: str, response_type: str, role: str, definition: Fill) -> str:
    items = item_type_arguments(item_type, response_type)
    return f"""  class {class_name} extends uc_agent_base_pkg::uc_sequence_base #({items});
    typedef {item_type} item_t;
    typedef {response_type} response_t;
    `uvm_object_utils({class_name})

    function new(string name = "{class_name}");
      super.new(name);
    endfunction

{render_fill(definition, role, "    ")}
  endclass"""


def render_sequence_package(
    name: str, item_type: str, response_type: str, sequences: dict[str, Fill]
) -> str:
    classes = "\n\n".join(
        _render_sequence(f"{name}_{operation}_seq", item_type, response_type, f"sequence.{operation}", definition)
        for operation, definition in sequences.items()
    )
    return f"""package {name}_seq_pkg;
  import uvm_pkg::*;
  `include "uvm_macros.svh"

{classes}
endpackage
"""
