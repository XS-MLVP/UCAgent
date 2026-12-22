`ifndef UC_SEQUENCER_BASE_SVH
`define UC_SEQUENCER_BASE_SVH

// Contract
//
//   Types
//     ITEM_T / RSP_T   Match the request and response types of the driver and sequences.
//
//   Public API
//     seq_item_export   Connect the driver's seq_item_port here.
//     sequence.start()  Pass this sequencer to start a sequence.
//
//   Runtime
//     Arbitration  Use standard UVM arbitration.
//     Responses    UVM routes responses using the IDs set by the driver.
class uc_sequencer_base #(type ITEM_T, type RSP_T = ITEM_T) extends uvm_sequencer #(ITEM_T, RSP_T);
  function new(string name, uvm_component parent);
    super.new(name, parent);
  endfunction
endclass

`endif
