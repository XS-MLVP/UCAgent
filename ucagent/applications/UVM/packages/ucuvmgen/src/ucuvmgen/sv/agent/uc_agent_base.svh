`ifndef UC_AGENT_BASE_SVH
`define UC_AGENT_BASE_SVH

// Contract
//
//   Types
//     ITEM_T / VIF_T        Request, observed transaction, and virtual interface types.
//     RSP_T                 Response type. Defaults to ITEM_T.
//     DRIVER_T / MONITOR_T  Factory-registered concrete child types.
//
//   Configuration
//     vif        Set on the agent through uvm_config_db #(VIF_T).
//     is_active  Set UVM_ACTIVE or UVM_PASSIVE through Config DB.
//
//   Lifecycle
//     Active           Build the monitor, driver, and sequencer.
//     Passive          Build the monitor only.
//     VIF setup        Forward the agent's VIF to its children.
//     Phase overrides  Call super in build_phase and connect_phase.
//     create_sequencer()  Select the concrete sequencer when the agent is active.
//
//   Public API
//     analysis_port    Connect to scoreboard and coverage subscribers.
//     get_sequencer()  Start sequences here. Returns null when passive.
virtual class uc_agent_base #(
  type ITEM_T,
  type VIF_T,
  type DRIVER_T,
  type MONITOR_T,
  type RSP_T = ITEM_T
) extends uvm_agent;

  typedef uc_sequencer_base #(ITEM_T, RSP_T) sequencer_t;

  local uc_driver_base #(ITEM_T, VIF_T, RSP_T) driver;
  local uc_monitor_base #(ITEM_T, VIF_T) monitor;
  local sequencer_t seqr;

  uvm_analysis_port #(ITEM_T) analysis_port;

  function new(string name, uvm_component parent);
    super.new(name, parent);
    analysis_port = new("analysis_port", this);
  endfunction

  virtual function void build_phase(uvm_phase phase);
    VIF_T vif;

    super.build_phase(phase);
    if (!uvm_config_db #(VIF_T)::get(this, "", "vif", vif) || vif == null) begin
      `uvm_fatal("AGENT_NO_VIF", "Missing or null virtual interface for config key 'vif'")
    end

    uvm_config_db #(VIF_T)::set(this, "monitor", "vif", vif);
    monitor = MONITOR_T::type_id::create("monitor", this);

    if (get_is_active() == UVM_ACTIVE) begin
      uvm_config_db #(VIF_T)::set(this, "driver", "vif", vif);
      driver = DRIVER_T::type_id::create("driver", this);
      seqr = create_sequencer();
    end
  endfunction

  virtual function void connect_phase(uvm_phase phase);
    super.connect_phase(phase);
    monitor.analysis_port.connect(analysis_port);
    if (driver != null) begin
      driver.seq_item_port.connect(seqr.seq_item_export);
    end
  endfunction

  protected virtual function sequencer_t create_sequencer();
    sequencer_t created_seqr;
    created_seqr = new("seqr", this);
    return created_seqr;
  endfunction

  function sequencer_t get_sequencer();
    return seqr;
  endfunction
endclass

`endif
