item_t item;

forever begin
  @(vif.sample_done);

  item = item_t::type_id::create("observed");
  item.a   = vif.a;
  item.b   = vif.b;
  item.sum = vif.sum;

  publish(item);
end
