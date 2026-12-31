vif.a = item.a;
vif.b = item.b;
#1ns;
vif.notify_sample();

// Keep the sampled values stable until the Monitor has run.
#1ps;
response = null;
