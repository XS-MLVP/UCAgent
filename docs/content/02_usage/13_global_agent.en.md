# Global Agent: Persistent Conversation and Workflow Sessions

See [Project Workspaces](15_workspaces.md) for shared CLI, single/multi and Web project rules.

Global is the natural-language entry point: it selects workflows from your instructions, starts Supers as needed, receives validated results, and summarizes them. Each Super executes one workflow and owns stage advancement, Checkers, and Sub task delegation. When a task ends, Global waits for your next input.

## Startup and Input

Follow the [installation guide](../01_start/00_installation.en.md) for the PyPI release and simulator tools, and configure a model in OpenCode. Put the RTL, its dependencies, and the specification in your project. For a first run, use the [normal-mode DUT example](../01_start/02_normal_mode.en.md#21-prepare-the-dut) to create `Adder/Adder.v` and `Adder/README.md`.

From the project directory containing `Adder/`, start Global:

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

This creates the project under `./workspace`. Keep `Adder/` in the launch directory; Global prepares the selected source in its task workspace. Change only workspace to store another project’s state separately. From the repository root, `make multi MULTI_BACKEND=opencode` followed by “Perform ToffeeUT verification on examples/Adder” uses the bundled source directly.

Enter one request in the Global conversation:

> Perform ToffeeUT verification on Adder.

Global prepares a task workspace and starts a Super. Select the task in the sidebar to follow progress. This example writes reports and run evidence under `ut_project/` in that workspace; see [Result Analysis](../01_start/06_summary.en.md). See the [unit testing workflow guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md) for workflow selection and existing projects. For direct CLI submission or Make in a source checkout, see [Multi-Agent Startup](11_multi_agent.en.md).

For a new unit testing request without a named workflow, Global's default is to choose `toffee-ut:ut` when available and ask before choosing another workflow if it is unavailable. Existing tasks continue with their original workflows. Unless you request a separate task, Global reuses a unique compatible task and asks you to choose when several match. The source directory must be inside the project or a configured source root.

`--agent-mode multi` and `--as-master` select different hosts and cannot share one launch command. Multi connects to the local Master already running for the same project or starts a management service if none is running. Web and Multi share tasks, workspaces, the queue, and control APIs. See the [Web Master guide](07_web_master.en.md) for starting the management service separately and [Workflow Handoff](12_workflow_handoff.en.md) for cross-workflow orchestration.

## Configuring the Workflow Catalog

Merge this example into your YAML configuration to restrict the catalog to the default unit testing workflow and set smaller concurrency and launch limits.

```yaml
multi:
  global:
    policy:
      application_selectors: []
      allowed_workflows: [toffee-ut:ut]
      target_configs: {}
      max_parallel_supers: 2
      max_runs_per_request: 12
      workspace_roots: []
      resources: {simulator: 1}
    launch_profiles:
      standard:
        super:
          agent: {}
          delegation: {max_subagents: 2}
          launch: {no_embed_tools: null}
        max_attempts: 2
        preparation_timeout: 900
        resources: [simulator]
```

- Startup discovers installed plugins, repository plugins, and plugins in `plugin.search_paths`. `multi.global.policy.application_selectors` can explicitly select sources and resolve name conflicts. Catalog discovery imports plugin declarations without activating business tools or stages; configure only trusted plugin paths. One plugin's loading failure does not prevent using others.
- An empty `allowed_workflows` allows all discovered workflows; a nonempty list explicitly restricts them to the listed `application-ID:workflow-name` values. The catalog lists purposes, inputs, outputs, preparation parameters, and reasons for unavailability. The UCAgent wheel includes the unit testing workflow. Plugins such as Formal must be installed or available in configured search paths. Restart Global after adding plugins to discover them.
- A profile uses `super.agent` for execution overrides, `super.delegation` for scheduling and `super.launch` for launch behavior. Omitted fields inherit. See [configuration scopes](11_multi_agent.en.md#configuration-scopes-and-precedence).
- Operators define `launch_profiles`. Global selects a profile name rather than supplying arbitrary shell commands, argv, or configuration overrides. Catalog queries do not return secret profile values.
- Child configuration precedence is `target_configs[workflow]`, the profile's `config`, then Global's launch configuration. CLI task overrides, output directory, and explicit Skill switches pass to children. The framework fixes launch mode and process identity.
- `super.launch.no_embed_tools: null` selects tool paths according to backend capabilities; `true` forces external tools. When MCP is needed, it listens on a dynamically allocated local port.
- `max_parallel_supers` limits Supers preparing or executing concurrently. A profile's `super.delegation.max_subagents` limits Subs for that Super.
- Profile `resources` consume capacity of the same name. For example, a simulator capacity of 1 serializes Supers requiring it.
- `max_runs_per_request` limits launches for one user request and subsequent launches triggered by its results; retries also consume this budget. `max_attempts` permits the initial execution plus retries up to that total in a failure sequence. Operator cancellation and reconnecting do not count as failures. Reconnecting does not consume launch budget; relaunch does not erase previous failure consumption.
- The project directory defaults to `workspace/` under the launch directory and can be set with a positional argument or `MULTI_WORKSPACE`. It stores project state independently of DUT source locations. By default, source discovery includes the project and the initial launch directory. A nonempty `workspace_roots` replaces that additional source-root list; configured relative roots resolve against the project.
- Global reopens the same project session, `default`, at `<project>/output/default/global/`. Master owns tasks and results across conversations. New task/workspace IDs are allocated durably as `task-000001`, with new business workspaces under `<multi.global.policy.root>/task-000001/workspace/`. Without an explicit root, `output` remains the output root.

### Default Session, Continuation, and Automatic Exit

Reopening restores task references, request status, and bounded recent user and assistant messages. An interrupted model operation becomes `interrupted`; its tools are never replayed automatically. Complete backend-private model memory is not guaranteed to resume. One Master owns each management database, and one Global controller owns each project.

The default layout below needs no output-root override. `multi.global.policy.root` can select another in-project subdirectory for the conversation and new tasks:

```text
<project>/output/
  default/                  # Persistent Global conversation
    session.json / session.sqlite3 / inbox.json
    global/                 # Global controller workspace
  task-000001/workspace/     # New Super business workspace
  task-000002/workspace/
```

The output root must be inside the project management root. Tasks still belong to the project’s Master. Web Projects launches in the selected project root; the separate Launch upload/compile flow allocates managed task workspaces. The common allocator advances IDs across output directories. Existing tasks resume at their recorded paths without being moved. Output trees are excluded from automatic DUT discovery, source fingerprints and new-workspace copies; explicitly selecting an existing business workspace still uses the continuation checks. `--output` continues to select the child workflow's artifact directory, separately from `multi.global.policy.root`.

For local Supers, the operating system assigns automatic service ports when the listeners bind. Each Super reports its actual ports to Master. Relaunch assigns new automatic ports. Explicit ports still bind to the requested values, and conflicts return an error.

For an existing task, “continue”, “restart”, “recover” and “try again” all use `ContinueSuper(task_id, message="")`. UCAgent keeps the same task and saved progress, resumes paused work, and starts a replacement process when necessary. A running task keeps running. Include any user reply or new guidance in `message`; process and interruption IDs are selected automatically.

`StartSuper` uses the same continuation path when it finds compatible unfinished work. Accepted results are reused. Several compatible candidates require an explicit `task_id` or `workspace_id`; a new task is created only when no compatible task exists or the user explicitly requests `independent=true`.

Continuation operations return `pending`, `succeeded`, `blocked`, or `cancelled`, separately from task completion. Starting a process does not mean execution has resumed. Global follows startup and recovery and delivers status automatically. Requests to stop, pause, or stop for now use `PauseSuper`, which interrupts current work while keeping the Super process available. Active Subs are interrupted rather than frozen; `ContinueSuper` resumes saved progress. Pause requires an available Super after startup and before shutdown; queued/preparing tasks must finish startup or be cancelled. Use `CancelSuper` only for an explicit request to end, cancel, terminate, or shut down the process; it shuts down the Super and its Subs while preserving files and history. Interpret mixed instructions separately: “stop A, end B” means `PauseSuper(A)` and `CancelSuper(B)`. If pausing is unavailable, report that state; do not substitute shutdown or relaunch the task to pause it. `MessageSuper` adds guidance without resuming execution.

One user request may own multiple Supers. `request_id` controls request attribution and launch budgets; continuation, pause and cancellation are deduplicated by message, task, and action. Replaying an operation returns its recorded result. After cancellation, a new explicit user instruction can continue the original task even within the same request. A new operation resets neither request budgets nor task failure counts. Continuation during shutdown waits for the old process to exit; another cancellation withdraws that wait. Completed continuation records retain their original results when a task execution is ended later.

Automatic notifications may start downstream new work already requested by the user, but cannot continue, pause or cancel an existing task, including through `StartSuper`. New interruptions require new user instructions. After Global restarts, unfinished control operations become `blocked` and are not replayed. Each explicit `/continue TASK_ID`, `/pause TASK_ID` or `/cancel TASK_ID` input is a new operation.

Control records are stored in the session's `session.sqlite3`. If startup requests a control import, stop Global and run `python -m ucagent.runtime.task_store import-controls <session_directory>`, using `<project>/output/default/` or `default/` beneath the configured output root. The command saves `session.before-controls.sqlite3` before converting records atomically. It preserves tasks, workspaces, and budgets and starts no tasks. Restart Global, inspect task status, then explicitly continue. Missing control records require recovery from a verified session backup; do not delete records to bypass deduplication.

Existing Web or standalone workspaces can continue through an exact `source_workspace` or `workspace_id`. Master uses existing relaunch registration and checks DUT, workflow and saved configuration. An unprovable match is rejected; identical DUT names alone are insufficient. Changed source content, preparation options or business configuration cannot reuse stale successful evidence. Ordinary hidden inputs such as `.include/defs.vh` participate in the fingerprint. Changes after queue admission fail preparation explicitly; submit the updated source again. Tasks with the older fingerprint algorithm are not automatically considered compatible under the new algorithm.

Opening Global alone does not resume a paused task. An explicit continuation uses the current user instruction; generic startup text is never an answer to a saved question. Reviews and budget decisions retain their operator controls.

`--exit-on-completion` exits once accepted requests and result notifications have been processed, all tasks tracked by Global are terminal, and no model operation is active. Request or task failures return a nonzero exit code. Paused live tasks must be handled first. Without the option, Global continues waiting for new messages after the tasks finish.

Queued launch declarations are stored as private Master launch material. Configuration reaches the child through an anonymous file descriptor, outside argv and ordinary task JSON. The `private_launch` directory uses mode 0700 and material files use 0600; tasks and execution archives hold references. Back up and restore this material with the database; missing material fails explicitly. History references retain their material; unreferenced material is removed after persistence. When `ContinueSuper` creates a new process, it uses the current Global execution declarations and targeted overrides while preserving task identity and business recovery checks. Running Supers are unaffected.

## DUT Selection and Workspace Preparation

`ListDUTs` performs a bounded scan of the project and additional source roots: at most three subdirectory levels and 2,000 directories, returning up to 200 candidates. It recognizes raw RTL and `<DUT>_RTL` workspaces and does not scan hidden runtime directories. For deeper sources or non-RTL tasks, explicitly provide `dut_name` and `source_workspace`. Paths must be within allowed roots; Global's runtime-state directories cannot be inputs.

For a raw `.v` or `.sv` candidate, the source is the file's containing directory. If you have `Alu/rtl/Alu.sv`, `Alu/include/`, and `Alu/README.md`, selecting only `Alu/rtl` leaves out the headers and requirements. Ask Global to “Verify `Alu` with ToffeeUT using `Alu/` as the source, including `rtl/`, `include/`, and `README.md`” (`dut_name=Alu`, `source_workspace=Alu`).

If the RTL includes `defs.svh` directly, use `source_file="Alu/rtl/Alu.sv"` and `include_dirs=["Alu/include"]`. Add `top` and `filelist` as needed. Without a registered recipe, pass these arguments to `BuildToffeeDUT`. With a [build recipe](15_simulators.en.md#select-and-build-the-dut), put all inputs there and call `BuildToffeeDUT()` without arguments.

`StartSuper` resolves the DUT, workflow and preparation options. A new task normally follows `waiting → preparing → waiting → starting → running → stopped`: after preparation, it returns to the queue. It can show `stopping` during shutdown, `unknown` when the executor's state cannot be confirmed, or `failed` on failure. `task_outcome` and `evidence_status` record business results and evidence separately. Preparation consumes concurrency and profile resources; its progress is visible in the UI. Cancellation terminates preparation commands, and failed preparation does not start Super. On a preparation retry, `ContinueSuper` moves partial files into the old `client_id`'s `preparation/` history before preparing the same workspace. The profile's `preparation_timeout` defaults to 900 seconds (range 1–86400 seconds).

- `toffee-ut:ut` stages raw DUT sources under `<DUT>/`, preserving README, RTL, and include paths. Projects already using this workflow retain their layout. After inventory and scaffolding, `BuildToffeeDUT` uses Picker and the [selected simulator](15_simulators.en.md) to build `{OUT}/dut/<DUT>/`.
- `formal:formal` arranges `<DUT>/` from raw RTL or a workspace's `<DUT>_RTL`, without inheriting unit tests or simulator interfaces. Operators must still configure the necessary EDA tools.
- Workflows without a preparation hook safely copy the specified source directory. For example, select an existing test workspace for incremental unit testing. Copying excludes `.ucagent`, `.git`, virtual environments, and similar state, and rejects out-of-root file symlinks and directory symlinks.

Master saves a separate `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` for each execution, independently of `--log`, `--log-file`, and `--msg-file`. Preparation output and failure details appear in Web Task logs and the Super TUI Console. Use `/api/task/<task_id>/logs?channel=preparation&client_id=<client_id>` to read it, or add `download=true` for the complete file. Retries use a new client directory and preserve the previous log. Global failure notifications include the preparation phase, command exit code, and log location.

For older UnitTest projects, prepare inputs using the [migration notes (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/README.md) and check that `allowed_workflows` permits `toffee-ut:ut`.

## Interfaces and Navigation

Global's TUI centers on conversation, with a sidebar showing Super/Sub, workflows, and execution status. The main conversation shows user input, model messages, and thinking/reasoning text published by the backend. Tool and framework logs, preparation output, operation results such as `global_message: succeeded`, and delivery notices stay out of Messages. Global request failures appear in the separate attention bar; live events remain available in Console/API. Explicit `/help` and other interface commands still render their requested replies. Selecting an Agent opens its detailed messages instead of mixing all child tool output into the main conversation.

Drag the divider between Global conversation and the Agent tree, or use Ctrl-Left/Right or Ctrl-H/L to move it. Widths are clamped when the terminal shrinks so both columns remain visible. Returning from a Super/Sub page preserves the Global split. Sizes are retained within the current TUI instance; reopening starts with the default width.

Super and Sub both use the existing execution TUI: Mission on the left, Messages on the right, Console below, and a bottom status bar, retaining draggable dividers, command history, and name completion. Super shows stages, changed files, tool calls, and the Sub list. Sub shows its workflow, task instructions, status, result, and own messages. Switching pages does not cancel tasks; pages independently retain messages, draft input, history, and pane sizes.

The Agent tree and Sub page titles use `stage-number-stage-name-Sub-number`, such as `2-check_interfaces-1` and `2-check_interfaces-2`. The name comes from the workflow stage `name` at dispatch. The title and the `worker_id` used by tools have different formats. Once a Sub ends and its messages catch up, `Result` is appended once at the end of Messages. Errors and artifacts remain on the left.

Relaunching a Super in place retains Subs from earlier executions in the Agent tree. Historical pages are read-only and read the original execution's message text log when logging was enabled. These records also survive a Master restart; unfinished historical Subs are marked `interrupted`.

On first opening a Super/Sub page, the TUI displays task state already available in the Agent tree; direct attachment first reads saved Master state. Live status refreshes in the background about once per second. Messages and logs poll independently at 0.25-second intervals, while stage clocks still advance every second. Slow status queries do not block initial content, incoming messages, or input. Hidden pages stop polling; reopening retains their content and resumes updates.

Initial loading selects the current Agent and attempt's latest 200 activity and 200 system events. Events are chunks rather than whole messages; display limits and eviction notices still apply. Incremental backlogs drain continuously. Offline pages read enabled message text logs and show the system log location, without replaying an entire execution.

Super/Sub **Messages** shows only that Agent's model exchanges: task/guidance inputs, assistant output, tool calls and returned values. Existing message rendering, tool-result formatting and inline streaming remain in use, preserving headings, colors, indentation, newlines and readable summaries. No message cards, folding or combined tool exchanges are introduced. MCP tool results also follow each tool's existing display rules, retaining readable summaries and hiding internal coordination fields where the tool specifies this instead of displaying a raw dictionary. Actual tool data returned to the model is unchanged; literal JSON strings read from files remain verbatim. External CLIs expose only framework-supplied and client-published exchanges, not their complete private model history. Super no longer includes Sub conversations; Sub views select the exact worker and execution attempt.

The lower **Console** shows system output directly, without HTTP tabs, a System subtitle, or category switching. Tool INFO, emitted DEBUG, ordinary prints, multiline diagnostics, command output and warnings/errors retain their original format. Model terminal echoes are not repeated. HTTP events stay out of Super/Sub Console and Messages; when logging is enabled they still go to the owning Agent's system file.

Console retains scrolling and following. `clear`, or Shift-Right while the output has focus, clears only the display, not files; with input focus, Shift-Right selects text. Explicit commands and responses appear in Console; guidance appears in Messages when delivered. Global's home page retains its conversation and Agent tree; Web keeps its own live views.

| Action | Purpose |
| --- | --- |
| Natural language | Start tasks, ask questions, or describe follow-up work |
| `/agents` | Query Agent status |
| `/open TASK_ID` | Open a specific Super |
| `/pause TASK_ID` | Pause current work while keeping the Super process available |
| `/cancel TASK_ID` | End the current execution and shut down the Super and its Subs |
| `/continue TASK_ID` | Continue the original task with saved progress |
| `/help` | Show Global interface commands |
| `/quit` | Exit the Global host; running tasks follow the Master ownership rules below |
| Ctrl-Q | Return from Global TUI to Console while tasks continue |
| Escape, `/back`, or click `ESC Back` | Return to the parent Agent page; first close help, completion, or Console paging mode |
| Ctrl-Left/Right or Ctrl-H/L | Resize Global columns; resize columns on Super/Sub pages |
| Ctrl-Up/Down or Ctrl-K/J | Resize rows on Super/Sub pages |
| F1 / Ctrl-T | Show shortcuts / choose a theme on Super/Sub pages |

The Super page accepts registered Console commands such as `status` and `task_status`, including `/status` forms. Other plain text becomes supplemental guidance delivered at a safe planning boundary. Guidance from a Sub page goes to its parent Super rather than directly rewriting a running Sub task. A Sub cannot be paused or cancelled independently. Ctrl-C on its parent Super pauses the entire Super, including its Subs; resume through Global with `ContinueSuper` or enter `loop` on the parent page. To end the whole execution, return to Global and enter `/cancel TASK_ID` or ask Global to call `CancelSuper`.

## Viewing from Another Terminal

ListAgents provides the session directory: `<project>/output/default/`, or `<multi.global.policy.root>/default/` with a custom root.

```bash
ucagent attach /absolute/path/to/session_dir --agent task-000001
```

Attach connects to an existing instance without creating an Agent or rerunning a workflow. Closing the viewer does not stop tasks. Saved read-only status and messages remain viewable after task completion while Master is available; if Master is offline, reopen the project manager first.

Same-root local Master discovery and verified local process execution are supported. Closing Global detaches from an existing external Master. When Global owns the Master, it ends referenced task executions and saves progress before closing. Reopening uses the same management space. Remote automatic discovery and managed-workflow container execution are not enabled. Global workspace and process isolation alone are not an OS sandbox; see [Workflow Configuration](../03_develop/03_workflow.md#docker-sandbox-for-ucagent-verification-processes) for the optional Docker sandbox for UCAgent verification processes.

## Global Tools

| Tool | Purpose |
| --- | --- |
| ListDUTs | Query DUT names and raw or prepared source paths |
| ListWorkflows / ListLaunchProfiles | Query the workflow catalog and launch profiles |
| StartSuper | Prefer a compatible existing task; otherwise prepare a new task asynchronously, returning `task_id` |
| ListAgents / AgentStatus | Page through task summaries or read one task’s current details and artifacts |
| AgentHistory | Page through execution/Sub history or select details by client_id and worker_id |
| MessageSuper | Deliver supplemental guidance to an active Super |
| ContinueSuper | Continue the original task; recover its process automatically when needed |
| PauseSuper | Stop or pause current work while keeping the Super available |
| CancelSuper | End the current execution and shut down the Super and its Subs, retaining files and history |
| ReadAgentArtifact | Read accepted artifacts within size limits and recheck file digests |

Use `dut_name` and `source_workspace` from `AgentStatus` to continue working on “the same DUT.” Different workflows can prepare independently from the same source files without inheriting the entire previous task directory. Completion results enter Global's conversation automatically without model polling. See [Workflow Handoff](12_workflow_handoff.en.md#artifact-handoff) to pass accepted artifacts explicitly.

## Acceptance and History

After Super exits, Master verifies a zero exit code, the final exit heartbeat, the run receipt, and task/workspace/execution identity. It also verifies completed stages and artifact digests. Stages follow the workflow's completion and allowed-skip rules; its Checkers determine business correctness. When the workflow declares outputs, those exact files must pass acceptance. Otherwise, the runtime collects regular files with valid artifact paths from the workflow output directory.

`ReadAgentArtifact` reads the first 64 KiB by default and returns UTF-8 text; `max_bytes` can be at most 1 MiB. Acceptance copies artifacts into an execution history snapshot. Later edits in the business workspace do not change the accepted version. Reads and downstream input copies recheck snapshot digests.

When Web deletes a task, Global sends one notification, closes that reference and continues tracking other tasks. Execution history remains available through the Master task-history endpoint.

The session retains all pending messages and the latest 20 terminal turns. The last assistant reply per turn has a 2000-character recovery limit with explicit truncation, independent of logging. Older terminal turns retain only identity, request association and delivery deduplication under `inbox_history/`, without input/reply bodies. A backlog of 1000 pending messages rejects further admission without dropping accepted work. Master commits changed management records to SQLite and does not load the full history on restart. See [Development Architecture](../03_develop/12_multi_agent_architecture.en.md).

### State and Evidence Index

| Location relative to the project | Purpose and boundary |
| --- | --- |
| `.ucagent/master_db/management.sqlite3` | Shared task/workspace records; process liveness is probed separately |
| `output/default/session.json` / `session.sqlite3` | Identity manifest, indexed references, request associations and notification cursors; no task scheduler |
| Session `inbox.json` | Bounded conversation recovery and pending input; not success evidence |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` | New-workspace preparation log |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/` | Accepted artifacts and execution log files; indexed execution state lives in management.sqlite3 |
| Execution history `accepted/` | Accepted receipt and artifact snapshot |
| `.ucagent/ucagent_info.json` inside the business workspace | Unified task progress: stages, batches, Super budgets, pending decisions and guidance (default filename) |
| `<multi.global.policy.root>/<task_id>/workspace/` by default for new tasks | Relaunch uses the business workspace path recorded in Master |

`task_id` identifies the business task, `workspace_id` the workspace, and `client_id` one Super execution. `attempt` counts attempts within one Sub rather than identifying a Super execution. The actual `worker_id` follows `stage-NNN-<stage-name>-sub-NNN`; see the [Sub delegation contract](11_multi_agent.en.md#planning-continuous-execution-and-acceptance).

After a Master crash, interrupted preparation becomes explicitly failed with partial assets preserved. Unknown exit codes cannot produce accepted success; unknown executor status keeps the workspace reserved. New processes do not reset budgets or approve pending questions/reviews. Correlate diagnostics by `task_id/client_id`; see [Troubleshooting](14_troubleshooting.en.md). Restricted `connection.json` contains credentials and must not be copied into issue reports.

### Local Message and Log Archives

Output persistence uses `--log`, `--log-file PATH`, and `--msg-file PATH`. Any of these enables both system and message text logs. Without them, output remains in bounded live buffers; task state, evidence, checkpoints and bounded conversation recovery remain persistent.

Global defaults to `log/global/ucagent-log.log` and `log/global/ucagent-msg.log` under the project directory. Explicit relative log paths also resolve against the project root. Custom paths apply exactly to the top-level channel; an unspecified channel uses its default. Paths resolve absolutely before child launch and derive from each channel's directory and filename. The adjacent `agents/` tree is reserved for output; DUT preparation excludes it along with the two top-level files and their rotations:

```text
log/global/
  ucagent-log.log
  ucagent-msg.log
  agents/<run_id>/super/<task_id>/<client_id>/
    ucagent-log.log
    ucagent-msg.log
    sub/worker-<encoded_worker_id>/attempt-<N>/
      ucagent-log.log
      ucagent-msg.log
```

Each Super execution and Sub attempt has separate files; parents do not copy child bodies. Private MCP traffic belongs to its Sub, shared services to their host. HTTP uses system files; raw output has no separate full archive. Both multi channels rotate at 10 MiB with five backups. Completed execution directories remain; this is not a project-wide quota or automatic expiry policy.

Live buffers retain up to 10000 events and roughly 1 MiB of text per category, truncating oversized display records. CMD `GET /api/events` still supports actor-scoped live pagination. There is no structured replay after process exit; executions without logging explicitly report unavailable output history. Logs cover framework-captured or backend-published content, not external CLIs' private model history.

Master `GET /api/task/{task_id}/logs?client_id=...&channel=messages` reads the message tail; `channel=system` selects system logs. Use `worker_id` and `worker_attempt` for a Sub, `backup=0..5` for a rotation, and `download=true` to download it. Task logs default to the Super's two text files and its separate preparation log. Offline TUI pages show recent message text and the system log location, without fabricating structured events from plain text.

Managed process capture keeps bounded startup diagnostics. Multi CLI execution consumes pipes without another permanent stdout/stderr transcript. Temporary Web Console capture is bounded and removed on exit. Preparation/compilation logs and external CLI-owned history retain their own policies. Existing logs and old event files are not automatically deleted.

## Pending Tasks and Interface Recovery

Global retains its conversation, Agent tree, and input layout. The top summarizes running and pending tasks, the tree shows specific pause categories, and the bottom indicates which Super to open. Each status change generates only one notification.

Super retains the Mission / Messages / Console layout and adds an execution status card above Messages. When paused, it expands the reason, current planning consumption, and applicable actions. Details distinguish Agent reports, runtime condition checks, and actual call evidence. The budget dialog shows explicit increments that take effect only on submission. Human review keeps its existing approval and version checks.

Sub shows only its assigned stages, own tool statistics, tool-result bodies, and own Console. After an attempt ends, it indicates that Super is handling the task and offers a direct link to the parent. Text entered in Sub's input box is guidance for Super.

Sub lists and history pages sort by stage, execution start time, and Sub sequence; earlier executions are marked `previous run`. Normal task termination waits for Subs to drain and saves final presentation snapshots. Global, Super, and Sub retain their content with updated status; ended details become read-only and their clocks stop. Full presentation snapshots are also saved periodically during execution. After an abnormal exit, pages show the last saved content and explicitly indicate that the final snapshot is unavailable. Completed Subs retain their results; unfinished Subs show `cancelled` or `interrupted` according to the task outcome. Presentation snapshots do not replace acceptance evidence, and message history still follows the logging settings.

Use `ContinueSuper` or `/continue TASK_ID` for ordinary continuation. User replies go in `message`; budget additions and formal reviews still use the Super operator controls. A blocked result explains the required next action. If Global itself exits while continuation is pending, a fresh continuation request resumes the follow-up. See [Multi-Agent Pausing and Recovery](11_multi_agent.md#issue-categories-pausing-and-recovery) for operator controls.

Explicit revalidation of accepted stages remains an operator action through Master `/api/relaunch`, with the current `expected_client_id`, `force_stage_index` and new `instruction`; ordinary continuation does not select a stage.


## Long Runs and History Queries

The Global tree displays at most 50 task summaries per page. Use the controls below the tree or `/next`, `/previous`, and `/first`; normal refreshes consume a change cursor. The Super page has history pagination in its Sub tree, also available through `/workers-next`, `/workers-previous`, and `/workers-first`. Hidden detail pages stop polling. Even if a page was released, drafts and display positions can still be restored within the same TUI session. Input history retains 100 entries.

`ListAgents(after="", limit=50)` returns `cursor` and `has_more` with at most 100 results per call. `AgentHistory(task_id=..., kind="executions")` pages through executions; `kind="workers"` selects Sub history. It defaults to 20 rows per page and allows up to 100. Supply `client_id` to select an execution; with `kind="workers"`, also supply `worker_id` to read an exact archived Sub result. Task summaries contain the fields needed for current navigation.

Existing management data requires explicit offline import. See [Multi-Agent architecture](../03_develop/12_multi_agent_architecture.en.md#history-storage-and-resource-bounds) for commands and limits. Archiving does not reset request budgets, notification deduplication or acceptance requirements.


### Agent status and process lifetime

Global trees, Super pages and Sub pages share one primary `status` vocabulary. Queued work uses
`queued`, while Master retains process `waiting`. For a live Super,
`status` follows execution (`idle`, `running`, `pausing`, `paused`, `waiting_human`, `handoff`,
`completed`, `failed`); it does not simply repeat process `running`. Startup, shutdown and terminal
process facts take precedence over stale execution snapshots. Process state remains separate in
`process_status`, and evidence acceptance remains in `evidence_status`.

An operator pause is `paused`; a missing input, review, environment prerequisite or exhausted budget
is `waiting_human`. Global attention counts use the same `waiting_human` key. The Super workflow
scheduler owns execution facts; Runtime projects `waiting_plan` to `idle` and `needs_attention` to
`waiting_human` instead of maintaining separate interpretations in each view.
Ending a planning call after submitting a plan is normal scheduling, not a workflow pause; read-only
chat also preserves workflow state. Global confirms new pause notifications with the live instance
before requesting user intervention, so an older heartbeat cannot undo an observed resume.
Automatic notifications are labeled as runtime events. Model history includes only earlier turns,
excluding later queued user instructions.

Sub `status` maps submission to `validating` and retains `verified` after validation, displayed as **Verified**; its detailed
`state` retains `submitted` or `verified`. Sub `needs_attention` remains distinct: it requests Super
intervention, which may be automatic, rather than necessarily requiring a human. A completed Sub does
not prove that the parent stage or whole task passed.
Super `completed` is displayed as **Execution complete**. Only the Master's `task_outcome=succeeded` and
`evidence_status=accepted` establish task success. Control-operation `succeeded` merely acknowledges
the action; pause and shutdown can still be draining. Replaying an old pause does not pause a resumed
execution again, and a new pause withdraws any pending continuation.

Successful results are separate from presentation and tracing warnings. A final display capture or
Sub trace export failure does not turn accepted `succeeded` / `verified` results into `failed`;
trees show the warning count and details show its cause. Failed display capture retains the last
valid snapshot and marks incomplete final presentation, while final heartbeats and acceptance continue.
Progress persistence, artifact validation, execution teardown, result reporting and final heartbeat
failures still block acceptance. Completing every stage does not replace formal Sub result submission.
Failure diagnostics identify the failing step rather than using `mission_completed` as the error.
