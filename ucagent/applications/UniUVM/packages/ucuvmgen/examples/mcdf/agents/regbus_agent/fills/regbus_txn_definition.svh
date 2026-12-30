rand logic [1:0] cmd;
rand logic [7:0] addr;
rand logic [31:0] data;

logic [31:0] rdata;
logic rvalid;

constraint cmd_c {
  cmd inside {2'b00, 2'b01, 2'b10};
}

`uvm_object_utils(regbus_txn)
