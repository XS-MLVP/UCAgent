bit [31:0] a;
bit [31:0] b;

virtual task body();
  item_t item;

  item = item_t::type_id::create("item");
  start_item(item);
  item.a = a;
  item.b = b;
  finish_item(item);
endtask
