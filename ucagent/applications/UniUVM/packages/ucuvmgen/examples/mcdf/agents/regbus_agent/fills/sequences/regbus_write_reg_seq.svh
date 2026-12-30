logic [7:0] addr = 8'h00;
logic [31:0] data = 32'h0;

virtual task body();
  item_t req;
  req = item_t::type_id::create("req");
  start_item(req);
  req.cmd = 2'b10;
  req.addr = addr;
  req.data = data;
  finish_item(req);
endtask
