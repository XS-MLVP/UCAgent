`ifndef UC_MONITOR_BASE_SVH
`define UC_MONITOR_BASE_SVH

// Contract
//
//   Types
//     ITEM_T  Type of each observed transaction.
//     VIF_T   Virtual interface type.
//
//   Configuration
//     vif  Read through uvm_config_db #(VIF_T) during build_phase.
//
//   Subclass responsibilities
//     Factory          Register the concrete monitor used by the agent.
//     collect_trans()  Own sampling loops and threads for the entire run_phase.
//     publish(item)    Publish each completed observation as a fresh snapshot.
//
//   Public API
//     analysis_port  Broadcast observed transactions to subscribers.
virtual class uc_monitor_base #(type ITEM_T, type VIF_T) extends uvm_monitor;

  protected VIF_T vif;
  uvm_analysis_port #(ITEM_T) analysis_port;

  function new(string name, uvm_component parent);
    super.new(name, parent);
    analysis_port = new("analysis_port", this);
  endfunction

  virtual function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (!uvm_config_db #(VIF_T)::get(this, "", "vif", vif) || vif == null) begin
      `uvm_fatal("MONITOR_NO_VIF", "Missing or null virtual interface for config key 'vif'")
    end
  endfunction

  virtual task run_phase(uvm_phase phase);
    super.run_phase(phase);
    collect_trans();
  endtask

  pure virtual protected task collect_trans();

  protected function void publish(ITEM_T item);
    `uvm_info("MON_PUBLISH", {"Publishing observed item: ", uc_transaction_text(item)}, UVM_HIGH)
    analysis_port.write(item);
  endfunction
endclass

`endif
