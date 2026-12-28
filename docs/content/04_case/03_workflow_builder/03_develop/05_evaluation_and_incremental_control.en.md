# Parent Workflow Evaluation, Incremental, and Console Secondary Development

This guide covers modifying the parent workflow's evaluation suite, incremental repair state machine, controlled deployment, and the "Workflow Build and Evaluation Console." Changes focus on `tools/workflow_evaluation_control/` and the root evaluation/incremental configs rather than single evaluation reports or generated sub-workflow code.

## Secondary Development Goals

Typical changes include adding report types or check IDs, tuning severity rules or approval actions, extending candidate staging and deployment, adjusting backup recovery, or adding console editors. Keep JSON schemas consistent, approval provenance traceable, deployed files recoverable, and API paths tightly confined.

## Parent Workflow Modification Entry Points

- `eval_*.yaml`, `inc.yaml`, and corresponding GuideDocs: Agent stages and task boundaries.
- `tools/workflow_evaluation_control/json_store.py`: structured file schemas, CRUD, and atomic persistence.
- `approvals.py`: finding/suggestion decisions and fingerprinting.
- `incremental.py`, `incremental_runs.py`: candidates, deployment, history, and run identity.
- `review_server.py`, `design_editor.py`, and frontend assets: console API and UI.
- `uc_tools.py`, `uc_checkers.py`: controlled operations and acceptance checks exposed to the parent Agent.
- evaluation split, review UI, and write-boundary regressions: behavior protection.

## Report Model

Each evaluation writes checks and findings per run into `eval/*_report.json`. `eval/summary.json` summarizes only the latest run of each domain; read the domain reports for run history. Approvals and suggestions carry stable IDs, statuses, and provenance, with approval records also logging rationale and timestamps.

Read and write reports and approvals through the structured APIs, and update schemas, validation, templates, and the console together when adding fields. Hiding a version entry in the console and deleting its archived files are distinct operations; see [Restore and Delete History](#restore-and-delete-history).

## Incremental Run Identity

`run_inc` and `run_inc_cli` call `start-inc-run` to create `tmp/inc_runs/<run_id>/`, `run.json`, and the `current.json` pointer. Candidates, command receipts, and deployment records tie back to this run ID. Each deployment still re-validates current approvals instead of trusting an old report or prior candidate.

## Candidates and Deployment

`IncrementalCandidateStager` copies deployed files into the current attempt's `candidate/` directory. The deployer validates candidates and their projected effects, archives prior versions, and replaces formal files atomically via same-directory temporary files. Final static audits, `make check`, and targeted tests then run against the deployed `workflow/`.

Replaced files are archived under `tmp/inc_runs/<run_id>/history/<change_id>/before/<target>`, and `eval/applied_changes.json` records the target, backup path, hash, timestamp, and run ID. An explicit restore archives the displaced current file under `tmp/change_history/<restore_id>/before/<target>`, which may also hold earlier archives.

## State Machine Termination Conditions

- No valid approvals: record `no_change` per contract without expanding scope, and re-verify any prior deployment whose files have not drifted. The current deployment Checker rejects an empty `eval/applied_changes.json` deployment list.
- Deployment validation rejects a candidate: fix the candidate or record the blocker without overwriting deployed files.
- Deployed workflow fails `make check` within approved scope: start a new attempt, stage current files, repair, redeploy, and rerun audits and regressions (with no fixed retry limit).
- Deployed workflow passes regressions and targeted checks: record `fix_applied_pending_recheck` for a follow-up evaluation.
- Fix requires work outside approved scope or hits an external blocker: record `failed` or `blocked`, an open finding, and the command receipt, then terminate the run without auto-rolling back.

Re-running the same failing command with unchanged state, files, and evidence is a spin loop—stop and enter an explicit repair or blocked branch.

## Console Extensions

The backend entry point lives in `tools/workflow_evaluation_control/review_server.py`, and structured design editing lives in `design_editor.py`. When adding page fields, extend the server-side schema and validation first, then build the frontend view. Always resolve file paths from the allowlist and workspace root, never accepting arbitrary absolute paths from the browser.

## Testing Priorities

- Report history is retained per run, and stale `expected_revision` values are rejected.
- Current-format documents load cleanly, and malformed inputs pinpoint the error.
- Unapproved items never enter incremental snapshots.
- Separate incremental runs never share candidates.
- Backups are saved before deployment, and restored files match original hashes.
- Hiding a version preserves files and audit trails; deleting an archive preserves audit metadata.
- Illegal paths, symlinks, and out-of-bounds targets are rejected.
- Failed post-deployment regressions never stay in a pending state.

## Structured File Model

Evaluation control manages `eval/` and `res/` through a fixed allowlist. Documents carry `schema_version` and `revision`. CRUD collections use `runs` (evaluation and incremental reports), `items` (approvals and suggestions), `entries` (deployments), and `events` (audits). Agents submit individual records; user resources are read-only inputs.

Each report run includes `run_id`, `contract_version`, `status`, timestamps, `checks`, and `findings`, plus optional target metadata and `metrics`. Findings carry stable IDs, fingerprints, severity, evidence, impact, and recommendations. Approval records keep the source report, run ID, item ID, and fingerprint; whether an approval remains current depends on the source item's present fingerprint.

## JSON Load and Validation Code Analysis

Source location: `tools/workflow_evaluation_control/json_store.py`, symbols `load_document()` and `validate_document()`.

```python
value = json.loads(path.read_text(encoding="utf-8"))
return validate_document(relative, value)
```

This loader separates missing-file, invalid-JSON, and schema-validation errors. `validate_document()` picks rules by `relative` path, blocking Agents from inventing unknown eval files. Adding a new document type requires updating:
- the allowlist and base document;
- validation rules, collection name, and record ID rules;
- templates, CLI, and console.

Validating on every load surfaces manual corruption immediately instead of letting the next mutation overwrite it silently. Error messages include line and column numbers for manual recovery, though normal writes should always go through the structured tools.

## Atomic Write and Permission Code Analysis

Source location: `tools/workflow_evaluation_control/json_store.py`, symbol `_atomic_write()`.

```python
tmp_root = workspace / "tmp/json_store"
fd, temporary = tempfile.mkstemp(dir=tmp_root)
json.dump(value, stream, indent=2, ensure_ascii=False)
stream.flush()
os.fsync(stream.fileno())
os.replace(temporary, path)
```

Writes create a temp file in `tmp/json_store/`, flush and fsync, and swap into place via `os.replace()`. The helper temporarily grants owner write permission on the parent directory and target file, restores the directory mode afterward, and clears group/other write bits on `eval/` files (except `eval/user_suggestions.json`) so readers never observe half-written JSON.

Read-only protection works alongside controlled directory-level replacement rather than locking files permanently—never work around it with a blanket `chmod -R 777`, which breaks audit boundaries. Exception paths must clean up temporary files and restore modes.

## CRUD and Concurrency Code Analysis

Source location: `tools/workflow_evaluation_control/json_store.py`, symbol `mutate_document()`.

Callers can pass `expected_revision`; mismatches against the loaded `revision` are rejected. `create` rejects duplicate IDs, `update` and `delete` require an existing record, and `upsert` handles both. The design editor uses a file fingerprint instead, described below.

A successful mutation bumps `revision`, replaces the file atomically, and appends an audit event; `list` and `get` return deep copies. Because `mutate_document()` does not hold a lock or cross-file transaction across the whole read–modify–write-and-audit sequence, test concurrent updates and partial failures explicitly when adding batch writes.

## Approval Freshness Analysis

Source location: `tools/workflow_evaluation_control/approvals.py`, symbols `_fingerprint()`, `decide_item()`, and `approval_is_current()`.

`_fingerprint()` prefers an explicit `fingerprint` on the item and falls back to SHA-256 over sorted JSON. Approval records store the source run and fingerprint. In the console, `review_state()` displays past decisions by source report and item ID, while at deployment `approval_is_current()` checks against the current source item's fingerprint. After re-evaluation, if the source item vanished or its fingerprint changed, the stale approval cannot authorize deployment—even if the UI still shows it—until the user reviews and approves the updated item.

Approve, reject, and defer are human decisions; Agents cannot self-approve findings. Default choices can speed up triage as long as the user can override them in the console. Batch approvals apply only to user-selected records and store per-item provenance rather than creating one untraceable umbrella approval.

## Incremental Candidates and Run Identity

A `batch` groups related approvals, and an `attempt` represents one repair iteration for that batch. Staged files live in `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`, with per-attempt checks in the sibling `checks/` folder and final audits/receipts in the run-root `checks/`. The stager copies named formal files and records source hashes; the deployer checks per-file authorization.

Each identifier serves a clear boundary: `run_id` isolates separate incremental runs, `batch` groups related approvals, and `attempt` tracks retries within a batch. Carry all three through reports, candidates, evidence, and history instead of reusing one shared `tmp/candidate/` folder across runs.

## Deployer Code Analysis

Source location: `tools/workflow_evaluation_control/incremental.py`, symbol `deploy_incremental_changes()`.

The deployer checks `workflow_root`, mappings, change ID, fixed manifest path, run identity, and current approvals. Each mapping requires a workspace-relative `source`, workflow-relative `target`, `approval_ids`, and a `rationale` of at least 20 characters; every approval passed in must cover at least one file mapping. A projected audit blocks candidates that introduce new deterministic high-risk findings.

```python
approved = {
    str(item["id"]): item
    for item in approvals["items"]
    if item.get("id") and approval_is_current(workspace, item)
}
if not approval_ids or any(item not in approved for item in approval_ids):
    raise IncrementalDeploymentError(
        "every deployment requires a current provenance-bound approval; legacy or stale approvals must be renewed"
    )
```

This guard blocks stale approvals, forged IDs, and outdated findings, while requiring mappings to cite covering approvals so `applied_changes.json` records why each file was allowed to change.

## Backup, Atomic Replacement, and Rollback

Source location: `tools/workflow_evaluation_control/incremental.py`, symbols `_atomic_copy()`, `_archive_target()`, and `_rollback_targets()`.

`_atomic_copy()` writes a temp file in the target's parent directory using `copy2` to preserve metadata, then swaps with `os.replace`—working cleanly even when the old target is read-only. `_archive_target()` copies the pre-replacement file to its relative path under `history/before` and records its SHA-256 (recording `existed=False` for new files).

If copying or persistence fails mid-deployment, `_rollback_targets()` restores archived files and removes newly created ones in reverse order. A `make check` failure after deployment finishes is handled by the incremental retry loop, not this automatic rollback.

## Restore and Delete History

`restore_incremental_backup()` locates the record, validates the archive root and hash, and backs up the currently deployed file before restoring archived bytes. `delete_incremental_backup()` verifies the archive path and hash, removes the backup file from disk, and preserves the original hash, path, deletion timestamp, and reason.

In the console, `delete_repair_items()` sets `console_deleted_at` and logs an audit entry—hiding the entry from the UI list without touching deployed files or backups—while archive deletion is a separate explicit action. Both require a reason, and tests should verify both JSON metadata and files on disk.

## Incremental State Machine and make check

`verify_and_report_increment` checks the deployed workflow using `StaticEvaluationAudit` and `EvaluationCommandRunner(command='make_check')`, recording the exit code, output tail, and deployed file fingerprints.

When blocked by an out-of-scope issue or external failure, write `blocking_reason_code` (`outside_approved_scope` or `external_execution_block`) and `make_check_receipt` to the report while keeping the finding open. `IncrementalRegressionChecker` accepts that exit (setting `repair_succeeded: false`) as long as deployment evidence is valid, deployed YAML parses, and the receipt matches current file fingerprints.

To avoid spin loops, compare state, candidate hashes, check exit codes, and new evidence across iterations—if repeating the same command changes none of them, stop and enter the repair or blocked branch instead of treating stage prompts as fresh check requests.

## Console Backend and Structure Editing

`review_server.py` binds fixed endpoints to the workspace. `design_editor.py` provides schemas, drafts, cross-file validation, and saving for allowlisted files: before saving, the server re-verifies each file's SHA-256 and replaces files atomically. Saving is blocked during `running` or `invalid` states, and fingerprint mismatches return HTTP 400 with `revision conflict`.

The workflow file-tree API also enforces path bounds, symlink checks, size caps, and binary filtering. Files without a fixed schema are read-only raw text—never guess fields just to render a form and write back. When adding monitored files, update the allowlist, artifact parser, frontend renderer, and API regressions together.

## Fault Scenarios and Testing

Core regressions run in isolated temporary workspaces without touching live business data and should cover:
- corrupted JSON, revision conflicts, duplicate IDs, and expired approvals;
- out-of-bounds candidates or targets, backup hash mismatches, and a second run touching prior candidates;
- mid-batch deployment failures, rollback failures, read-only targets, history restore/delete, and post-deployment regression failures.

For the console, also test port collisions across two workspaces, detection of a healthy existing server, HTTP 400 on illegal paths, unsaved drafts, schema validation failures, batch approvals, and explicit deletions. HTTP 200 only proves the endpoint responded—re-read JSON and target files on disk to verify the actual state.

## Five Evaluation Workflows Itemized Responsibilities

The evaluation suite uses five separate YAML files to keep reading scopes, target reports, and tool permissions narrow, ensuring static checks never launch expensive child workflows.

| Configuration & Stage | Input/Output | Must Check | Explicitly Prohibited |
| --- | --- | --- | --- |
| `eval_tools.yaml` / `evaluate_tool_contracts` | Read tool source, registration, specs, fixtures, requirements, and `res/`; write `eval/tools_report.json` | Verify tool coverage, registration and adapter compliance with UCAgent's calling contract, business logic against specs, and behavior and requirement coverage through fixtures and direct calls | Do not start sub-workflows, modify `workflow/`, or treat file existence as proof that tools work. |
| `eval_checkers.yaml` / `evaluate_checker_contracts` | Read Checker source, config args, fixture, stage product contracts, and `res/`; write `eval/checkers_report.json` | Checker exists, protocol/docstring, class import, constructor args match registration, positive examples pass and single-negative fails, determines if proof of requirement, does not reference future files or form unpassable thresholds | Do not lower business semantics to make existing products pass, do not directly modify Checkers. |
| `eval_flow.yaml` / `evaluate_flow_contracts` | Read config/inc, workflow spec, Tool/Checker/GuideDoc index, and requirements; write `eval/flow_report.json` | Beyond YAML parsing, check placeholder declarations, concrete and timely reference/output paths, Tool/Checker/GuideDoc loadability, stage handoffs, and doc-to-signature alignment | Do not only grep for `{INPUT}`—check all undeclared variables and reference closures; do not start child workflows. |
| `eval_env.yaml` / `evaluate_environment_contracts` | Read Makefile, setup.py, `ucagent_setup.sh`, requirements, schema, and environment docs; write `eval/env_report.json` | Make targets and variable priorities, setup controlled updates, requirements distinguish Python/non-Python, paths portable, secrets not written to disk, port conflicts resolvable, permissions do not block atomic replacement | Do not treat local absolute paths as portable; do not modify user `res/checkers.json` without authorization. |
| `eval_run.yaml` / `evaluate_requested_runtime` | Read `eval/run_request.json`, target input, and static evidence; write `eval/run_report.json` | Use `ChildWorkflowSupervisor` to start the requested child workflow and record stage, duration, failures, artifact changes, stalls, and termination. | `run_eval` does not start runtime evaluation; run `run_eval_runtime_default` or `run_eval_runtime_inc` separately. |

All five evaluations share one severity scale: issues that prevent UCAgent startup, cause infinite loops, overwrite or corrupt formal files out of bounds, or block rollback sit at the top; deliverables that miss user semantics while claiming completion come next; broken deterministic checks, missing critical evidence, and non-reproducible setups are high/medium; cosmetic text and optional polish are low.

## Incremental Workflow Four Stages Itemized Explanation

| `inc.yaml` stage | Primary Input | Tools & Products | Checker & Pass Semantics |
| --- | --- | --- | --- |
| `understand_generated_workflow` | `tmp/inc_runs/current.json`, configs, fixed contracts, current approvals, and deployment records | `IncrementalContextInventory` creates, updates, and validates `<run_dir>/context/incremental_context_report.json`. | `generated_workflow_context_complete` checks the run directory, context report, and evidence for fixed files without scanning all source files. |
| `plan_approved_changes` | Current approvals, context report, and relevant structured records | Write a compact batch list to `eval/incremental_report.json`: batch ID, approvals, target component, affected file categories, and targeted checks. | No Checker is registered for this stage. Staging and detailed source reading happen later. |
| `deploy_approved_changes` | Current approvals, batch plan, and related source, specs, registrations, tests, and documentation | Use `IncrementalCandidateStager` to copy existing files, edit candidates, then have `IncrementalChangeDeployer` validate mappings, back up, and deploy files, writing `eval/applied_changes.json`. | `approved_changes_deployed` verifies deployment evidence; `applied_changes_have_approval` verifies authorization and coverage of current approvals. |
| `verify_and_report_increment` | Deployed files, `eval/applied_changes.json`, and this run's checks and approval conditions | Run static audit, `make check`, and targeted tests on the deployed files. Retry or record termination evidence, then write `eval/incremental_report.json`. | `incremental_make_check_passed` checks receipts; `incremental_report_complete`, `incremental_guide_complete`, `incremental_static_audit_covered`, and `all_current_approvals_deployed` verify reporting, guidance, audit, and authorization. |

Approvals bound the repair scope. Iterating within that approved scope needs no re-approval as long as every replacement keeps a backup and evidence; crossing outside scope requires writing a failed or blocked report and waiting for a new approval.

## Console Subsystem Secondary Development Map

The "Workflow Build and Evaluation Console" combines evaluation approvals, build-design editing, and version history management. Build design allows editing allowlisted fields across three fixed YAMLs and the five body sections of the last stage entry in `wfgen/workflow_implementation_plan.md` (stage names and numbers are read-only); files without an editor schema are view-only. Version management separates restore, list hiding, and archive deletion.

Component responsibilities divide cleanly:
- `review_server.py`: HTTP routing, workspace binding, error codes, and static assets.
- `json_store.py` and `approvals.py`: evaluation and approval data persistence.
- `design_editor.py`: editor schemas, drafts, and cross-validation for allowlisted fields in `wfgen/input_example_manifest.yaml`, `wfgen/workflow_build.yaml`, and `wfgen/requirements_manifest.yaml`.
- artifact reader: parses implementation plan markers, YAML outlines, JSON reports, and the `workflow/` file tree.

The server re-runs full validation on every save instead of trusting browser-side word counts or cross-file checks. When adding editable fields, update allowlists, value types, create/delete rules, word-count/stat derivatives, cross-file references, revision-conflict handling, and save regressions together—never expose raw full-file overwrites to bypass structural views. When adding read-only monitored files, update the allowlist, parser, outline navigation, size caps, and illegal-path/symlink regressions.

## Continue Reading

Every invariant in evaluation and incremental control needs deterministic regressions behind it. Continue to [Testing and Regression](06_testing.md) to see which boundaries each regression script protects.