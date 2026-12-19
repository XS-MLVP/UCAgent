# Evaluation, Approval, and Incremental Fixing Issues

## Configuration Errors Not Detected During Evaluation

**Symptom**: A stage uses an undefined variable, references a future file, or checks the wrong artifact, yet evaluation reports no finding.

**Root Cause Types**: Evaluation guides list only surface rules; the Agent searches keywords without tracing stage data flow; the read or evidence budget ran out; or one domain assumed another domain owned the check.

**Remedy**: Inspect the latest run, `checks`, and static audit evidence in `eval/flow_report.json` with the active `WS`. Trace variable definitions to uses, stage inputs to outputs, reference timing, and Checkers to their actual target files. Add a general regression for reproducible omissions rather than matching one variable name.

## How Users Approve and Propose Suggestions

Use the console, or run `make eval-list` from the parent root with the same `WS`. `make eval-approve`, `make eval-reject`, and `make eval-defer` require `ID` and `REASON`; `make eval-suggest` requires `TITLE` and `DESCRIPTION`. Put the repair scope and acceptance goal in the reason, and approve new suggestions explicitly before launching an incremental run.

## Incremental Phase Takes a Long Time to Read

Check that `tmp/inc_runs/current.json` points to the active run and inspect `<run_dir>/context/incremental_context_report.json`. The discovery stage reads only the core files listed in `inc.yaml`, using `IncrementalContextInventory` to build a file and hash index. Save detailed source reads for the deployment stage per approved batch, and read narrow line ranges so context compaction doesn't trigger another full scan.

## Incremental Process Does Not Complete All Approvals

Compare current approvals against per-file mappings in `eval/applied_changes.json`; `all_current_approvals_deployed` lists any uncovered approval IDs. A passing `make check` alone does not prove every approval was applied. When an existing deployment needs no further edits, verify its actual hashes and current command receipt.

## `make check` Fails After Deployment but Process Waits

Inspect the `make_check` receipt in this run's `checks/` directory. If the failure falls within approved scope, start a new attempt from the currently deployed files, repair, redeploy, and recheck without requesting another approval. If it falls outside scope or hits an external blocker, verify the report records `failed` or `blocked`, an open finding, `blocking_reason_code`, and `make_check_receipt`. This exit path never auto-restores prior files; use console version management for explicit restores.

## Old Findings Remain After Fix

Domain reports keep historical runs. After fixing an issue, rerun the relevant `make run_eval_tools`, `make run_eval_checkers`, `make run_eval_flow`, or `make run_eval_env` with the same `WS`. When running a single evaluation target, follow up with `make aggregate_eval` to refresh `eval/summary.json`, then verify against the latest run's evidence.

## Fix Completed Abnormally Quickly

Check `eval/applied_changes.json`, diffs on deployed files, deployment receipts, and command exit codes. Sometimes the report was updated without actually deploying files—trust on-disk files and check receipts.

## Evaluation Agent Continues to Fail

Separate a report Checker failure from an actual finding in the target workflow. Inspect the last tool call, JSON store error, required check IDs, and report status: if the tool expects a single record while the Agent passed the full document, fix the guide example; if evidence is missing, add source citations or command outputs rather than weakening the Checker.

## Finding Quality Assessment

Good findings are reproducible, cite requirements, include source snippets or exit codes, justify severity, and define a clear fix scope. Low-quality findings speculate ("there may be risks"), inflate style nits to critical, cite nonexistent paths, or suggest rewriting the whole system. Merge duplicate findings sharing one root cause before approving.

## Candidate Plan and Build Plan

`wfgen/workflow_implementation_plan.md` belongs to the initial build. Incremental batch plans live in the current run inside `eval/incremental_report.json`, and candidate files live in `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`. Verify the run ID in `tmp/inc_runs/current.json` before inspecting reports.

## Read-Only Formal Files and Early Termination

Because the deployer writes same-directory temp files and swaps them with `os.replace()`, read-only target files deploy normally as long as the parent directory is writable and backups succeed. When a run stops early, check current approvals, the incremental report, `eval/applied_changes.json`, and command receipts to see whether it stopped during planning, deployment, or verification; `backup.path` points to the archived file, typically under this run's `history/` directory.