
# Reproduce a failure in the original project · review

`toffee-ut:review` answers a focused question: keeping the original DUT, test, and seed, can you reproduce **the exact same first mismatch**? It appends findings directly alongside the original CASE. If a separate reviewer needs an independent copy, use [bug_review](bug_review.md) instead.

## 1. Identify the registered CASE

Look under `ut_project/docs/bugs/open/` for a report such as `BUG-001-CASE-001-mismatch/report.md`, and note the original run ID and parameterized pytest node. Replace `BUG-001-CASE-001` below with your actual ID. If the failure exists only in `cases.json` and has no report yet, [investigate and register the CASE](failures.md) first.

## 2. Start review

This workflow runs in the numbered directory of a prepared Single UT task. Stop the previous instance and reuse the original DUT and project directory (for a CASE from Global, [locate the task workspace](project.md#from-global) first). Automated review requires UCAgent-managed OpenCode or LangChain so tool access stays restricted. This example uses [OpenCode](../../01_start/00_installation.md#3-configure-the-model-backend):

```bash
ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT --output ut_project \
  --app toffee-ut:review \
  --override "runtime_options.ut_review_cases=['BUG-001-CASE-001']" \
  --single --backend opencode --embed-tools off --ui tui --loop
```

Have the agent check `availability` with `ReviewUTCase(action="list")` first:

| State | Action |
| --- | --- |
| `accepted_reproduction` | Reuse the accepted record and cite its source. |
| `replayable` | Rerun the original DUT, node, and seed. |
| `incomparable` | Follow `detail` to restore verifiable inputs, environment, and build, then recheck. |
| `historical_only` | Keep for reference and pick a replayable open CASE. |
| `rebuild_required` | Keep the original, rebuild in `ut` to produce a new run, and open a new CASE if it still fails. |

## 3. Compare the first deviation

Inspect `reproduce.md` and `reproduce.log` for each CASE, checking stimuli, sampling time, the first differing field and value, and the independent requirement behind the expectation—two FAIL outcomes can still have different root causes. If the original CASE lacks a waveform observation for that requirement, have the agent inspect the replay with `ReviewUTCase(action="replay_wave")` and record which run produced each observation.

Once the review saves a verified replay waveform observation, the original CASE directory receives `waveform-<CASE directory name>-reproduce.<extension>` along with its viewer settings, and `reproduce.md` links straight to the replay view. You can still open the original observation from the focused-waveform link in `report.md`. See the [waveform guide](../../03_develop/10_waveform_analysis.md) for naming and viewer details.

Every selected CASE needs an accepted reproduction record. If the specification, waveforms, or delivery artifacts are missing, try recovering the originals first; if that fails, leave the finding inconclusive. To continue reviewing the remaining cases, stop the instance, drop the incomplete ID from `ut_review_cases`, and restart.

Once you have an accepted reproduction of the same RTL fault and authorization to patch, move on to [fix](fix.md). If the fault lies in the test infrastructure or assertions, return to [ut](ut.md) to fix and reverify.
