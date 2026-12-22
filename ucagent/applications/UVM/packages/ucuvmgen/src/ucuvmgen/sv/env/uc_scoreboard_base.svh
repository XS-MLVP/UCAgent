`ifndef UC_SCOREBOARD_BASE_SVH
`define UC_SCOREBOARD_BASE_SVH

// Contract
//
//   Inputs   The generated subclass provides typed analysis inputs.
//   Checks   Implement the write callbacks needed by this scoreboard.
virtual class uc_scoreboard_base extends uvm_scoreboard;
  function new(string name, uvm_component parent);
    super.new(name, parent);
  endfunction
endclass

`endif
