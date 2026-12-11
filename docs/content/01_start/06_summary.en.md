
# Result Analysis and Process Summary

After verification is complete, review the stage status, test reports, and generated files simultaneously. A stage displaying as completed only indicates that the stage's Checker has passed; whether the DUT contains defects must still be determined by combining test assertions, failure logs, and Bug evidence.

## Workspace Structure

The normal-mode example uses `workspace/Adder/` as its workspace:

```text
workspace/Adder/
├── Adder/                   # RTL and independent requirements
├── guide_doc/               # Runtime guidance
├── ut_project/
│   ├── docs/                # Specifications, issues, and delivery reports
│   ├── dut/Adder/           # Compiled native DUT package
│   ├── tests/               # Test cases
│   └── results/             # Build and test evidence
└── .ucagent/                # Configuration snapshots, history, and runtime state
```

Here `workspace/Adder/` is an explicitly selected single project, not an extra wrapper added by UCAgent. In multi, inspect each Super’s `output/task-*/workspace/` inside its project. Web Projects uses the same layout; see [Project Workspaces](../02_usage/15_workspaces.md).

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

## Verification Quality and Delivery

1. **Clarify the specification first.** Build the DUT `README.md` from independent specifications and verification requirements, covering interfaces, timing, boundaries, and acceptance criteria. A Code Agent can help organize it, but review it manually; current RTL behavior is not automatically the intended behavior.
2. **Choose verification methods.** Determine whether reference models, Mock components, and UT/Formal workflows are appropriate. See the [workflow guide](05_architecture.md) for inputs and tools.
3. **Close the loop on failures.** Run ToffeeUT and investigate each failure. Repair test infrastructure, retain evidence for reproducible DUT defects, and run regressions after fixes. Check specifications and assertions for suspected false positives; do not change expectations merely to obtain Pass.
4. **Add independent verification.** Use Formal to cross-check suitable properties. Finding no further Bugs does not prove that no defects remain.
5. **Check coverage targets.** Review functional and RTL code coverage, uncovered cases, and exclusions. If your project requires more than 99% code coverage, define the metric and substantiate it with actual reports. This is not a universal acceptance threshold or a substitute for functional correctness.
6. **Package delivery evidence.** Include specification versions, scope, reproduction commands, report locations, known defects, and unverified areas so recipients can rerun the work.

For stronger stage review, enable [LLM review](../02_usage/06_llm_check.md) and [human review](../02_usage/02_assit.md). Stage completion runs Checkers first, then enabled LLM Pass review, followed by required human confirmation. LLM suggestions after failures help repairs and do not replace rechecking.
