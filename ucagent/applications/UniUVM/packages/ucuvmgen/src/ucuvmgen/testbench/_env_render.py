"""Render SystemVerilog classes and the package for an assembled environment."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from ..component import item_type_arguments

if TYPE_CHECKING:
    from .env import AgentInstance


def _analysis_callback(agent: AgentInstance, *, indent: str = "") -> str:
    return (
        f"{indent}virtual function void write_{agent.name}({agent.plan.item_type} item);\n"
        f"{indent}endfunction"
    )


def render_analysis_component(
    class_name: str,
    base_class: str,
    agents: list[AgentInstance],
    implementation: str,
    *,
    constructor_lines: tuple[str, ...] = (),
) -> str:
    inputs_type = f"{class_name}_inputs"
    lines = [f"virtual class {inputs_type} extends uc_env_base_pkg::{base_class};"]
    for agent in agents:
        lines.append(
            f"  uvm_analysis_imp_{agent.name} #({agent.plan.item_type}, {inputs_type})"
            f" {agent.name}_in;"
        )
    lines.extend(["", "  function new(string name, uvm_component parent);", "    super.new(name, parent);"])
    for agent in agents:
        lines.append(f'    {agent.name}_in = new("{agent.name}_in", this);')
    lines.append("  endfunction")
    for agent in agents:
        lines.extend(["", _analysis_callback(agent, indent="  ")])
    lines.extend([
        "endclass",
        "",
        f"class {class_name} extends {inputs_type};",
        f"  `uvm_component_utils({class_name})",
        "",
        implementation,
    ])
    lines.extend([
        "",
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        *constructor_lines,
        "  endfunction",
    ])
    lines.extend(["endclass", ""])
    return "\n".join(lines)


def render_virtual_sequencer(name: str, agents: list[AgentInstance], *, has_clock: bool) -> str:
    vseqr_type = f"{name}_vseqr"
    lines = [
        f"class {vseqr_type} extends uc_env_base_pkg::uc_virtual_sequencer_base;",
        f"  `uvm_component_utils({vseqr_type})",
        "",
    ]
    if has_clock:
        lines.append("  virtual uc_clk_rst_if clk_rst_vif;")
    for agent in agents:
        if agent.mode == "active":
            items = item_type_arguments(agent.plan.item_type, agent.plan.response_type)
            lines.append(f"  uc_agent_base_pkg::uc_sequencer_base #({items}) {agent.name}_seqr;")
    lines.extend([
        "",
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        "  endfunction",
        "endclass",
        "",
    ])
    return "\n".join(lines)


def render_env(
    name: str, agents: list[AgentInstance], analysis_components: tuple[str, ...], *, has_clock: bool
) -> str:
    vseqr_type = f"{name}_vseqr"
    env_type = f"{name}_env"
    active_agents = [agent for agent in agents if agent.mode == "active"]
    # Escape standalone SV member names so an instance such as reg keeps its UVM name.
    members = {name: f"\\{name} " for name in (*[agent.name for agent in agents], *analysis_components)}
    lines = [
        f"class {env_type} extends uc_env_base_pkg::uc_env_base #({vseqr_type});",
        f"  `uvm_component_utils({env_type})",
        "",
    ]
    for agent in agents:
        agent_type = agent.plan.name
        lines.append(f"  {agent_type}_agent_pkg::{agent_type}_agent {members[agent.name]};")
    for instance in analysis_components:
        lines.append(f"  {name}_{instance} {members[instance]};")
    lines.extend([
        "",
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        "  endfunction",
        "",
        "  virtual function void build_phase(uvm_phase phase);",
        "    super.build_phase(phase);",
    ])
    if has_clock:
        lines.extend([
            '    if (!uvm_config_db #(virtual uc_clk_rst_if)::get(this, "", "clk_rst_vif", vseqr.clk_rst_vif) ||',
            "        vseqr.clk_rst_vif == null) begin",
            '      `uvm_fatal("ENV_NO_CLK_RST", "Missing virtual clock/reset interface")',
            "    end",
        ])
    for agent in agents:
        instance = agent.name
        vif_type = f"virtual {agent.plan.interface_type}"
        agent_type = agent.plan.name
        lines.extend([
            f"    begin : configure_{instance}",
            f"      {vif_type} vif;",
            f'      if (!uvm_config_db #({vif_type})::get(this, "", "{agent.bus_name}", vif) || vif == null) begin',
            f'        `uvm_fatal("ENV_NO_VIF", "Missing or null interface for config key \'{agent.bus_name}\'")',
            "      end",
            f'      uvm_config_db #({vif_type})::set(this, "{instance}", "vif", vif);',
            f'      uvm_config_db #(uvm_active_passive_enum)::set(this, "{instance}", "is_active", UVM_{agent.mode.upper()});',
            f'      {members[instance]}= {agent_type}_agent_pkg::{agent_type}_agent::type_id::create("{instance}", this);',
            "    end",
        ])
    for instance in analysis_components:
        lines.append(f'    {members[instance]}= {name}_{instance}::type_id::create("{instance}", this);')
    lines.extend([
        "  endfunction",
        "",
        "  virtual function void connect_phase(uvm_phase phase);",
        "    super.connect_phase(phase);",
    ])
    for agent in active_agents:
        lines.append(f"    vseqr.{agent.name}_seqr = {members[agent.name]}.get_sequencer();")
    for agent in agents:
        for component in analysis_components:
            lines.append(f"    {members[agent.name]}.analysis_port.connect({members[component]}.{agent.name}_in);")
    lines.extend(["  endfunction", "endclass", ""])
    return "\n".join(lines)


def render_env_package(name: str, headers: Iterable[Path]) -> str:
    includes = "\n".join(f'  `include "{header.as_posix()}"' for header in headers)
    return f"""package {name}_env_pkg;
  import uvm_pkg::*;
  `include "uvm_macros.svh"

{includes}
endpackage
"""
