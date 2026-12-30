logic [7:0] addr = 8'h00;
logic [31:0] readback = 32'h0;

virtual task body();
  item_t req;
  response_t rsp;
  req = item_t::type_id::create("req");
  start_item(req);
  req.cmd = 2'b01;
  req.addr = addr;
  req.data = 32'h0;
  finish_item(req);
  get_response(rsp);
  readback = rsp.data_out;
endtask
