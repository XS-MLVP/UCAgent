
# Result Analysis and Process Summary

After verification is complete, review the stage status, test reports, and generated files simultaneously. A stage displaying as completed only indicates that the stage's Checker has passed; whether the DUT contains defects must still be determined by combining test assertions, failure logs, and Bug evidence.

## Workspace Structure

The normal-mode example uses `output/toffee_Adder/` as its workspace:

```text
output/toffee_Adder/
├── Adder/                   # RTL and independent requirements
├── guide_doc/               # Runtime guidance
├── ut_project/
│   ├── docs/                # Specifications, issues, and delivery reports
│   ├── dut/Adder/           # Compiled native DUT package
│   ├── tests/               # Test cases
│   └── results/             # Build and test evidence
└── .ucagent/                # Configuration snapshots, history, and runtime state
```

Here `output/toffee_Adder/` is an explicitly selected single project, not an extra wrapper added by UCAgent. In multi, inspect each Super’s `output/task-*/workspace/` inside its project. Web Projects uses the same layout; see [Project Workspaces](../02_usage/15_workspaces.md).

## Key Artifacts

- `guide_doc/`: Runtime reference documents and format examples. It guides the Agent in writing artifacts; it is not a test result and should not be used as verification evidence.
- `ut_project/docs/spec/`: Design evidence, verification scope, scenarios, and checkpoints.
- `ut_project/results/`: Build logs, actual test runs, and signed receipts. Each run's `cases.json` records per-case outcomes. Use the receipt to identify the coverage and waveforms that were collected.
- `ut_project/docs/README.md` and `ut_project/docs/delivery-summary.json`: The overview and machine-readable summary generated at delivery.
- `.ucagent/runtime_config.json`: Resolved non-sensitive runtime configuration, read by Skill and other runtime scripts; do not write API Keys into it.

See the [ToffeeUT user guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md) for workflow selection, artifact layout, and evidence locations.

## Recommended Review Order

1. Check `status` to confirm whether there are any incomplete or skipped stages.
2. Open `receipt.json` and `cases.json` in the current run directory to confirm the test selection and distinguish infrastructure failures from reproducible DUT failures.
3. For each failed case, return to the test code, RTL, and specification to check inputs, assertions, logs, and necessary waveform evidence.
4. Review the delivery summary and the failed cases recorded under `ut_project/docs/bugs/open/`.
5. After fixing, re-run the relevant tests and invoke `Check`; use `GoToStage` to return to a reached stage when backfilling is needed.

## Preparing Your Own Task

Prepare at least:

```text
<workspace>/
└── <DUT>/
    ├── <top>.v or .sv
    └── README.md
```

The `<DUT>` directory can also contain auxiliary RTL, include files, reference models, and other requirement documents. Prepare the workspace as shown in [Normal Mode](02_normal_mode.md), then start it with `ucagent toffee-ut`. To submit a task from a conversation, see [Global Agent](../02_usage/13_global_agent.md).
