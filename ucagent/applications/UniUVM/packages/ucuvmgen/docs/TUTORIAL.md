# Build an Adder testbench from scratch

[简体中文](TUTORIAL.zh-CN.md)

Build a UVM testbench for a 32-bit combinational Adder, starting with the RTL and test plan. Generate and fill the Agent, wire the DUT, add checks and coverage, and run two tests with VCS. This tutorial uses the reference fills from the repository's [Adder example](../examples/adder/README.md).

Follow [Installation and dependencies](../README.md#installation-and-dependencies) to prepare the Python environment. Run the commands in order from the `ucuvmgen` package directory in one shell.

## 1. Prepare the RTL and test plan

```bash
example="$PWD/examples/adder"
mkdir -p "$PWD/output"
project="$(mktemp -d "$PWD/output/adder-from-scratch-XXXXXX")"
cp -R "$example/rtl" "$project/rtl"
cp "$example/testplan.yaml" "$project/testplan.yaml"
printf 'Project: %s\n' "$project"
```

`rtl/adder.f` points to `Adder.v`. The DUT takes `a` and `b` and returns the low 32 bits of their sum. The plan defines two cases, `adder_smoke` and `wrap_to_zero`. The `addition_cg` covergroup has three bins for a mathematical sum below, equal to, or above `2^32`.

## 2. Create and fill the Agent

```bash
agent="$project/agents/adder_agent"
ucuvmgen agent init adder --sequence add -o "$agent"
```

The command creates `agent.yaml`, empty fills, and an Agent scaffold under `$agent/preview/`. The Adder Agent uses five fill files.

| Fill file | Implementation |
| --- | --- |
| `adder_if_declarations.svh` | Declare the three 32-bit signals and the `sample_done` synchronization event. |
| `adder_txn_definition.svh` | Declare the two operands and the sampled result. |
| `adder_drive_trans.svh` | Drive `a` and `b`, wait for the output to settle, and trigger `sample_done`. |
| `adder_collect_trans.svh` | Wait for the event, read `a`, `b`, and `sum`, and publish the observed transaction. |
| `sequences/adder_add_seq.svh` | Build and send one addition transaction using the Sequence parameters. |

Copy the reference fills and set `interface.drives` in `agent.yaml` to `[a, b]`. The Agent drives these inputs and samples `sum` from the DUT.

```bash
cp -R "$example/agents/adder_agent/fills/." "$agent/fills/"
python - "$agent/agent.yaml" <<'PY'
from pathlib import Path
import sys
import yaml

path = Path(sys.argv[1])
agent = yaml.safe_load(path.read_text())
agent["interface"]["drives"] = ["a", "b"]
path.write_text(yaml.safe_dump(agent, sort_keys=False, allow_unicode=True))
PY
ucuvmgen agent generate "$agent/agent.yaml"
```

The generated interface, transaction and Agent packages are in `$agent/generated/`. The testbench generator reads `agent.yaml` when assembling the environment.

## 3. Initialize the testbench and wire the DUT

```bash
bench="$project/testbench.yaml"
ucuvmgen testbench init adder -o "$project"
ucuvmgen testbench agent -a "$bench" agent \
  --spec agents/adder_agent/agent.yaml --mode active
```

`agent` is the Agent's instance name in the Env. A port mapping uses `<instance>.<interface_signal>` as its key and a DUT port name as its value. The script fills in `tb.dut` and preserves the Agent instance you registered.

```bash
python - "$bench" <<'PY'
from pathlib import Path
import sys
import yaml

path = Path(sys.argv[1])
testbench = yaml.safe_load(path.read_text())
testbench["tb"]["dut"] = {
    "module": "Adder",
    "filelist": "rtl/adder.f",
    "ports": {
        "agent.a": "a",
        "agent.b": "b",
        "agent.sum": "sum",
    },
}
path.write_text(yaml.safe_dump(testbench, sort_keys=False, allow_unicode=True))
PY
```

Both `filelist` and the Agent's `spec` are relative to `testbench.yaml`. This combinational DUT uses the Agent's internal `sample_done` event to synchronize sampling. See the [YAML format reference](YAML.md#testbenchyaml) for all supported fields.

## 4. Register coverage and tests, then fill in the Env logic

```bash
ucuvmgen testbench coverage -s "$bench" --testplan "$project/testplan.yaml"
ucuvmgen testbench tests -s "$bench" --testplan "$project/testplan.yaml"
```

These commands update `env.coverage.groups` and `tests` and create any missing fills. `testbench init` already registered the Scoreboard fill.

```bash
cp "$example/fills/scoreboard_checks.svh" "$project/fills/scoreboard_checks.svh"
cp "$example/fills/coverage/addition_cg.svh" "$project/fills/coverage/"
cp -R "$example/fills/tests/." "$project/fills/tests/"
```

The Scoreboard computes the expected sum from the observed operands in `write_agent()` and compares it with the sampled `sum`. Coverage computes the full 33-bit mathematical sum from the same transaction. Both tests use `p_sequencer.agent_seqr` to run the Agent's `adder_add_seq`. One sends a single addition that wraps to zero. The other sends an ordinary addition, a sum exactly at the wrap boundary, and a sum above it.

## 5. Generate the complete testbench

```bash
ucuvmgen testbench generate "$bench" --testplan "$project/testplan.yaml"
```

The complete sources are in `$project/tb/`. Refer to `$project/preview/` for the fill insertion points.

| Path | Contents |
| --- | --- |
| `agents/adder_agent/` | Agent sources used by this testbench |
| `env/` | Env, Virtual Sequencer, Scoreboard, and Coverage |
| `tb_top.sv` | DUT and Agent interface instances, port connections, and Config DB registration |
| `filelist.f` | Complete compilation order and include paths for the simulator |
| `rtl.f` | A reference to the project's DUT RTL file list |
| `tests/` | Shared Virtual Sequence base, both test cases, and the Test package |

Make day-to-day changes in `testbench.yaml`, `agent.yaml`, or the relevant fills. If a planned group or case ID changes, rerun the corresponding sync command, then run `testbench generate`.

## 6. Compile and run both tests

Compile the generated testbench with VCS from a shell where VCS is configured. The generated `filelist.f` includes UVM 1.2 and the base packages. VCS also needs the UVM DPI source.

```bash
uc_uvm="$(python -c 'from ucuvmgen.resources import uvm_home; print(uvm_home())')"

(
  cd "$project/tb"
  vcs -full64 -sverilog -timescale=1ns/1ps -top tb_top -f filelist.f \
    -CFLAGS -DVCS "$uc_uvm/src/dpi/uvm_dpi.cc" -l compile.log
  ./simv -no_save +UVM_TESTNAME=wrap_to_zero_test -l wrap_to_zero.log
  ./simv -no_save +UVM_TESTNAME=adder_smoke_test -l adder_smoke.log
)
```

Both tests should finish with zero `UVM_ERROR` and `UVM_FATAL`. The compilation and simulation logs are in `$project/tb/`.
