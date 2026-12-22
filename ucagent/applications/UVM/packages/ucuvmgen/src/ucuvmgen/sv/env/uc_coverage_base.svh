`ifndef UC_COVERAGE_BASE_SVH
`define UC_COVERAGE_BASE_SVH

// Contract
//
//   Inputs     The generated subclass provides typed analysis inputs.
//   Sampling   Implement the write callbacks that sample project covergroups.
//   Lifecycle  Construct embedded covergroups in the concrete constructor.
virtual class uc_coverage_base extends uvm_component;
  function new(string name, uvm_component parent);
    super.new(name, parent);
  endfunction
endclass

`endif
