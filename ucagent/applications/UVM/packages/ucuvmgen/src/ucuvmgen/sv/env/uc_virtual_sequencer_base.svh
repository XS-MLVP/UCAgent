`ifndef UC_VIRTUAL_SEQUENCER_BASE_SVH
`define UC_VIRTUAL_SEQUENCER_BASE_SVH

// Contract
//
//   Topology
//     The concrete Virtual Sequencer declares the typed handles used by its
//     Virtual Sequences. The Env connects those handles to its Agents.
//
//   Execution
//     Start Virtual Sequences here. They send items through the Agent Sequencers.
//     Register the concrete Virtual Sequencer with the UVM factory.
virtual class uc_virtual_sequencer_base
  extends uc_agent_base_pkg::uc_sequencer_base #(uvm_sequence_item);

  function new(string name, uvm_component parent);
    super.new(name, parent);
  endfunction
endclass

`endif
