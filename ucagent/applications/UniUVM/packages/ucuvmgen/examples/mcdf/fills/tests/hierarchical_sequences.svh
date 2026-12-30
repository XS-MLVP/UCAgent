class mcdf_ch_burst_seq extends uc_agent_base_pkg::uc_sequence_base #(channel_txn_pkg::channel_txn);
  `uvm_object_utils(mcdf_ch_burst_seq)

  logic [31:0] base_data = 32'h0;
  int unsigned beat_count = 4;
  int unsigned delay_cycles = 0;

  function new(string name = "mcdf_ch_burst_seq");
    super.new(name);
  endfunction

  virtual task body();
    channel_seq_pkg::channel_send_beat_seq seq;
    for (int unsigned i = 0; i < beat_count; i++) begin
      seq = channel_seq_pkg::channel_send_beat_seq::type_id::create($sformatf("beat%0d", i));
      seq.data = base_data + i;
      seq.delay_cycles = delay_cycles;
      seq.start(get_sequencer(), this);
    end
  endtask
endclass

class mcdf_fmt_grant_seq extends uc_agent_base_pkg::uc_sequence_base #(fmt_txn_pkg::fmt_txn);
  `uvm_object_utils(mcdf_fmt_grant_seq)

  int unsigned grant_count = 1;
  int unsigned grant_delay = 0;

  function new(string name = "mcdf_fmt_grant_seq");
    super.new(name);
  endfunction

  virtual task body();
    fmt_seq_pkg::fmt_grant_packet_seq seq;
    for (int unsigned i = 0; i < grant_count; i++) begin
      seq = fmt_seq_pkg::fmt_grant_packet_seq::type_id::create($sformatf("grant%0d", i));
      seq.grant_delay = grant_delay;
      seq.start(get_sequencer(), this);
    end
  endtask
endclass
