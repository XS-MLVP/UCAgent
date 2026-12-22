adder_seq_pkg::adder_add_seq seq;
bit [31:0] a_values[] = '{32'd2, 32'hffff_ffff, 32'hffff_ffff};
bit [31:0] b_values[] = '{32'd3, 32'd1, 32'd2};

seq = adder_seq_pkg::adder_add_seq::type_id::create("add");
foreach (a_values[index]) begin
  seq.a = a_values[index];
  seq.b = b_values[index];
  seq.start(p_sequencer.agent_seqr, this);
end
