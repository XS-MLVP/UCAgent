
# Global Agent: Persistent Conversation and Workflow Sessions

Global is the workflow orchestration session for a management root. Use it to browse the catalog, submit tasks, follow progress and arrange handoffs.

Each task selects Single or Multi independently. `StartWorkflowTask` defaults to `agent_mode="multi"` and accepts `agent_mode="single"`. See [Task lifecycle](00_lifecycle.md) for pause, resume and acceptance.

Start `ucagent global` in a terminal. `--single` / `--multi` and Make’s `GLOBAL_AGENT_MODE` select only the first workflow, defaulting to Multi. The session can start idle and subsequent requests choose their own modes. `--backend` and `GLOBAL_BACKEND` select the Global backend alone. Use `common.agent` for shared defaults and [role settings](11_multi_agent.md#configuration-scopes-and-precedence) for individual executors.

## Startup and Input

Follow the [installation guide](../01_start/00_installation.md) for the PyPI release and simulator tools, and configure a model in OpenCode. Put the RTL, its dependencies, and the specification in your project. For a first run, use the [normal-mode DUT example](../01_start/02_normal_mode.md#21-prepare-the-dut) to create `Adder/Adder.v` and `Adder/README.md`.

From the project directory containing `Adder/`, start Global:

Use `ucagent global --message "List tasks" --once` to exit after one turn. `ucagent global --start Adder --once` exits after Master confirms submission. The task continues under Master. Use `--exit-on-completion` to wait for task completion and result delivery.

```bash
ucagent global --backend opencode --ui tui --log
```

By default this creates or opens the [task workspace](15_workspaces.md) under `./workspace`. Start by asking:

> Which workflows are available in this project? List the inputs and deliverables for each one. Do not start a task yet.

When submitting a task, specify your goal, input directory and application. For example, to run unit verification with ToffeeUT, prepare the [simulation tools](../01_start/00_installation.md#4-rtl-builds-and-simulation) and [tutorial inputs](../01_start/first_verification.md#adder-input). Put `Adder/` in the launch directory and enter:

> Use ToffeeUT to verify Adder/ in the launch directory. Run tests against the requirements in README.md. Tell me where the report is and which requirements remain unverified.

With an explicit DUT and workflow, Global can submit the first task immediately. Omit `--single` to use Multi for that task.

```bash
ucagent global --root workspace --dut Adder --app toffee-ut:ut --start Adder --single --ui tui
```

`--message` supplies instructions for that task or starts a conversation when no workflow is selected. Global normally waits for further requests. `--exit-on-completion` exits after the results have been checked and the final response delivered. A failed task yields a nonzero exit code.

In a source checkout use `make global GLOBAL_BACKEND=opencode`. `GLOBAL_DUT` names the module and `GLOBAL_TASK_WORKFLOW` selects the initial workflow. `GLOBAL_SOURCE` supplies the exact input directory passed to `--start`. It defaults to a directory named after the DUT directly under the launch directory. From the repository root, use `make global GLOBAL_DUT=Adder GLOBAL_SOURCE=examples/Adder GLOBAL_TASK_WORKFLOW=toffee-ut:ut`. `GLOBAL_WORKFLOW` limits the session catalog. Use `GLOBAL_UI='--ui console'` for Console and `WORKSPACE=workspace_B` for another project. `make global_help` lists the other options.

Global asks Master to prepare and execute the task; select the task in the sidebar to follow progress. ToffeeUT reports and run evidence live under `ut_project/` in that workspace (see [Result Analysis](../01_start/06_summary.md)), while other ToffeeUT workflows and existing-project steps are covered in the [ToffeeUT user guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md). For direct CLI submission or Make in a source checkout, see [Multi-Agent Startup](11_multi_agent.md).

For a new unit-verification request without a named workflow, Global picks `toffee-ut:ut` when available, whereas existing tasks keep their original workflows. Unless you ask for a separate task, Global reuses a single compatible task (or asks you to pick when several match). Source directories must reside inside the project or a configured source root.

## How do I follow up on a task?

1. **Find it.** Select the task in the Agents tree, or enter `/agents` and then `/open task-1` with the actual ID to inspect the task's current stage. Press `Esc` to return.
2. **Add instructions.** Give Global the task ID and new requirements. For a paused task, explicitly ask it to continue or enter `/continue task-1`. Handle review and budget requests [on the Super page](11_multi_agent.md#issue-categories-pausing-and-recovery).
3. **Check results.** Ask whether the task passed acceptance, where its delivered files are, and what remains unresolved. Use [acceptance and history](#acceptance-and-history) to identify the execution that produced each file.

To start another task, explicitly ask for a “new independent task”; specify an ID when several compatible tasks exist. To pass delivered files to another workflow, see [workflow handoff](12_workflow_handoff.md).

## Configuring the Workflow Catalog

Global lists discovered workflows by default. Configure policy only when you need to restrict the catalog or concurrency; the example below limits the catalog to `toffee-ut:ut`.

```yaml
management:
  workspace_roots: []
  resources: {simulator: 1}
  max_parallel_supers: 10
  max_runs_per_request: 30
  catalog:
    application_selectors: []
    allowed_workflows: [toffee-ut:ut]
  target_configs: {}
  profiles:
    standard:
      super:
        agent: {}
        delegation: {max_parallel_subs: 2}
        execution: {embed_tools: auto}
      max_attempts: 2
      preparation_timeout: 900
      resources: [simulator]
global:
  policy:
    max_parallel_supers: 2
    max_runs_per_request: 12
```

- `management.catalog.allowed_workflows` applies to both Web and Global. `global.policy.allowed_workflows` can narrow the session further. An empty list adds no restriction. Disjoint nonempty lists yield an empty catalog.
- `management` sets root ceilings. `global.policy` can only reduce session Super concurrency and starts per request. This example allows two concurrent Supers and twelve starts per request. Single launches also count toward the request budget.
- Both modes use the profile’s `task`, resources and retry settings. Single applies `single` and Multi applies `super`. Direct CLI Multi uses an empty profile with a default failure limit of 2. The bundled `standard` sets 10 and the example explicitly sets 2.
- Startup discovers installed plugins, repository plugins, and plugins in `plugin.search_paths`. `management.catalog.application_selectors` can explicitly select sources and resolve name conflicts. Catalog discovery imports plugin declarations without activating business tools or stages; configure only trusted plugin paths. One plugin's loading failure does not prevent using others.
- The catalog uses `application-ID:workflow-name` references and lists purposes, inputs, outputs, preparation parameters, and reasons for unavailability. The UCAgent wheel bundles ToffeeUT; plugins such as Formal must be installed or available in configured search paths. Restart Global after adding plugins to discover them.
- A profile uses `super.agent` for execution overrides, `super.delegation` for scheduling and `super.execution` for launch behavior. Omitted fields inherit. See [configuration scopes](11_multi_agent.md#configuration-scopes-and-precedence).
- Operators define `management.profiles`. Global selects a profile name rather than supplying arbitrary shell commands, argv, or configuration overrides. Catalog queries do not return secret profile values.
- Global selects the first declared task file from `management.target_configs[workflow]`, the profile's `config`, `management.task_config` and the bound project file. With `--start SOURCE`, `--output`, `--skills`, `--no-skills` and `--skill-path` apply to that initial task.
- With `super.execution.embed_tools: auto`, the backend determines whether to enable embedding tools. Set `"off"` to disable them. MCP uses a dynamically allocated local port when required.
- By default, each Global session can prepare or run up to 10 Supers at once. Set `management.max_parallel_supers` to adjust this limit. A profile's `super.delegation.max_parallel_subs` limits Subs for that Super.
- Profile `resources` consume capacity of the same name. For example, a simulator capacity of 1 serializes Single and Multi tasks requesting it.
- `max_runs_per_request` limits launches for one user request and subsequent launches triggered by its results; retries also consume this budget. `max_attempts` permits the initial execution plus retries up to that total in a failure sequence. Operator cancellation and reconnecting do not count as failures. Reconnecting does not consume launch budget; relaunch does not erase previous failure consumption.
- The management root defaults to `workspace/` under the launch directory. Use `--root DIR` on the CLI or `WORKSPACE` with Make. It stores runtime state separately from DUT sources. Source discovery searches the management root and the initial launch directory. A nonempty `management.workspace_roots` replaces the additional roots. Relative paths resolve against the management root.
- Global reopens the session at `global/.ucagent/`. Master owns task identities and accepted evidence across conversations.

### Default Session, Continuation, and Automatic Exit

Reopening Global restores task references, request states, and recent user/assistant messages. Any interrupted model call is marked `interrupted` without replaying its tool calls (full backend-private model memory is not guaranteed to survive). One Master owns each management database, and one Global controller owns each management root.

Enter `q` on Global home to return to Console. Enter `q` in the launching Console to close this controller and stop automatic follow-up. The terminal lists visible running Singles and Supers. Accepted tasks continue. Leaving an attached Console only disconnects that client.

**Offline notifications** cover stage issues, requests for input and their outcomes. Managed tasks save these facts locally until Master acknowledges durable storage. Master deduplicates them by execution and event and records exit and verification results. While Global is offline, Super can schedule authorized work. Decisions that need approval still wait. Use Web or attach to the task to intervene.

Reopen Global on the same root without repeating the first task’s `--start` and `--dut`. Global reconciles current state first, then collects important changes for linked tasks within current permissions and advances its cursor after saving the inbox. Expired requests and previous executions are informational only. Check interrupted turns before issuing fresh instructions. Ordinary output stays in task history. Deleting the task removes its Master notification records.

**Message priority.** Global handles user messages in submission order. When the current model turn ends, user messages take priority over queued notifications, including after a restart. Global can process input while Master synchronizes task state. Task queries and controls still require an available Master.

After a bulk pause or cancellation, check the Agents tree for individual states. The Console groups routine pauses and cancellations by status without calling the model for each task. Requests for input, stage issues, renewed interruptions after a continuation and verification results requiring follow-up still receive individual attention. Process exit alone never proves acceptance.

Use `--name Adder`, `GLOBAL_TASK_NAME=Adder` or `StartWorkflowTask(task_name="Adder", …)` to set a custom name. A new name starts independent work, and a repeated name resumes compatible work. An occupied name with a conflicting task identity is rejected. Without a name, Global uses its standard reuse rules. Use the ID from `ListAgents` to control the task. See [Task Workspaces](15_workspaces.md) for directory naming.

Tasks are visible within the authorized catalog and source roots. `AgentStatus(task_id, view="message")` or `view="console"` returns up to 8,192 recent characters. Only Single and Multi tasks linked to this session and request count toward its budget, result notifications and automatic exit. Viewing a manual task does not grant the model control.

- **Service ports**: Local Supers bind OS-assigned automatic ports and report them to Master (relaunching allocates new automatic ports; explicit ports bind as configured and fail on conflicts).

Task control tools divide responsibilities clearly:

- **Continuation and reuse**. Use `ContinueWorkflowTask` for a live Super or a Single. Use `ResumeWorkflowTask` for an exited Super. A completed Super requires an explicit `force_stage_index`. Pass replies or guidance in `message`. `StartWorkflowTask` follows the same continuation path when it finds a single compatible unfinished task, or reuses accepted results; multiple matches require an explicit `task_id` or `workspace_id`, and a new task is created only when none match or `independent=true` is requested.
- **Control status and pausing/cancelling (`PauseWorkflowTask` / `CancelWorkflowTask` / `MessageWorkflowTask`)**: Continuation returns `pending`, `succeeded`, `blocked`, or `cancelled` for the control action itself while Global tracks startup and recovery automatically. `PauseWorkflowTask` interrupts active work (interrupting live Subs rather than freezing them) while keeping the Single or Super alive; it applies only to running tasks between startup and shutdown (queued or preparing tasks must finish starting or be cancelled, and unavailable pauses report their state instead of converting into cancellation or relaunch). `CancelWorkflowTask` shuts down the Single or the Super and its Subs while keeping files and history (use only for explicit “end”, “cancel”, or “terminate” requests). Mixed instructions split per task (“stop A, end B” runs `PauseWorkflowTask(A)` and `CancelWorkflowTask(B)`), while `MessageWorkflowTask` delivers guidance without resuming execution.
- **Request budgets and deduplication**: One user request can track multiple workflow tasks under `request_id` for attribution and launch budgets, deduplicating continue/pause/cancel actions by message, task, and action (replays return the recorded result; after cancellation, a fresh explicit instruction can continue the task even within the same request without resetting budgets or failure counts). Wait for Super shutdown to finish before requesting a restart, and completed continuation records keep their original results even if the task is ended later.
- **Automatic notifications**: Notifications may kick off downstream new tasks already requested by the user, but never continue, pause, or cancel existing tasks (even via `StartWorkflowTask`); new interruptions require fresh user instructions. After a Global restart, unfinished control actions become `blocked` instead of replaying, while each `/continue TASK_ID`, `/resume TASK_ID`, `/pause TASK_ID`, or `/stop TASK_ID` command starts a new action.

Global stores control records in `session.sqlite3`. If a control reference is invalid or `inbox_sequence.json` is missing from an existing inbox, stop Global and restore the complete session from a verified backup. Keep the session files together to preserve message IDs and prevent duplicate delivery.

Reuse requires a matching session, mode, DUT, workflow, applications and plugins, source fingerprint, preparation settings, business configuration and accepted inputs. Hidden files participate in the fingerprint. Resubmit changed inputs.

Opening Global alone does not resume a paused task. An explicit continuation uses the current user instruction; generic startup text is never an answer to a saved question. Reviews and budget decisions retain their operator controls.

`--exit-on-completion` waits until accepted requests and result notifications have finished processing, all linked tasks are terminal, and Global has no active model operation, then selects an exit code from request-processing and task outcomes. A Sub submission or one Super finishing does not directly exit Global. Without the flag, Global keeps waiting for user messages; paused live tasks must first be handled through their recovery actions.

Queued launch declarations are stored as private Master launch material. Configuration reaches the child through an anonymous file descriptor, outside argv and ordinary task JSON. The `private_launch` directory uses mode 0700 and material files use 0600; tasks and execution archives hold references. Back up and restore this material with the database; missing material fails explicitly. History references retain their material; unreferenced material is removed after persistence. Master inherits the Super’s last effective settings and applies only explicitly requested adjustable changes.

## DUT Selection and Workspace Preparation

`ListDUTs` performs a bounded scan of the management root and additional source roots (up to 3 subdirectory levels, 2,000 directories, and 200 candidates), detecting raw RTL and `<DUT>_RTL` workspaces while skipping hidden runtime directories. For deeper trees or non-RTL tasks, pass `dut_name` and `source_workspace` explicitly (paths must fall within allowed roots, excluding Global's runtime-state directories).

`StartWorkflowTask` resolves the DUT, workflow, and preparation options:

- **Lifecycle and timeouts**: Process states progress through `waiting → preparing → starting → running → stopped/failed`, while `task_outcome` and `evidence_status` track business results and accepted evidence. Preparation counts against execution/resource capacity (default `preparation_timeout` is 900 seconds) and displays progress in the UI; cancelling aborts preparation commands, and failed preparation prevents Super startup (`ResumeWorkflowTask` for a Super saves partial files in the prior client's `preparation/` history before retrying the same task/workspace).
- **Workflow preparation behavior**: `toffee-ut:ut` stages raw DUT files under `<DUT>/` while keeping README, RTL, and include paths intact (retaining layout for existing ToffeeUT projects and recognizing root-level `<DUT>.v/.sv` and README in flat workspaces), then `BuildToffeeDUT` invokes Picker/Verilator to build `{OUT}/dut/<DUT>/`. `formal:formal` prepares `<DUT>/` from raw RTL or `<DUT>_RTL` without UT tests or simulator wrappers (operators still configure required EDA tools). Workflows without a preparation hook copy the source directory safely (excluding `.ucagent`, `.git`, virtual environments, and out-of-root symlinks—for example, incremental UT should point to an existing test workspace).
- **Preparation logs**: Master writes `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` for each run independently of `--log`, `--log-file`, and `--msg-file`. View preparation output in Web Task logs, Super TUI Console, or via `/api/task/<task_id>/logs?channel=preparation&client_id=<client_id>` (append `download=true` for the full file). Retries allocate a new client directory while preserving old logs, and Global failure notifications include the preparation phase, exit code, and log path.

## Terminal Interface and Navigation

Global sessions are terminal-only. They do not support `--ui web`, `--web-terminal` or `terminal_api_start`. `ucagent attach` connects to the local controller or browses the saved task tree after normal shutdown. A forced exit may leave only the initial snapshot and partial output. Web Master lists same-root Singles and Supers and provides access to Subs through their Super.

Global's TUI centers on conversation, with a sidebar showing Single, Super and Sub, workflows, and execution status. The main conversation shows user input, model messages, and thinking/reasoning text published by the backend. Tool and framework logs, preparation output, operation results such as `global_message: succeeded`, and delivery notices stay out of Messages. Global request failures appear in the separate attention bar; live events remain available in Console/API. Explicit `/help` and other interface commands still render their requested replies. Selecting an Agent opens its detailed messages instead of mixing all child tool output into the main conversation.

Drag the divider between the conversation and Agent tree—or use Ctrl-Left/Right or Ctrl-H/L—to resize panes (widths clamp on small terminals so both columns stay visible). Split sizes persist within the current TUI session when switching views and reset on restart.

Use **Super and Sub detail pages** to track progress and debug issues: Super's left Mission panel lists stages, changed files, tool calls, and Subs, and opening a Sub shows its instructions, status, and results (tasks keep running as you switch pages, and each page preserves drafts, messages, and pane sizes). Tree entries and Sub titles use `number-English_stage_name` (such as `1-parse_specification`, `2-check_interfaces`, or the delegated leaf name for nested stages). Once a Sub ends and replay catches up, `Result` appends once at the bottom of Messages while errors and artifacts stay on the left. Relaunching a Super in place preserves earlier Subs in the tree as read-only history (showing their message text logs when logging was enabled, surviving Master restarts with unfinished historical Subs marked `interrupted`).

Polling and panel rendering work as follows:

On first opening a Super/Sub page, the TUI displays task state already available in the Agent tree; direct attachment first reads saved Master state. Live status refreshes in the background about once per second. Messages and logs poll independently at 0.25-second intervals, while stage clocks still advance every second. Slow status queries do not block initial content, incoming messages, or input. Hidden pages stop polling; reopening retains their content and resumes updates.

The first page contains up to 200 chunks each for Message and Console for the selected actor and attempt. Backlogs drain incrementally. The UI indicates eviction or truncation. Archived views use retained events and indicate missing transcripts.

Super/Sub **Messages** shows only that Agent's model exchanges: task/guidance inputs, assistant output, tool calls and returned values. Existing message rendering, tool-result formatting and inline streaming remain in use, preserving headings, colors, indentation, newlines and readable summaries. No message cards, folding or combined tool exchanges are introduced. MCP tool results also follow each tool's existing display rules, retaining readable summaries and hiding internal coordination fields where the tool specifies this instead of displaying a raw dictionary. Actual tool data returned to the model is unchanged; literal JSON strings read from files remain verbatim. External CLIs expose only framework-supplied and client-published exchanges, not their complete private model history. Super no longer includes Sub conversations; Sub views select the exact `sub_id` and `sub_attempt`.

The lower **Console** shows system output directly, without HTTP tabs, a System subtitle, or category switching. Tool INFO, emitted DEBUG, ordinary prints, multiline diagnostics, command output and warnings/errors retain their original format. Model terminal echoes are not repeated. HTTP events stay out of Super/Sub Console and Messages; when logging is enabled they still go to the owning Agent's system file.

Console retains scrolling and following. `clear` / Shift-Right clears only the display, not files. Explicit commands and responses appear in Console; guidance appears in Messages when delivered. The Global TUI home screen displays the orchestration conversation and Agent tree.

| Action | Purpose |
| --- | --- |
| Natural language | Start tasks, ask questions, or describe follow-up work |
| `/agents` | Query Agent status |
| `/open TASK_ID` | Open a specific Single or Super |
| `/pause TASK_ID` | Pause work and keep the Single or Super process running |
| `/stop TASK_ID` | End the current execution and shut down the Single or the Super and its Subs. Keep the task and history. |
| `/continue TASK_ID` | Continue a live Super or a Single |
| `/resume TASK_ID [options]` | Restart an exited Super. See [restart rules](00_lifecycle.md#super-resume) |
| `/help` | Show Global interface commands |
| `q`, `quit`, `exit` or `Ctrl+Q` | Leave the view. Commands also accept a leading `/`. A detail page returns to its parent. |
| Escape or `/back` | Return to the parent Agent page; first close help, completion, or Console paging mode |
| Ctrl-Left/Right or Ctrl-H/L | Resize Global columns; resize columns on Super/Sub pages |
| Ctrl-Up/Down or Ctrl-K/J | Resize rows on Super/Sub pages |
| F1 / Ctrl-T | Show shortcuts / choose a theme on Super/Sub pages |

`Ctrl+C` cancels only the active foreground operation of this session. On Global home this means a conversation turn you submitted here. Use `/open TASK_ID` before running `loop` in a workflow. For recovery, follow the status card's `/resume`, `/reply` or `/budget` instructions.

The Super page accepts registered Console commands such as `status` and `task_status` (including `/status` forms), while plain text becomes supplemental guidance delivered at a safe planning boundary (guidance entered on a Sub page goes to its parent Super rather than rewriting a running Sub). To pause the current Super, enter `pause` on its page or `/pause TASK_ID` on Global home. Pause or cancel individual Subs from their parent Super page.

## Viewing from Another Terminal

Use `attach TASK --root DIR` or `attach --path TASK_DIR` for Single or Super. Use `attach --path ROOT` for the Global view. Copy task and Sub IDs from the Agent tree.

```bash
ucagent attach --path workspace/task-1@Adder@toffee-ut@ut
ucagent attach --path workspace
ucagent attach task-1 --root workspace
ucagent attach task-1 --root workspace --sub stage-001-prepare-sub-001
```

Closing the attached TUI leaves the controller running. Use `--execution CLIENT_ID` to select a saved managed execution. Add `--sub SUB_ID --attempt 2` to select a specific Sub attempt. Attempts start at 1. Global limits the visible tasks to its workflow catalog and source roots.

One Master owns each root. Closing Global leaves queueing, execution and verification with Master. Reopening Global restores associations. Discovery is local to the host and orchestrated tasks use local processes.

## Global Tools

| Tool | Purpose |
| --- | --- |
| ListDUTs | Query DUT names and raw or prepared source paths |
| ListWorkflows / ListLaunchProfiles | Query the workflow catalog and launch profiles |
| StartWorkflowTask | Prefer a compatible existing task; otherwise prepare a new task asynchronously, returning `task_id` |
| ListAgents / AgentStatus | Page through task summaries or read one task’s current details and artifacts |
| AgentHistory | Page through execution/Sub history or select details by client_id and sub_id |
| MessageWorkflowTask | Deliver supplemental guidance to an active Single or Super |
| ContinueWorkflowTask | Continue a live Super or a Single |
| ResumeWorkflowTask | Restart an exited Super with optional settings and a starting stage |
| PauseWorkflowTask | Stop or pause current work while keeping the Single or Super available |
| CancelWorkflowTask | End the current execution and shut down the Single or the Super and its Subs, retaining files and history |
| ReadAgentArtifact | Read accepted artifacts within size limits and recheck file digests |

Completion results include `dut_name` and `source_workspace` so follow-up tasks for “the same DUT” can reuse them explicitly. By default, different workflows prepare independently from the original source files rather than taking the entire previous task directory as input. Results flow back into Global's conversation automatically without repeated status polling. To chain workflows, Global waits until upstream artifacts pass acceptance before launching the downstream task, copying accepted files identified by `task_id`, `client_id`, and `path` into the target `inputs/` directory.

## Acceptance and History

A Single or Multi task succeeds when it exits cleanly with a valid run receipt, matching task/workspace/client identities, completed stages, and verified output files and digests (stage results follow the workflow's completion and allowed-skip semantics, Checkers judge business correctness, and Global cannot declare success early in a text reply).

`ReadAgentArtifact` returns up to 64 KiB by default (with a 1 MiB cap). Upon acceptance, artifacts are copied into a read-only historical snapshot so subsequent edits in the business workspace never alter the accepted version; both reads and downstream input copies re-verify snapshot digests.

Permanent deletion clears the task's workspace and execution history from Master. Global emits one notification, drops the reference and keeps tracking other tasks. Use `/stop TASK_ID` to end execution and retain history.

Each session preserves all pending messages plus the latest 20 terminal turns (storing up to 2,000 characters of each turn's final assistant reply with explicit truncation for restart recovery, regardless of logging flags). Older terminal turns retain only IDs, request links, and delivery deduplication records under `inbox_history/` without message bodies, and a queue backlog of 1,000 pending messages rejects new admissions without dropping accepted work. Master commits changes atomically in SQLite and reloads from the last committed state on restart; see [Development Architecture](../03_develop/12_multi_agent_architecture.md).

### State and Evidence Index

| Location relative to the management root | Purpose and boundary |
| --- | --- |
| `.ucagent/master_db/management.sqlite3` | Shared task/workspace records; process liveness is probed separately |
| `global/.ucagent/session.json` / `session.sqlite3` | Identity manifest, indexed references, request associations and notification cursors; no task scheduler |
| Session `inbox.json` | Bounded conversation recovery and pending input; not success evidence |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` | New-workspace preparation log |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/` | Accepted artifacts and execution log files; indexed execution state lives in management.sqlite3 |
| Execution history `accepted/` | Accepted receipt and artifact snapshot |
| `task-<N>@<DUT>@<app>@<workflow>[@<name>]/.ucagent/ucagent_info.json` | Unified task progress: stages, batches, Super budgets, pending decisions and guidance (default filename) |
| `task-<N>@<DUT>@<app>@<workflow>[@<name>]/` | Business workspace retained across relaunches |

Global task identities have no `attempt`; internally, `sub_attempt` identifies one Sub execution while cumulative execution budgets are tracked separately, and the framework assigns Sub IDs formatted as `stage-NNN-<stage-name>-sub-NNN` (see the [Multi-Agent delegation contract](11_multi_agent.md) for numbering and plan-local references). Events carry `id/time/generation/cursor/gap`, so reconnecting a view never alters business identity.

After a Master crash, interrupted preparation fails explicitly with partial assets preserved, and runs with unknown exit codes cannot pass acceptance; unknown executor states keep the workspace reserved, and replacement processes never auto-approve pending reviews/questions or reset budgets. Correlate diagnostics by `task_id/client_id` (see [Troubleshooting](14_troubleshooting.md)), and keep restricted `connection.json` files out of issue reports because they contain credentials.

### Local Message and Log Archives

Any of `--log`, `--log-file PATH` or `--msg-file PATH` enables both system and message text logs. Bounded display transcripts, task state, evidence, checkpoints and conversation recovery persist independently of these options.

Global writes text logs under `log/global/`. Custom paths select its top-level files. Each Super inherits the file names and stores its logs under its own task directory. Sub logs are separated by attempt.

```text
task-1@Adder@toffee-ut@ut@Adder/log/<run_id>/<client_id>/
  ucagent-log.log
  ucagent-msg.log
  sub/sub-<encoded_sub_id>/attempt-<N>/
    ucagent-log.log
    ucagent-msg.log
```

Log collection, rotation, and querying follow these rules:

Each live channel retains up to 10,000 chunks and roughly 1 MiB of text. `GET /api/events?view=message` and `view=console` support independent cursors. Both channels are saved by default, independently of `--log`. Each rotates at 1 MiB of serialized records with one previous segment per execution. Oversized records can cross the rotation threshold. Local Single and Global runs use `~/.ucagent/executions/`. Managed transcripts use the Master’s `task_history/<task_id>/<client_id>/` directory. Each Sub is selected by ID and attempt. Only framework-captured and backend-published content is available.

Master `GET /api/task/{task_id}/logs?client_id=...&channel=messages` reads the message tail; `channel=system` selects system logs. Use `sub_id` and `sub_attempt` for a Sub, `backup=0..5` for a rotation, and `download=true` to download it. Task logs default to the Super's two text files and its separate preparation log. Before an execution produces a transcript, Console displays available workspace preparation diagnostics.

Managed process capture keeps bounded startup diagnostics. Multi CLI execution consumes pipes without another permanent stdout/stderr transcript. Web Console keeps its default diagnostic tail in memory. An explicit capture path receives the full output as it arrives. Preparation/compilation logs and external CLI-owned history retain their own policies. Existing logs and old event files are not automatically deleted.

## Pending Tasks and Interface Recovery

If Master times out, Global retains the last task tree and retries with increasing delays of up to 30 seconds. The third consecutive failure changes the connection indicator to `disconnected`. It leaves the session and admitted tasks running. Once Master is reachable, Global resumes from the saved cursors and checks active tasks in batches. A snapshot shown during an outage may be stale.

If a continuation command loses its acknowledgement, inspect `AgentStatus` before sending another instruction. Global keeps checking an acknowledged operation by ID. It blocks a command with an unknown outcome to prevent duplicate execution. A changed management root, incompatible protocol or changed access scope requires operator review.

- **Global home**: Keeps the conversation pane, Agent tree, and input box, summarizing running and pending tasks at the top, showing specific pause categories in the tree, and indicating which Super to open at the bottom (emitting one notification per state transition).
- **Super and Sub pages**: Super keeps the Mission / Messages / Console layout and places an execution status card above Messages—expanding pause reasons, planning usage, and available actions while distinguishing Agent reports, runtime condition checks, and call evidence (the budget dialog applies explicit increments only on submission, and human review keeps its approval and revision checks). Sub shows only its assigned stages, own tool stats, tool-result bodies, and Console, offering a direct link back to the parent Super once an attempt finishes (text typed in Sub's input box goes to Super as guidance).
- **Snapshots and sorting**: Sub lists and history pages sort by stage, start time, and Sub sequence (`previous run` marks earlier runs). Normal completion drains Subs and saves a final presentation snapshot, making ended details read-only and stopping their clocks; periodic snapshots are also saved mid-run so abnormal exits display the last valid snapshot with a notice that the final one is unavailable (completed Subs keep their results while unfinished ones show `cancelled` or `interrupted`; snapshots never replace acceptance evidence).

Use `/continue TASK_ID` for a live Super. After exit, use `/resume TASK_ID`, for example `/resume task-1 --from-stage 0 --max-subs 3`. Supply guidance in the tool’s `message` argument. Budget grants and formal reviews remain on the [Super operator controls](11_multi_agent.md#issue-categories-pausing-and-recovery).


## Long Runs and History Queries

The Global tree shows up to 50 task summaries per page (`/next` and `/first` switch pages, while normal refreshes advance via a change cursor). Opening a Super loads its Subs on demand (`/subs-next` and `/subs-first` page through history). Hidden detail pages stop polling; the two most recent hidden pages retain drafts and scroll positions, while older pages unload and reload when reopened (input history stores 100 entries).

On the API side, `ListAgents(after="", limit=50)` returns `cursor` and `has_more`, while `AgentHistory(task_id=..., kind="executions"|"subs")` pages through executions or Sub history (supplying `client_id` and `sub_id` to inspect an individual archived Sub result; task summaries omit historical bodies and logs).

See [Multi-Agent architecture](../03_develop/12_multi_agent_architecture.md#history-storage-and-resource-bounds) for management-data version requirements and resource bounds. Archiving never relaxes acceptance checks or resets request budgets and notification deduplication.


### Agent status and process lifetime

Global trees, Super pages, and Sub pages share a single primary `status` vocabulary: queued work shows `queued` (while Master retains process `waiting`); for a live Super, `status` reflects actual execution (`idle`, `running`, `pausing`, `paused`, `waiting_human`, `completed`, `failed`), with startup, shutdown, and terminal process states taking precedence over stale snapshots. Process lifecycle and evidence acceptance live separately in `process_status` and `evidence_status`.

Status transitions and view alignment work as follows:

- **Pauses and attention states**: An operator pause reports `paused`, while missing inputs, reviews, environment prerequisites, or exhausted budgets report `waiting_human` (matching Global's attention counter). The Super scheduler owns execution facts, and Runtime maps `waiting_plan` to `idle` and `needs_attention` to `waiting_human` consistently across all views. Ending a planning turn after submitting a plan is normal scheduling (and read-only chat leaves workflow state untouched); Global verifies new pause notifications with the live instance so stale heartbeats never override an observed resume. Automatic notifications are tagged as runtime events, and model history excludes later queued user messages.
- **Sub and Super completion**: Sub `status` moves to `validating` upon submission and `verified` once validated (shown as **Verified**, while detailed `state` keeps `submitted` or `verified`, and `needs_attention` signals Super intervention that may resolve automatically). Remember that a **Verified** Sub does not prove its parent stage or overall task passed; Super `completed` renders as **Execution complete**, and overall task success requires both `task_outcome=succeeded` and `evidence_status=accepted` from Master. Control-operation `succeeded` simply means the action was accepted (replaying an old pause never re-pauses a resumed task and a new pause cancels any pending continuation).
- **Warnings and failure isolation**: A failure when capturing the final presentation snapshot or exporting Sub traces adds a warning count and reason without flipping accepted `succeeded` / `verified` outcomes to `failed` (the UI keeps the last valid snapshot marked incomplete while final heartbeats and acceptance proceed). In contrast, failures in progress persistence, artifact validation, execution teardown, result reporting, or final heartbeats block acceptance and record the exact failing step rather than reporting `mission_completed` (and completing every stage never substitutes for formal Sub submission).

## Local session API

A Global with the CMD API enabled advertises its protocol and capabilities at `GET /api/session`. Verify the management root and pin subsequent requests to the controller with `expected_client_id`. The task's `client_id` selects a separate execution.

Under `/api/session`, `tasks`, `counts`, `changes` and `children` share the current visibility scope. Use `actor` for the task snapshot and session-specific workflow actions. Both `events` and `logs` select the exact execution and Sub attempt. The read-only `files` and `file` endpoints target a live execution or mounted Sub and limit text previews to 2 MiB. Use `operation` for a parent execution's command result.

Submit input and controls to `POST /api/session/action`. A stable `submission_id` on a user message returns the original receipt for an identical retry. Different text returns HTTP 409. Page through retained turns with `messages` and its `before` cursor. The task controller handles guidance, command confirmation and review. Supply the observed stage index and control revision for review. Master can keep managed workflows running after Global exits.

When Global advertises `workbench`, `GET /api/session/catalog` lists available DUTs, workflows and launch profiles. The `issues` endpoint pages through visible tasks waiting for human intervention and their recovery actions. Recheck the issue and revision with `actor` before acting. To launch directly, post `action=start_workflow`, `session_id`, `submission_id` and a Global orchestration `request` to `action`. Confirmed retries replay the receipt. Conflicting or unconfirmed submissions return 409. Check the task before resubmitting.

Use `history` with `task_id` for executions or add `client_id` for Sub attempts in one execution. Page using either `after` or `before`. With the task and execution IDs, `stage` takes a stage `index` and reads live outputs and changes without writing history. The `artifact` endpoint reads a listed, digest-verified accepted `path` with a 1 MiB preview limit.

### Optional workbench capabilities

Check the protocol and capabilities first. The standalone `uc-desktop` client requires protocol 1 and `messages`. After an upgrade, run matching versions of Global and Master. Send `expected_client_id` on subsequent requests. The Global visibility rules still apply.

- `task_search` enables `query` on `GET /api/session/tasks` for a substring of a task ID, name, DUT or workflow (up to 128 characters). The optional `filter_by` accepts `active`, `ended`, `waiting_human`, `single` or `super`. Reset the cursor when a filter changes. Keep the same filters when paging with either `after` or `before`.
- `related_tasks` enables `GET /api/session/related`. Repeat `request_id` for 1–20 IDs on a conversation page. The server checks up to 100 references independently of the current task page.
- `submission_query` enables `GET /api/session/submission?submission_id=...`. `unknown` means no record was found. `submitted` means the receipt remains unconfirmed. `succeeded` and `blocked` include the original admission `receipt`. This lookup never launches a task. Admission does not imply completion. Check existing tasks before using a new ID.
- `result_view` enables `GET /api/session/result?task_id=...&client_id=...` for successful executions with accepted evidence. The application returns a presentation or `null` when no summary is available. Presentation errors leave acceptance unchanged. Use `artifact` to read accepted files.
