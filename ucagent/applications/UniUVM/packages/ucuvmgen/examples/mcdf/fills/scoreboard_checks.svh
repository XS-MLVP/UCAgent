logic [5:0] ctrl_reg [3];
time ctrl_wr_time [3];
logic [31:0] exp_q [3][$];
logic [31:0] last_read_data;

bit sb_in_pkt;
logic [1:0] sb_chid;
logic [5:0] sb_len;
int unsigned sb_beats;

bit prev_end;
bit prev_req;
logic [1:0] prev_req_chid;
logic [5:0] prev_req_len;
bit grant_seen_for_req;

int unsigned packets_checked;
int unsigned beats_checked;
int unsigned arb_checks;

virtual function void build_phase(uvm_phase phase);
  super.build_phase(phase);
  for (int i = 0; i < 3; i++) begin
    ctrl_reg[i] = 6'h07;
    ctrl_wr_time[i] = 0;
  end
  last_read_data = 32'h0;
  sb_in_pkt = 1'b0;
  sb_chid = 2'b00;
  sb_len = 6'd0;
  sb_beats = 0;
  prev_end = 1'b0;
  prev_req = 1'b0;
  prev_req_chid = 2'b00;
  prev_req_len = 6'd0;
  grant_seen_for_req = 1'b0;
  packets_checked = 0;
  beats_checked = 0;
  arb_checks = 0;
endfunction

function logic [5:0] decode_len(logic [2:0] code);
  case (code)
    3'd0: return 6'd4;
    3'd1: return 6'd8;
    3'd2: return 6'd16;
    default: return 6'd32;
  endcase
endfunction

function logic [1:0] predict_winner(logic [2:0] mask);
  logic [1:0] best_prio;
  logic [1:0] cur_prio;
  int best;
  bit found;

  found = 1'b0;
  best = 0;
  best_prio = 2'd3;
  for (int i = 0; i < 3; i++) begin
    if (mask[i] === 1'b1) begin
      cur_prio = ctrl_reg[i][2:1];
      if (!found || cur_prio < best_prio) begin
        found = 1'b1;
        best = i;
        best_prio = cur_prio;
      end
    end
  end
  return best[1:0];
endfunction

function void handle_channel(int ch, channel_txn_pkg::channel_txn item);
  if (item.valid === 1'b1 && item.ready === 1'b1 && item.accepted !== 1'b1) begin
    `uvm_error("SB_CH_HS", $sformatf("channel %0d valid&&ready but accepted field is not 1", ch))
  end
  if (item.accepted === 1'b1) begin
    exp_q[ch].push_back(item.data);
  end
  if (item.ready === 1'b1 && ctrl_reg[ch][0] === 1'b0 && $time > ctrl_wr_time[ch]) begin
    `uvm_error("SB_CH_DISABLED", $sformatf("channel %0d ready high while disabled at time %0t", ch, $time))
  end
endfunction

virtual function void write_ch0_input(channel_txn_pkg::channel_txn item);
  handle_channel(0, item);
endfunction

virtual function void write_ch1_input(channel_txn_pkg::channel_txn item);
  handle_channel(1, item);
endfunction

virtual function void write_ch2_input(channel_txn_pkg::channel_txn item);
  handle_channel(2, item);
endfunction

virtual function void write_reg_cmd(regbus_txn_pkg::regbus_txn item);
  int idx;
  logic [31:0] exp_rd;

  if (item.cmd === 2'b11) begin
    for (int i = 0; i < 3; i++) begin
      ctrl_reg[i] = 6'h07;
      ctrl_wr_time[i] = $time;
      exp_q[i].delete();
    end
    last_read_data = 32'h0;
    sb_in_pkt = 1'b0;
    sb_chid = 2'b00;
    sb_len = 6'd0;
    sb_beats = 0;
    prev_end = 1'b0;
    prev_req = 1'b0;
    prev_req_chid = 2'b00;
    prev_req_len = 6'd0;
    grant_seen_for_req = 1'b0;
    return;
  end

  if (item.cmd === 2'b10) begin
    idx = -1;
    case (item.addr)
      8'h00: idx = 0;
      8'h04: idx = 1;
      8'h08: idx = 2;
      default: idx = -1;
    endcase
    if (idx >= 0) begin
      ctrl_reg[idx] = item.data[5:0];
      ctrl_wr_time[idx] = $time;
    end
  end else if (item.cmd === 2'b01) begin
    idx = -1;
    case (item.addr)
      8'h00: idx = 0;
      8'h04: idx = 1;
      8'h08: idx = 2;
      default: idx = -1;
    endcase
    if (idx >= 0) begin
      exp_rd = {26'b0, ctrl_reg[idx]};
      if (item.rvalid !== 1'b1) begin
        `uvm_error("SB_REG_RVALID", $sformatf("control read addr=%02h missing rvalid", item.addr))
      end
      if (item.rdata !== exp_rd) begin
        `uvm_error("SB_REG_CTRL", $sformatf("control read addr=%02h expected=%08h actual=%08h", item.addr, exp_rd, item.rdata))
      end
      last_read_data = exp_rd;
    end else if (item.addr === 8'h10 || item.addr === 8'h14 || item.addr === 8'h18) begin
      if (item.rvalid !== 1'b1) begin
        `uvm_error("SB_REG_RVALID", $sformatf("status read addr=%02h missing rvalid", item.addr))
      end
      if ($isunknown(item.rdata) || item.rdata[31:8] !== 24'h0 || item.rdata[7:0] > 8'd32) begin
        `uvm_error("SB_REG_STATUS", $sformatf("status read addr=%02h invalid value %08h", item.addr, item.rdata))
      end
      last_read_data = item.rdata;
    end else begin
      if (item.rvalid !== 1'b1) begin
        `uvm_error("SB_REG_RVALID", $sformatf("reserved read addr=%02h missing rvalid", item.addr))
      end
      if (item.rdata !== last_read_data) begin
        `uvm_error("SB_REG_HOLD", $sformatf("reserved read addr=%02h expected hold %08h actual=%08h", item.addr, last_read_data, item.rdata))
      end
    end
  end
endfunction

virtual function void write_formatter(fmt_txn_pkg::fmt_txn item);
  logic [1:0] exp_win;
  logic [5:0] exp_len;
  logic [31:0] exp_data;

  if (prev_end && (item.is_beat === 1'b1 || item.start === 1'b1 || item.packet_end === 1'b1)) begin
    `uvm_error("SB_IDLE_GAP", "no idle cycle between consecutive output packets")
  end
  prev_end = (item.packet_end === 1'b1);

  if (item.arb_valid === 1'b1 && item.arb_mask !== 3'b000 && !$isunknown({item.arb_mask, item.arb_winner})) begin
    exp_win = predict_winner(item.arb_mask);
    if (item.arb_winner > 2'd2) begin
      `uvm_error("SB_ARB", $sformatf("arbitration selected invalid channel %0d mask=%03b", item.arb_winner, item.arb_mask))
    end else if (item.arb_mask[item.arb_winner] !== 1'b1 || item.arb_winner !== exp_win) begin
      `uvm_error("SB_ARB", $sformatf("priority arbitration mismatch mask=%03b prio={%0d,%0d,%0d} expected=%0d actual=%0d",
        item.arb_mask, ctrl_reg[0][2:1], ctrl_reg[1][2:1], ctrl_reg[2][2:1], exp_win, item.arb_winner))
    end else begin
      arb_checks++;
    end
  end

  if (prev_req && item.req === 1'b1) begin
    if (item.chid !== prev_req_chid || item.length !== prev_req_len) begin
      `uvm_error("SB_REQ_STABLE", $sformatf("fmt_chid/length changed while req held: prev chid=%0d len=%0d now chid=%0d len=%0d",
        prev_req_chid, prev_req_len, item.chid, item.length))
    end
  end
  if (prev_req && item.req !== 1'b1 && !grant_seen_for_req) begin
    `uvm_error("SB_REQ_DROP", "fmt_req_o dropped before fmt_grant_i was observed")
  end
  if (item.is_beat === 1'b1 && item.req === 1'b1) begin
    `uvm_error("SB_REQ_SEND", "fmt_req_o asserted while packet beat is being sent")
  end
  if (item.grant_event === 1'b1) begin
    grant_seen_for_req = 1'b1;
  end

  if (item.start === 1'b1) begin
    if (sb_in_pkt) begin
      `uvm_error("SB_PKT_START", "fmt_start_o asserted inside an active packet")
    end
    if (!grant_seen_for_req) begin
      `uvm_error("SB_START_NO_GRANT", "fmt_start_o asserted without prior fmt_grant_i handshake")
    end
    grant_seen_for_req = 1'b0;
    sb_in_pkt = 1'b1;
    sb_chid = item.chid;
    sb_len = item.length;
    sb_beats = 0;
    if (item.chid > 2'd2) begin
      `uvm_error("SB_PKT_CHID", $sformatf("invalid fmt_chid_o %0d at packet start", item.chid))
    end else begin
      exp_len = decode_len(ctrl_reg[item.chid][5:3]);
      if (item.length !== exp_len) begin
        `uvm_error("SB_PKT_LEN", $sformatf("channel %0d fmt_length_o=%0d expected decoded length %0d for code %0d",
          item.chid, item.length, exp_len, ctrl_reg[item.chid][5:3]))
      end
      if (sb_len !== 6'd4 && sb_len !== 6'd8 && sb_len !== 6'd16 && sb_len !== 6'd32) begin
        `uvm_error("SB_PKT_LEN_BAD", $sformatf("invalid fmt_length_o %0d", sb_len))
      end
    end
  end

  if (item.is_beat === 1'b1) begin
    if (!sb_in_pkt) begin
      `uvm_error("SB_BEAT_NO_PKT", "output data beat observed outside start/end window")
    end else begin
      if (item.chid !== sb_chid || item.length !== sb_len) begin
        `uvm_error("SB_PKT_STABLE", $sformatf("channel/length changed inside packet: expected chid=%0d len=%0d actual chid=%0d len=%0d",
          sb_chid, sb_len, item.chid, item.length))
      end
      if (sb_chid <= 2'd2) begin
        if (exp_q[sb_chid].size() == 0) begin
          `uvm_error("SB_UNEXPECTED_DATA", $sformatf("channel %0d output beat with empty expected queue beat=%0d data=%08h",
            sb_chid, sb_beats, item.data))
        end else begin
          exp_data = exp_q[sb_chid].pop_front();
          if ($isunknown(item.data) || item.data !== exp_data) begin
            `uvm_error("SB_DATA_MISMATCH", $sformatf("channel %0d beat %0d expected=%08h actual=%08h",
              sb_chid, sb_beats, exp_data, item.data))
          end
        end
      end
      sb_beats++;
      beats_checked++;
      if (item.packet_end === 1'b1) begin
        if (sb_beats !== sb_len) begin
          `uvm_error("SB_BEAT_COUNT", $sformatf("channel %0d packet beat count=%0d expected=%0d", sb_chid, sb_beats, sb_len))
        end
        if (item.packet_beats !== sb_len) begin
          `uvm_error("SB_MON_BEATS", $sformatf("channel %0d monitor packet_beats=%0d expected=%0d", sb_chid, item.packet_beats, sb_len))
        end
        sb_in_pkt = 1'b0;
        packets_checked++;
      end else if (sb_beats >= sb_len) begin
        `uvm_error("SB_MISSING_END", $sformatf("channel %0d packet reached %0d beats without fmt_end_o", sb_chid, sb_beats))
      end
    end
  end else if (item.packet_end === 1'b1) begin
    `uvm_error("SB_END_NO_BEAT", "fmt_end_o asserted outside an output data beat")
  end

  prev_req = (item.req === 1'b1);
  prev_req_chid = item.chid;
  prev_req_len = item.length;
endfunction

virtual function void check_phase(uvm_phase phase);
  super.check_phase(phase);
  for (int i = 0; i < 3; i++) begin
    if (exp_q[i].size() != 0) begin
      `uvm_error("SB_LEFTOVER", $sformatf("channel %0d still has %0d expected data beats at end of test", i, exp_q[i].size()))
    end
  end
  if (sb_in_pkt) begin
    `uvm_error("SB_OPEN_PKT", "output packet still open at end of test")
  end
  if (arb_checks != packets_checked) begin
    `uvm_error("SB_ARB_COUNT", $sformatf("checked %0d arbitration events for %0d output packets",
      arb_checks, packets_checked))
  end
  `uvm_info("SB_SUMMARY", $sformatf("packets_checked=%0d beats_checked=%0d arb_checks=%0d",
    packets_checked, beats_checked, arb_checks), UVM_LOW)
endfunction
