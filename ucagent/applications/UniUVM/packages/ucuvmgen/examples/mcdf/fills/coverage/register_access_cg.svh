option.per_instance = 1;

cp_reg_op: coverpoint (
  (observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null) ?
    {observed.reg_cmd_item.cmd, observed.reg_cmd_item.addr} : 10'b0
) iff (
  observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null &&
  (observed.reg_cmd_item.cmd === 2'b01 || observed.reg_cmd_item.cmd === 2'b10) &&
  !$isunknown({observed.reg_cmd_item.cmd, observed.reg_cmd_item.addr})
) {
  bins bin_write_ctrl0 = {{2'b10, 8'h00}};
  bins bin_write_ctrl1 = {{2'b10, 8'h04}};
  bins bin_write_ctrl2 = {{2'b10, 8'h08}};
  bins bin_read_ctrl0 = {{2'b01, 8'h00}};
  bins bin_read_ctrl1 = {{2'b01, 8'h04}};
  bins bin_read_ctrl2 = {{2'b01, 8'h08}};
  bins bin_read_status0 = {{2'b01, 8'h10}};
  bins bin_read_status1 = {{2'b01, 8'h14}};
  bins bin_read_status2 = {{2'b01, 8'h18}};
}

cp_ctrl_wr_en: coverpoint (
  (observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null) ?
    observed.reg_cmd_item.data[0] : 1'b0
) iff (
  observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null &&
  observed.reg_cmd_item.cmd === 2'b10 &&
  (observed.reg_cmd_item.addr === 8'h00 || observed.reg_cmd_item.addr === 8'h04 ||
   observed.reg_cmd_item.addr === 8'h08) &&
  !$isunknown(observed.reg_cmd_item.data[0])
) {
  bins bin_en_disable = {1'b0};
  bins bin_en_enable = {1'b1};
}

cp_ctrl_wr_prio: coverpoint (
  (observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null) ?
    observed.reg_cmd_item.data[2:1] : 2'd0
) iff (
  observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null &&
  observed.reg_cmd_item.cmd === 2'b10 &&
  (observed.reg_cmd_item.addr === 8'h00 || observed.reg_cmd_item.addr === 8'h04 ||
   observed.reg_cmd_item.addr === 8'h08) &&
  !$isunknown(observed.reg_cmd_item.data[2:1])
) {
  bins bin_prio0 = {2'd0};
  bins bin_prio1 = {2'd1};
  bins bin_prio2 = {2'd2};
  bins bin_prio3 = {2'd3};
}

cp_ctrl_wr_reserved: coverpoint (
  (observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null) ?
    (|observed.reg_cmd_item.data[31:6]) : 1'b0
) iff (
  observed.source == COV_FROM_reg_cmd && observed.reg_cmd_item != null &&
  observed.reg_cmd_item.cmd === 2'b10 &&
  (observed.reg_cmd_item.addr === 8'h00 || observed.reg_cmd_item.addr === 8'h04 ||
   observed.reg_cmd_item.addr === 8'h08) &&
  !$isunknown(observed.reg_cmd_item.data[31:6])
) {
  bins bin_reserved_zero = {1'b0};
  bins bin_reserved_nonzero = {1'b1};
}
