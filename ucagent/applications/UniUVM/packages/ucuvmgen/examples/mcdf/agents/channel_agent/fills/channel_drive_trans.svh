response = null;

@(negedge vif.clk);
while (vif.rstn !== 1'b1) begin
  vif.valid <= 1'b0;
  @(negedge vif.clk);
end

for (int unsigned d = 0; d < item.delay_cycles; d++) begin
  vif.valid <= 1'b0;
  @(negedge vif.clk);
end

vif.data <= item.data;
vif.valid <= 1'b1;

forever begin
  @(posedge vif.clk);
  if (vif.rstn !== 1'b1) begin
    @(negedge vif.clk);
    vif.valid <= 1'b0;
    break;
  end
  if (vif.ready === 1'b1) begin
    @(negedge vif.clk);
    vif.valid <= 1'b0;
    break;
  end
end
