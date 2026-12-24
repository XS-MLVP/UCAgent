
# Runtime Troubleshooting: Startup, Pauses, and Failures

An unresponsive interface does not necessarily mean the model disconnected—the run could simply be waiting for user input, human review, or available capacity. Start by identifying whether you are looking at single mode, Global, Super, or Sub, then narrow the problem down to startup, execution, acceptance, or teardown.

## Preserve a Minimal Incident Record

- Record the version/commit, complete launch command (with credentials redacted), backend, workflow, and failure timestamp.
- In single mode, record the workspace path, the stage name and index from `task_status`, runtime statistics from `status`, and the current Checker diagnostic (stage indices vary by workflow).
- For multi mode, record the session, `task_id`, `client_id`, and `AgentStatus` errors/recovery details; for a Sub, also note its parent Super and task ID.
- Save the last successful operation, the first explicit error, and the output paths for that execution (`client_id`) rather than only copying the final model reply.
- Keep `.ucagent` and existing checkpoints intact for diagnosis; do not delete them or manually rewrite receipts. Before sharing logs or configuration, strip out full settings, `connection.json`, API keys, MCP tokens, and client login files.

See the [State and Evidence Index](13_global_agent.md#state-and-evidence-index) for Global directories, and [Runtime Control](10_runtime_control.md#4-http-queries-and-control) for operation queries and cancellation in single mode. To inspect resolved Agent settings and their sources without starting models or services, append `--explain-config` to the original launch command.

## Identify the Failure Layer

| Symptom or evidence | Interpretation | Next action |
| --- | --- | --- |
| `Directory already has an active controller` | Another controller is already running in this workspace | Stop the existing CLI/Web process or use another workspace; do not delete the lock file |
| Project mode/DUT conflict, or relocated identity | Launch arguments do not match the saved project identity | Reopen the original path with its recorded mode and DUT, or start a new project |
| Global cannot find the requested source | Source roots or path ambiguity | Run ListDUTs to inspect searched roots, then specify an exact source path or configure allowed roots (no manual DUT copy needed) |
| Service/interface is open but nothing is running | The instance is waiting for an explicit trigger | In single mode, check whether `loop` / `continue` was submitted; in Global, check input acceptance and operation state instead of resubmitting repeatedly |
| Configuration, plugin discovery, or workspace preparation fails | Failed before model execution began | Follow the first error to plugins, workflow, source paths, and preparation logs rather than switching models |
| `Required workflow MCP tools are unavailable` | Business MCP tool-set preflight failed | Check file-tool enablement, filters, and plugin registration per [MCP Integration](../01_start/03_mcp_mode.md) |
| `CLI configuration validation failed; no model was started` | CLI client inspection/validation failed | Check the backend's inspect/validate settings against the local CLI configuration (this is a pre-launch config validation failure, distinct from missing MCP tools or network errors) |
| `Configured CLI executable is unavailable` | Client executable is missing or not on this process's PATH | Check the executable path in the exact same launch environment |
| `CLI probe requires...`, probe timeout, or non-JSON output | Pre-execution client probe failed | Verify the configured probe command, output format, and timeout (distinct from a model request) |
| Nonzero CLI exit or explicit connection/authentication error in request logs | Backend execution failed | Check that role's private `stderr.log` and `stdout.log`, then resolve the connection, authentication, or client error |
| `UT_BUILD_ERROR` | Build arguments, inputs, or environment checks failed (possibly before logs exist) | Read `error` first. For `Picker is unavailable`, run `command -v picker` in the launch environment and follow the [installation guide](../01_start/00_installation.md). For missing files, verify workspace paths against the [build recipe](15_simulators.md) |
| `DUT_BUILD_FAILED` | Build failed to produce a valid DUT package | Follow `logs` under the project root (default `ut_project/`) to `results/build-*/build.json`. Check `error`, `source_changed`, `changed_inputs`, and `interrupted` for concurrent edits, cancellation, or timeout; then use the first error in `stderr.log` and `stdout.log` to check tools, top module, and dependencies. Archive any partial package before rebuilding |
| `Path ... is not allowed to write` | Target path is outside the tool's write scope | Run `list_rw_paths`. Within authorized bounds, pass an existing parent directory to `add_write_path` or remove a mistaken exclusion with `del_un_write_path <exact-entry>`. If OS file permissions still block writes, restore them with `protect_files_off <path>` |
| `overlaps protected path` | The output directory contains a protected path | Check the reported descendant with `list_rw_paths`. Pick another output directory or remove a mistaken rule with `del_un_write_path <exact-entry>` (allowing writes to a parent does not lift protection on a descendant) |
| Checker fails while model tool calls still work | Stage validation failed | Follow `failure_summary` (or the raw Checker result if absent). In the main `toffee-ut:ut` workflow, keep the original artifacts and record confirmed infrastructure errors as `verification` with `UTProject(action="export_case", ...)` per `guide_doc/ut_results.md`. Fix the infrastructure, retest with `RunToffee(targets=["<nodeid>"])`, then rerun the full suite |
| An existing CASE cannot be reviewed or fixed | Missing original evidence, reproduction, or authorization | In `toffee-ut:review`, `toffee-ut:fix`, or an enabled UT follow-up stage, check status with `ReviewUTCase(action="list")` and follow `guide_doc/ut_bug_review.md`. Keep the original CASE for reproduction |
| A `ready` submission is rejected | Batches, descendants, or closing evidence are incomplete | Continue in the same Sub, following `CurrentTips.submission` to complete checks, Skill evidence, or the journal instead of creating a new Sub |
| Super waits for review, budget, or external conditions | Recoverable pause | Use the recovery controls in [Multi-Agent Pause and Recovery](11_multi_agent.md#issue-categories-pausing-and-recovery) |
| Submitted, cancelling, or CLI exited, yet task has not succeeded | Teardown, artifact validation, or finalization failed or is still running | Confirm tools and child processes have stopped, then check digests, receipts, and Checker output (a zero exit code only means the process exited cleanly, not that validation passed) |

Keep in mind that MCP readiness only confirms the local endpoint is listening, and passing client preflight only confirms valid configuration—neither guarantees that the next model request will succeed. Check actual request logs or process errors before concluding the model disconnected.

If Adder fails to build or produces no test results, run the [repository regression script in the same environment](../01_start/adder_lab.md#reproduce-report). Seeing two passes and two failures confirms the simulator works on the example circuit; you can then compare your task's build recipe, input paths, and first error.

## Follow One Execution Chain

1. Identify the role and failure layer: Global scheduling, Super execution, stage state, and HTTP operations each have their own state machine.
2. Check live state first for a running instance. For offline analysis, correlate snapshots, logs, and receipts by `task_id` and `client_id` (a file's timestamp only shows when it was last flushed, not whether the process is still alive).
3. On stage failure, read the bounded Checker diagnostic before raw logs. Advancing a batch with `Check` or submitting a Sub does not mean the stage passed final acceptance.
4. In multi mode, raw CLI output lives in each role's private session directory rather than its working directory (see [External Execution, Cancellation, and Output](11_multi_agent.md#external-execution-cancellation-and-output)). Match logs using each role's client session ID.
5. Even when a receipt exists, the framework verifies identity, client, stages, and artifact digests—do not hand-edit JSON or copy receipts from another run.

## Recovery Boundaries

| Action | What it preserves or changes |
| --- | --- |
| Switch Console/TUI | Keeps the same instance running without creating a new task |
| `ucagent attach` | Connects to a local session or reads saved state; does not rerun workflows or adopt processes whose host exited |
| `MessageWorkflowTask` | Delivers supplemental guidance for the next planning boundary; use the dedicated controls for reviews, budget grants, or recovery |
| `ContinueWorkflowTask` | Continue a live Super or a Single |
| `ResumeWorkflowTask` | Restart an exited Super, preserving the task, files, history and budget. Select a starting stage for completed work |
| Restart single | Restores stage progress from workspace persistence; full model history, old operation IDs, and in-flight calls may not resume |

Cancellation relies on cooperative signals and process cleanup: once a cancel request is accepted, active tools or simulations may still take a few seconds to exit. Wait until the previous execution has stopped completely before starting another task in the same workspace.

## Reporting an Issue

Include the version, redacted launch command, role and workflow, stage title/index, `task_id`/`client_id`, first error, last successful operation, relevant log excerpts, and expected vs. actual behavior. Note any configuration edits, retries, manual file changes, or reused workspaces. Share full logs only after stripping credentials and verifying the recipient is trusted.

## Responsiveness and memory

See [TUI](04_tui.md) for refresh rates and display retention limits. Display omission notices only cap what is shown on screen—they do not remove verification evidence or alter stage acceptance and cancellation behavior.

- Completed operation metadata and results are written to a temporary SQLite archive for the running instance. Page through metadata with `GET /api/operations` and fetch individual results by ID (serializing or reading large results still uses transient memory, and operation history does not persist across restarts).
- LangChain uses the official SQLite checkpointer to store historical snapshots and pending writes in a private temporary database for the active instance (current context remains in memory). Exiting removes the temporary database, so this trades extra disk space and I/O for in-process recovery rather than cross-process persistence.
- For unit tests, `RunToffee` writes each run under `results/<run-id>/` relative to the project root (`ut_project/` by default, or the `--output` directory). Inspect `stdout.log`, `stderr.log`, and `cases.json` (if present) there; for native coverage failures, follow the log path in the run diagnostic.

If a task runs slowly, monitor CPU, memory, and disk I/O for UCAgent, pytest, and the simulator, and correlate them with the active stage to separate model wait, compilation, simulation, waveform analysis, and UI rendering. If an operation reports `history_write_failed`, the runtime keeps that result and stops accepting new work—resolve the storage issue and restart.
