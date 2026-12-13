
# Evaluation, Approval, and Incremental Fixing Issues

## Configuration Errors Not Detected During Evaluation

**Symptom**: A stage uses an undefined variable, references a future file, or checks the wrong artifact, but the evaluation reports no finding.

**Root Cause Types**: Evaluation guidelines list only a few surface-level rules; the evaluation Agent searches for keywords without performing phase data flow verification; the evidence budget is exhausted; or a specific component considers the issue belongs to another responsibility domain.

**Remedy**: Verify the latest run and its `checks` and static audit evidence in `eval/flow_report.json`, and confirm the `WS`. Trace variable definitions to uses, stage inputs to outputs, reference availability, and Checkers to the artifacts they inspect. Add a regression for a reproducible omission rather than matching a single variable name.

## How Users Approve and Propose Suggestions

Use the console or run `make eval-list` from the parent directory with the same `WS` to find items. `make eval-approve`, `make eval-reject`, and `make eval-defer` require `ID` and `REASON`; `make eval-suggest` requires `TITLE` and `DESCRIPTION`. State the repair scope and acceptance criteria in the reason. Approve a new suggestion explicitly before running incremental maintenance.

## Incremental Phase Takes a Long Time to Read

Check that `tmp/inc_runs/current.json` points to this run and inspect `<run_dir>/context/incremental_context_report.json`. The discovery stage reads only the core files named in `inc.yaml`; `IncrementalContextInventory` produces the file and hash index. Read detailed source per approved batch during deployment. Limit each read to the range needed to avoid restarting full scans after compression.

## Incremental Process Does Not Complete All Approvals

Compare current approvals with per-file mappings in `eval/applied_changes.json`. `all_current_approvals_deployed` lists uncovered current approval IDs. A passing `make check` alone does not prove each item was addressed. If an existing deployment needs no change, confirm its actual hashes and the current receipt.

## `make check` Fails After Deployment but Process Waits

Check the `make_check` receipt in this run's `checks/`. For a failure within scope, create a new attempt from the currently deployed files, repair, deploy, and recheck without a second approval. If the failure is out of scope or externally blocked, verify that the report records `failed` or `blocked`, an open finding, `blocking_reason_code`, and `make_check_receipt`. The run does not automatically restore files on termination; use console version management if you need to restore them.

## Old Findings Remain After Fix

The individual reports retain past runs. Rerun the relevant `make run_eval_tools`, `make run_eval_checkers`, `make run_eval_flow`, or `make run_eval_env` with the same `WS`. After an individual evaluation target, run `make aggregate_eval` to update `eval/summary.json`. Use the new run's evidence to tell whether the issue reproduces.

## Fix Completed Abnormally Quickly

Check `eval/applied_changes.json`, diffs of the deployed files, deployment receipts, and actual command exit codes. A report update may have happened without deployment. Use the files and check evidence to judge whether the fix worked.

## Evaluation Agent Continues to Fail

First, distinguish between a reported Checker failure and a target finding. Read the last tool invocation, JSON store errors, required check id, and report status. If the tool only accepts records but the Agent passes the entire document, the guideline example should be fixed; if evidence is missing, source code or commands should be added, not the Checker lowered directly.

## Finding Quality Assessment

High-quality findings are reproducible, cite requirements, include source code or return codes, have justified severity, and have clear suggestion scopes. Low-quality findings merely state "there may be risks," set format preferences as critical, cite non-existent paths, or suggest rewriting the entire system. Merge duplicate items with the same root cause before approval.

## Candidate Plan and Build Plan

`wfgen/workflow_implementation_plan.md` is the build plan. Incremental batch plans are recorded in the current run in `eval/incremental_report.json`; candidate files live in `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`. Confirm the run ID using `tmp/inc_runs/current.json`.

## Read-Only Formal Files and Early Termination

The deployer uses same-directory temporary files and `os.replace()`. A read-only file can still be replaced when the directory permits it; lack of directory permission or a failed backup blocks deployment. On early termination, compare current approvals, the incremental report, `eval/applied_changes.json`, and real command receipts to distinguish planning, deployment, and verification failures. `backup.path` identifies the archived file, usually under this run's `history/` directory.
