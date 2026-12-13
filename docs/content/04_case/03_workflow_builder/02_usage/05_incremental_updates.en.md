
# Incremental Repair and Version Management

The incremental process organizes "approved findings, candidate modifications, formal deployment, regression evidence, and historical versions" into a single, identity-bound execution. It addresses controlled maintenance of generated workflows without replacing the regeneration of all business files.

## Current Round Inputs

The plan includes only findings or user suggestions whose `decision` in `eval/approvals.json` is `approved` and whose source fingerprint is still current. Deployment checks the authorization again. `eval-suggest` creates a suggestion; use `eval-approve` or the console to approve it. Start from the fixed architecture baseline and current approvals, then read the source and documentation for the current batch.

## Candidate Plan

`tmp/inc_runs/current.json` identifies the run directory containing the architecture report. The run's record in `eval/incremental_report.json` stores the batch plan, including approval IDs, target components, categories of files to update together, and focused checks. `wfgen/workflow_implementation_plan.md` records the design for the initial build.

## Modification and Verification

`IncrementalCandidateStager` makes an exact copy of each live file to be edited in the attempt's `candidate/` directory. `IncrementalChangeDeployer` checks file authorization, candidate paths, and syntax, then checks an isolated projection for newly introduced, relevant high-risk static findings. After preflight, it backs up and atomically replaces live files. Final verification runs the static audit, the full `make check`, and affected focused checks on the deployed `workflow/`.

## Historical Versions

Existing files are backed up before replacement under `tmp/inc_runs/<run-id>/history/<change-id>/before/<target>`. `eval/applied_changes.json` records the target, hashes, backups, and deployment authorization. Use the console to view records or restore from an available backup.

A restore backs up the live file to `tmp/change_history/` if it exists, then atomically writes the selected version. Run the affected checks after restoring. Deleting a historical backup preserves its hash and deletion audit trail. Removing a deployment version from the list keeps the backup. See [Version Management Operations](../01_quickstart/04_console.md#version-management-operations).

## Regression Failure Handling

If `make check` fails after deployment and the cause is within scope, start a new attempt from the current live files, fix them, redeploy, and verify again. The original approval covers retries within the same scope; there is no version-by-version approval. An out-of-scope failure records `outside_approved_scope`. An external execution blocker records `external_execution_block`. Both keep the command receipt and end the run. Rollback of a failed deployment write is separate from a failed post-deployment regression, which does not guarantee automatic rollback.

## Completion Checklist

- All current approvals map to deployed changes. An already deployed file whose hash has not drifted retains its mapping and is checked again.
- `applied_changes.json` is consistent with file hashes.
- Replaced versions can be found and restored.
- The affected tool and Checker unit tests, static audit, and `make check` pass.
- No unregistered modifications, temporary files outside the workspace, or arbitrary shell operations.
- Passing fixes are marked `fix_applied_pending_recheck` until an independent re-evaluation confirms them.

## Minimum Fields for Candidate Plan

Group each approval or set of closely related components into a batch. Each batch starts at `attempt-001`. One approval can affect multiple files, and multiple approvals can authorize changes to one file. For deployment, attach each file's directly applicable `approval_ids`.

The plan is not a deployment record. After actual deployment, the deployer records source/target hashes, backup, timestamp, and result; the Agent cannot pre-write plan items as applied.

## Candidate Modification Rules

Use `IncrementalCandidateStager` to copy existing files and record their hashes before editing. Create new files under the current attempt's `candidate/` as well. The attempt's `candidate_staging.json` records the staging. Commands run against the live workflow have receipts under the run's `checks/` directory.

Static preflight on candidates and regression checks on the deployed workflow provide separate evidence. A successful preflight does not replace final acceptance.

## History and Failure Exit

The Builder's `make clean` preserves `tmp/inc_runs/` and `tmp/change_history/`. If the report is `failed` or `blocked`, check the `run_id`, target file, actual exit code, and deployment records. The blocker determines whether to obtain a new approval, resolve a dependency, or restore a historical version.
