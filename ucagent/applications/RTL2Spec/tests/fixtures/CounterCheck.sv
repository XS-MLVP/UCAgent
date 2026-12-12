// Observe byte coherence and expiry exclusively at the ByteCounter bus and pulse outputs.
module CounterCheck;
  bit clk_i, rst_i, valid_i, wr_i;
  bit [1:0] addr_i;
  bit [7:0] wdata_i;
  logic [7:0] rdata_o;
  logic expired_o;
  ByteCounter dut (.*);

  // Each call checks pre-edge bus data and the pulse produced by that edge.
  task automatic step(input bit valid, write_en, input bit [1:0] offset,
                      input bit [7:0] data, expected_read, input bit expired);
    valid_i = valid; wr_i = write_en; addr_i = offset; wdata_i = data;
    #1;
    if (rdata_o !== expected_read) $fatal(1, "read %x expected %x at %t", rdata_o, expected_read, $time);
    clk_i = 1; #1;
    if (expired_o !== expired) $fatal(1, "expiry expected %b at %t", expired, $time);
    clk_i = 0;
  endtask

  initial begin
    rst_i = 1; step(0,0,0,0,0,0); rst_i = 0;
    step(1,1,0,0,0,0); step(1,1,1,1,0,0);
    step(1,0,0,0,0,0); step(1,0,1,0,1,0);
    step(1,1,0,1,0,0); step(1,0,0,0,8'hfd,0); step(1,0,1,0,0,0);
    step(1,1,1,0,0,0); step(0,0,0,0,0,0); step(0,0,0,0,0,1); step(0,0,0,0,0,0);
    step(1,1,0,0,0,0); step(1,1,1,0,0,0); step(1,1,1,0,0,0); step(0,0,0,0,0,1);
    step(1,1,1,0,0,0); rst_i = 1; step(1,1,1,0,0,0); rst_i = 0; step(0,0,0,0,0,0);
    $finish;
  end
endmodule
