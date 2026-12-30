# MCDF Register Bus Agent

[agent.yaml](agent.yaml) defines the command interface, request transaction, and
separate response transaction. The `write_reg` and `read_reg` Flat Sequences
access the control and status registers. Reads return data to the initiating
sequence. The Monitor independently observes commands and readback for the
Scoreboard and coverage.
