
# Console, TUI, and HTTP Runtime Control

Console, TUI and Web can control the same Single or Super execution concurrently. The terminal reads Runtime Views over a local connection. Browser HTTP requests read the same state. The execution controller owns commands and keeps background work running after a UI closes. See [Global Agent](13_global_agent.md) for cross-task control.

External agents invoke tools through the MCP protocol. MCP shares the running instance's tools and stage state, though it does not expose Console commands. If you are using an automatic loop alongside a manual MCP client, pause the loop and wait for the active operation to finish before taking over so they do not advance the same stage at once. For managing multiple instances and tasks, see the [Web Master guide](07_web_master.md).

## 1. Open Multiple Interfaces for One Instance

If a Single instance is running, use its Console. For a new instance, start from the `Adder/` inputs in the [ToffeeUT example](../01_start/02_normal_mode.md).

```bash
ucagent run Adder --app toffee-ut --ui console --loop --cmd-api --cmd-listen 127.0.0.1:8765
```

Run these commands in that Console, checking each service with its status command once started:

```text
start_mcp_server 127.0.0.1 5000
mcp_server_status
cmd_api_status
tui
```

You can then connect an MCP client to `http://127.0.0.1:5000/mcp` or open `http://127.0.0.1:8765/` in a browser. Pressing `q` in the TUI returns to the same Console, and running `tui` again reuses the local session. You can also enable all of these interfaces at startup:

```bash
ucagent run Adder --app toffee-ut --ui tui --loop \
  --mcp full --mcp-host 127.0.0.1 --mcp-port 5000 \
  --cmd-api --cmd-listen 127.0.0.1:8765
```

Use one of these launch approaches. For a running task, reconnect with `ucagent attach --path workspace/task-1@Adder@toffee-ut@ut` or open its execution in [Master](07_web_master.md). Use a separate [workspace](15_workspaces.md) for an independent task.

Once `mcp_server_status` or `cmd_api_status` returns `state: ready`, check `endpoint` for the actual address. Use `stop_mcp_server` to stop MCP independently. Managed workflows need the command service and their owning Master connection for terminal access and result delivery. They reject `cmd_api_stop` and any `connect_master_close` that would disconnect the owner. To remove an extra observer, specify its address alone.

Default execution behavior depends on how the single-mode instance starts:

- **Direct interactive or service launches** (Console, TUI, HTTP or MCP) wait for commands by default in Single. Super starts a loop and exits on completion by default. Use `--no-loop` to disable the loop and check `--icmd` and `init_cmds` for model commands. Enter `loop` or `continue` when ready. Web and Global use their own launch settings.
- **Headless runs without services**: Execute automatically even if no startup loop is configured.
- **Model initialization** — The first model action initializes the backend. Manual TUI, status, MCP discovery and deterministic tools can run while it is idle. `--no-loop` leaves interactive model commands available. To disable the current Single, Super or Global model, use `--no-loop --override runtime_options.agent_model_enabled=False` with a TUI, Console or MCP service. This boolean defaults to `true` and conflicts with automatic model work. A Global CLI override applies only to Global itself. Submitted workflows use their own configuration and launch profiles. Sub profiles, embedding, model-assisted checks and required review retain their own settings.

## 2. Commands, Arguments, and Long Operations

Ordinary task commands in Console, TUI, and HTTP share a single registry. Run `help` to list available commands or `help <command>` to inspect arguments (plugin commands appear only after their plugin is active). Display commands such as `tui` and `clear` require a local terminal. The examples below are independent; wait for one tool call to finish before submitting the next:

```text
help loop
status
task_status
tool_list Check
tool_invoke Check
tool_invoke StdCheck {"lines":-1}
tool_invoke GoToStage {"index":2}
shell ls -l
```

- **`tool_invoke` arguments**: Pass a single JSON object, or omit it if the tool takes no arguments. Python positional arguments, `key=value` pairs, and expressions are not supported.
- **System commands**: Prefix shell commands explicitly with `shell <command>`. Unknown commands fail immediately, and certain shell commands require confirmation.
- **Session working directory**: `cd`, `pwd`, and `chcwd` apply only to the current interactive session and do not affect the process directory or other HTTP sessions.
- **Model concurrency**: While `loop`, `chat`, or `tool_invoke` is running, the interface still accepts query commands, but only one model operation runs at a time; submitting another conflicting command returns `busy`.
- **Background suffix `&`**: In the TUI, appending `&` runs the command in the background for that session without increasing model concurrency. Long operations in the Console already run asynchronously and do not need `&`.
- **Console layout**: In an interactive terminal, active commands appear between the output area and the `(UnityChip)` prompt, each on its own line with a spinner (hidden when idle). If the terminal is short, the final status line shows how many additional commands are running. Returning from the TUI keeps displaying any active operations.
- **Empty-line repeat**: Pressing Enter on an empty line in the Console repeats the previous command by default (`repeat_mode off` disables this). An empty line in the TUI does nothing.

Long operations record an ID, a state (`queued`, `running`, `cancelling`, or terminal `succeeded` / `failed` / `cancelled`), and a result or error. HTTP also records completed entries for synchronous commands. Note that `succeeded` only means the command completed without an execution error—for example, if `Check` returns `check_pass: false`, the stage still needs fixes before it can pass.

After making manual fixes, follow [Human intervention and stage review](02_assit.md) to verify and resume.

## 3. Pause, Cancel, Detach, and Shut Down

| Action | Effect |
| --- | --- |
| `Ctrl+C` | Cancel this session's latest active foreground operation and its children. Stay in the view when idle. Background work and other sessions continue. |
| `pause` | Pause the current execution at a safe boundary. Let any running tool finish first. |
| `pause_status` and `clear_pause` | Check or clear the pause flag. Clearing it starts no work. |
| `loop [instruction]` | Start or continue the current task's model loop. `continue`, `c` and `cont` invoke the same command with the same optional instruction. Use `next_round` for one round. |
| `q`, `quit`, `exit` | Go up one page, return from the root to Console, or disconnect the task Console while execution continues. |
| `stop` | End the selected execution from a writable Single or Super Console, task page or HTTP command API. Sub pages reject this command. |
| `tui` | Reopen the root TUI from the same interactive Console and retain foreground ownership. |

After a cancellation request, an operation may stay in `cancelling` briefly while tools or subprocesses finish unwinding. Wait until it reaches `cancelled`, `failed`, or `succeeded` before starting conflicting work. To cancel work from another HTTP session, target its operation ID; stop manually launched external MCP clients using that client's own controls.

A normal `stop` stops accepting new work, cancels active model requests, waits for running tools to return safely, then saves stage state, syncs the workspace, notifies connected clients and closes services. The entire shutdown sequence shares a default 5-second timeout. Repeating `stop` leaves that timer unchanged.

On timeout, the instance stays in `closing` and reports outstanding work. A stop request can leave it `stopping` until process exit confirms `stopped`. When using `ucagent stop TASK` from the shell, Master may terminate the executor if its command service is unavailable or rejects the request. Unsaved progress can be lost.

The LangChain backend cancels main model calls, summaries, and protocol probes asynchronously, while synchronous tools and Checkers finish at safe boundaries. Custom providers that only support synchronous calls cannot be interrupted mid-request; status output notes this limitation. For OS signals, `SIGTERM` triggers shutdown, while `SIGINT` cancels the local foreground operation (or requests a pause if no local interface is attached).

EOF or `q` disconnects the task Console for direct launches, Make, attach and browser sessions. The exit summary distinguishes running, idle, paused, waiting for input and awaiting finalization. If status is unknown, check the task before acting. Follow the reconnect hint or use `ucagent attach --path <task-directory>`. Process exit and evidence acceptance are reported separately.

In Single mode, the last required stage’s successful `Complete` finishes the mission and stops its timer. Calling `Exit` again preserves the original end time. In Multi mode, Super must still collect the task results and finish its final turn. One-shot runs and instances with `--exit-on-completion` finish automatically. With `--no-exit-on-completion` in interactive or service mode, a managed workflow remains available for inspection and reports that it is awaiting finalization. Enter `stop` or confirm **Finish & verify** on the Web Agent page. Master marks `evidence_status=accepted` only after it receives the final receipt, confirms execution exit and validates the evidence. Reopening stages clears the pending completion until the checks pass again.

## 4. HTTP Queries and Control {#4-http-queries-and-control}

`--cmd-api` and `cmd_api_start` expose the web dashboard and command API for the running Agent. The API does not depend on the TUI, and closing the browser leaves the instance running. If a service password is set, add `-u ':<password>'` to the `curl` examples below.

After `cmd_api_start` starts a TCP listener, UCAgent attempts to open the dashboard in the host machine's default browser. If the browser launch fails, the log prints the URL to open manually. Use `cmd_api_start --no-browser` or the `--cmd-api` startup option for service-only startup.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/cmds` | List command names; pass `prefix` for completion |
| `GET /api/help` | View command signatures and help; pass `cmd` for a specific command |
| `POST /api/cmd` | Submit a command and return an `operation_id` |
| `POST /api/cmds/batch` | Run commands sequentially (waiting for each command and its children) and record individual results |
| `GET /api/runtime/status` | Query instance, execution, and stage status, task outcome, and active operations; `?details=false` omits stage artifacts |
| `GET /api/operations` | Page through completed operation metadata; pass the returned `cursor` as `after` on the next call |
| `GET /api/operations/{operation_id}` | Query an operation's state, result, error, and cancellation flag |
| `POST /api/operations/{operation_id}/cancel` | Request cancellation of an operation and its children |
| `POST /api/operations/foreground/cancel-session?session_id=SESSION_ID&expected_client_id=CLIENT_ID` | Cancel the selected session's active foreground operation |
| `POST /api/runtime/pause` | Request a cooperative pause once the active call finishes |
| `GET /api/mission` | Read the stage list. The live parent workspace also returns the displayed `control_revision` and execution identifier `client_id` |
| `GET /api/stages/state` | Query stage state and `control_revision` |
| `POST /api/stages/review` | Submit a stage review against the observed revision, optionally resuming on approval |
| `POST /api/stages/update` | Update stage flags against the observed revision |

`/api/cmds/batch` takes a `cmds` array of command strings and an optional `session_id`. If an ordinary command fails, the batch records the error and continues with the remaining commands without rolling back earlier steps.

For example, query status or submit a command from another terminal:

```bash
curl -s http://127.0.0.1:8765/api/runtime/status
curl -s http://127.0.0.1:8765/api/cmd \
  -H 'Content-Type: application/json' \
  -d '{"cmd":"status","session_id":"operator-a"}'
```

`status: accepted` in the response confirms the request was queued. Check `data.state` or poll the returned `<operation_id>` for the final result (or cancel it):

```bash
curl -s "http://127.0.0.1:8765/api/operations/<operation_id>"
curl -s -X POST "http://127.0.0.1:8765/api/operations/<operation_id>/cancel"
```

Keep these details in mind when calling the HTTP API:

- **Session IDs and working directory**: Reuse `session_id` across calls in the same interactive session to preserve state such as `cd` (omitting it generates a new session per request). Optional `cwd` must point to an existing directory inside the workspace. For shell commands that require confirmation, pass `confirmed: true`.
- **Stage write revisions**: Both `review` and `update` require the latest observed `control_revision` in `expected_revision`. A review payload includes `index`, `expected_revision`, and `approved` (plus optional `message`, and `resume: true` to continue after approval). A flag update includes `indices`, `expected_revision`, and the target flags (`hmcheck_needed`, `skip`, `llm_fail_suggestion`, or `llm_pass_suggestion`, where `null` restores inheritance for the two LLM flags). On `stale_revision`, reread stage state first; on `busy`, wait or cancel the conflicting operation.
- **Interface boundaries**: HTTP rejects local display commands, and sub-workspace views cannot control the parent workspace through command or cancellation endpoints. MCP tool calls are also independent of these HTTP operation IDs; see [Architecture](../03_develop/02_architecture.md).

The Web dashboard refreshes status, stages, tools, files, and recent changes for the selected workspace. Switching workspaces clears the stage selection and closes file dialogs. Writes already sent may finish in the original workspace. Pending uploads stop before sending the next file. Bulk changes use the revision shown in the list. If another operator changes it, check the refreshed state and select the stages again. When the list supplies an execution ID, include it as the `expected_client_id` query parameter on `POST /api/stages/update` to avoid editing a replacement execution.

### Workspace files and stage history

Open `/view/ut_project/docs/Report.md` in a browser to use the file manager’s **View** renderer on a standalone page. URLs under `/workspace/` serve the original file, with Markdown shown as plain text. Files without a preview redirect to the original URL for the browser to handle. A Markdown path such as `../notes.md` resolves from the document’s directory, and `/notes.md` resolves from the selected workspace root. File links open in new tabs, while links to anchors within the document stay in the current preview.

Web file management runs under operator permissions: it enforces HTTP authentication, the selected workspace boundary, and OS file permissions, without applying LLM `write_dirs/un_write_dirs` limits or altering file permissions automatically. Operator reads, edits, and uploads do not generate LLM tool-use or reference-file-read records.

Open `/view/ut_project/results` to browse that directory in the selected workspace. Click a directory to open it or a file to open its standalone preview. Open `/view/` for the workspace root.

Directory and file previews use the theme saved in the current browser for that service origin. Choose **Dark**, **Light**, or **Graphite** in the preview header.

When a child is selected via `sub_workspace`, file operations stay confined to that child workspace, and uploads, renames, reads, and downloads validate resolved paths and symlink targets. Ordinary deletion supports recursive directory removal while protecting the workspace root. To remove an entire sub-workspace, use the dedicated sub-workspace deletion endpoint; its `cleanup_parents=true` option cleans up only non-workspace parent directories left empty after deletion, keeping other files and workspaces intact.

Viewing stage artifacts, historical files, and diffs is read-only and does not sync history, create commits, or run Checkers:

- Read the current file with `GET /api/stage/{index}/file_current?file_path=…`. Use `POST /api/stage/{index}/file_current/sync?file_path=…` to sync history for the live current stage. Saved child workspace snapshots are read-only.
- Deleting a file from the working directory leaves its existing stage commits readable; if history is unavailable, the endpoint reports that explicitly.

## 5. Recovery Scope

Switching between Console and TUI in the same process keeps the local session context, and HTTP continues serving the same instance. Stage state, history, and partial tool evidence persist to the workspace so stage work can resume after a restart.

Run `ucagent attach --path <workspace>` (or `ucagent attach <task-id> --root <root>`) locally to connect to the existing controller. It listens on loopback with a per-run credential kept in the current user’s private registry. This listener does not change once-mode, EOF or exit-on-completion behavior. Network access requires an explicitly configured service. An operation ID is valid only for its owning process. An archived transcript cannot resume an in-flight call. See [Global Agent](13_global_agent.md) for execution and attempt selection.
