
# Parent Workflow Evaluation, Incremental, and Console Secondary Development

This guide instructs users on secondary development of the parent workflow evaluation suite, incremental state machine, controlled deployment, and the "Workflow Build and Evaluation Console". Modifications focus on `tools/workflow_evaluation_control/` and root evaluation/incremental configurations, not on individual evaluation reports or sub-workflow source code.

## Secondary Development Goals

Typical changes include adding report types or check IDs, changing severity rules or approval actions, extending candidate staging and deployment, adjusting backup recovery, or adding console editors. Keep JSON contracts consistent, approval sources traceable, deployed files recoverable, and API paths restricted.

## Parent Workflow Modification Entry Points

- `eval_*.yaml`, `inc.yaml`, and corresponding GuideDocs: Agent phase and task boundaries.
- `tools/workflow_evaluation_control/json_store.py`: structured file schema, CRUD, and atomic persistence.
- `approvals.py`: finding/suggestion decision and fingerprint.
- `incremental.py`, `incremental_runs.py`: candidates, deployment, history, and run identity.
- `review_server.py`, `design_editor.py`, and frontend resources: console API and UI.
- `uc_tools.py`, `uc_checkers.py`: expose controlled operations and acceptance to the parent Agent.
- evaluation split, review UI, write boundary regression: behavior protection.

## Report Model

Each evaluation stores checks and findings by run in `eval/*_report.json`. `eval/summary.json` summarizes only the latest run of each evaluation; consult the individual reports for history. Approvals and suggestions have stable IDs, status, and provenance. Approval decisions also record a reason and time.

Use the structured interfaces to read and modify reports and approvals. When extending fields, update the schema, validation, templates, and console. Hiding a version in the console and deleting its archived file are separate operations; see [Restore and Delete History](#restore-and-delete-history).

## Incremental Run Identity

`run_inc` and `run_inc_cli` call `start-inc-run` to create `tmp/inc_runs/<run_id>/`, its `run.json`, and the `current.json` pointer. Candidates, receipts, and deployment evidence use this run ID. Each deployment must still validate current approvals rather than relying on an old report or candidate.

## Candidates and Deployment

`IncrementalCandidateStager` copies deployed files into the current attempt's `candidate/` directory. The deployer validates candidates and their projected effects, archives old versions, and replaces deployed files atomically using same-directory temporary files. The final static audit, `make check`, and affected tests run against deployed `workflow/` files.

Deployment backups are stored at `tmp/inc_runs/<run_id>/history/<change_id>/before/<target>`. `eval/applied_changes.json` records the target, backup, hash, timestamp, and run ID. An explicit restore archives the displaced current version under `tmp/change_history/<restore_id>/before/<target>`, where older archives may also exist.

## State Machine Termination Conditions

- No valid approvals: the execution contract calls for `no_change` and no new scope. Revalidate any previous deployment whose files have not drifted. The current deployment Checker rejects an empty `eval/applied_changes.json` deployment list.
- Deployment validation rejects a candidate: correct it or record the blocker without replacing deployed files.
- The deployed workflow fails `make check` within scope: start a new attempt, stage the current files, repair, deploy, and rerun audit and regression. There is no fixed retry count.
- The deployed workflow passes regression and targeted checks: record `fix_applied_pending_recheck` for a later evaluation.
- Failure requires authorization outside scope or an external dependency: record `failed` or `blocked`, an open finding, and the actual command receipt, then end the run. This branch does not automatically roll back.

Repeated execution of the same failed command with unchanged state, files, and evidence constitutes a spin loop; the cycle should stop and enter an explicit fix or block branch.

## Console Extensions

The backend entry point is located at `tools/workflow_evaluation_control/review_server.py`, with structured design edit logic in `design_editor.py`. When adding new page fields, extend the server-side schema and validation first, then implement frontend presentation. File paths must be resolved from an allowlist and workspace root; arbitrary absolute paths passed by the browser are prohibited.

## Testing Priorities

- Report history is retained by run, and stale `expected_revision` values are rejected.
- Current-format documents load, and validation errors identify the issue.
- Unapproved entries cannot enter incremental snapshots.
- Two incremental runs do not share candidates.
- Old versions are saved before deployment; hashes match after recovery.
- Hiding a version preserves files and audit history; deleting an archive retains audit metadata.
- Illegal paths, symlinks, and out-of-bounds targets are rejected.
- Failed post-deployment regressions do not remain pending.

## Structured File Model

Evaluation control uses a fixed allowlist for `eval/` and `res/`. Documents carry `schema_version` and `revision`. CRUD collections are `runs` for evaluation and incremental reports, `items` for approvals and suggestions, `entries` for deployments, and `events` for audits. The Agent writes individual records. User resources are read-only inputs.

A report run includes `run_id`, `contract_version`, `status`, timestamps, `checks`, and `findings`, and can include target details and `metrics`. A finding has a stable ID, fingerprint, severity, evidence, impact, and recommendation. Approval records retain the source report, run ID, item ID, and fingerprint. Freshness depends on the current source item's fingerprint.

## JSON Load and Validation Code Analysis

Source location: `tools/workflow_evaluation_control/json_store.py`, symbols `load_document()` and `validate_document()`.

```python
value = json.loads(path.read_text(encoding="utf-8"))
return validate_document(relative, value)
```

This seemingly simple load function separates reporting "file not found", "JSON format error", and "invalid schema". `validate_document()` selects the corresponding structural rule based on the relative path, rejecting Agent-created unknown eval files. Developers adding new document types must simultaneously update the allowlist, base document, validation, collection name, record ID, template, CLI, and console.

Validation at load time means historical file corruption is immediately exposed upon reading, rather than silently overwriting during the next mutation. Error messages retain line and column numbers to facilitate user repair of manually corrupted files, but the normal flow should still write through structured tools.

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

The store writes temporary JSON under `tmp/json_store/`, flushes and fsyncs, then uses `os.replace()`. It temporarily adds owner write permission to the parent directory and old file, restores the directory mode, and clears group/other write bits on `eval/` files except `eval/user_suggestions.json`. Atomic replacement prevents readers from seeing a partially written JSON file.

Read-only is not "permanently locked": controlled storage and deployers can update via directory-level atomic replacement. Developers cannot globally `chmod -R 777` for convenience, as this would break audit boundaries. Exception branches must clean up temporary files and restore permissions.

## CRUD and Concurrency Code Analysis

Source location: `tools/workflow_evaluation_control/json_store.py`, symbol `mutate_document()`.

A caller can pass `expected_revision`; the store rejects it if it differs from the loaded `revision`. Create rejects duplicate IDs, update and delete require an existing record, and upsert handles both cases. The design editor uses a file fingerprint instead, as described below.

A successful mutation increments the revision, replaces the document atomically, and then appends an audit entry; list and get return deep copies. `mutate_document()` does not lock the entire read–modify–write-and-audit sequence or provide a transaction across files. Test concurrent updates and partial failures when designing batch operations.

## Approval Freshness Analysis

Source location: `tools/workflow_evaluation_control/approvals.py`, symbols `_fingerprint()`, `decide_item()`, and `approval_is_current()`.

`_fingerprint()` uses an explicit `fingerprint` when present and otherwise hashes the sorted JSON with SHA-256. An approval records source run and fingerprint; `approval_is_current()` compares the fingerprint with the current source item. Even when the ID is unchanged, a missing item or changed fingerprint requires renewed approval.

Approve, reject, and defer are user decisions; the Agent cannot approve its own findings. Default responses reduce input, but the console must allow user modification. Batch approvals apply only to user-selected records, saving sources for each item, avoiding an untraceable "big approval" for specific issues.

## Incremental Candidates and Run Identity

A batch groups related approvals and an attempt is a revision of that batch. Copies go in `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`, with a sibling `checks/` directory. The final audit and receipts use the run-level `checks/`. The stager copies explicitly selected files and records their hashes; the deployer verifies per-file authorization.

Run ID resolves issues with old candidate mixing; batch represents a group of related approvals; attempt represents retry fixes within the same batch. Reports, candidates, evidence, and history must carry these identities. A single long-lived `tmp/candidate/` directory covering all rounds cannot be used.

## Deployer Code Analysis

Source location: `tools/workflow_evaluation_control/incremental.py`, symbol `deploy_incremental_changes()`.

The deployer validates `workflow_root`, mappings, change ID, the fixed manifest path, run identity, and current approvals. Each mapping has a workspace-relative `source`, workflow-relative `target`, `approval_ids`, and a `rationale` of at least 20 characters. Every approval passed to a deployment must authorize at least one file mapping. A projected audit rejects newly introduced deterministic high-risk findings.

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

This check prevents old approvals, forged IDs, or changed findings from being deployed. Mappings must also reference covering approvals, allowing applied changes to answer "why this file is allowed to be modified".

## Backup, Atomic Replacement, and Rollback

Source location: `tools/workflow_evaluation_control/incremental.py`, symbols `_atomic_copy()`, `_archive_target()`, and `_rollback_targets()`.

`_atomic_copy()` creates a temporary file in the target parent directory, uses `copy2` to preserve metadata, and then `os.replace`. The original target can be a read-only file because it is not written in-place. `_archive_target()` saves the pre-replacement file to a relative path under the current `history/before` and computes the SHA-256 hash; the new file records `existed=False`.

If a file or record write fails during deployment, the code attempts to restore existing files and remove newly added files in reverse order. Once deployment succeeds, a later `make check` failure is handled by the incremental workflow, outside this automatic rollback branch.

## Restore and Delete History

`restore_incremental_backup()` looks up the record, verifies the history root and hash, and backs up the currently deployed file before restoring the archived bytes. `delete_incremental_backup()` checks the selected archive's path and hash and removes its bytes, retaining the original path and hash plus the deletion time and reason.

`delete_repair_items()` marks versions with `console_deleted_at` and adds audit entries. This hides them from the console version list while preserving deployed files and backups. Deleting the archived file is a separate action. Both require a reason; test records and on-disk files for each operation.

## Incremental State Machine and make check

`verify_and_report_increment` checks the deployed workflow with `StaticEvaluationAudit` and `EvaluationCommandRunner(command='make_check')`. The receipt records the exit code, output tails, and workflow fingerprint. For an out-of-scope failure or external blocker, record `blocking_reason_code` (`outside_approved_scope` or `external_execution_block`), `make_check_receipt`, and an open finding. `IncrementalRegressionChecker` accepts this termination with `repair_succeeded: false` if deployment evidence is valid, the deployed YAML parses, and the receipt matches the current file fingerprint.

Anti-loop conditions should compare state, candidate hash, check return code, and new evidence. If the same command is executed consecutively and none of these values change, the process should enter a fix or block state, no longer treating stage prompts as new requests for repeated verification.

## Console Backend and Structure Editing

`review_server.py` binds fixed endpoints to the workspace. `design_editor.py` provides schemas, drafts, cross-file validation, and saving for allowlisted files. The server rechecks the file SHA-256 before saving and replaces each file atomically. `running` or `invalid` state blocks saves, and a fingerprint conflict returns HTTP 400 with `revision conflict`.

The workflow file tree reading API must also restrict paths, symbolic links, size, and binary types. Files without a fixed schema display raw text only; guessing fields for a pretty interface and writing back is not allowed. When adding monitored files, simultaneously update the whitelist, artifact parser, frontend renderer, and API regression tests.

## Fault Scenarios and Testing

Test coverage must include: corrupted JSON, revision conflicts, duplicate IDs, expired approvals, candidate out-of-bounds, target out-of-bounds, backup hash mismatch, second run using old candidate, batch deployment failure midway, rollback failure, read-only targets, history restore and delete, and post-deployment regression failure. Each test runs in a temporary workspace without touching real business data.

For the console, also test: two workspace port conflicts, existing service detection, invalid path 400, unsaved draft, structure validation failure, batch approval, and explicit deletion. HTTP 200 only proves API response; business state correctness must be re-asserted by re-reading JSON and target files.

## Five Evaluation Workflows Itemized Responsibilities

The evaluation suite uses five independent YAML files. Splitting them limits reading scope, report writing, and tool permissions, avoiding the need to start high-cost sub-workflows for any single static evaluation.

| Configuration & Stage | Input/Output | Must Check | Explicitly Prohibited |
| --- | --- | --- | --- |
| `eval_tools.yaml` / `evaluate_tool_contracts` | Read tool source, registration, specs, fixtures, requirements, and `res/`; write `eval/tools_report.json` | Verify tool coverage, registration and adapter compliance with UCAgent's calling contract, business logic against specs, and behavior and requirement coverage through fixtures and direct calls | Do not start sub-workflows, modify `workflow/`, or treat file existence as proof that tools work. |
| `eval_checkers.yaml` / `evaluate_checker_contracts` | Read Checker source, config args, fixture, stage product contracts, and `res/`; write `eval/checkers_report.json` | Checker exists, protocol/docstring, class import, constructor args match registration, positive examples pass and single-negative fails, determines if proof of requirement, does not reference future files or form unpassable thresholds | Do not lower business semantics to make existing products pass, do not directly modify Checkers. |
| `eval_flow.yaml` / `evaluate_flow_contracts` | Read config/inc, workflow spec, Tool/Checker/GuideDoc index, and requirements; write `eval/flow_report.json` | YAML parsing is just the start; also check placeholder declarations, reference/output specifics and timeliness, Tool/Checker/GuideDoc loadability, stage outputs support subsequent stages, documents match real signatures | Do not just search for `{INPUT}` patterns; check all undeclared variables and closure references; do not start sub-processes. |
| `eval_env.yaml` / `evaluate_environment_contracts` | Read Makefile, setup.py, `ucagent_setup.sh`, requirements, schema, and environment docs; write `eval/env_report.json` | Make targets and variable priorities, setup controlled updates, requirements distinguish Python/non-Python, paths portable, secrets not written to disk, port conflicts resolvable, permissions do not block atomic replacement | Do not treat local absolute paths as portable, do not modify user `res/checkers.json` without authorization. |
| `eval_run.yaml` / `evaluate_requested_runtime` | Read `eval/run_request.json`, target input, and static evidence; write `eval/run_report.json` | Use `ChildWorkflowSupervisor` to start the requested child workflow and record stage, duration, failures, artifact changes, stalls, and termination. | `run_eval` does not start runtime evaluation; run `run_eval_runtime_default` or `run_eval_runtime_inc` separately. |

Severity ordering is: issues preventing UCAgent startup, infinite retries, destructive/out-of-bounds replacement of formal files, or inability to rollback are highest risk; products deviating from user semantics while claiming completion follow closely; deterministic check failures, missing critical evidence, and non-reproducible installs are high/medium risk; text not affecting results and optional improvements are low risk.

## Incremental Workflow Four Stages Itemized Explanation

| `inc.yaml` stage | Primary Input | Tools & Products | Checker & Pass Semantics |
| --- | --- | --- | --- |
| `understand_generated_workflow` | `tmp/inc_runs/current.json`, configs, fixed contracts, current approvals, and deployment records | `IncrementalContextInventory` creates, updates, and validates `<run_dir>/context/incremental_context_report.json`. | `generated_workflow_context_complete` checks the run directory, context report, and evidence for the fixed files. A full source scan is unnecessary. |
| `plan_approved_changes` | Current approvals, context report, and relevant structured records | Write a compact batch list to `eval/incremental_report.json`: batch ID, approvals, target component, affected file categories, and targeted checks. | No Checker is registered for this stage. Staging and detailed source reading happen later. |
| `deploy_approved_changes` | Current approvals, batch plan, and related source, specs, registrations, tests, and documentation | Use `IncrementalCandidateStager` to copy existing files, edit candidates, then have `IncrementalChangeDeployer` validate the mappings, back up, and deploy files. It writes `eval/applied_changes.json`. | `approved_changes_deployed` verifies deployment evidence; `applied_changes_have_approval` verifies authorization and coverage of current approvals. |
| `verify_and_report_increment` | Deployed files, `eval/applied_changes.json`, and this run's checks and approval conditions | Run static audit, `make check`, and targeted tests on the deployed files. Retry or record termination evidence, then write `eval/incremental_report.json`. | `incremental_make_check_passed` checks receipts; `incremental_report_complete`, `incremental_guide_complete`, `incremental_static_audit_covered`, and `all_current_approvals_deployed` verify reporting, guidance, audit, and authorization. |

Approval defines the repair scope. Repeated repairs in that scope do not require another approval, but every replacement needs version and evidence records. If the repair requires work outside scope, record a failed or blocked run and wait for a new approval.

## Console Subsystem Secondary Development Map

The console provides evaluation and approval, build design, and version management. Build design edits allowlisted fields in three YAML files and the five sections of the latest stage record in `wfgen/workflow_implementation_plan.md`; the stage name and index are read-only. Other files without an editor contract are view-only. Version management separates restore, list hiding, and archive deletion.

`review_server.py` handles HTTP routing, workspace binding, error codes, and static resources; `json_store.py` and `approvals.py` manage evaluation data; `design_editor.py` manages editor schemas, drafts, and cross-validation for `wfgen/input_example_manifest.yaml`, `wfgen/workflow_build.yaml`, `wfgen/requirements_manifest.yaml`, and other allowed fields; artifact reader parses implementation plan markers, YAML outlines, JSON reports, and the `workflow/` file tree. The server must re-verify every save; it cannot trust that the browser has already performed word count and cross-file checks.

When adding new editable fields, synchronize allowed fields, value types, create/delete rules, word counts/statistical derived values, cross-file references, revision conflicts, and save regression tests. Do not open raw full-text coverage to bypass the structural view. When adding new read-only monitored files, update the allowed list, parser, navigation outline, file size limits, and illegal/symbolic link path regression tests.

## Continue Reading

Every invariant for evaluation and incremental control requires deterministic regression. Please continue reading [Testing and Regression](06_testing.md) to understand the responsibility boundaries protected by each existing regression script.
