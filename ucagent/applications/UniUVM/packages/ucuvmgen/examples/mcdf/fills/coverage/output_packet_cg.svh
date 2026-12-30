option.per_instance = 1;

cp_output_chid: coverpoint (
  (observed.source == COV_FROM_formatter && observed.formatter_item != null) ?
    observed.formatter_item.chid : 2'b11
) iff (
  observed.source == COV_FROM_formatter && observed.formatter_item != null &&
  observed.formatter_item.start === 1'b1 &&
  !$isunknown(observed.formatter_item.chid)
) {
  bins bin_ch0 = {2'd0};
  bins bin_ch1 = {2'd1};
  bins bin_ch2 = {2'd2};
}

cp_decoded_length: coverpoint (
  (observed.source == COV_FROM_formatter && observed.formatter_item != null) ?
    observed.formatter_item.length : 6'd0
) iff (
  observed.source == COV_FROM_formatter && observed.formatter_item != null &&
  observed.formatter_item.req === 1'b1 &&
  !$isunknown(observed.formatter_item.length)
) {
  bins bin_len4 = {6'd4};
  bins bin_len8 = {6'd8};
  bins bin_len16 = {6'd16};
  bins bin_len32 = {6'd32};
}

cp_beat_count: coverpoint (
  (observed.source == COV_FROM_formatter && observed.formatter_item != null) ?
    observed.formatter_item.packet_beats : 0
) iff (
  observed.source == COV_FROM_formatter && observed.formatter_item != null &&
  observed.formatter_item.packet_end === 1'b1 &&
  observed.formatter_item.packet_beats != 0
) {
  bins bin_beats4 = {4};
  bins bin_beats8 = {8};
  bins bin_beats16 = {16};
  bins bin_beats32 = {32};
}

cp_grant_wait: coverpoint (
  (observed.source == COV_FROM_formatter && observed.formatter_item != null) ?
    observed.formatter_item.grant_wait_cycles : 0
) iff (
  observed.source == COV_FROM_formatter && observed.formatter_item != null &&
  observed.formatter_item.grant_event === 1'b1
) {
  bins bin_wait1 = {1};
  bins bin_wait2 = {2};
  bins bin_wait3_plus = {[3:$]};
}

cp_beat_role: coverpoint (
  (observed.source == COV_FROM_formatter && observed.formatter_item != null) ?
    (observed.formatter_item.is_first === 1'b1 ? 2'd0 :
     (observed.formatter_item.is_last === 1'b1 ? 2'd1 : 2'd2)) : 2'b11
) iff (
  observed.source == COV_FROM_formatter && observed.formatter_item != null &&
  observed.formatter_item.is_beat === 1'b1 &&
  !$isunknown({observed.formatter_item.start, observed.formatter_item.packet_end})
) {
  bins bin_first = {2'd0};
  bins bin_middle = {2'd2};
  bins bin_last = {2'd1};
}
