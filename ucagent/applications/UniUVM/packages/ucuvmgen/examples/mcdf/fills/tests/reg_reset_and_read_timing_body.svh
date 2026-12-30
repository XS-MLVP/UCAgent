regbus_seq_pkg::regbus_read_reg_seq rs;
virtual regbus_if rvif;
logic [7:0] addr;
logic [31:0] exp_val;
logic [31:0] prev_val;

rvif = get_reg_cmd_vif();

for (int i = 0; i < 9; i++) begin
  if (i < 3) begin
    addr = (i == 0) ? 8'h00 : ((i == 1) ? 8'h04 : 8'h08);
    exp_val = 32'h0000_0007;
  end else if (i < 6) begin
    addr = (i == 3) ? 8'h00 : ((i == 4) ? 8'h04 : 8'h08);
    exp_val = 32'h0000_0007;
  end else begin
    addr = (i == 6) ? 8'h10 : ((i == 7) ? 8'h14 : 8'h18);
    exp_val = 32'h0000_0020;
  end
  if (i >= 3 && i < 6) begin
    repeat (2) @(posedge rvif.clk);
  end
  rs = regbus_seq_pkg::regbus_read_reg_seq::type_id::create($sformatf("rd%0d", i));
  rs.addr = addr;
  rs.start(p_sequencer.reg_cmd_seqr, this);
  if (rs.readback !== exp_val) begin
    `uvm_error("REG_RESET_VALUE", $sformatf("addr=%02h expected=%08h actual=%08h", addr, exp_val, rs.readback))
  end
  if (i == 6) begin
    prev_val = rs.readback;
    repeat (2) @(posedge rvif.clk);
    if (rvif.data_out !== prev_val) begin
      `uvm_error("REG_READ_HOLD", $sformatf("cmd_data_o changed while idle: expected=%08h actual=%08h", prev_val, rvif.data_out))
    end
  end
end

prev_val = rvif.data_out;
repeat (2) @(posedge rvif.clk);
rs = regbus_seq_pkg::regbus_read_reg_seq::type_id::create("rd_reserved");
rs.addr = 8'h0C;
rs.start(p_sequencer.reg_cmd_seqr, this);
if (rs.readback !== prev_val) begin
  `uvm_error("REG_RESERVED_HOLD", $sformatf("reserved read changed cmd_data_o: expected hold=%08h actual=%08h", prev_val, rs.readback))
end
repeat (2) @(posedge rvif.clk);
