# MCDF Channel Agent

[agent.yaml](agent.yaml) defines the ready/valid interface and a single data-beat
transaction. The Driver presents data until the DUT accepts it. The Monitor
reports the observed handshake and data. The three input channels instantiate
this same Agent, and the `send_beat` Flat Sequence supplies one input beat.
