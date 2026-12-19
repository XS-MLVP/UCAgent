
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

- **Plugin discovery**: Startup scans installed plugins, repository plugins, and `plugin.search_paths` (`multi.global.policy.application_selectors` selects sources explicitly and resolves name collisions). Discovery imports plugin declarations without activating business tools or stages; only configure trusted plugin paths (one failing plugin does not block others).
- **Catalog restrictions**: Leave `allowed_workflows` empty to expose all discovered workflows, or list explicit `application-ID:workflow-name` entries to restrict them (catalog entries list purposes, inputs, outputs, preparation options, and reasons for unavailability). The UCAgent wheel bundles ToffeeUT; plugins such as Formal must be installed or present in search paths (restart Global to discover newly added plugins).
- **Launch profiles**: Profiles override execution, scheduling, and launch behavior through `super.agent`, `super.delegation`, and `super.launch`, inheriting omitted fields (see [configuration scopes](11_multi_agent.md#configuration-scopes-and-precedence)). Operators define `launch_profiles`; Global picks a profile name without crafting arbitrary shell commands, argv, or config overrides, and catalog queries omit secret values.
- **Configuration precedence**: Child config files apply in order `target_configs[workflow]` → profile `config` → Global launch config. CLI task overrides, output directory, and explicit Skill switches pass down to children, while the framework pins launch mode and process identity.
- **Tools and concurrency**: `super.launch.no_embed_tools: null` chooses tool paths based on backend capabilities, while `true` forces external tools (binding a dynamic local port when MCP is needed). `max_parallel_supers` caps concurrent Supers preparing or running, `super.delegation.max_parallel_subs` caps Subs per Super, and `resources` consumes named capacity (for example, `simulator: 1` serializes Supers that request it).
- **Request and retry budgets**: `max_runs_per_request` caps launches for a user request plus follow-up launches triggered by its results (retries count against this budget). `max_attempts` caps the initial run plus retries in a failure sequence; operator cancellations and reconnects do not count as failures, reconnects consume no launch budget, and relaunching does not clear prior failure counts.
- **Directories and default session**: The project directory defaults to `workspace/` under the launch directory (overridable by positional argument or `MULTI_WORKSPACE`), keeping project state separate from DUT sources. Source discovery scans the project and initial launch directory by default (a nonempty `workspace_roots` replaces those extra roots, resolving relative paths against the project). Global reopens the project's `default` session at `<project>/output/default/global/`, with Master owning tasks and results across sessions and allocating durable IDs (`task-000001`, ...) under `<multi.global.policy.root>/task-000001/workspace/` (defaulting to `output`).

### Default Session, Continuation, and Automatic Exit

Reopening Global restores task references, request states, and recent user/assistant messages. Any interrupted model call is marked `interrupted` without replaying its tool calls (full backend-private model memory is not guaranteed to survive). One Master owns each management database, and one Global controller owns each project.

The default layout below requires no output-root override; set `multi.global.policy.root` only if you want conversations and new tasks stored in another subdirectory inside the project:

```text
<project>/output/
  default/                  # Persistent Global conversation
    session.json / inbox.json
    global/                 # Global controller workspace
  task-000001/workspace/     # New Super business workspace
  task-000002/workspace/
```

Output-root and path rules work as follows:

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

`--exit-on-completion` waits until accepted requests and result notifications finish processing, all Supers reach terminal states, and Global has no active model call before exiting with a code reflecting request and task outcomes (a Sub submission or single Super finishing does not exit Global early). Without the flag, Global stays open for further messages, and paused live tasks require explicit recovery actions first.

Queued launch declarations are stored as private Master launch material and passed to child processes over an anonymous file descriptor (kept out of argv and ordinary task JSON): `private_launch` uses mode `0700` and material files use `0600`, referenced by tasks and archives. Back up and restore this directory alongside the database (referenced materials are retained while unreferenced ones are pruned after persistence). `ContinueSuper` launches replacement processes using current Global declarations and targeted overrides while keeping task identity and recovery checks intact (live Supers stay untouched).

## DUT Selection and Workspace Preparation

`ListDUTs` performs a bounded scan of the project and additional source roots (up to 3 subdirectory levels, 2,000 directories, and 200 candidates), detecting raw RTL and `<DUT>_RTL` workspaces while skipping hidden runtime directories. For deeper trees or non-RTL tasks, pass `dut_name` and `source_workspace` explicitly (paths must fall within allowed roots, excluding Global's runtime-state directories).

`StartSuper` resolves the DUT, workflow, and preparation options:

- **Lifecycle and timeouts**: Process states progress through `waiting → preparing → starting → running → stopped/failed`, while `task_outcome` and `evidence_status` track business results and accepted evidence. Preparation counts against execution/resource capacity (default `preparation_timeout` is 900 seconds) and displays progress in the UI; cancelling aborts preparation commands, and failed preparation prevents Super startup (`ContinueSuper` saves partial files in the prior client's `preparation/` history before retrying the same task/workspace).
- **Workflow preparation behavior**: `toffee-ut:ut` stages raw DUT files under `<DUT>/` while keeping README, RTL, and include paths intact (retaining layout for existing ToffeeUT projects and recognizing root-level `<DUT>.v/.sv` and README in flat workspaces), then `BuildToffeeDUT` invokes Picker/Verilator to build `{OUT}/dut/<DUT>/`. `formal:formal` prepares `<DUT>/` from raw RTL or `<DUT>_RTL` without UT tests or simulator wrappers (operators still configure required EDA tools). Workflows without a preparation hook copy the source directory safely (excluding `.ucagent`, `.git`, virtual environments, and out-of-root symlinks—for example, incremental UT should point to an existing test workspace).
- **Preparation logs**: Master writes `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` for each run independently of `--log`, `--log-file`, and `--msg-file`. View preparation output in Web Task logs, Super TUI Console, or via `/api/task/<task_id>/logs?channel=preparation&client_id=<client_id>` (append `download=true` for the full file). Retries allocate a new client directory while preserving old logs, and Global failure notifications include the preparation phase, exit code, and log path.

## Interfaces and Navigation

Use the **Global home screen** to chat and switch tasks (conversation on the left, tasks and statuses on the right). Check the attention bar on request failure, and select an Agent on the right to inspect its tool output.

Drag the divider between the conversation and Agent tree—or use Ctrl-Left/Right or Ctrl-H/L—to resize panes (widths clamp on small terminals so both columns stay visible). Split sizes persist within the current TUI session when switching views and reset on restart.

Use **Super and Sub detail pages** to track progress and debug issues: Super's left Mission panel lists stages, changed files, tool calls, and Subs, and opening a Sub shows its instructions, status, and results (tasks keep running as you switch pages, and each page preserves drafts, messages, and pane sizes). Tree entries and Sub titles use `number-English_stage_name` (such as `1-parse_specification`, `2-check_interfaces`, or the delegated leaf name for nested stages). Once a Sub ends and replay catches up, `Result` appends once at the bottom of Messages while errors and artifacts stay on the left. Relaunching a Super in place preserves earlier Subs in the tree as read-only history (showing their message text logs when logging was enabled, surviving Master restarts with unfinished historical Subs marked `interrupted`).

Polling and panel rendering work as follows:

- **Background polling and initial load**: Opening a Super/Sub page renders state already in the Agent tree immediately (or reads saved Master state on direct attach), then refreshes status and stage clocks roughly every second while polling messages and logs independently every 0.25 seconds without blocking input or initial rendering (hidden pages pause polling while keeping their content).
- **Initial event window and offline view**: Initial load fetches the latest 200 activity and 200 system events for the current Agent and attempt (events are output chunks, subject to display caps and eviction notices, with backlogs draining continuously). Offline pages read enabled message text logs and display the system log path rather than replaying a full run.
- **Messages pane**: Displays only that Agent's model exchanges—task/guidance inputs, assistant replies, tool calls, and tool results—using standard streaming formatting, colors, indentation, and summaries (MCP tools follow their own summary and hidden-field rules, while JSON strings read from files appear verbatim). External CLIs display only framework-supplied and client-published exchanges rather than private model history, and Super views never mix in Sub conversations (Sub views are scoped by `sub_id` and `sub_attempt`).
- **Console pane**: Displays tool INFO, emitted DEBUG, prints, multiline diagnostics, command output, and warnings/errors directly in their original format (without repeating model terminal echoes; HTTP events go only to the owning Agent's system log file). Console keeps scroll position and auto-follow (`clear` / Shift-Right clears only the screen), with explicit commands shown in Console and delivered guidance appearing in Messages. Global home and Web maintain separate live views.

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

Fetch the session directory from ListAgents—by default `<project>/output/default/`, or `<multi.global.policy.root>/default/` when customized:

```bash
ucagent attach /absolute/path/to/session_dir --agent task-000001
```

`attach` connects to a running instance (or views saved read-only state and messages while Master is online; if Master is offline, reopen the project manager first) without creating an Agent or rerunning a workflow, and closing the viewer leaves tasks running.

Same-root local Master discovery and verified local process execution are supported: closing Global detaches from an existing external Master, whereas a Global-owned Master shuts down referenced tasks and saves progress before exiting (reopening reuses the same management space). Remote automatic discovery and container execution for managed workflows are not enabled, and workspace/process isolation is not an OS security sandbox.

## Global Tools

| Tool | Purpose |
| --- | --- |
| ListDUTs | Query DUT names and raw or prepared source paths |
| ListWorkflows / ListLaunchProfiles | Query the workflow catalog and launch profiles |
| StartSuper | Prefer a compatible existing task; otherwise prepare a new task asynchronously, returning `task_id` |
| ListAgents / AgentStatus | Page through task summaries or read one task’s current details and artifacts |
| AgentHistory | Page through execution/Sub history or select details by client_id and sub_id |
| MessageSuper | Deliver supplemental guidance to an active Super |
| ContinueSuper | Continue the original task; recover its process automatically when needed |
| PauseSuper | Stop or pause current work while keeping the Super available |
| CancelSuper | End the current execution and shut down the Super and its Subs, retaining files and history |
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
| `output/default/session.json` / `session.sqlite3` | Identity manifest, indexed references, request associations and notification cursors; no task scheduler |
| Session `inbox.json` | Bounded conversation recovery and pending input; not success evidence |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` | New-workspace preparation log |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/` | Accepted artifacts and execution log files; indexed execution state lives in management.sqlite3 |
| Execution history `accepted/` | Accepted receipt and artifact snapshot |
| `<multi.global.policy.root>/<task_id>/workspace/.ucagent/ucagent_info.json` | Unified task progress: stages, batches, Super budgets, pending decisions and guidance (default filename) |
| `<multi.global.policy.root>/<task_id>/workspace/` | Business workspace retained across relaunches |

Global task identities have no `attempt`; internally, `sub_attempt` identifies one Sub execution while cumulative execution budgets are tracked separately, and the framework assigns Sub IDs formatted as `stage-NNN-<stage-name>-sub-NNN` (see the [Multi-Agent delegation contract](11_multi_agent.md) for numbering and plan-local references). Events carry `id/time/generation/cursor/gap`, so reconnecting a view never alters business identity.

After a Master crash, interrupted preparation fails explicitly with partial assets preserved, and runs with unknown exit codes cannot pass acceptance; unknown executor states keep the workspace reserved, and replacement processes never auto-approve pending reviews/questions or reset budgets. Correlate diagnostics by `task_id/client_id` (see [Troubleshooting](14_troubleshooting.md)), and keep restricted `connection.json` files out of issue reports because they contain credentials.

### Local Message and Log Archives

Log persistence is controlled by `--log`, `--log-file PATH`, and `--msg-file PATH`: enabling any of them saves both system and message text logs, whereas omitting all three keeps output in bounded live buffers (task state, evidence, checkpoints, and bounded conversation recovery always persist).

By default, Global writes `log/global/ucagent-log.log` and `log/global/ucagent-msg.log` under the project root (explicit relative paths resolve against the project root as well). Custom paths apply to their respective top-level log while the unspecified channel uses its default; child paths resolve to absolute paths at launch from each top-level log's directory and filename. The `agents/` subdirectory is reserved for output and skipped (along with the two top-level logs and their rotations) during DUT preparation:

```text
log/global/
  ucagent-log.log
  ucagent-msg.log
  agents/<run_id>/super/<task_id>/<client_id>/
    ucagent-log.log
    ucagent-msg.log
    sub/sub-<encoded_sub_id>/attempt-<N>/
      ucagent-log.log
      ucagent-msg.log
```

Log collection, rotation, and querying follow these rules:

- **Per-role files and rotation**: Each Super execution and Sub attempt writes its own files without copying child bodies into parent logs (private MCP traffic goes to its Sub, shared services to their host, and HTTP events go to system logs without a separate raw transcript). Both channels rotate at 10 MiB with five backups, and completed execution directories stay on disk with no project-wide quota or auto-expiry.
- **Live buffers and query endpoints**: Live buffers hold up to 10,000 events and roughly 1 MiB of text per category (truncating oversized records), queryable during the run via CMD `GET /api/events` with actor-scoped pagination. Once a process exits, only enabled text logs are available—use Master `GET /api/task/{task_id}/logs?client_id=...&channel=messages` (or `channel=system`) with optional `sub_id`, `sub_attempt`, `backup=0..5`, and `download=true` (Task logs default to the Super's two logs plus `preparation.log`, while offline TUI pages show recent message text and the system log path). Framework logs cover framework-captured and backend-published output rather than external CLIs' private model history.
- **Managed subprocess output**: Managed CLIs stream over pipes with bounded startup diagnostics rather than keeping another full stdout/stderr file, temporary Web Console captures are bounded and cleared on exit, and preparation/compilation logs plus external CLI histories follow their own retention policies.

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
