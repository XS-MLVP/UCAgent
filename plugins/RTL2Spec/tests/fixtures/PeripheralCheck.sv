// Check pre-edge bus data and post-edge interrupt for the published EventLatch example.
module PeripheralCheck;
  bit clk_i, rst_i, valid_i, grant_i, write_i, arm_i, event_i;
  bit [1:0] addr_i;
  bit [7:0] wdata_i;
  logic ready_o, irq_o, disabled_ready, disabled_irq;
  logic [7:0] rdata_o, disabled_data;

  EventLatch enabled_dut (.*);
  EventLatch #(.HAS_EVENT(0)) disabled_dut (
    .ready_o(disabled_ready), .rdata_o(disabled_data), .irq_o(disabled_irq), .*
  );

  // Sample the bus before the active edge and the stored result after it.
  task automatic step(input bit ready, input bit [7:0] read_value, input bit pending);
    #1;
    if ({ready_o, rdata_o} !== {ready, read_value} || {disabled_ready, disabled_data} !== {ready, 8'd0})
      $fatal(1, "unexpected bus response at %0t", $time);
    clk_i = 1;
    #1;
    if (irq_o !== pending || disabled_irq !== 1'b0)
      $fatal(1, "unexpected interrupt at %0t", $time);
    clk_i = 0;
  endtask

  initial begin
    rst_i = 1; grant_i = 1; step(0, 0, 0);
    rst_i = 0; valid_i = 1; arm_i = 1; event_i = 1; step(1, 0, 1);
    arm_i = 0; event_i = 0; step(1, 1, 1);
    grant_i = 0; step(0, 0, 1);
    grant_i = 1;
    write_i = 1; wdata_i = 1; step(1, 0, 1);
    addr_i = 2; step(1, 0, 1);
    write_i = 0; step(1, 0, 1);
    addr_i = 1; step(1, 0, 1);
    write_i = 1; wdata_i = 8'hfe; step(1, 0, 1);
    wdata_i = 1; valid_i = 0; step(1, 0, 1);
    valid_i = 1; grant_i = 0; repeat (3) step(0, 0, 1);
    grant_i = 1; step(1, 0, 0);
    write_i = 0; addr_i = 0; event_i = 1; step(1, 0, 0);
    arm_i = 1; addr_i = 1; write_i = 1; step(1, 0, 1);
    rst_i = 1; #1;
    if (irq_o !== 1'b1 || ready_o !== 1'b0) $fatal(1, "reset must gate ready before clearing the flag");
    step(0, 0, 0);
    $finish;
  end
endmodule
