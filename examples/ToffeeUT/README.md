
# Directed unit test examples

These examples run `Adder`, `Mux`, `FSM`, `ALU754` and `uart_tx` with Picker and Toffee's managed pytest runner. They exercise representative requirements and keep known RTL failures visible. They do not replace a complete verification plan.

Install the checkout into the active Python environment with `python -m pip install .` so the pytest subprocess can import UCAgent from the generated workspace. Use the same environment for Picker, and make sure the selected simulator is available (Verilator by default). From the repository root:

```bash
python -m examples.ToffeeUT.run Adder --workspace output/toffee-smoke-Adder
python -m examples.ToffeeUT.run Mux --workspace output/toffee-smoke-Mux
python -m examples.ToffeeUT.run uart_tx --workspace output/toffee-smoke-uart_tx
```

Use a new workspace for each invocation. The command copies the original RTL, creates a unit test project, builds the DUT, and runs the checked-in cases without a model. Results and diagnostics are in `ut_project/results/`. The command exits nonzero if setup, build, or tests fail. Keep reproducible failures as **FAIL** with their original evidence. Do not weaken the oracle, skip vectors, or mark them `xfail` to make the command succeed. Diagnose setup or simulator errors separately.

## Directed coverage and expected results

On the checked-in RTL with Verilator, the following results are a comparison baseline, not a pass criterion:

| DUT | PASS / FAIL | Stimuli and observed failures |
| --- | --- | --- |
| Adder | 2 / 2 | Basic addition with and without carry-in passes. Bit 63 and carry-out boundary cases fail. |
| Mux | 3 / 1 | Each selector is tested against input patterns 0–15 until a mismatch. Selector 3 fails. |
| FSM | 1 / 1 | Release passes; holding the key low retriggers the pulse. |
| ALU754 | 8 / 4 | Addition, multiplication, division and comparison; `1.0 / 2.0` and all three range-flag checks fail. |
| uart_tx | 5 / 2 | Three 8N1 frames, independent 8N2 and FIFO saturation pass. Both normal parity checks fail against [the standalone LCR contract](../uart_tx/README.md). |

The UART FIFO case holds transmission disabled through 17 pushes, checks full/count at 16 and 17, then checks the original 16 bytes in order on TXD. The 8N2 case checks `busy` during both stops so idle high cannot stand in for the second stop.

`functional-coverage.json` counts directed stimulus categories reached at comparisons, including mismatches. Hitting every bin does not imply every check passed or that all RTL paths were exercised. The managed run requests seed `1`; the fixture declares `declared_native_seed` in `cases.json` only when passing a seed argument to Verilator or VCS. This records what was supplied, not proof of simulator adoption. UVS has no native seed declaration here.

For VCS or UVS, add `--simulator vcs` or `--simulator uvs` and use a configured vendor environment. See the [simulator guide](../../docs/content/02_usage/15_simulators.en.md) for dependencies and supported inputs.

Use `make test_Adder` to start a separate verification task, or open the workspace created by the example script with `ucagent toffee-ut <workspace> <DUT> --backend blank --tui`. In that workspace, use `RunToffee` with an exact target node ID from the recorded results to rerun a provided case.
