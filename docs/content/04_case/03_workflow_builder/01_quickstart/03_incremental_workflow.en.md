
# Start Incremental Workflow

The examples use task-1 for the build and task-2 for incremental work. Substitute the directories printed by Master. Select the stopped build task for evaluation.

Incremental maintenance handles findings and suggestions with a current, explicit approval. Run the following commands from `examples/workflow_builder/`. Approve any new suggestion before it can enter a repair run.

## 1. Approve or Add Suggestions

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-list
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-suggest \
  TITLE='Supplement DOCX font fallback explanation' \
  DESCRIPTION='User documentation should explain alternative strategies when the Linux environment lacks specified fonts'
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-list
```

Copy the item's full `review_id` from `eval-list` and substitute it below. Findings have a report prefix such as `flow/` or `tools/`; user suggestions have the `user/` prefix:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-approve \
  ID='user/<suggestion-id>' \
  REASON='Allow adding font fallback instructions to the generated workflow documentation and running documentation checks'
```

The approval reason should state what may be modified and how the change will be verified. Approving an item does not mean writing patches by hand—it authorizes the incremental workflow to prepare candidate fixes within those boundaries.

## 2. Start Incremental Process

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_inc \
  RUN_EXTRA='--override vmanager.progress_file=incremental.json'
```

Incremental execution copies the selected baseline into a new numbered task. Verify workflow/ and eval/ under that new directory.

![Incremental Workflow Running Interface](../resource/incremental_workflow_running.png)

## 3. Fix and Deployment Semantics

The incremental workflow maps the generated workflow, then stages and edits candidates in batches based on valid approvals. The deployer checks candidates, backs up old versions, and replaces live files. The final stage runs a static audit, the full `make check`, and relevant focused checks on the deployed `workflow/`. A failure within the original approval starts a new repair attempt without another approval. An out-of-scope failure or external blocker ends the run with a `failed` or `blocked` report. See [Incremental Repair and Version Management](../02_usage/05_incremental_updates.md) for details.

To check the generated workflow yourself, run:

```bash
cd ~/work/ucagent_tasks/docx/workspace/task-2@workflow_inc@ucagent@yaml/workflow
make check
make check_example
```

If the change touched tools or Checkers, check their unit tests too. `make check_example` checks the bundled input and is especially useful whenever the input contract changes.

## 4. View Results

- `eval/incremental_report.json`: Current round's goals, execution status, checks, and unresolved issues.
- `eval/applied_changes.json`: Deployed target paths, file hashes, approvals, and backup locations.
- `tmp/inc_runs/current.json`: Current run ID and directory.
- `tmp/inc_runs/<run-id>/`: This run's candidates and pre-deployment backups. Look in `checks/` for command receipts.
- `tmp/inc_runs/<restore_id>/history/`: Backups made before a console restore.

Re-run the affected evaluation components after an incremental fix. Editing files does not update old findings on its own; aggregated reports only close the loop once they read a fresh evaluation run.

## Common Errors

- No valid approval: The run records `no_change` and verification details without deploying anything. If no prior deployment exists, acceptance rejects an empty deployment manifest, so approve at least one item before the first repair run.
- Long first-stage reads: The discovery phase should read indexes and summaries first, then target only files relevant to approved items instead of scanning every large document in full.
- Stalled after `make check` fails: Check the command receipt, verify whether the failure is still inside the approved scope, and see if the report notes a blocker.
- Read-only live files: The controlled deployer updates files via a same-directory temp file and atomic replacement while backing up the old version; plain overwrites are not enough.
- Suspiciously fast fix: Check applied changes, source diffs, and real command exit codes to make sure the run did not just update the report.

## Approval Reason Examples

Good approval reasons:

```text
Allow modification of workflow/config.yaml and its generation source so that the first stage only references specific files existing before execution;
Must retain existing stage names, and accept with static config check and `make check` returning 0.
```

Vague reasons like "Agree to fix" or "Optimize all" give no boundaries, leaving the incremental Agent guessing whether it may edit a GuideDoc, Checker, or generator. When deferring an item, note the missing business decision—for example, whether downloading fonts over the network is allowed.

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

When you first enable version management, run a quick recovery drill on a non-critical edit in a test workspace: view history, restore the old version, verify the hash, run checks, and restore the new version. A real drill confirms the backup paths in the console actually work.
