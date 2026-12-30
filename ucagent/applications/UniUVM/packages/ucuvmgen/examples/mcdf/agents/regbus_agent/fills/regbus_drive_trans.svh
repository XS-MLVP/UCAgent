response = null;

@(negedge vif.clk);
while (vif.rstn !== 1'b1) begin
  vif.cmd <= 2'b00;
  @(negedge vif.clk);
end

if (item.cmd === 2'b00) begin
  vif.cmd <= 2'b00;
  @(posedge vif.clk);
  @(negedge vif.clk);
end else begin
  vif.cmd <= item.cmd;
  vif.addr <= item.addr;
  vif.data <= item.data;
  @(posedge vif.clk);
  @(negedge vif.clk);
  if (item.cmd === 2'b01) begin
    response = response_t::type_id::create("read_response");
    response.data_out = vif.data_out;
  end
  vif.cmd <= 2'b00;
  vif.addr <= 8'h00;
  vif.data <= 32'h0;
end
