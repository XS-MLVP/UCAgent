`ifndef UC_ENV_BASE_SVH
`define UC_ENV_BASE_SVH

// Contract
//
//   Types      VSEQR_T is a factory-registered virtual sequencer type.
//   Build      Call super.build_phase() to create vseqr.
//   Connect    The generated Env binds the active Agents' sequencers.
//   Public API Start virtual sequences on vseqr.
virtual class uc_env_base #(type VSEQR_T) extends uvm_env;
  VSEQR_T vseqr;

  function new(string name, uvm_component parent);
    super.new(name, parent);
  endfunction

  virtual function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    vseqr = VSEQR_T::type_id::create("vseqr", this);
  endfunction
endclass

`endif
