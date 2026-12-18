
# Check the ToffeeUT delivery report

After full verification, open `docs/README.md` to find out what ran, which tests failed and which requirements remain unverified. If you have the simulation report `coverage.html` open, follow the [four Adder tests](adder_lab.md) to read its charts.

## 1. Locate the delivery {#workspace-structure}

**For a task submitted through Global**, start with the [accepted snapshot for that execution](first_verification.md#read-delivery). Ask in the Global conversation, substituting your own task ID:

> Check the accepted report for task-000001. What ran, which tests did not pass, and which requirements are still unverified? Include the execution ID, run ID and report path.

**For a direct launch**, open `ut_project/docs/README.md` in the [task workspace](../04_case/toffee_ut/project.md#workspace). The same directory holds the machine-readable `delivery-summary.json`. If you [selected specific stages](../04_case/toffee_ut/ut.md#scope), make sure delivery was in scope before relying on a report that could be from an earlier task.

## 2. Check what ran {#key-artifacts}

1. Find **Run** under **ToffeeUT result**. It identifies one simulation, such as `results/<run-id>`. One task can have many runs. Check [the records for the referenced run](../04_case/toffee_ut/project.md#run-files).
2. Check **Full selection**. `true` means the run selected all registered tests. It says nothing about whether every test passed or every requirement was verified.
3. Under **FG / FC / CK verification progress**, trace a functional group (FG) to a feature requirement (FC) and checkpoint (CK). **Compared / planned** counts each planned check once, including failed comparisons. Read **Result** and **Scope and evidence gaps** to see what still lacks evidence.
4. Find the full test name under **Detailed cases** (the pytest node ID, including any parameters in brackets). Look for its registered issue report (CASE) under **Bug / issue records**.

For example, suppose the plan calls for separate checks of the sum and the carry. Comparing the sum ten times still gives **1 / 2** until you check the carry. Once both have been compared, progress reads **2 / 2**. Check **Result** to see whether they passed.

If a test fails during the call phase but no individual comparison failed, start with `checkpoints_for_review` in `delivery-summary.json`. For example, if it lists `C1`, get the full node ID from `checkpoints.C1.unmapped_failures`. Check `phases.call.comparisons` in the same run's `cases.json` and read the failure log. The flag means the test shares a scenario with `C1`. It does not establish that a comparison for `C1` failed.

## 3. Read the delivery status {#read-the-delivery-status}

**Run**, **Full selection** and **Delivery status** correspond to `run`, `full_selection` and `status` in `delivery-summary.json`.

| Delivery status | Meaning and next step |
| --- | --- |
| `FAIL` | At least one test node has status `FAIL`, `ERROR`, `XPASS` or `INCOMPLETE`. Find it in `failing_nodes` and [investigate the first mismatch](../04_case/toffee_ut/failures.md). |
| `INCOMPLETE` | No such failing nodes, but gaps remain. Examples include unconfirmed requirements, missing scenarios, unmet coverage goals or `UNCERTAIN`, `SKIP` or `XFAIL` results. Read **Scope and evidence gaps**. |
| `PASS` | The tests and evidence in scope meet the delivery criteria. The conclusion applies only to the current inputs, specification and verification scope. |

**Report status and workflow acceptance are separate.** An `INCOMPLETE` test node blocks the run receipt, while `ERROR`, `XPASS`, failed self-tests, and unresolved verification-environment failures block final delivery. By contrast, an accepted delivery can still contain a real DUT `FAIL`—in that case, [choose a review path](../04_case/toffee_ut/failures.md#next).

## 4. Check coverage targets and delivery scope {#verification-quality-and-delivery}

- **Functional coverage:** Compare `coverage`, `goal` and `covered` for each group in `functional_coverage.groups` in `delivery-summary.json`. For individual points, open the JSON file at `coverage_reports.functional` returned by a full `RunToffee()`. The path is relative to the project root.
- **Native code coverage:** With line coverage review enabled, inspect `targets` in `CoverageInfo()` and review gaps and exclusions against the [configured thresholds](../04_case/toffee_ut/options.md).
- **Handoff:** Include the specification revision, verified and unverified scope, reproduction commands, report locations and known defects. For reruns, supply the matching project and run records as well.
