item_t snapshot;

forever begin
  @(posedge vif.clk);
  if (vif.rstn !== 1'b1) continue;

  snapshot = item_t::type_id::create("observed");
  snapshot.data = vif.data;
  snapshot.valid = vif.valid;
  snapshot.ready = vif.ready;
  snapshot.accepted = (vif.valid === 1'b1 && vif.ready === 1'b1);
  publish(snapshot);
end
