regbus_seq_pkg::regbus_write_reg_seq ws;
regbus_seq_pkg::regbus_read_reg_seq rs;
logic [7:0] addr;
logic [31:0] wdata;
logic [31:0] exp_rd;

for (int i = 0; i < 8; i++) begin
  case (i)
    0: begin addr = 8'h00; wdata = 32'h0000_0001; exp_rd = 32'h0000_0001; end
    1: begin addr = 8'h04; wdata = 32'h0000_000A; exp_rd = 32'h0000_000A; end
    2: begin addr = 8'h08; wdata = 32'h0000_0015; exp_rd = 32'h0000_0015; end
    3: begin addr = 8'h00; wdata = 32'h0000_001E; exp_rd = 32'h0000_001E; end
    4: begin addr = 8'h04; wdata = 32'hFFFF_FFE1; exp_rd = 32'h0000_0021; end
    5: begin addr = 8'h08; wdata = 32'hFFFF_FFEB; exp_rd = 32'h0000_002B; end
    6: begin addr = 8'h00; wdata = 32'hFFFF_FFF5; exp_rd = 32'h0000_0035; end
    default: begin addr = 8'h04; wdata = 32'hFFFF_FFFF; exp_rd = 32'h0000_003F; end
  endcase
  ws = regbus_seq_pkg::regbus_write_reg_seq::type_id::create($sformatf("wr%0d", i));
  ws.addr = addr;
  ws.data = wdata;
  ws.start(p_sequencer.reg_cmd_seqr, this);

  rs = regbus_seq_pkg::regbus_read_reg_seq::type_id::create($sformatf("rd%0d", i));
  rs.addr = addr;
  rs.start(p_sequencer.reg_cmd_seqr, this);
  if (rs.readback !== exp_rd) begin
    `uvm_error("REG_WRITE_READBACK", $sformatf("i=%0d addr=%02h wrote=%08h expected=%08h actual=%08h",
      i, addr, wdata, exp_rd, rs.readback))
  end
  if (rs.readback[31:6] !== 26'h0) begin
    `uvm_error("REG_RESERVED_BITS", $sformatf("addr=%02h reserved bits not zero: %08h", addr, rs.readback))
  end
end
