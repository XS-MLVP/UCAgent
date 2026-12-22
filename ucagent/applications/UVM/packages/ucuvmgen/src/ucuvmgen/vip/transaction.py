"""Render a concrete transaction and its public package."""

from dataclasses import dataclass
from pathlib import Path

from ..component import Fill, FillLoader, load_fill, render_fill, validate_fields


@dataclass(frozen=True)
class TransactionSpec:
    package_name: str
    class_name: str
    definition: Fill
    section: str

    @property
    def item_type(self) -> str:
        return f"{self.package_name}::{self.class_name}"


def transaction_spec(
    description: Path, name: str, values: object, *, response: bool = False, read_fill: FillLoader = load_fill
) -> TransactionSpec:
    section = "response_transaction" if response else "transaction"
    suffix = "rsp" if response else "txn"
    validate_fields(description, section, values, {"definition": None})
    definition = read_fill(description, f"{section}.definition", values["definition"])
    class_name = f"{name}_{suffix}"
    return TransactionSpec(f"{class_name}_pkg", class_name, definition, section)


def render_transaction(spec: TransactionSpec) -> str:
    return f"""package {spec.package_name};
  import uvm_pkg::*;
  `include "uvm_macros.svh"

  class {spec.class_name} extends uc_agent_base_pkg::uc_transaction_base;
{render_fill(spec.definition, f"{spec.section}.definition", "    ")}

    function new(string name = "{spec.class_name}");
      super.new(name);
    endfunction
  endclass
endpackage
"""
