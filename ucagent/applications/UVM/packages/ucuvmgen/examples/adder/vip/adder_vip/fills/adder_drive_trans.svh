vif.a = item.a;
vif.b = item.b;
#1ns;
-> vif.sample_done;

// Keep the sampled values stable until the Monitor has run.
#1ps;
response = null;
