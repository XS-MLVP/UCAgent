rand logic [31:0] data;
rand int unsigned delay_cycles;

logic valid;
logic ready;
logic accepted;

constraint delay_cycles_c {
  delay_cycles inside {[0:8]};
}

`uvm_object_utils(channel_txn)
