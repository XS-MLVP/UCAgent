int unsigned grant_delay = 0;

virtual task body();
  item_t req;
  req = item_t::type_id::create("req");
  start_item(req);
  req.grant_delay = grant_delay;
  finish_item(req);
endtask
