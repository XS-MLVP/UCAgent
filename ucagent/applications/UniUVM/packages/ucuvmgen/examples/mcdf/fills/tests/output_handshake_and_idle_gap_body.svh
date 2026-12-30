regbus_seq_pkg::regbus_write_reg_seq ws;
channel_seq_pkg::channel_send_beat_seq cs;
fmt_seq_pkg::fmt_grant_packet_seq gs;
virtual fmt_if fvif;

fvif = get_formatter_vif();

ws = regbus_seq_pkg::regbus_write_reg_seq::type_id::create("cfg_ch0");
ws.addr = 8'h00;
ws.data = 32'h0000_0007;
ws.start(p_sequencer.reg_cmd_seqr, this);
repeat (2) @(posedge fvif.clk);

fork
  begin : send_three_packets
    for (int i = 0; i < 12; i++) begin
      cs = channel_seq_pkg::channel_send_beat_seq::type_id::create($sformatf("d%0d", i));
      cs.data = 32'h9000_0000 + i;
      cs.delay_cycles = 0;
      cs.start(p_sequencer.ch0_input_seqr, this);
    end
  end
  begin : grants_with_delays
    for (int k = 0; k < 3; k++) begin
      gs = fmt_seq_pkg::fmt_grant_packet_seq::type_id::create($sformatf("g%0d", k));
      if (k == 0) begin
        gs.grant_delay = 0;
      end else if (k == 1) begin
        gs.grant_delay = 1;
      end else begin
        gs.grant_delay = 2;
      end
      gs.start(p_sequencer.formatter_seqr, this);
    end
  end
join
do @(posedge fvif.clk); while (fvif.packet_end !== 1'b1);
repeat (2) @(posedge fvif.clk);
