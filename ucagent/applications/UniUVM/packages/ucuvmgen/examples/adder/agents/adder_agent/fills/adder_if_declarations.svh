logic [31:0] a;
logic [31:0] b;
logic [31:0] sum;

// Notify the Monitor once per transaction, even for identical operands.
event sample_done;

function automatic void notify_sample();
  -> sample_done;
endfunction
