adder_seq_pkg::adder_add_seq seq;

seq = adder_seq_pkg::adder_add_seq::type_id::create("add");
seq.a = 32'hffff_ffff;
seq.b = 32'd1;
seq.start(p_sequencer.agent_seqr, this);
