interface uc_clk_rst_if;
  timeunit 1ps;
  timeprecision 1ps;

  logic clk = 1'b0;
  logic rst;

  time half_period;
  bit configured;
  bit reset_enabled;
  bit reset_active;
  int unsigned reset_cycles;

  function automatic void configure(
      input int unsigned period_ns,
      input bit has_reset,
      input bit active_level,
      input int unsigned cycles
  );
    half_period = (time'(period_ns) * 1ns) / 2;
    reset_enabled = has_reset;
    reset_active = active_level;
    reset_cycles = cycles;
    if (reset_enabled) begin
      rst = reset_active;
      report_reset_assertion();
    end
    configured = 1'b1;
  endfunction

  initial begin
    wait (configured);
    forever begin
      #(half_period) clk = ~clk;
    end
  end

  task automatic apply_reset();
    if (!reset_enabled) $fatal(1, "This testbench has no template-owned reset");
    // Count the rising edges observed by the DUT and release on the opposite edge.
    if (rst !== reset_active) report_reset_assertion();
    rst <= reset_active;
    repeat (reset_cycles) @(posedge clk);
    @(negedge clk);
    rst = !reset_active;
    uvm_pkg::uvm_report_info("RESET_RELEASE", $sformatf("%m released reset (level=%b)", rst),
                             uvm_pkg::UVM_LOW);
  endtask

  function automatic void report_reset_assertion();
    uvm_pkg::uvm_report_info("RESET_ASSERT",
                             $sformatf("%m asserted reset (level=%b, cycles=%0d)", reset_active, reset_cycles),
                             uvm_pkg::UVM_LOW);
  endfunction
endinterface
