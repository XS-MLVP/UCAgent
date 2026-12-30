rand int unsigned grant_delay;

logic req;
logic grant;
logic [1:0] chid;
logic [5:0] length;
logic [31:0] data;
logic start;
logic packet_end;
logic is_beat;
logic is_first;
logic is_last;
int unsigned beat_index;
int unsigned packet_beats;
logic grant_event;
int unsigned grant_wait_cycles;
logic [2:0] arb_mask;
logic arb_valid;
logic [1:0] arb_winner;

constraint grant_delay_c {
  grant_delay inside {[0:8]};
}

`uvm_object_utils(fmt_txn)
