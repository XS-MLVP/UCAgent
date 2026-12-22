`ifndef UC_SEQUENCE_BASE_SVH
`define UC_SEQUENCE_BASE_SVH

// Contract
//
//   Types
//     ITEM_T         Request type.
//     RSP_T          Response type. Defaults to ITEM_T.
//
//   Execution
//     body()         Define transaction creation, sending, and response handling.
//     start()        The caller supplies the compatible sequencer.
//     Factory        Register each concrete Sequence that is created by type_id.
virtual class uc_sequence_base #(type ITEM_T = uvm_sequence_item, type RSP_T = ITEM_T)
  extends uvm_sequence #(ITEM_T, RSP_T);

  function new(string name = "uc_sequence_base");
    super.new(name);
  endfunction

  virtual function void mid_do(uvm_sequence_item item);
    super.mid_do(item);
    if (item.is_item()) begin
      `uvm_info("SEQ_SUBMIT", {"Submitting item: ", uc_transaction_text(item)}, UVM_HIGH)
    end
  endfunction
endclass

`endif
