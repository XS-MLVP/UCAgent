`ifndef UC_DRIVER_BASE_SVH
`define UC_DRIVER_BASE_SVH

// Contract
//
//   Types
//     ITEM_T  Request type.
//     RSP_T   Response type. Defaults to ITEM_T.
//     VIF_T   Virtual interface type.
//
//   Configuration
//     vif  Read through uvm_config_db #(VIF_T) during build_phase.
//
//   Subclass responsibilities
//     Factory        Register the concrete driver used by the agent.
//     drive_trans()  Drive one request through protocol completion.
//     response       Return an RSP_T response when expected, or null.
//
//   Base responsibilities
//     Sequencer handshake  Call get_next_item() and item_done().
//     Response routing     Copy the request IDs to each response.
virtual class uc_driver_base #(type ITEM_T, type VIF_T, type RSP_T = ITEM_T)
  extends uvm_driver #(ITEM_T, RSP_T);

  protected VIF_T vif;

  function new(string name, uvm_component parent);
    super.new(name, parent);
  endfunction

  virtual function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (!uvm_config_db #(VIF_T)::get(this, "", "vif", vif) || vif == null) begin
      `uvm_fatal("DRIVER_NO_VIF", "Missing or null virtual interface for config key 'vif'")
    end
  endfunction

  virtual task run_phase(uvm_phase phase);
    ITEM_T item;
    RSP_T response;

    super.run_phase(phase);
    forever begin
      seq_item_port.get_next_item(item);
      `uvm_info("DRV_RECEIVE", $sformatf("Request %0d: %s",
                item.get_transaction_id(), uc_transaction_text(item)), UVM_HIGH)
      response = null;
      drive_trans(item, response);
      if (response != null) begin
        response.set_id_info(item);
      end
      `uvm_info("DRV_DONE", $sformatf("Completed request %0d%s",
                item.get_transaction_id(),
                response == null ? "" : {", response: ", uc_transaction_text(response)}), UVM_HIGH)
      seq_item_port.item_done(response);
    end
  endtask

  pure virtual protected task drive_trans(ITEM_T item, output RSP_T response);
endclass

`endif
