option.per_instance = 1;

cp_sum_range: coverpoint (
  observed.agent_item == null ? 33'b0 :
  ({1'b0, observed.agent_item.a} + {1'b0, observed.agent_item.b})
) iff (observed.source == COV_FROM_agent && observed.agent_item != null) {
  bins bin_below_limit = {[33'h0_0000_0000:33'h0_ffff_ffff]};
  bins bin_at_limit = {33'h1_0000_0000};
  bins bin_above_limit = {[33'h1_0000_0001:33'h1_ffff_fffe]};
}
