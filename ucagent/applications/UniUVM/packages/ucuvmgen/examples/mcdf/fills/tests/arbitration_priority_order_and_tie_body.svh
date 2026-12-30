regbus_seq_pkg::regbus_write_reg_seq ws;
mcdf_ch_burst_seq burst0;
mcdf_ch_burst_seq burst1;
mcdf_ch_burst_seq burst2;
mcdf_fmt_grant_seq gseq;
virtual fmt_if fvif;
int unsigned p0;
int unsigned p1;
int unsigned p2;
logic [31:0] base;
logic [31:0] cfg;

fvif = get_formatter_vif();

for (int sc = 0; sc < 3; sc++) begin
  case (sc)
    0: begin p0 = 3; p1 = 2; p2 = 1; end
    1: begin p0 = 3; p1 = 0; p2 = 2; end
    default: begin p0 = 3; p1 = 3; p2 = 3; end
  endcase

  cfg = 32'h0000_0001 | (p0 << 1);
  ws = regbus_seq_pkg::regbus_write_reg_seq::type_id::create($sformatf("p%0d_c0", sc));
  ws.addr = 8'h00;
  ws.data = cfg;
  ws.start(p_sequencer.reg_cmd_seqr, this);
  cfg = 32'h0000_0001 | (p1 << 1);
  ws = regbus_seq_pkg::regbus_write_reg_seq::type_id::create($sformatf("p%0d_c1", sc));
  ws.addr = 8'h04;
  ws.data = cfg;
  ws.start(p_sequencer.reg_cmd_seqr, this);
  cfg = 32'h0000_0001 | (p2 << 1);
  ws = regbus_seq_pkg::regbus_write_reg_seq::type_id::create($sformatf("p%0d_c2", sc));
  ws.addr = 8'h08;
  ws.data = cfg;
  ws.start(p_sequencer.reg_cmd_seqr, this);
  repeat (2) @(posedge fvif.clk);

  base = 32'h3000_0000 + (sc << 24);
  fork
    begin
      burst0 = mcdf_ch_burst_seq::type_id::create($sformatf("p%0d_b0", sc));
      burst0.base_data = base | 32'h0001_0000;
      burst0.beat_count = 4;
      burst0.delay_cycles = 0;
      burst0.start(p_sequencer.ch0_input_seqr, this);
    end
    begin
      burst1 = mcdf_ch_burst_seq::type_id::create($sformatf("p%0d_b1", sc));
      burst1.base_data = base | 32'h0002_0000;
      burst1.beat_count = 4;
      burst1.delay_cycles = 0;
      burst1.start(p_sequencer.ch1_input_seqr, this);
    end
    begin
      burst2 = mcdf_ch_burst_seq::type_id::create($sformatf("p%0d_b2", sc));
      burst2.base_data = base | 32'h0003_0000;
      burst2.beat_count = 4;
      burst2.delay_cycles = 0;
      burst2.start(p_sequencer.ch2_input_seqr, this);
    end
    begin
      gseq = mcdf_fmt_grant_seq::type_id::create($sformatf("p%0d_g", sc));
      gseq.grant_count = 3;
      gseq.grant_delay = 0;
      gseq.start(p_sequencer.formatter_seqr, this);
    end
  join
  do @(posedge fvif.clk); while (fvif.packet_end !== 1'b1);
  repeat (2) @(posedge fvif.clk);
end
