`ifndef UC_TRANSACTION_BASE_SVH
`define UC_TRANSACTION_BASE_SVH

// Concrete transactions declare their own fields and constraints and register
// with the UVM factory. They inherit the standard sequence item API.
virtual class uc_transaction_base extends uvm_sequence_item;
  function new(string name = "uc_transaction_base");
    super.new(name);
  endfunction
endclass

`endif
