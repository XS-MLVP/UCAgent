logic [31:0] data = 32'h0;
int unsigned delay_cycles = 0;

virtual task body();
  item_t req;
  req = item_t::type_id::create("req");
  start_item(req);
  req.data = data;
  req.delay_cycles = delay_cycles;
  finish_item(req);
endtask
