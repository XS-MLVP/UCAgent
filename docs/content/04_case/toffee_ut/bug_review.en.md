
# Debug in a separate workspace · bug_review

Use `toffee-ut:bug_review` when a reviewer needs to rerun original cases inside an isolated copy and keep their findings separate. To append findings back to the original project instead, use [in-project review](review.md).

## 1. Gather the handoff inputs

You need the verifiable original project, the original run, and at least one registered CASE—a report bundle and waveforms alone cannot replay a test. When handing off multiple cases together, they must all come from the same original run and seed. For cases from Global, [locate the task workspace](project.md#from-global) first.

The standalone `ucagent-toffee-ut` plugin provides `toffee-ut prepare-review`. If you only have the bundled workflows, [set up and activate the plugin environment](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/development.md) first. The checks below should list `prepare-review`, print the dependency paths, and pass plugin validation; stay in this environment for the rest of the steps:

```bash
toffee-ut --help
python -I -c 'import toffee, xspcomm; print(toffee.__file__, xspcomm.__file__)'
python -m ucagent plugin validate toffee-ut
```

## 2. Prepare a separate workspace

Substitute your own paths, DUT name, and report directory. `--project` names the project package under the original workspace and must be a single valid Python identifier; for a root-level project launched with `--output .`, `prepare-review` cannot take `--project .`, so use [in-project review](review.md) instead. Here `--output` must point to a new, nonexistent directory outside the original workspace:

```bash
toffee-ut prepare-review /abs/workspace MyDUT --project ut_project \
  --report /abs/workspace/ut_project/docs/bugs/open/BUG-001-CASE-001-mismatch/report.md \
  --review-mode reproduce --output /abs/reviews/bug-001
```

Pass `--report` multiple times for multiple cases. If attribution is still unclear, start with the default `reproduce` mode. If preparation fails, save the terminal output and verify the original receipt, inputs, and report version. Cleanup removes the unfinished directory created by that failed attempt (so `review-plan.json` may be gone), while earlier successful workspaces stay intact; pick a fresh nonexistent `--output` directory when retrying.

## 3. Run and deliver in the new workspace

Check that `/abs/reviews/bug-001` contains `review-plan.json`, `baseline/`, `candidate/`, and `handoff/`. Use this handoff directory as the source. UCAgent prepares a numbered task under `/abs/review-tasks` and runs it with the required output name `review`.

In Web Master, choose `toffee-ut:bug_review` in **Launch**. At the handoff root, choose **Directory actions → Select DUT Directory** on the right of the file table header. Select `review-plan.json` and all files under `baseline/`, `candidate/` and `handoff/`. You can tag all of them **Other Source**. Enter the DUT recorded in the plan and set **Output Directory** to `review`.

```bash
python -m ucagent run /abs/reviews/bug-001 --root /abs/review-tasks --dut MyDUT \
  --app toffee-ut:bug_review \
  --output review --single --backend opencode --ui tui --loop
```

The agent reruns the original nodes via `ReviewCase`. In the numbered task directory, under `handoff/<original-run-id>/BUG-001-CASE-001-mismatch/`, compare the first mismatch and attribution between `report.md` and `reproduce.md`, tracking which run produced each observation (the leaf directory keeps the full original report folder name, including its description suffix).

**Check the sampling time.** If the replay generated a waveform, have the agent inspect signals around the first mismatch with `ReviewCase(action="replay_wave")` and save the observation using `record_reproduction`. Opening the [replay waveform link](../../03_develop/10_waveform_analysis.md) in `reproduce.md` jumps directly to those signals and timestamps. The separate workspace stores waveforms and viewer configs under `review/waveforms/<replay-id>/<full CASE directory name>/`.

An `rtl` verdict requires both an independent requirement source and a verifiable waveform observation for that same requirement from either the original CASE or this replay. If you have only the replay log and cannot rule out a sampling mistake, retain the original FAIL and record `inconclusive`.

With authorization and a verifiable build recipe, prepare a new directory using `--review-mode fix`. **Only enter patching if every selected CASE reproduces as an RTL failure.** If `rtl` appears alongside `verification` or `inconclusive`, spin up a separate repair workspace with only the confirmed RTL cases. The agent edits authorized RTL files under `candidate/`; review `fix.md` for the exact edits, rebuild status, and test outcomes, then hand the per-case conclusions back to the owner. The original project never merges changes or closes defects automatically.
