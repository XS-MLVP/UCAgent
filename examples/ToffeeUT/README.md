
# Directed unit test examples

These examples run `Adder`, `Mux`, `FSM`, `ALU754` and `uart_tx` with Picker and Toffee's managed pytest runner. They exercise representative requirements and keep known RTL failures visible. They do not replace a complete verification plan.

Install the checkout with `python -m pip install .` so the pytest subprocess can import UCAgent from the generated workspace. Run `python -m pip install uc-picker` in the same environment and check Verilator and the native toolchain using the [installation guide](../../docs/content/01_start/00_installation.en.md#4-rtl-builds-and-simulation). From the repository root, choose a DUT:

```bash
python -m examples.ToffeeUT.run Adder --workspace output/toffee-smoke-Adder
python -m examples.ToffeeUT.run Mux --workspace output/toffee-smoke-Mux
python -m examples.ToffeeUT.run FSM --workspace output/toffee-smoke-FSM
python -m examples.ToffeeUT.run ALU754 --workspace output/toffee-smoke-ALU754
python -m examples.ToffeeUT.run uart_tx --workspace output/toffee-smoke-uart_tx
```

Use a new management root for each initial run. The command prepares a numbered Single UT task, copies the RTL, then creates the project, builds the DUT and runs the cases in the final task directory without a model. The command writes one JSON result to stdout and diagnostics to stderr. Save the printed `workspace_dir`, `project_dir`, `run` and `nodes`. This local runner creates a Toffee run ID. Master assigns a `client_id` when you open the task through UCAgent. The command exits nonzero if setup, build, or tests fail. Keep reproducible failures as **FAIL** with their original evidence. Do not weaken the oracle, skip vectors, or mark them `xfail` to make the command succeed. Diagnose setup or simulator errors separately.

## Directed coverage and expected results

On the checked-in RTL with Verilator, every baseline below includes a FAIL, so a matching run exits **1**. Check the reported counts and the failing nodes in `<project_dir>/results/<run-id>/cases.json`; exit code 1 alone does not establish that the expected failures were reproduced.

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

## Replay one node

From the repository root, use the printed numbered directory and an exact node ID, including its parameters. A replay saves a new result in the same project.

```bash
task=output/toffee-smoke-Mux/task-1@Mux@toffee-ut@ut
python -m examples.ToffeeUT.run Mux --workspace "$task" --replay 'tests/test_mux.py::test_select[0]'
ucagent run --standalone "$task" --dut Mux --no-loop --override runtime_options.agent_model_enabled=False --embed-tools off --ui console
```

In the Console, enter `tool_invoke RunToffee '{"targets":["tests/test_mux.py::test_select[0]"]}'`. This node should pass. Select `tests/test_mux.py::test_select[3]` to reproduce the known failure. Keep the project and its build evidence in the original directory. Close the running instance before using the local replay command again. Use `make test_Adder` after [configuring a model backend](../../docs/content/02_usage/01_direct.en.md) for a separate verification task.
