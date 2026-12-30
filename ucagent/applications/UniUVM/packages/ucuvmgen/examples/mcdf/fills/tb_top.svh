// Align the candidate mask with the arbiter's registered winner.
logic [2:0] arb_sel_mask_s;
logic       arb_sel_pending_s;
logic [2:0] obs_arb_mask_r;
logic       obs_arb_valid_r;
logic [1:0] obs_arb_winner_r;

always @(posedge dut.clk_i or negedge dut.rstn_i) begin
  if (!dut.rstn_i) begin
    arb_sel_mask_s    <= 3'b000;
    arb_sel_pending_s <= 1'b0;
    obs_arb_mask_r    <= 3'b000;
    obs_arb_valid_r   <= 1'b0;
    obs_arb_winner_r  <= 2'b11;
  end else begin
    obs_arb_valid_r <= arb_sel_pending_s;
    if (arb_sel_pending_s) begin
      obs_arb_mask_r   <= arb_sel_mask_s;
      obs_arb_winner_r <= dut.arbiter_inst.id_sel_r;
    end
    arb_sel_pending_s <= dut.f2a_id_req_s;
    if (dut.f2a_id_req_s) begin
      arb_sel_mask_s <= {dut.slv2_req_s, dut.slv1_req_s, dut.slv0_req_s};
    end
  end
end

assign formatter_bus.arb_mask   = obs_arb_mask_r;
assign formatter_bus.arb_valid  = obs_arb_valid_r;
assign formatter_bus.arb_winner = obs_arb_winner_r;
