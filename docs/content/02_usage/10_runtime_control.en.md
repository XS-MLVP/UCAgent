
# Console, TUI, and HTTP Runtime Control

You can view and control the same single-mode task from three interfaces: enter commands in the Console, monitor live progress in the TUI, or query and cancel operations over HTTP from a browser or script. Switching interfaces keeps the task running. For multi-agent control commands, see [Global Agent](13_global_agent.md).

External agents invoke tools through the MCP protocol. MCP shares the running instance's tools and stage state, though it does not expose Console commands. If you are using an automatic loop alongside a manual MCP client, pause the loop and wait for the active operation to finish before taking over so they do not advance the same stage at once. For managing multiple instances and tasks, see the [Web Master guide](07_web_master.md).

## 1. Open Multiple Interfaces for One Instance

If a single-mode instance is already running, enter commands directly in its Console. To try this with the [ToffeeUT example](../01_start/02_normal_mode.md), prepare `workspace/task-1@Adder@toffee-ut@ut/` and launch an instance:

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --human --loop
```

Run these commands in that Console, checking each service with its status command once started:

```text
start_mcp_server 127.0.0.1 5000
mcp_server_status
cmd_api_start 127.0.0.1 8765
cmd_api_status
tui
```

You can then connect an MCP client to `http://127.0.0.1:5000/mcp` or open `http://127.0.0.1:8765/` in a browser. Pressing `q` in the TUI returns to the same Console, and running `tui` again reuses the local session. You can also enable all of these interfaces at startup:

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --human --tui --loop \
  --mcp-server --mcp-server-host 127.0.0.1 --mcp-server-port 5000 \
  --export-cmd-api 127.0.0.1:8765
```

Pick one launch approach. Starting another process against an occupied [workspace](15_workspaces.md) fails with `active controller`: add services from the running instance's Console, or use a separate workspace for an independent instance.

Stop either service with `stop_mcp_server` or `cmd_api_stop`. Once a status command returns `state: ready`, check `endpoint` for the active listening address and port.

Default execution behavior depends on how the single-mode instance starts:

- **Interactive or service launches** (Console, TUI, HTTP, or MCP): Wait for commands by default. Enter `loop` or `continue` once ready, or trigger execution at startup with `--loop` or a model command in `--icmd` / `init_cmds`.
- **Headless runs without services**: Execute automatically even if no startup loop is configured.
- **Model initialization**: Status queries and deterministic tool calls do not initialize the main model. The `blank` backend rejects model execution; if embedding, model review, failure suggestions, or a tool/Checker require a separate model, configure those models individually.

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
| Press `Ctrl+C` in local Console/TUI | Request cancellation of this session's latest active foreground operation (including continuation children); keep the interface open when idle |
| `agent_break` | Request a pause at the next execution boundary; any active tool call finishes first |
| `agent_unbreak` | Clear the pause flag without starting work; run `loop` or `continue` to resume |
| Enter `q` / `quit` / `exit` or press `Ctrl+Q` in TUI | Close the TUI and return to the Console while tasks and services keep running |
| Enter `q` / `quit` / `exit` in ordinary Console | Request shutdown of the entire instance |
| `shutdown` | Request instance shutdown from Console, TUI, or the HTTP command API |
| `shutdown force` | Terminate the process immediately without waiting for saves or cleanup; use only when forced exit is necessary |

After a cancellation request, an operation may stay in `cancelling` briefly while tools or subprocesses finish unwinding. Wait until it reaches `cancelled`, `failed`, or `succeeded` before starting conflicting work. To cancel work from another HTTP session, target its operation ID; stop manually launched external MCP clients using that client's own controls.

A normal `shutdown` stops accepting new work, cancels active model requests, waits for running tools to return safely, then saves stage state, syncs the workspace, notifies connected clients, and closes services. The entire shutdown sequence shares a default 5-second timeout; repeating `q` does not reset it.

If cleanup is still in progress when the timeout expires, the instance stays in `closing` and reports which task, tool, or cleanup step is still running. In the Console, `q` refreshes shutdown status and `q force` exits immediately (pending saves or logs may be lost). Normal shutdown leaves active file-writing tools and running tasks in their real state until they finish safely.

The LangChain backend cancels main model calls, summaries, and protocol probes asynchronously, while synchronous tools and Checkers finish at safe boundaries. Custom providers that only support synchronous calls cannot be interrupted mid-request; status output notes this limitation. For OS signals, `SIGTERM` triggers shutdown, while `SIGINT` cancels the local foreground operation (or requests a pause if no local interface is attached).

Closing the terminal or sending EOF differs from leaving the TUI: on Console EOF, the CLI requests shutdown unless the HTTP command service is ready. If you need headless background execution without a local terminal, launch directly in service mode.

In Single mode, the last required stage’s successful `Complete` finishes the mission and stops its timer. Calling `Exit` again preserves the original end time. In Multi mode, Super must still collect the task results and finish its final turn. Interactive and service launches keep the instance alive for inspection unless `--exit-on-completion` is set; headless one-shot runs exit according to their completion policy.

## 4. HTTP Queries and Control {#4-http-queries-and-control}

`--export-cmd-api` and `cmd_api_start` expose the web dashboard and command API for the running Agent. The API does not depend on the TUI, and closing the browser leaves the instance running. If a service password is set, add `-u ':<password>'` to the `curl` examples below.

After `cmd_api_start` starts a TCP listener, UCAgent attempts to open the dashboard in the host machine's default browser. If the browser launch fails, the log prints the URL to open manually. Use `cmd_api_start --no-browser` or the `--export-cmd-api` startup option for service-only startup.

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
| `POST /api/runtime/pause` | Request a cooperative pause once the active call finishes |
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

### Workspace files and stage history

Open `/view/ut_project/docs/Report.md` in a browser to use the file manager’s **View** renderer on a standalone page. URLs under `/workspace/` serve the original file, with Markdown shown as plain text. Files without a preview redirect to the original URL for the browser to handle. A Markdown path such as `../notes.md` resolves from the document’s directory, and `/notes.md` resolves from the selected workspace root. File links open in new tabs, while links to anchors within the document stay in the current preview.

Web file management runs under operator permissions: it enforces HTTP authentication, the selected workspace boundary, and OS file permissions, without applying LLM `write_dirs/un_write_dirs` limits or altering file permissions automatically. Operator reads, edits, and uploads do not generate LLM tool-use or reference-file-read records.

Open `/view/ut_project/results` to browse that directory in the selected workspace. Click a directory to open it or a file to open its standalone preview. Open `/view/` for the workspace root.

Directory and file previews use the theme saved in the current browser for that service origin. Choose **Dark**, **Light**, or **Graphite** in the preview header.

When a child is selected via `sub_workspace`, file operations stay confined to that child workspace, and uploads, renames, reads, and downloads validate resolved paths and symlink targets. Ordinary deletion supports recursive directory removal while protecting the workspace root. To remove an entire sub-workspace, use the dedicated sub-workspace deletion endpoint; its `cleanup_parents=true` option cleans up only non-workspace parent directories left empty after deletion, keeping other files and workspaces intact.

Viewing stage artifacts, historical files, and diffs is read-only and does not sync history, create commits, or run Checkers:

- Explicit `sync_history=true` is only allowed for the live current stage, not when inspecting a saved snapshot of a child workspace (a snapshot only reflects the state when it was captured, and the child Agent may still be running).
- Deleting a file from the working directory leaves its existing stage commits readable; if history is unavailable, the endpoint reports that explicitly.

## 5. Recovery Scope

Switching between Console and TUI in the same process keeps the local session context, and HTTP continues serving the same instance. Stage state, history, and partial tool evidence persist to the workspace so stage work can resume after a restart.

Run `ucagent attach <workspace>` locally to connect to the existing controller. It listens on loopback with a per-run credential kept in the current user’s private registry. This listener does not change once-mode, EOF or exit-on-completion behavior. Network access requires an explicitly configured service. An operation ID is valid only for its owning process. An archived transcript cannot resume an in-flight call. See [Global Agent](13_global_agent.md) for execution and attempt selection.
