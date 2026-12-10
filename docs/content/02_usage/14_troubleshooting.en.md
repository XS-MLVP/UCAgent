
# Runtime Troubleshooting: Startup, Pauses, and Failures

No reply in the interface does not imply a model disconnection. Identify single, Global, Super, or Sub first, then distinguish startup, execution, acceptance, and finalization. Waiting for input, human review, or resource capacity can also produce no new model output.

## Preserve a Minimal Incident Record

- Record the version/commit, complete launch command, backend, workflow, and failure time; redact credentials from commands.
- For single, record the workspace, runtime stage index, `status`, and current Checker diagnostic. Stage numbers change with workflows; do not report only “stage 16.”
- For multi, record the session, `task_id`, `client_id`, and `AgentStatus` errors/recovery details. Also associate a Sub with its parent Super and task ID.
- Preserve the last successful operation, first explicit error, and output paths for that execution, not just the final model reply.
- Do not first delete `.ucagent`, rewrite checkpoints, or reuse old receipts. Never publish full configuration, `connection.json`, API keys, MCP tokens, or client login files.

See [State and Evidence Index](13_global_agent.md) for Global directories and [Runtime Control](10_runtime_control.md) for single operation queries and cancellation.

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
| Checker fails while model tool calls still work | Business acceptance failed | Follow `error_code`, artifact, observed/expected, and `next_action`; do not classify infrastructure failures as DUT bugs |
| A `ready` submission is rejected | Batches, descendants, or closing evidence remain incomplete | Continue the same Sub using `CurrentTips.submission` to finish checks, Skill evidence, or journal; do not create a Sub for the next batch |
| Super waits for review, budget, or external conditions | Recoverable pause, not necessarily a crash | Use the explicit actions in [Multi-Agent Pause and Recovery](11_multi_agent.md#issue-categories-pausing-and-recovery) |
| Submitted/cancelling or CLI exited, but task has not succeeded | Execution teardown, artifact validation, or finalization is incomplete or failed | Confirm tools/processes have stopped, then check digests and receipts; a zero exit code cannot replace Checker acceptance |

MCP readiness proves endpoint startup, not backend authentication. Passing client configuration preflight does not guarantee that the next model request succeeds. Only specific request/process errors support a model-disconnection diagnosis.

## Follow One Execution Chain

1. Identify the role and failure layer. Global scheduling, Super execution, stages, and HTTP operations have different state machines.
2. Query live state first for a running instance. For offline analysis, correlate snapshots, logs, and receipts for the same task_id/client_id. A file may reflect the last refresh; its timestamp alone does not prove ongoing work.
3. Read bounded Checker diagnostics before raw output. A batch-advancing `Check` is not stage completion, and Sub submission is not final acceptance.
4. Multi CLI raw output lives in each role's private session, separate from the business cwd; see [External Execution](11_multi_agent.md). Do not mix Global, Super, and Sub client session IDs.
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

See [TUI](04_tui.en.md) for refresh and display retention limits. An omission notice does not remove verification evidence or change stage acceptance and cancellation rules.

- Completed operation payloads use at most 4 MiB of in-memory spooling before moving to a private temporary file. Queries by operation ID still return complete results. Serializing or explicitly reading a large result still needs transient memory. Identity and lifecycle metadata remain in memory and grow with the number of operations. The temporary file does not provide recovery across process restarts.
- LangChain uses the official SQLite checkpoint component. Historical snapshots and pending writes stay in a private temporary database, preserving the running instance's recovery chain. Current context still requires memory. Closing the backend removes the database; this adds no recovery across process restarts. This applies only to LangChain and trades memory retention for disk space and I/O.
- UnitTest writes pytest stdout/stderr directly to `.ucagent/test_logs/pytest-*/` in the workspace; standalone RunPyTest uses the same relative path under the test directory. `last_execution.stdout_log` / `stderr_log` identify the full files. Requested log output returns the last 64 KiB per stream, with a full-file path when truncated. Diagnostics still scan the complete logs; truncation cannot turn a timeout, collection error or invalid report into success. Logs remain on disk for operator-controlled archival or cleanup.

Restart UCAgent to load the changed implementation. If a complex DUT remains slow, sample CPU, memory and disk I/O for both the parent and pytest/simulator child processes and correlate them with stages. Display optimizations do not guarantee shorter model waits, compilation, simulation or waveform analysis. A temporary directory on a memory filesystem still consumes system memory. Storage failures remain visible; a failed operation-result archive keeps its in-memory copy and logs the failure.
