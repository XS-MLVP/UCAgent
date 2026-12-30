response = null;

vif.grant <= 1'b0;
@(negedge vif.clk);
while (vif.rstn !== 1'b1) begin
  vif.grant <= 1'b0;
  @(negedge vif.clk);
end

begin : wait_req
  int unsigned waited;
  waited = 0;
  while (vif.req !== 1'b1) begin
    vif.grant <= 1'b0;
    @(negedge vif.clk);
    waited++;
    if (vif.rstn !== 1'b1) break;
    if (waited > 20000) begin
      `uvm_error("FMT_DRV", "Timeout waiting for fmt_req_o assertion")
      break;
    end
  end
end

if (vif.rstn === 1'b1 && vif.req === 1'b1) begin
  for (int unsigned d = 0; d < item.grant_delay; d++) begin
    vif.grant <= 1'b0;
    @(negedge vif.clk);
  end

  vif.grant <= 1'b1;

  begin : hold_grant
    int unsigned waited;
    waited = 0;
    @(negedge vif.clk);
    while (vif.req === 1'b1 && waited < 20000) begin
      @(negedge vif.clk);
      waited++;
    end
    if (waited >= 20000) begin
      `uvm_error("FMT_DRV", "Timeout waiting for fmt_req_o deassertion after grant")
    end
  end

  vif.grant <= 1'b0;
end else begin
  vif.grant <= 1'b0;
end
