
# Result Analysis and Process Summary

After verification, review the stage status, test reports, and generated files together. A completed stage has passed its checks and any applicable review. Use test assertions, failure logs, and Bug evidence to determine whether the DUT has defects.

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
- `ut_project/results/build-*/`: The recipe, result, and logs for each native build.
- `ut_project/results/<run-id>/`: Logs and artifacts for each test run. Check `receipt.json` for run settings, input versions, and waveform file records, `cases.json` for individual test results, and `manifest.json` for coverage files.
- `ut_project/docs/README.md` and `ut_project/docs/delivery-summary.json`: The overview updated at delivery and the generated machine-readable summary.
- `.ucagent/runtime_config.json`: Resolved non-sensitive runtime configuration, read by Skill and other runtime scripts; do not write API Keys into it.

See the [unit testing workflow guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md) for workflow selection, artifact layout, and evidence locations.

## Recommended Review Order

In Global, use `AgentStatus` for progress and `ReadAgentArtifact` for accepted outputs. Enter the following console commands in the single-task console or the corresponding Super page. Ask the Agent running that task to call the workflow tools.

1. Check `task_status` to confirm whether there are any incomplete or skipped stages.
2. Use `UTProject(action="runs")` to find the published full run or relevant targeted run. Open its `receipt.json` and `cases.json` to confirm the test selection and distinguish infrastructure failures from reproducible DUT failures.
3. Check the specification, test code, RTL, inputs, and assertions. Call `WaveInfo(test_case_name="<nodeid>")` with the exact pytest node ID from `cases.json`, including parameters. To review a particular round, confirm the inputs still match and specify `run="results/<run-id>"`. Follow the [waveform guide](../03_develop/10_waveform_analysis.md) to select a recording and inspect the first mismatch. If the tool is unavailable, ask the operator to restore it and retry. If the original observations cannot be obtained, retain the FAIL and record the gap.
4. Review the delivery summary and the failed cases recorded under `ut_project/docs/bugs/open/`.
5. Use `GoToStage` to return to a reached, non-skipped stage. It does not invalidate later accepted stages. If RTL or build inputs changed, first rebuild the DUT package as described in the [build guide](../02_usage/15_simulators.md). Retest with `RunToffee`, invoke `Check`, recheck affected downstream stages, and update the delivery summary.

## Preparing Your Own Task

Prepare at least:

```text
<workspace>/
└── <DUT>/
    ├── <top>.v or .sv
    └── README.md
```

The `<DUT>` directory can also contain auxiliary RTL, include files, reference models, and other requirement documents. Prepare the workspace as shown in [Normal Mode](02_normal_mode.md), then start it with `ucagent toffee-ut <workspace> <DUT>`. To submit a task from a conversation, see [Global Agent](../02_usage/13_global_agent.md).

## Verification Quality and Delivery

1. **Clarify the specification first.** Build the DUT `README.md` from independent specifications and verification requirements, covering interfaces, timing, boundaries, and acceptance criteria. A Code Agent can help organize it, but review it manually; current RTL behavior is not automatically the intended behavior.
2. **Choose verification methods.** Determine whether reference models, Mock components, and UT/Formal workflows are appropriate. See the [workflow guide](05_architecture.md) for inputs and tools.
3. **Close the loop on failures.** Run ToffeeUT and investigate each failure. Repair test infrastructure, retain evidence for reproducible DUT defects, and run regressions after fixes. Check specifications and assertions for suspected false positives; do not change expectations merely to obtain Pass.
4. **Add independent verification.** Use Formal to cross-check suitable properties. Finding no further Bugs does not prove that no defects remain.
5. **Check coverage targets.** Check each functional group and item's `goal` (default: 100%) in `coverage_reports.functional` from a full `RunToffee()`. With native line coverage enabled, inspect `targets` in `CoverageInfo()`. Defaults are 99% for lines and, when collected, 99% for branches and 90% for toggles. Review gaps and exclusions against your project's actual targets. Meeting them does not establish functional correctness.
6. **Package delivery evidence.** Include specification versions, scope, reproduction commands, report locations, known defects, and unverified areas so recipients can rerun the work.

For stronger stage review, enable [LLM review](../02_usage/06_llm_check.md) and [human review](../02_usage/02_assit.md). Stage completion runs Checkers first, then enabled LLM Pass review, followed by required human confirmation. LLM suggestions after failures help repairs and do not replace rechecking.
