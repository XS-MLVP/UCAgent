option.per_instance = 1;

cp_contention_winner: coverpoint (
  (observed.source == COV_FROM_formatter && observed.formatter_item != null) ?
    observed.formatter_item.arb_winner : 2'b11
) iff (
  observed.source == COV_FROM_formatter && observed.formatter_item != null &&
  observed.formatter_item.arb_valid === 1'b1 &&
  !$isunknown({observed.formatter_item.arb_mask, observed.formatter_item.arb_winner}) &&
  (observed.formatter_item.arb_mask === 3'b011 ||
   observed.formatter_item.arb_mask === 3'b101 ||
   observed.formatter_item.arb_mask === 3'b110 ||
   observed.formatter_item.arb_mask === 3'b111)
) {
  bins bin_win_ch0 = {2'd0};
  bins bin_win_ch1 = {2'd1};
  bins bin_win_ch2 = {2'd2};
}
