package uc_agent_base_pkg;
  import uvm_pkg::*;

  `include "uvm_macros.svh"

  // Use a transaction's custom summary when provided, or print its UVM fields.
  function automatic string uc_transaction_text(uvm_object item);
    string summary;

    if (item == null) return "<null>";
    summary = item.convert2string();
    if (summary != "") return summary;
    return {"\n", item.sprint()};
  endfunction

  `include "uc_transaction_base.svh"
  `include "uc_monitor_base.svh"
  `include "uc_driver_base.svh"
  `include "uc_sequence_base.svh"
  `include "uc_sequencer_base.svh"
  `include "uc_agent_base.svh"
endpackage
