
# ToffeeUT directed regression examples

These examples run `Adder`, `Mux`, `FSM`, `ALU754` and `uart_tx` with Picker and Toffee's managed pytest runner. They exercise representative requirements and keep known RTL failures visible. They do not replace a complete verification plan.

From the repository root, using the same Python environment as Picker and UCAgent:

```bash
python -m examples.ToffeeUT.run Adder --workspace output/toffee-smoke-Adder
python -m examples.ToffeeUT.run Mux --workspace output/toffee-smoke-Mux
```

Use a new workspace for each invocation. The command copies the original RTL, creates a ToffeeUT project, builds the DUT, and runs the checked-in cases. Results and diagnostics are in `ut_project/results/`. The command exits nonzero on real failures, including the intentionally incorrect Adder width and Mux selector. For VCS or UVS, add `--simulator vcs` or `--simulator uvs` and use a configured vendor environment. See the [simulator guide](../../docs/content/02_usage/15_simulators.en.md) for backend requirements and GSim FIRRTL inputs.

To study or extend the full verification workflow, use `make test_Adder` or open an existing example workspace with `ucagent toffee-ut <workspace> <DUT>`. To rerun the provided cases from the workflow, call `RunToffee`.
