int unsigned checked_count;

virtual function void write_agent(adder_txn_pkg::adder_txn item);
  logic [31:0] expected;
  expected = item.a + item.b;
  checked_count++;
  if ($isunknown({item.a, item.b, item.sum}) || item.sum !== expected) begin
    `uvm_error("ADDER_MISMATCH",
      $sformatf("a=%08h b=%08h expected=%08h sum=%08h", item.a, item.b, expected, item.sum))
  end
endfunction
