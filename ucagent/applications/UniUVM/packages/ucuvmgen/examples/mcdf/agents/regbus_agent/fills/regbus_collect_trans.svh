item_t snapshot;
item_t pending_q[$];
bit in_reset;

in_reset = 1'b0;

forever begin
  @(posedge vif.clk);
  if (vif.rstn !== 1'b1) begin
    pending_q.delete();
    if (!in_reset) begin
      snapshot = item_t::type_id::create("reset_observed");
      snapshot.cmd = 2'b11;
      snapshot.addr = 8'h00;
      snapshot.data = 32'h0;
      snapshot.rdata = 32'h0;
      snapshot.rvalid = 1'b0;
      publish(snapshot);
      in_reset = 1'b1;
    end
    continue;
  end
  in_reset = 1'b0;

  if (pending_q.size() > 0) begin
    snapshot = pending_q.pop_front();
    snapshot.rdata = vif.data_out;
    snapshot.rvalid = 1'b1;
    publish(snapshot);
  end

  if (vif.cmd === 2'b01 || vif.cmd === 2'b10) begin
    snapshot = item_t::type_id::create("observed");
    snapshot.cmd = vif.cmd;
    snapshot.addr = vif.addr;
    snapshot.data = vif.data;
    snapshot.rdata = 32'h0;
    snapshot.rvalid = 1'b0;
    if (vif.cmd === 2'b01) begin
      pending_q.push_back(snapshot);
    end else begin
      publish(snapshot);
    end
  end
end
