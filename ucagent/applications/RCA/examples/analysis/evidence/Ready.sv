module Ready(input logic clk, reset, valid, ready, output logic response);
  always_ff @(posedge clk) begin
    if (reset) response <= 1'b0;
    else response <= valid;
  end
endmodule
