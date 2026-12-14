
# Runtime Troubleshooting: Startup, Pauses, and Failures

No reply in the interface does not imply a model disconnection. Identify single, Global, Super, or Sub first, then distinguish startup, execution, acceptance, and finalization. Waiting for input, human review, or resource capacity can also produce no new model output.

## Preserve a Minimal Incident Record

- Record the version/commit, complete launch command, backend, workflow, and failure time; redact credentials from commands.
- In single mode, record the workspace, stage name and index from `task_status`, runtime statistics from `status`, and the current Checker diagnostic. Stage indices vary by workflow.
- For multi, record the session, `task_id`, `client_id`, and `AgentStatus` errors/recovery details. Also associate a Sub with its parent Super and task ID.
- Preserve the last successful operation, first explicit error, and output paths for that execution, not just the final model reply.
- Do not first delete `.ucagent`, rewrite checkpoints, or reuse old receipts. Never publish full configuration, `connection.json`, API keys, MCP tokens, or client login files.

See the [State and Evidence Index](13_global_agent.md#state-and-evidence-index) for Global directories and [Runtime Control](10_runtime_control.md#4-http-queries-and-control) for operation queries and cancellation in single mode. Add `--explain-config` to the original launch arguments to view Agent settings and their sources without starting models or services.

## Identify the Failure Layer

| Symptom or evidence | Interpretation | Next action |
| --- | --- | --- |
| `Directory already has an active controller` | The project already has a writer | Stop the existing CLI/Web execution or use another workspace; do not remove the lock file |
| Project mode/DUT conflict, or relocated identity | The requested path does not match the saved project identity | Reopen the original path with its recorded mode/DUT, or prepare a new project |
| Global cannot find the requested source | Check saved source roots and path ambiguity | Use ListDUTs to inspect searched roots; name an exact source path or configure allowed roots without manually copying the DUT |
| Service/interface is open but no execution operation exists | It may be waiting for an explicit request | In single, check whether `loop` / `continue` was submitted; in Global, check input acceptance and operation state rather than repeatedly submitting |
| Configuration, plugin discovery, or workspace preparation fails | Normal model execution has not started | Follow the first error to plugins, workflow, source paths, and preparation logs before changing the model |
| `Required workflow MCP tools are unavailable` | Business MCP tool-set preflight failed | Check file-tool enablement, filters, and plugin registration using [MCP Integration](../01_start/03_mcp_mode.md) |
| `CLI configuration validation failed; no model was started` | Command-line client configuration inspection/validation failed | Check the backend's inspect/validate settings against actual CLI configuration; this is not the preceding required-tool check or evidence of a model network error |
| `Configured CLI executable is unavailable` | Client executable is missing from this process's PATH or unavailable | Check its path in the same launch environment, not only another terminal |
| `CLI probe requires...`, probe timeout, or non-JSON output | Pre-execution client probe failed | Check the configured probe command, result format, and timeout; distinguish probing from a model request |
| Nonzero CLI exit or explicit connection/authentication error in request logs | Backend execution failed | Inspect this role's private `stderr.log` and `stdout.log`, then address the specific connection, authentication, or client error |
| `UT_BUILD_ERROR` | Build arguments, inputs, or environment checks failed, possibly before logs were created | Read `error` first. For `Picker is unavailable`, check `command -v picker` in the launch environment, follow the [installation guide](../01_start/00_installation.md), and retry. For missing files, check workspace paths against the [build recipe](15_simulators.md) |
| `DUT_BUILD_FAILED` | The build did not produce a valid DUT package | Follow `logs` under the project root (default `ut_project/`) to `results/build-*/build.json`. Check `error`, `source_changed`, `changed_inputs`, and `interrupted` for concurrent edits, cancellation, or timeout. Otherwise use the first error in `stderr.log` and `stdout.log` to check tools, top name, and dependencies. Ask the operator to archive any partial package before rebuilding |
| `Path ... is not allowed to write` | The target is outside the tool's write scope | Run `list_rw_paths`. For authorized writes, pass an existing parent directory to `add_write_path` or remove an incorrect exclusion with `del_un_write_path <exact-entry>`. If filesystem permissions still block writing, restore them with `protect_files_off <path>` |
| `overlaps protected path` | The output directory contains a protected path | Check the reported descendant with `list_rw_paths`. Choose another output directory or remove a mistaken rule with `del_un_write_path <exact-entry>`. Allowing writes to the parent does not override the protected descendant |
| Checker fails while model tool calls still work | Stage validation failed | Follow `failure_summary`, or read the original Checker result if absent. In the main `toffee-ut:ut` workflow, preserve the originals and use `UTProject(action="export_case", ...)` to record confirmed infrastructure failures as `verification` per `guide_doc/ut_results.md`. Fix the infrastructure, retest with `RunToffee(targets=["<nodeid>"])`, then run the full suite |
| An existing CASE cannot be reviewed or fixed | Missing original evidence, reproduction, or authorization | In `toffee-ut:review`, `toffee-ut:fix`, or an enabled UT follow-up stage, check the case status with `ReviewUTCase(action="list")` and follow `guide_doc/ut_bug_review.md`. Preserve the CASE; a new report cannot substitute for reproduction |
| A `ready` submission is rejected | Batches, descendants, or closing evidence remain incomplete | Continue the same Sub using `CurrentTips.submission` to finish checks, Skill evidence, or journal; do not create a Sub for the next batch |
| Super waits for review, budget, or external conditions | Recoverable pause, not necessarily a crash | Use the explicit actions in [Multi-Agent Pause and Recovery](11_multi_agent.md#issue-categories-pausing-and-recovery) |
| Submitted/cancelling or CLI exited, but task has not succeeded | Execution teardown, artifact validation, or finalization is incomplete or failed | Confirm tools/processes have stopped, then check digests and receipts; a zero exit code cannot replace Checker acceptance |

MCP readiness proves endpoint startup, not backend authentication. Passing client configuration preflight does not guarantee that the next model request succeeds. Only specific request/process errors support a model-disconnection diagnosis.

## Follow One Execution Chain

1. Identify the role and failure layer. Global scheduling, Super execution, stages, and HTTP operations have different state machines.
2. Query live state first for a running instance. For offline analysis, correlate snapshots, logs, and receipts for the same task_id/client_id. A file may reflect the last refresh; its timestamp alone does not prove ongoing work.
3. Read bounded Checker diagnostics before raw output. A batch-advancing `Check` is not stage completion, and Sub submission is not final acceptance.
4. Raw CLI output in multi mode is stored in each role's private session, separate from its working directory. See [External Execution, Cancellation, and Output](11_multi_agent.md#external-execution-cancellation-and-output). Match logs to the client session ID for each role.
5. Receipts still require framework checks of identity, client, stages, and artifact digests. Do not “restore success” by editing JSON or copying a different client's receipt.

## Recovery Boundaries

| Action | What it preserves or changes |
| --- | --- |
| Switch Console/TUI | The same instance continues; no new task is created |
| `ucagent attach` | Connects to a local session or reads saved state; neither reruns workflows nor adopts processes whose host has exited |
| `MessageSuper` | Adds guidance, not formal review, budget grants, or recovery |
| `ContinueSuper` | Continues the original task and saved progress; resumes live work or relaunches an exited process automatically, preserving files, history and budgets |
| Restart single | Restores stage work through existing persistence, without guaranteeing full model conversation, old operation IDs, or in-flight calls |

Cancellation involves cooperative execution and process cleanup. Acceptance of a cancel request does not mean writers have exited. Do not start another executor on the same workspace until the previous execution is confirmed stopped.

## Reporting an Issue

Include the version, redacted command, role/workflow, stage title/index, task_id/client_id, first error, last successful action, relevant log excerpts, and expected/actual behavior. Mention configuration changes, retries, manual edits, or reused workspaces. Share complete logs only after checking for credentials and verifying the recipient is trusted.

## Responsiveness and memory

See [TUI](04_tui.md) for refresh and display retention limits. An omission notice does not remove verification evidence or change stage acceptance and cancellation rules.

- Completed operation metadata and results are written to a temporary SQLite archive for the instance. Page through metadata with `GET /api/operations`, then look up individual results by ID. Serializing and reading large results still uses transient memory. Operation history does not survive a process restart.
- LangChain uses the official SQLite checkpoint component. Historical snapshots and pending writes stay in a private temporary database, preserving the running instance's recovery chain. Current context still requires memory. Closing the backend removes the database; this adds no recovery across process restarts. This applies only to LangChain and trades memory retention for disk space and I/O.
- For unit testing, `RunToffee` identifies the run by its project-relative `results/<run-id>/` path. Check `stdout.log`, `stderr.log`, and `cases.json` (if produced) in that directory. The default project root is `ut_project/`; use the configured directory if you set `--output`. For native coverage tool failures, follow the log path in the run diagnostic.

If a task remains slow, measure CPU, memory, and disk I/O for UCAgent, pytest, and the simulator, then match the measurements to the current stage to distinguish model wait, compilation, simulation, waveform analysis, and rendering. If an operation reports `history_write_failed`, the runtime keeps that result and stops accepting new operations; resolve the storage problem and restart.
