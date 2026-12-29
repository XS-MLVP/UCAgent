
# Check the ToffeeUT delivery report

After full verification, open `docs/Report.md` to find out what ran, which tests failed and which requirements remain unverified. If you have the simulation report `coverage.html` open, follow the [four Adder tests](adder_lab.md) to read its charts.

## 1. Locate the delivery {#workspace-structure}

**For a task submitted through Global**, start with the [accepted snapshot for that execution](first_verification.md#read-delivery). Ask in the Global conversation, substituting your own task ID:

> Check the accepted report for task-1. What ran, which tests did not pass, and which requirements are still unverified? Include the execution ID, run ID and report path.

**For a direct launch**, open `ut_project/docs/Report.md` in the [task workspace](../04_case/toffee_ut/project.md#workspace). The same directory holds the machine-readable `delivery-summary.json`. If you [selected specific stages](../04_case/toffee_ut/ut.md#scope), make sure delivery was in scope before relying on a report that could be from an earlier task.

## 2. Check what ran {#key-artifacts}

The generated Markdown report is in Chinese. Use the field names in `delivery-summary.json` to look up the same evidence.

1. Follow the run link near the top of the report or read the `run` field in the JSON summary. It identifies one simulation, such as `results/<run-id>`. One task can have many runs. Check [the records for the referenced run](../04_case/toffee_ut/project.md#run-files).
2. Check `full_selection` in the JSON summary. `true` means the run selected all registered tests. It says nothing about whether every test passed or every requirement was verified.
3. In the report's FG / FC / CK table, trace a functional group (FG) to a feature requirement (FC) and checkpoint (CK). The ratio counts how many planned checks were compared, including failed comparisons, with each check counted once. Review the checkpoint result and the evidence gaps listed below the table.
4. Find the exact pytest node ID, including any parameters in brackets, in the per-case details near the end of the report. Use its case reference (such as C1) to find the corresponding issue report (CASE) in the issue table above.

For example, suppose the plan calls for separate checks of the sum and the carry. Comparing the sum ten times still gives **1 / 2** until you check the carry. Once both have been compared, progress reads **2 / 2**. Check the checkpoint result to see whether they passed.

In `tier_summary`, the planned count for each tier equals `PASS + FAIL + UNCERTAIN + MISSING`. An `UNCERTAIN` comparison counts toward progress, but not as a pass.

If a test fails during the call phase but no individual comparison failed, start with `checkpoints_for_review` in `delivery-summary.json`. For example, if it lists `C1`, get the full node ID from `checkpoints.C1.unmapped_failures`. Check `phases.call.evidence.comparisons` in the same run's `cases.json` and read the failure log. The flag means the test shares a scenario with `C1`. It does not establish that a comparison for `C1` failed.

## 3. Read the delivery status {#read-the-delivery-status}

The report starts with the delivery status and run information. The `status`, `run` and `full_selection` fields in `delivery-summary.json` record the same values.

| Delivery status | Meaning and next step |
| --- | --- |
| `FAIL` | At least one test node has status `FAIL`, `ERROR`, `XPASS` or `INCOMPLETE`. Find it in `failing_nodes` and [investigate the first mismatch](../04_case/toffee_ut/failures.md). |
| `INCOMPLETE` | No such failing nodes, but gaps remain. Examples include unconfirmed requirements, missing scenarios, unmet coverage goals or `UNCERTAIN`, `SKIP` or `XFAIL` results. Review the evidence gaps listed after the verification progress table. |
| `PASS` | The tests and evidence in scope meet the delivery criteria. The conclusion applies only to the current inputs, specification and verification scope. |

**Report status and workflow acceptance are separate.** An `INCOMPLETE` test node blocks the run receipt, while `ERROR`, `XPASS`, failed self-tests, and unresolved verification-environment failures block final delivery. By contrast, an accepted delivery can still contain a real DUT `FAIL`—in that case, [choose a review path](../04_case/toffee_ut/failures.md#next).

## 4. Check coverage targets and delivery scope {#verification-quality-and-delivery}

- **Specification sources:** Check `specification_issues` even when generating only a summary or running delivery alone. A source marked as pending cannot confirm a requirement. Follow the diagnostic to the source line and its linked requirement or checkpoint.
- **Assertion quality:** `weak_assertions` lists rejected checks and their source locations by test node. Comparing a value with itself cannot establish a matrix or contract pass. Invalid arguments fail the functional test but do not count as a comparison or prove a DUT mismatch. Fix the test and rerun it.
- **Functional coverage:** Check `functional_coverage.covered` in `delivery-summary.json` or the top-level `covered` in `CoverageInfo(metric="functional")`. Even if every group met its `goal`, review `missing_checkpoints`, `missing_hazards` and `unknown_checkpoints`. For example, hitting one of two bins meets a 50% goal but leaves coverage incomplete if the other bin is mandatory. Use `view="bins"` to compare the raw `count` with `case_count` from functional tests. Samples taken at module import do not count toward acceptance. For the full data, open `coverage_reports.functional` from a full `RunToffee()` relative to the project root.
- **Native code coverage:** With line coverage review enabled, inspect `targets` in `CoverageInfo()` and review gaps and exclusions against the [configured thresholds](../04_case/toffee_ut/options.md).
- **Handoff:** Include the specification revision, verified and unverified scope, reproduction commands, report locations and known defects. For reruns, supply the matching project and run records as well.
