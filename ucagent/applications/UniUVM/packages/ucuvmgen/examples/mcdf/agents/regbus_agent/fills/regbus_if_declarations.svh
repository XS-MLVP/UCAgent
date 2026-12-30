logic clk;
logic rstn;
logic [1:0] cmd = 2'b00;
logic [7:0] addr = 8'h00;
logic [31:0] data = 32'h0;
logic [31:0] data_out;
