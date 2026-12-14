
# Start Incremental Workflow

Incremental maintenance handles findings and suggestions with a current, explicit approval. Run the following commands from `examples/workflow_builder/`. Approve any new suggestion before it can enter a repair run.

## 1. Approve or Add Suggestions

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-list
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-suggest \
  TITLE='Supplement DOCX font fallback explanation' \
  DESCRIPTION='User documentation should explain alternative strategies when the Linux environment lacks specified fonts'
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-list
```

Copy the item's full `review_id` from `eval-list` and substitute it below. Findings have a report prefix such as `flow/` or `tools/`; user suggestions have the `user/` prefix:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-approve \
  ID='user/<suggestion-id>' \
  REASON='Allow adding font fallback instructions to the generated workflow documentation and running documentation checks'
```

The approval reason should specify the target for modification and the acceptance criteria. Approval does not require the user to input large blocks of fix code individually, but rather authorizes the incremental process to formulate candidate solutions within a controlled scope.

## 2. Start Incremental Process

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_inc
```

The entry point assigns a new incremental run id, saving the current round's manifest, candidate files, evidence, and status under `tmp/inc_runs/<run-id>/`. Different runs cannot share a candidate directory without an identity, as this would confuse old reports, old patches, and the current approval scope.

![Incremental Workflow Running Interface](../resource/incremental_workflow_running.png)

## 3. Fix and Deployment Semantics

The incremental workflow maps the generated workflow, then stages and edits candidates in batches based on valid approvals. The deployer checks candidates, backs up old versions, and replaces live files. The final stage runs a static audit, the full `make check`, and relevant focused checks on the deployed `workflow/`. A failure within the original approval starts a new repair attempt without another approval. An out-of-scope failure or external blocker ends the run with a `failed` or `blocked` report. See [Incremental Repair and Version Management](../02_usage/05_incremental_updates.md) for details.

To check the generated workflow yourself, run:

```bash
cd ~/work/ucagent_tasks/docx/workspace/workflow
make check
make check_example
```

If the change affected tools or Checkers, also review their unit tests. `make check_example` checks the bundled input and is especially useful when the input contract changed.

## 4. View Results

- `eval/incremental_report.json`: Current round's goals, execution status, checks, and unresolved issues.
- `eval/applied_changes.json`: Deployed target paths, file hashes, approvals, and backup locations.
- `tmp/inc_runs/current.json`: Current run ID and directory.
- `tmp/inc_runs/<run-id>/`: This run's candidates and pre-deployment backups. Look in `checks/` for command receipts.
- `tmp/change_history/`: Backups made before a console restore; may also contain older archives.

After completing the incremental process, re-run affected evaluation components. Old findings will not automatically become new conclusions just because files were modified. Aggregated reports can only form a true closure when reading a new round of evaluation results.

## Common Errors

- No valid approval: Record `no_change` and the verification results without deploying changes. If there is no previous deployment, the current version rejects the empty deployment manifest at acceptance. Obtain a valid approval before launching the first repair.
- Long first-stage reading: The cognitive phase should read indexes and summaries, then read directionally according to approved goals, not scan all large documents in full.
- No progress after `make check` fails: Check the command receipt, whether the failure is within the approved scope, and whether the report explains a blocker.
- Formal files read-only: The controlled deployer should handle this via temporary files in the same directory and atomic replacement, saving the old version; relying on ordinary overwrite writes is not acceptable.
- Fix too fast: Check applied changes, source code diffs, and actual command return codes to confirm it is not just updating the report.

## Approval Reason Examples

Good approval reasons:

```text
Allow modification of workflow/config.yaml and its generation source so that the first stage only references specific files existing before execution;
Must retain existing stage names, and accept with static config check and `make check` returning 0.
```

Insufficient reasons are "Agree to fix" or "Optimize all." They lack modification boundaries, making it difficult for the incremental Agent to judge whether to modify GuideDoc, Checker, or generator. If deferring, explain missing business decisions, such as whether the user has decided to allow downloading fonts over the network.

## Directory of Current Run

```text
tmp/inc_runs/<run-id>/
├── run.json
├── context/
├── batches/<batch-id>/attempts/<attempt-id>/
│   ├── candidate/
│   └── checks/
├── checks/
└── history/<change-id>/before/
```

Use `tmp/inc_runs/current.json` to identify the current `run_id` before inspecting its directory. If nothing needed to change or there was no previous file to replace, the corresponding candidate or backup will be absent.

## Acceptance Order After Deployment

1. Run the minimum test against the modified object in formal `workflow/`.
2. Run `make check`, and `make check_example` if necessary.
3. Compare hashes in `applied_changes.json` with formal files.
4. Confirm old version records are readable.
5. Re-run affected evaluation components.

If step 1 or 2 fails, inspect the failure scope and deployment records in the report. The run has not passed. Re-evaluation independently confirms a fix; the post-deployment deterministic checks still have to pass.

## Recovery Drill

After enabling version management for the first time, suggest performing a recovery drill in a test workspace with a non-critical modification: view history, restore old version, confirm hash, run checks, then restore the new version. Only after a real drill can you confirm that the backup path displayed in the console is not an isolated record.
