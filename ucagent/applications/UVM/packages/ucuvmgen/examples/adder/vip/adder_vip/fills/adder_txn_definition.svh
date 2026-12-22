rand logic [31:0] a;
rand logic [31:0] b;
logic [31:0] sum;

`uvm_object_utils_begin(adder_txn)
  `uvm_field_int(a, UVM_DEFAULT)
  `uvm_field_int(b, UVM_DEFAULT)
  `uvm_field_int(sum, UVM_DEFAULT)
`uvm_object_utils_end
