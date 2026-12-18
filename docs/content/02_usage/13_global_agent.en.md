
# Global Agent: Persistent Conversation and Workflow Sessions

Global is the conversation interface for multi-agent mode. In one session, you can explore available workflows, submit tasks and ask about progress or results. The conversation stays open after a task finishes.

Global selects a workflow based on your request. A Super manages each workflow task, delegates stage work to Subs and checks results for Global to summarize. For pausing, resuming and checking acceptance, see the [task lifecycle](00_lifecycle.md).

## Startup and Input

Follow the [installation guide](../01_start/00_installation.md) for the PyPI release and simulator tools, and configure a model in OpenCode. Put the RTL, its dependencies, and the specification in your project. For a first run, use the [normal-mode DUT example](../01_start/02_normal_mode.md#21-prepare-the-dut) to create `Adder/Adder.v` and `Adder/README.md`.

From the project directory containing `Adder/`, start Global:

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

By default this creates or opens the [project workspace](15_workspaces.md) under `./workspace`. Start by asking:

> Which workflows are available in this project? List the inputs and deliverables for each one. Do not start a task yet.

When submitting a task, specify your goal, input directory and application. For example, to run unit verification with ToffeeUT, prepare the [simulation tools](../01_start/00_installation.md#4-rtl-builds-and-simulation) and [tutorial inputs](../01_start/first_verification.md#adder-input). Put `Adder/` in the launch directory and enter:

> Use ToffeeUT to verify Adder/ in the launch directory. Run tests against the requirements in README.md. Tell me where the report is and which requirements remain unverified.

For requests submitted at launch, see [multi-agent startup](11_multi_agent.md).

Global prepares the task workspace and launches a Super; select the task in the sidebar to follow progress. ToffeeUT reports and run evidence live under `ut_project/` in that workspace (see [Result Analysis](../01_start/06_summary.md)), while other ToffeeUT workflows and existing-project steps are covered in the [ToffeeUT user guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md). For direct CLI submission or Make in a source checkout, see [Multi-Agent Startup](11_multi_agent.md).

Workflow matching and launch entry points follow these rules:

- For a new unit-verification request without a named workflow, Global picks `toffee-ut:ut` when available, whereas existing tasks keep their original workflows. Unless you ask for a separate task, Global reuses a single compatible task (or asks you to pick when several match). Source directories must reside inside the project or a configured source root.
- `--agent-mode multi` and `--as-master` are separate launch entry points and cannot be combined in one command. Multi connects to the project's local Master (or starts it automatically), so Web and Multi share tasks, workspaces, queues, and control APIs. Global selects workflows across tasks, while each Super runs one workflow.

## How do I follow up on a task?

1. **Find it.** Select the task in the Agents tree, or enter `/agents` and then `/open task-000001` with the actual ID to inspect the Super's current stage. Press `Esc` to return.
2. **Add instructions.** Give Global the task ID and new requirements. For a paused task, explicitly ask it to continue or enter `/continue task-000001`. Handle review and budget requests [on the Super page](11_multi_agent.md#issue-categories-pausing-and-recovery).
3. **Check results.** Ask whether the task passed acceptance, where its delivered files are, and what remains unresolved. Use [acceptance and history](#acceptance-and-history) to identify the execution that produced each file.

To start another task, explicitly ask for a “new independent task”; specify an ID when several compatible tasks exist. To pass delivered files to another workflow, see [workflow handoff](12_workflow_handoff.md).

## Configuring the Workflow Catalog

Global lists discovered workflows by default. Configure policy only when you need to restrict the catalog or concurrency; the example below limits the catalog to `toffee-ut:ut`.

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
          delegation: {max_parallel_subs: 2}
          launch: {no_embed_tools: null}
        max_attempts: 2
        preparation_timeout: 900
        resources: [simulator]
```

- Startup discovers installed plugins, repository plugins, and plugins in `plugin.search_paths`. `multi.global.policy.application_selectors` can explicitly select sources and resolve name conflicts. Catalog discovery imports plugin declarations without activating business tools or stages; configure only trusted plugin paths. One plugin's loading failure does not prevent using others.
- An empty `allowed_workflows` allows all discovered workflows; a nonempty list explicitly restricts them to the listed `application-ID:workflow-name` values. The catalog lists purposes, inputs, outputs, preparation parameters, and reasons for unavailability. The UCAgent wheel bundles ToffeeUT; plugins such as Formal must be installed or available in configured search paths. Restart Global after adding plugins to discover them.
- A profile uses `super.agent` for execution overrides, `super.delegation` for scheduling and `super.launch` for launch behavior. Omitted fields inherit. See [configuration scopes](11_multi_agent.en.md#configuration-scopes-and-precedence).
- Operators define `launch_profiles`. Global selects a profile name rather than supplying arbitrary shell commands, argv, or configuration overrides. Catalog queries do not return secret profile values.
- Child configuration precedence is `target_configs[workflow]`, the profile's `config`, then Global's launch configuration. CLI task overrides, output directory, and explicit Skill switches pass to children. The framework fixes launch mode and process identity.
- `super.launch.no_embed_tools: null` selects tool paths according to backend capabilities; `true` forces external tools. When MCP is needed, it listens on a dynamically allocated local port.
- `max_parallel_supers` limits Supers preparing or executing concurrently. A profile's `super.delegation.max_parallel_subs` limits Subs for that Super.
- Profile `resources` consume capacity of the same name. For example, a simulator capacity of 1 serializes Supers requiring it.
- `max_runs_per_request` limits launches for one user request and subsequent launches triggered by its results; retries also consume this budget. `max_attempts` permits the initial execution plus retries up to that total in a failure sequence. Operator cancellation and reconnecting do not count as failures. Reconnecting does not consume launch budget; relaunch does not erase previous failure consumption.
- The project directory defaults to `workspace/` under the launch directory and can be set with a positional argument or `WORKSPACE`. It stores project state independently of DUT source locations. By default, source discovery includes the project and the initial launch directory. A nonempty `workspace_roots` replaces that additional source-root list; configured relative roots resolve against the project.
- Global reopens the session at `global/.ucagent/`. Master owns task identities and accepted evidence across conversations.

### Default Session, Continuation, and Automatic Exit

Reopening Global restores task references, request states, and recent user/assistant messages. Any interrupted model call is marked `interrupted` without replaying its tool calls (full backend-private model memory is not guaranteed to survive). One Master owns each management database, and one Global controller owns each project.

Use `--task-name Adder`, `MULTI_TASK_NAME=Adder` or `StartSuper(task_name="Adder", …)` to choose `task-Adder/`. The directory and display name can differ from the stable, sequential `task_id` and `workspace_id`. Use the ID from `ListAgents` for controls. A new name starts independent work. Repeating a name selects only compatible work. An occupied or incompatible directory is rejected. With no name, Global uses the standard reuse rules and assigns a number to each new directory.

Same-root Single tasks appear alongside Supers. Use `AgentStatus(task_id, view="message")` or `view="console"` for up to 8,192 characters of recent output. Only explicit user requests authorize pause, resume, guidance or termination. Single tasks do not consume Global budgets, trigger automatic follow-ups or delay Global exit. See [Project Workspaces](15_workspaces.md) for paths and examples.

- **Project ownership**: The output root must stay inside the project management root, with all tasks owned by the project's Master (Web Projects runs in the selected project root, whereas the Launch upload/compile flow allocates managed task workspaces). The shared allocator advances IDs across output directories without resetting, and existing tasks resume in their recorded paths rather than moving.
- **Discovery and `--output`**: Output trees are excluded from automatic DUT discovery, source fingerprints, and new-workspace copies (explicitly picking an existing business workspace still triggers continuation checks). `--output` continues to select the child workflow's artifact directory separately from `multi.global.policy.root`.
- **Service ports**: Local Supers bind OS-assigned automatic ports and report them to Master (relaunching allocates new automatic ports; explicit ports bind as configured and fail on conflicts).

Task control tools divide responsibilities clearly:

- **Resuming and reusing (`ContinueSuper` / `StartSuper`)**: Requests like “continue”, “restart”, “recover”, or “try again” on an existing task use `ContinueSuper(task_id, message="")`—preserving the task and saved progress, resuming paused work or spawning a replacement process as needed, and passing user replies or new guidance in `message` (already-running tasks stay running, and process/interruption IDs are chosen automatically). `StartSuper` follows the same continuation path when it finds a single compatible unfinished task, or reuses accepted results; multiple matches require an explicit `task_id` or `workspace_id`, and a new task is created only when none match or `independent=true` is requested.
- **Control status and pausing/cancelling (`PauseSuper` / `CancelSuper` / `MessageSuper`)**: Continuation returns `pending`, `succeeded`, `blocked`, or `cancelled` for the control action itself while Global tracks startup and recovery automatically. `PauseSuper` interrupts active work (interrupting live Subs rather than freezing them) while keeping a live Super process around; it applies only to running Supers between startup and shutdown (queued or preparing tasks must finish starting or be cancelled, and unavailable pauses report their state instead of converting into cancellation or relaunch). `CancelSuper` shuts down the Super and its Subs while keeping files and history (use only for explicit “end”, “cancel”, or “terminate” requests). Mixed instructions split per task (“stop A, end B” runs `PauseSuper(A)` and `CancelSuper(B)`), while `MessageSuper` delivers guidance without resuming execution.
- **Request budgets and deduplication**: One user request can track multiple Supers under `request_id` for attribution and launch budgets, deduplicating continue/pause/cancel actions by message, task, and action (replays return the recorded result; after cancellation, a fresh explicit instruction can continue the task even within the same request without resetting budgets or failure counts). Continuation during shutdown waits for the old process to exit (another cancel withdraws that wait), and completed continuation records keep their original results even if the task is ended later.
- **Automatic notifications**: Notifications may kick off downstream new tasks already requested by the user, but never continue, pause, or cancel existing tasks (even via `StartSuper`); new interruptions require fresh user instructions. After a Global restart, unfinished control actions become `blocked` instead of replaying, while each `/continue TASK_ID`, `/pause TASK_ID`, or `/cancel TASK_ID` command starts a new action.

Control records live in the session's `session.sqlite3`. If startup asks for a control import, stop Global and run `python -m ucagent.runtime.task_store import-controls <session_directory>` against `<project>/output/default/` (or `default/` under your configured output root): it backs up `session.before-controls.sqlite3` and converts records atomically while leaving tasks, workspaces, and budgets untouched and starting no tasks. Restart Global, check task status, and resume explicitly. If control records are missing, restore from a verified session backup rather than deleting records to bypass deduplication.

Existing Web or standalone workspaces can resume via an exact `source_workspace` or `workspace_id`. Master reuses relaunch registration to verify DUT, workflow, and saved config (rejecting unprovable matches rather than relying on matching DUT names alone). Changes to source content (including ordinary hidden inputs like `.include/defs.vh`), preparation options, or business config prevent reusing stale success evidence, and post-queue source edits fail preparation explicitly so you can resubmit the updated source (tasks created under older fingerprint algorithms also require fresh validation).

Opening Global alone never resumes a paused task. Explicit continuation restarts a stopped Super by restoring saved state and registering its service first, then applying the continuation message, checking recovery conditions, and starting planning (so the old startup prompt never runs ahead of new guidance). The original goal remains intact with new guidance appended, while reviews and budget grants stay behind operator controls.

Global persists operation receipts in `global/.ucagent/session.sqlite3`.

An existing Single keeps its identity. Only a Super with matching DUT, workflow, source fingerprint, preparation settings and business configuration can reuse its evidence. Hidden inputs such as `.include/defs.vh` participate in the fingerprint. If inputs change after admission, submit the updated source again.

Opening Global alone does not resume a paused task. An explicit continuation uses the current user instruction; generic startup text is never an answer to a saved question. Reviews and budget decisions retain their operator controls.

`--exit-on-completion` waits until accepted requests and result notifications have finished processing, all Supers are terminal, and Global has no active model operation, then selects an exit code from request-processing and task outcomes. A Sub submission or one Super finishing does not directly exit Global. Without the flag, Global keeps waiting for user messages; paused live tasks must first be handled through their recovery actions.

Queued launch declarations are stored as private Master launch material. Configuration reaches the child through an anonymous file descriptor, outside argv and ordinary task JSON. The `private_launch` directory uses mode 0700 and material files use 0600; tasks and execution archives hold references. Back up and restore this material with the database; missing material fails explicitly. History references retain their material; unreferenced material is removed after persistence. When `ContinueSuper` creates a new process, it uses the current Global execution declarations and targeted overrides while preserving task identity and business recovery checks. Running Supers are unaffected.

## DUT Selection and Workspace Preparation

`ListDUTs` performs a bounded scan of the project and additional source roots (up to 3 subdirectory levels, 2,000 directories, and 200 candidates), detecting raw RTL and `<DUT>_RTL` workspaces while skipping hidden runtime directories. For deeper trees or non-RTL tasks, pass `dut_name` and `source_workspace` explicitly (paths must fall within allowed roots, excluding Global's runtime-state directories).

`StartSuper` resolves the DUT, workflow, and preparation options:

- **Lifecycle and timeouts**: Process states progress through `waiting → preparing → starting → running → stopped/failed`, while `task_outcome` and `evidence_status` track business results and accepted evidence. Preparation counts against execution/resource capacity (default `preparation_timeout` is 900 seconds) and displays progress in the UI; cancelling aborts preparation commands, and failed preparation prevents Super startup (`ContinueSuper` saves partial files in the prior client's `preparation/` history before retrying the same task/workspace).
- **Workflow preparation behavior**: `toffee-ut:ut` stages raw DUT files under `<DUT>/` while keeping README, RTL, and include paths intact (retaining layout for existing ToffeeUT projects and recognizing root-level `<DUT>.v/.sv` and README in flat workspaces), then `BuildToffeeDUT` invokes Picker/Verilator to build `{OUT}/dut/<DUT>/`. `formal:formal` prepares `<DUT>/` from raw RTL or `<DUT>_RTL` without UT tests or simulator wrappers (operators still configure required EDA tools). Workflows without a preparation hook copy the source directory safely (excluding `.ucagent`, `.git`, virtual environments, and out-of-root symlinks—for example, incremental UT should point to an existing test workspace).
- **Preparation logs**: Master writes `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` for each run independently of `--log`, `--log-file`, and `--msg-file`. View preparation output in Web Task logs, Super TUI Console, or via `/api/task/<task_id>/logs?channel=preparation&client_id=<client_id>` (append `download=true` for the full file). Retries allocate a new client directory while preserving old logs, and Global failure notifications include the preparation phase, exit code, and log path.

## Interfaces and Navigation

Global's TUI centers on conversation, with a sidebar showing Single, Super and Sub, workflows, and execution status. The main conversation shows user input, model messages, and thinking/reasoning text published by the backend. Tool and framework logs, preparation output, operation results such as `global_message: succeeded`, and delivery notices stay out of Messages. Global request failures appear in the separate attention bar; live events remain available in Console/API. Explicit `/help` and other interface commands still render their requested replies. Selecting an Agent opens its detailed messages instead of mixing all child tool output into the main conversation.

Drag the divider between the conversation and Agent tree—or use Ctrl-Left/Right or Ctrl-H/L—to resize panes (widths clamp on small terminals so both columns stay visible). Split sizes persist within the current TUI session when switching views and reset on restart.

Use **Super and Sub detail pages** to track progress and debug issues: Super's left Mission panel lists stages, changed files, tool calls, and Subs, and opening a Sub shows its instructions, status, and results (tasks keep running as you switch pages, and each page preserves drafts, messages, and pane sizes). Tree entries and Sub titles use `number-English_stage_name` (such as `1-parse_specification`, `2-check_interfaces`, or the delegated leaf name for nested stages). Once a Sub ends and replay catches up, `Result` appends once at the bottom of Messages while errors and artifacts stay on the left. Relaunching a Super in place preserves earlier Subs in the tree as read-only history (showing their message text logs when logging was enabled, surviving Master restarts with unfinished historical Subs marked `interrupted`).

Polling and panel rendering work as follows:

Relaunching a Super in place retains Subs from earlier executions in the Agent tree. Historical pages show the retained Message and Console channels of the original execution in read-only mode. These records also survive a Master restart; unfinished historical Subs are marked `interrupted`.

On first opening a Super/Sub page, the TUI displays task state already available in the Agent tree; direct attachment first reads saved Master state. Live status refreshes in the background about once per second. Messages and logs poll independently at 0.25-second intervals, while stage clocks still advance every second. Slow status queries do not block initial content, incoming messages, or input. Hidden pages stop polling; reopening retains their content and resumes updates.

The first page contains up to 200 chunks each for Message and Console for the selected actor and attempt. Backlogs drain incrementally. The UI indicates eviction or truncation. Archived views use retained events and indicate missing transcripts.

Super/Sub **Messages** shows only that Agent's model exchanges: task/guidance inputs, assistant output, tool calls and returned values. Existing message rendering, tool-result formatting and inline streaming remain in use, preserving headings, colors, indentation, newlines and readable summaries. No message cards, folding or combined tool exchanges are introduced. MCP tool results also follow each tool's existing display rules, retaining readable summaries and hiding internal coordination fields where the tool specifies this instead of displaying a raw dictionary. Actual tool data returned to the model is unchanged; literal JSON strings read from files remain verbatim. External CLIs expose only framework-supplied and client-published exchanges, not their complete private model history. Super no longer includes Sub conversations; Sub views select the exact `sub_id` and `sub_attempt`.

The lower **Console** shows system output directly, without HTTP tabs, a System subtitle, or category switching. Tool INFO, emitted DEBUG, ordinary prints, multiline diagnostics, command output and warnings/errors retain their original format. Model terminal echoes are not repeated. HTTP events stay out of Super/Sub Console and Messages; when logging is enabled they still go to the owning Agent's system file.

Console retains scrolling and following. `clear` / Shift-Right clears only the display, not files. Explicit commands and responses appear in Console; guidance appears in Messages when delivered. Global's home page retains its conversation and Agent tree; Web switches between Message and Console within one panel.

| Action | Purpose |
| --- | --- |
| Natural language | Start tasks, ask questions, or describe follow-up work |
| `/agents` | Query Agent status |
| `/open TASK_ID` | Open a specific Super |
| `/pause TASK_ID` | Pause current work while keeping the Super process available |
| `/cancel TASK_ID` | End the current execution and shut down the Super and its Subs |
| `/continue TASK_ID` | Continue the original task with saved progress |
| `/help` | Show Global interface commands |
| `/quit` | On Global home, shut down the host and clean up child processes; on a Super/Sub page, return to the parent |
| Ctrl-Q | On Global home, return to Console while tasks continue; on a Super/Sub page, return to the parent |
| Escape or `/back` | Return to the parent Agent page; first close help, completion, or Console paging mode |
| Ctrl-Left/Right or Ctrl-H/L | Resize Global columns; resize columns on Super/Sub pages |
| Ctrl-Up/Down or Ctrl-K/J | Resize rows on Super/Sub pages |
| F1 / Ctrl-T | Show shortcuts / choose a theme on Super/Sub pages |

On Global home, bare `q`, `quit`, and `exit` are treated as chat messages. To answer a recovery prompt, enter `/open TASK_ID` to open the Super, then use `/resume`, `/reply`, or `/budget` as shown on its status card.

The Super page accepts registered Console commands such as `status` and `task_status` (including `/status` forms), while plain text becomes supplemental guidance delivered at a safe planning boundary (guidance entered on a Sub page goes to its parent Super rather than rewriting a running Sub). Pressing Ctrl-C on a Super page pauses only that Super while keeping its process alive and letting other Supers continue; pause or cancel individual Subs from their parent Super page.

## Viewing from Another Terminal

Use the project root. The following examples select single, Global, Super and Sub respectively. Copy task and Sub IDs from the tree.

```bash
ucagent attach workspace/Adder
ucagent attach workspace
ucagent attach workspace --agent task-000001
ucagent attach workspace --agent task-000001 --sub stage-001-prepare-sub-001
```

Attach shares the existing controller and does not start a workflow. After normal shutdown, both Web History and the attached TUI can navigate the saved Global tree. A forced exit can leave only the initial snapshot and previously written output. Closing the viewer leaves execution running. After shutdown the saved execution opens read-only. Use `--execution <execution_id>` to select a previous project run. The project execution ID appears in the History link as `client`. Managed tasks retain their own client and attempt IDs. Global limits task visibility by its workflow catalog and source roots.

Same-root local Master discovery and verified local process execution are supported: closing Global detaches from an existing external Master, whereas a Global-owned Master shuts down referenced tasks and saves progress before exiting (reopening reuses the same management space). Remote automatic discovery and container execution for managed workflows are not enabled, and workspace/process isolation is not an OS security sandbox.

## Global Tools

| Tool | Purpose |
| --- | --- |
| ListDUTs | Query DUT names and raw or prepared source paths |
| ListWorkflows / ListLaunchProfiles | Query the workflow catalog and launch profiles |
| StartSuper | Prefer a compatible existing task; otherwise prepare a new task asynchronously, returning `task_id` |
| ListAgents / AgentStatus | Page through task summaries or read one task’s current details and artifacts |
| AgentHistory | Page through execution/Sub history or select details by client_id and sub_id |
| MessageSuper | Deliver supplemental guidance to an active Single or Super |
| ContinueSuper | Continue the original task; recover its process automatically when needed |
| PauseSuper | Stop or pause current work while keeping the Single or Super available |
| CancelSuper | End the current execution and shut down the Single or the Super and its Subs, retaining files and history |
| ReadAgentArtifact | Read accepted artifacts within size limits and recheck file digests |

Completion results include `dut_name` and `source_workspace` so follow-up tasks for “the same DUT” can reuse them explicitly. By default, different workflows prepare independently from the original source files rather than taking the entire previous task directory as input. Results flow back into Global's conversation automatically without repeated status polling. To chain workflows, Global waits until upstream artifacts pass acceptance before launching the downstream task, copying accepted files identified by `task_id`, `client_id`, and `path` into the target `inputs/` directory.

## Acceptance and History

A Super succeeds when it exits cleanly with a valid run receipt, matching task/workspace/client identities, completed stages, and verified output files and digests (stage results follow the workflow's completion and allowed-skip semantics, Checkers judge business correctness, and Global cannot declare success early in a text reply).

`ReadAgentArtifact` returns up to 64 KiB by default (with a 1 MiB cap). Upon acceptance, artifacts are copied into a read-only historical snapshot so subsequent edits in the business workspace never alter the accepted version; both reads and downstream input copies re-verify snapshot digests.

When a task is deleted in Web, Global emits a single notification, drops that reference, and keeps tracking other tasks while Master retains execution history.

Each session preserves all pending messages plus the latest 20 terminal turns (storing up to 2,000 characters of each turn's final assistant reply with explicit truncation for restart recovery, regardless of logging flags). Older terminal turns retain only IDs, request links, and delivery deduplication records under `inbox_history/` without message bodies, and a queue backlog of 1,000 pending messages rejects new admissions without dropping accepted work. Master commits changes atomically in SQLite and reloads from the last committed state on restart; see [Development Architecture](../03_develop/12_multi_agent_architecture.md).

### State and Evidence Index

| Location relative to the project | Purpose and boundary |
| --- | --- |
| `.ucagent/master_db/management.sqlite3` | Shared task/workspace records; process liveness is probed separately |
| `global/.ucagent/session.json` / `session.sqlite3` | Identity manifest, indexed references, request associations and notification cursors; no task scheduler |
| Session `inbox.json` | Bounded conversation recovery and pending input; not success evidence |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` | New-workspace preparation log |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/` | Accepted artifacts and execution log files; indexed execution state lives in management.sqlite3 |
| Execution history `accepted/` | Accepted receipt and artifact snapshot |
| `task-<name-or-number>/.ucagent/ucagent_info.json` | Unified task progress: stages, batches, Super budgets, pending decisions and guidance (default filename) |
| `task-<name-or-number>/` | Business workspace retained across relaunches |

Global task identities have no `attempt`; internally, `sub_attempt` identifies one Sub execution while cumulative execution budgets are tracked separately, and the framework assigns Sub IDs formatted as `stage-NNN-<stage-name>-sub-NNN` (see the [Multi-Agent delegation contract](11_multi_agent.md) for numbering and plan-local references). Events carry `id/time/generation/cursor/gap`, so reconnecting a view never alters business identity.

After a Master crash, interrupted preparation fails explicitly with partial assets preserved, and runs with unknown exit codes cannot pass acceptance; unknown executor states keep the workspace reserved, and replacement processes never auto-approve pending reviews/questions or reset budgets. Correlate diagnostics by `task_id/client_id` (see [Troubleshooting](14_troubleshooting.md)), and keep restricted `connection.json` files out of issue reports because they contain credentials.

### Local Message and Log Archives

Any of `--log`, `--log-file PATH` or `--msg-file PATH` enables both system and message text logs. Bounded display transcripts, task state, evidence, checkpoints and conversation recovery persist independently of these options.

Global writes text logs under `log/global/`. Custom paths select its top-level files. Each Super inherits the file names and stores its logs under its own task directory. Sub logs are separated by attempt.

```text
task-Adder/log/<run_id>/<client_id>/
  ucagent-log.log
  ucagent-msg.log
  sub/sub-<encoded_sub_id>/attempt-<N>/
    ucagent-log.log
    ucagent-msg.log
```

Log collection, rotation, and querying follow these rules:

Each live channel retains up to 10,000 chunks and roughly 1 MiB of text. `GET /api/events?view=message` and `view=console` support independent cursors. Both channels are saved by default, independently of `--log`. Each rotates at 1 MiB of serialized records with one previous segment per execution. Oversized records can cross the rotation threshold. The project registry under `~/.ucagent/projects/` holds single and Global runs. Managed transcripts use the Master’s `task_history/<task_id>/<client_id>/` directory. Each Sub is selected by ID and attempt. Only framework-captured and backend-published content is available.

Master `GET /api/task/{task_id}/logs?client_id=...&channel=messages` reads the message tail; `channel=system` selects system logs. Use `sub_id` and `sub_attempt` for a Sub, `backup=0..5` for a rotation, and `download=true` to download it. Task logs default to the Super's two text files and its separate preparation log. Before an execution produces a transcript, Console displays available workspace preparation diagnostics.

Managed process capture keeps bounded startup diagnostics. Multi CLI execution consumes pipes without another permanent stdout/stderr transcript. Temporary Web Console capture is bounded and removed on exit. Preparation/compilation logs and external CLI-owned history retain their own policies. Existing logs and old event files are not automatically deleted.

## Pending Tasks and Interface Recovery

- **Global home**: Keeps the conversation pane, Agent tree, and input box, summarizing running and pending tasks at the top, showing specific pause categories in the tree, and indicating which Super to open at the bottom (emitting one notification per state transition).
- **Super and Sub pages**: Super keeps the Mission / Messages / Console layout and places an execution status card above Messages—expanding pause reasons, planning usage, and available actions while distinguishing Agent reports, runtime condition checks, and call evidence (the budget dialog applies explicit increments only on submission, and human review keeps its approval and revision checks). Sub shows only its assigned stages, own tool stats, tool-result bodies, and Console, offering a direct link back to the parent Super once an attempt finishes (text typed in Sub's input box goes to Super as guidance).
- **Snapshots and sorting**: Sub lists and history pages sort by stage, start time, and Sub sequence (`previous run` marks earlier runs). Normal completion drains Subs and saves a final presentation snapshot, making ended details read-only and stopping their clocks; periodic snapshots are also saved mid-run so abnormal exits display the last valid snapshot with a notice that the final one is unavailable (completed Subs keep their results while unfinished ones show `cancelled` or `interrupted`; snapshots never replace acceptance evidence).

For ordinary continuation, run `ContinueSuper` or `/continue TASK_ID` with user replies in `message` (budget grants and formal reviews stay on the Super operator controls, blocked responses explain the required action, and if Global exits mid-continuation, a fresh continuation request picks up where it left off; see [Multi-Agent Pausing and Recovery](11_multi_agent.md#issue-categories-pausing-and-recovery)). Explicit revalidation of already-accepted stages still goes through Master `/api/relaunch` with `expected_client_id`, `force_stage_index`, and a new `instruction`.


## Long Runs and History Queries

The Global tree shows up to 50 task summaries per page (`/next` and `/first` switch pages, while normal refreshes advance via a change cursor). Opening a Super loads its Subs on demand (`/subs-next` and `/subs-first` page through history). Hidden detail pages stop polling; the two most recent hidden pages retain drafts and scroll positions, while older pages unload and reload when reopened (input history stores 100 entries).

On the API side, `ListAgents(after="", limit=50)` returns `cursor` and `has_more`, while `AgentHistory(task_id=..., kind="executions"|"subs")` pages through executions or Sub history (supplying `client_id` and `sub_id` to inspect an individual archived Sub result; task summaries omit historical bodies and logs).

See [Multi-Agent architecture](../03_develop/12_multi_agent_architecture.md#history-storage-and-resource-bounds) for management-data version requirements, offline storage imports, and resource bounds. Archiving never relaxes acceptance checks or resets request budgets and notification deduplication.


### Agent status and process lifetime

Global trees, Super pages, and Sub pages share a single primary `status` vocabulary: queued work shows `queued` (while Master retains process `waiting`); for a live Super, `status` reflects actual execution (`idle`, `running`, `pausing`, `paused`, `waiting_human`, `completed`, `failed`), with startup, shutdown, and terminal process states taking precedence over stale snapshots. Process lifecycle and evidence acceptance live separately in `process_status` and `evidence_status`.

Status transitions and view alignment work as follows:

- **Pauses and attention states**: An operator pause reports `paused`, while missing inputs, reviews, environment prerequisites, or exhausted budgets report `waiting_human` (matching Global's attention counter). The Super scheduler owns execution facts, and Runtime maps `waiting_plan` to `idle` and `needs_attention` to `waiting_human` consistently across all views. Ending a planning turn after submitting a plan is normal scheduling (and read-only chat leaves workflow state untouched); Global verifies new pause notifications with the live instance so stale heartbeats never override an observed resume. Automatic notifications are tagged as runtime events, and model history excludes later queued user messages.
- **Sub and Super completion**: Sub `status` moves to `validating` upon submission and `verified` once validated (shown as **Verified**, while detailed `state` keeps `submitted` or `verified`, and `needs_attention` signals Super intervention that may resolve automatically). Remember that a **Verified** Sub does not prove its parent stage or overall task passed; Super `completed` renders as **Execution complete**, and overall task success requires both `task_outcome=succeeded` and `evidence_status=accepted` from Master. Control-operation `succeeded` simply means the action was accepted (replaying an old pause never re-pauses a resumed task, a new pause cancels any pending continuation, and Super Ctrl-C shares the same mechanism as Global `/pause`).
- **Warnings and failure isolation**: A failure when capturing the final presentation snapshot or exporting Sub traces adds a warning count and reason without flipping accepted `succeeded` / `verified` outcomes to `failed` (the UI keeps the last valid snapshot marked incomplete while final heartbeats and acceptance proceed). In contrast, failures in progress persistence, artifact validation, execution teardown, result reporting, or final heartbeats block acceptance and record the exact failing step rather than reporting `mission_completed` (and completing every stage never substitutes for formal Sub submission).
