item_t snapshot;
bit in_pkt;
int unsigned beat_idx;
bit in_req;
bit grant_seen;
int unsigned wait_cnt;

in_pkt = 1'b0;
beat_idx = 0;
in_req = 1'b0;
grant_seen = 1'b0;
wait_cnt = 0;

forever begin
  @(posedge vif.clk);
  if (vif.rstn !== 1'b1) begin
    in_pkt = 1'b0;
    beat_idx = 0;
    in_req = 1'b0;
    grant_seen = 1'b0;
    wait_cnt = 0;
    continue;
  end

  snapshot = item_t::type_id::create("observed");
  snapshot.req = vif.req;
  snapshot.grant = vif.grant;
  snapshot.chid = vif.chid;
  snapshot.length = vif.length;
  snapshot.data = vif.data;
  snapshot.start = vif.start;
  snapshot.packet_end = vif.packet_end;
  snapshot.arb_mask = vif.arb_mask;
  snapshot.arb_valid = vif.arb_valid;
  snapshot.arb_winner = vif.arb_winner;

  if (vif.start === 1'b1) begin
    in_pkt = 1'b1;
    beat_idx = 0;
  end
  snapshot.is_beat = in_pkt || (vif.start === 1'b1) || (vif.packet_end === 1'b1);
  snapshot.is_first = (vif.start === 1'b1);
  snapshot.is_last = (vif.packet_end === 1'b1);
  snapshot.beat_index = beat_idx;
  snapshot.packet_beats = 0;
  if (in_pkt) begin
    beat_idx++;
    if (vif.packet_end === 1'b1) begin
      snapshot.packet_beats = beat_idx;
      in_pkt = 1'b0;
      beat_idx = 0;
    end
  end

  if (vif.req === 1'b1) begin
    if (!in_req) begin
      in_req = 1'b1;
      grant_seen = 1'b0;
      wait_cnt = 0;
    end
    wait_cnt++;
    snapshot.grant_event = (vif.grant === 1'b1 && !grant_seen);
    snapshot.grant_wait_cycles = wait_cnt;
    if (snapshot.grant_event) grant_seen = 1'b1;
  end else begin
    in_req = 1'b0;
    grant_seen = 1'b0;
    wait_cnt = 0;
    snapshot.grant_event = 1'b0;
    snapshot.grant_wait_cycles = 0;
  end

  publish(snapshot);
end
