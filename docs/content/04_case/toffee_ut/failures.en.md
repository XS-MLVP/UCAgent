
# From FAIL to CASE: investigate a failure

A **FAIL** is the outcome of one test case in a single run, while a **CASE** is the registered issue report documenting its trigger, first mismatch, and supporting evidence. Start from the original run result—or, if you already have an ID like `BUG-001-CASE-001`, jump straight to [choosing a review path](#next).

## 1. Identify the run and test

Open `receipt.json` and `cases.json` in the [run directory](project.md#run-files), and record the `run` path, `seed`, and exact pytest node ID. If only `attempt.json` exists with no receipt, [diagnose the interruption](../../02_usage/14_troubleshooting.md) first.

In the [four Adder tests](../../01_start/adder_lab.md), both failures share one test function, so the bracketed parameters tell them apart:

| Exact node ID | First mismatch |
| --- | --- |
| `tests/test_adder.py::test_addition[9223372036854775808-0-0]` | The sum should be `2^63` but is `0`, and carry is unexpectedly set. |
| `tests/test_adder.py::test_addition[18446744073709551615-0-1]` | The sum is `0`, but the expected carry of `1` is missing. |

This fixed regression generates simulation records only. In full verification, even if a single bit-width bug explains both symptoms, register a separate CASE for each failure—each needs its own independent waveform evidence.

The first `ut_check` mismatch stops the current node. Other nodes continue. Parameterize independent inputs, including random vectors, so each node gets its own DUT. For checks that rely on earlier transactions, such as FIFO ordering, keep the entire sequence in one node. The `checked`, `passed`, and `failed` counts in the mismatch message cover only that matrix ID in that node, including the current mismatch.

## 2. Find the first mismatch

In an active [ut](ut.md) task, fill in the actual path and node in this prompt to the verification agent:

> Find the first mismatch for `<exact node ID>` in `results/<run-id>`. Identify the requirement behind the expected value. Give the inputs, sampling time, expected value and actual value. Distinguish log messages from waveform observations and list any missing evidence.

Run `tool_invoke UTProject {"action":"runs"}` in a single-task console to list recorded runs. Compare the agent's answer against the node's `phases` entry in `cases.json` to see whether it broke in `setup`, `call`, or `teardown`, and have the agent use `WaveInfo` to [inspect the waveform for that same run and node](waveforms.md), verifying input legality and actual sampling time.

| Observation | Action |
| --- | --- |
| Setup, teardown, or a self-test failed, or the assertion/sampling was wrong | Fix the test infrastructure in `ut` and rerun the original node. If `call` also failed, preserve both diagnostics and recheck the first mismatch after fixing the harness. |
| The result violates a confirmed independent requirement and the original waveform supports it | Keep FAIL, record the requirement, key events, and signal values, and explain the `rtl` attribution. |
| The requirement is unclear, original observations are missing, or a test issue remains possible | Keep FAIL as `unconfirmed` and note what information or control check is needed next. |

For rework, the agent can call `GoToStage` to jump back to an earlier reached, non-skipped stage (note that acceptance of later stages is not cleared automatically). Whenever build inputs change, [rebuild the DUT](../../02_usage/15_simulators.md) first, revalidate affected paths with `RunToffee` and `Check`, and then refresh the full run and delivery report.

## 3. Check the registered report

Before delivery, the agent exports each report with `UTProject`'s `export_case` action. Under **Bug / issue records** in the [delivery report](../../01_start/06_summary.md), open the `report.md` under `docs/bugs/open/` and verify the original run, exact node, and first mismatch (a clean run creates no CASE files).

In `BUG-001-CASE-001-mismatch/`, `BUG-001` groups related failures while `BUG-001-CASE-001` is the full CASE ID. Another failure with a suspected common root cause may share `BUG-001`, but still needs its own ID and evidence. Keep the original CASE outcome untouched and record retest results separately.

## 4. Choose a review path {#next}

- **Reproduce in the original project:** Use [review](review.md) to verify the same mismatch (for Global tasks, [locate the task workspace](project.md#from-global) first).
- **Hand off to another reviewer:** Use [bug_review](bug_review.md) to build an isolated copy from the original project; if you were handed only reports and waveforms, ask for the matching project and run records first.
- **Have an accepted RTL reproduction?** With authorization, use [fix](fix.md) to test a candidate patch, then run a regression on the target revision once adopted.
- **Want automatic reproduction in the main task?** Configure [failure follow-up](options.md#case-followup) before launching. Main-task follow-up selects by exact node ID, whereas standalone `review` and `fix` take CASE IDs or full directory names.
