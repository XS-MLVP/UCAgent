regbus_seq_pkg::regbus_write_reg_seq ws;
channel_seq_pkg::channel_send_beat_seq cs;
fmt_seq_pkg::fmt_grant_packet_seq gs;
virtual fmt_if fvif;
logic [7:0] addr;
logic [31:0] cfg;
int unsigned ch;
int unsigned len;

fvif = get_formatter_vif();

for (int i = 0; i < 8; i++) begin
  ch = i % 3;
  addr = (ch == 0) ? 8'h00 : ((ch == 1) ? 8'h04 : 8'h08);
  cfg = 32'h0000_0007 | (i << 3);
  if (i == 0) begin
    len = 4;
  end else if (i == 1) begin
    len = 8;
  end else if (i == 2) begin
    len = 16;
  end else begin
    len = 32;
  end

  ws = regbus_seq_pkg::regbus_write_reg_seq::type_id::create($sformatf("cfg%0d", i));
  ws.addr = addr;
  ws.data = cfg;
  ws.start(p_sequencer.reg_cmd_seqr, this);
  repeat (2) @(posedge fvif.clk);

  for (int b = 0; b < len; b++) begin
    cs = channel_seq_pkg::channel_send_beat_seq::type_id::create($sformatf("c%0d_b%0d", i, b));
    cs.data = 32'hF000_0000 | (i << 24) | b;
    cs.delay_cycles = 0;
    if (ch == 0) begin
      cs.start(p_sequencer.ch0_input_seqr, this);
    end else if (ch == 1) begin
      cs.start(p_sequencer.ch1_input_seqr, this);
    end else begin
      cs.start(p_sequencer.ch2_input_seqr, this);
    end
  end

  gs = fmt_seq_pkg::fmt_grant_packet_seq::type_id::create($sformatf("g%0d", i));
  gs.grant_delay = 0;
  gs.start(p_sequencer.formatter_seqr, this);
  do @(posedge fvif.clk); while (fvif.packet_end !== 1'b1);
  repeat (2) @(posedge fvif.clk);
end
