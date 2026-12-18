
# Multi-Agent Development Architecture

This page is for maintainers of scheduling, authorization, backends, and acceptance. [Multi-Agent](../02_usage/11_multi_agent.md) and [Global Agent](../02_usage/13_global_agent.md) define user startup and tool contracts; [Architecture](02_architecture.md) describes general layering.

## Roles, Processes, and Source Ownership

```text
Global host: persistent conversation, catalog, task reuse and result notifications
  └─ Shared Master: preparation, launch queue, lifecycle, history and result acceptance
  └─ Super child process: one workflow, StageManager, planning and delegation
       └─ Sub execution session: authorized scope, role tools, backend and submission
```

This is a responsibility tree rather than a one-process-per-role mapping: Super runs as its own child process and schedules Sub sessions, while command-line backends spawn their own CLI processes. LangChain and CLI backends enforce the same authorization and acceptance boundaries rather than relying on prompt promises for isolation.

| Source | Ownership |
| --- | --- |
| `ucagent/core/multi_agent/mode.py` | Public single/multi modes and internal Super identity validation |
| `ucagent/core/multi_agent/global_agent/` | Workflow catalog, launch parameters, role tools, and artifact receipt validation |
| `ucagent/runtime/agent_sessions.py` | Persistent conversation references, compatible-task discovery, task operations, and notifications |
| `ucagent/runtime/task_contracts.py` / `agent_view.py` | Transport-independent task client interface and shared Global/standalone TUI state view |
| `ucagent/runtime/task_queue.py` | Ordering, per-session parallelism, and resource capacity over the shared task records |
| `ucagent/runtime/task_store.py` / `workflow_evidence.py` | Recoverable management commits, history, and budgets; exit-evidence verification and immutable artifact publication |
| `ucagent/runtime/agent_events.py` / `events.py` | Serialized Global delivery, bounded recovery, and live event buffers |
| `ucagent/interfaces/server/api_master/` | Shared Web/Multi HTTP routes, executors, and preparation/relaunch coordination; `task_client.py` implements the HTTP adapter |
| `ucagent/interfaces/server/api_cmd/` | Shared runtime state, events, operations, pause, guidance, and review |
| `ucagent/core/multi_agent/super_agent/service.py` | Plans, Sub scheduling, cancellation, and post-execution acceptance |
| `ucagent/core/multi_agent/super_agent/supervisor.py` | StageDriver, scope leases, exclusive mutation ownership, and step tokens |
| `ucagent/core/multi_agent/super_agent/sub.py` | Sub tool binding, input/output boundaries, and submission prerequisites |
| `ucagent/core/agent/session.py` / `ucagent/core/backends/cmdline.py` | Backend sessions and client endpoint/configuration/process lifecycle |

The launcher wires these components and injects endpoints and process-launch capabilities; core modules never import runtime or interfaces to stand up network services. Global owns cross-workflow selection in multi mode; see [Workflow Handoff](../02_usage/12_workflow_handoff.md).

## Project Paths and Ownership

`util/project.py` defines the shared paths and identities. `launcher/preparation.py` holds each execution lease and keeps `project_root` separate from the task workspace. Single and Super use `.ucagent/project.json` in their respective directories. Global uses `global/.ucagent/global.json`. Master owns the management database and preparation queue. Discovery excludes sibling tasks, controller state and logs.

`runtime/project_runs.py` owns local project execution identities, private endpoint registration and read-only snapshots. The launcher binds a loopback CMD listener to the existing runtime. Web checks allowed roots in `api_master/project_routes.py`. An attached TUI uses `interfaces/server/project_client.py` to access the same queries. Global enforces task visibility in `api_cmd/session_routes.py` and pins dashboards to an execution and attempt in `actor_proxy.py`. `SavedGlobalViews` reads the archived tree without starting Master.

`util/project.py` allocates task IDs and names task directories. `runtime/task_workspaces.py` builds the same preparation job for Single and Super. CLI waits for preparation during startup, Make forwards CLI arguments, and Master schedules preparation in its existing task queue. Web form and DUT source adaptation belongs to `api_master/manual_launch.py`, which reuses shared task allocation, preparation, execution and recovery.

`api_master/projects.py` registers roots in the existing workspace store and reuses launch/relaunch and task execution. It validates the shared identity and controller lease rather than creating another scheduler. A standalone Web Master keeps management records in `.ucagent/master_db/` and its controller state in `.ucagent/master/`. This avoids writing a business project's stage checkpoint. Layouts, configuration and user-facing constraints are specified in [Project Workspaces](../02_usage/15_workspaces.md).

`tests/test_project_workspaces.py` covers default paths, locks, CLI/Web reopening, independent single/single, multi/multi and mixed lifetimes, project-local plugin discovery, and Global→Super→Sub completion. `tests/test_project_page.js` covers page registration and execution controls.

## Master and Runtime Boundaries

`AgentSessions` receives a `TaskClient`; it does not construct HTTP paths, decode response envelopes or catch requests exceptions. The HTTP adapter maps connection failures to `TaskUnavailable` and missing tasks to `TaskNotFound`. Global and standalone TUI share state projection. Runtime snapshots cannot overwrite task identity, process state or accepted evidence, or merge another client's state into the current execution.

Master retains the single task collection, launch lock and executors. `TaskQueue` orders that collection and evaluates capacity without a second queue or task database. `TaskStore` and `WorkflowEvidence` receive explicit data and a history root, never a Master object. The Master monitor probes processes/services; list and detail queries read its snapshot. Each notification pass reads at most 100 changes and 100 active references before querying those tasks; lists read only their selected page. Detail views and pending continuations may query the selected task's CMD without probing every task. Lists may lag by one monitor cycle.

`AgentSessions` implements `ContinueSuper` by selecting process recovery and following it through in the existing notification loop. Pending requests bind the current client and original interruption; asynchronous commands are queried by operation ID without resubmission. Recovery does not authorize a later interruption. Cancellation withdraws pending continuation; reopening Global marks unfinished continuations interrupted until a new request. Master retains launch, stop and capacity ownership.

Source manifests and generic copying share exclusions; ordinary hidden files participate in the digest. Master validates and saves the manifest on admission, compares it before and after preparation, and verifies bytes while copying. The selected configuration file is covered by the resolved business-configuration digest, so changing model providers can still reuse business progress. Changed inputs fail explicitly and require resubmission; they cannot silently replace content under the old business identity.

Persistence has these boundaries:

- `TaskStore` commits changed records, indexed counts and change events in one WAL/FULL transaction in `management.sqlite3`. Reads do not implicitly commit pending mutations. Private launch material remains in restricted digest-referenced files. Logs, receipts and accepted artifacts retain their locations; these external files are not part of the database transaction. Old JSON records are read only by explicit offline import.
- Inbox retains all pending input, 20 terminal turns and up to 2000 characters of the last assistant reply per turn. Historical entries retain identity/request/state deduplication only. Recovery is independent of output logging.
- `EventBuffer` classifies Message and Console before pagination. `Transcript` stores the two bounded channels per execution. Optional text files reuse producer logging plus runtime output sinks, route by actor context to separate handlers, and use explicit deferral to avoid duplicate terminal/system/raw writes. Both multi channels rotate and release Sub handlers after teardown.

## Multi-Agent Runtime Views

- `GlobalViews` reads the task tree, counts, and conversation from the current `AgentSessions`. Initial pages and changes use the same workflow and source-root checks. Keep the page position separate from the change watermark. Advance the source cursor even when all changes are filtered out. Remove rows that leave the scope and reload the current page.
- `TaskViews` serves Super and Sub details and events for both Global and standalone attach. An execution is identified by `task_id` and `client_id`. A Sub also needs `sub_id` and `sub_attempt`. Retries start with independent statistics and cursors. A temporary disconnect can freeze a previous snapshot of the same actor as read-only. Report permission failures and deleted records to the caller.
- `ManagementViews` binds to one Master's `TaskStore` and `TaskQueue` for paged tasks, execution history, and children. Each Master reads its own records. The server retains authentication, publication, process monitoring, and log draining after exit.

`final` marks the last display snapshot. `partial` indicates missing display data. While the owning Super is running, the Sub page checks for retries even if the previous attempt is marked `final`. A read-only Super page can stop fetching final history only after the Master confirms `history_complete` and children load successfully. Display fields cannot override execution identity or acceptance decisions.

## Event Attribution and Display Contract

Producers identify messages and system output using source/kind/message_role. Web and TUI share the Message and Console classification in `runtime/transcript.py`. Both channels exclude HTTP access records. Web switches between the channels in one panel. The TUI displays them separately. Attribution uses sub_id/sub_attempt and explicit service ownership, never text prefixes.

Tool-event `text` is only the display string while `content` keeps the raw body. The MCP adapter prefers a tool's `format_mcp_message`, falling back to `display_result` and then `format_message_value` for remaining dicts or lists (plain strings stay verbatim and the underlying MCP return value is unchanged). Display fields never substitute for protocol data or acceptance evidence; see [Global Agent](../02_usage/13_global_agent.md#local-message-and-log-archives) for log paths and retention limits.

## Do Not Collapse Every State into done

| Layer | What passing or ending means | What it does not imply |
| --- | --- | --- |
| BatchTask | Current batch artifacts pass and the next batch may begin | Entire stage completion |
| Sub submission | Result submitted and execution preparing to stop | Process/tool teardown or final artifact acceptance |
| Sub validation | Authorized inputs/outputs pass their checks | Final gates for the whole delegated scope pass |
| StageDriver finalization | All writers stopped and applicable scope acceptance passed | Super has exited or Global received the result |
| Super receipt | Runtime recorded workflow completion and artifact digests | Master verified task/client identity, exit outcome, and files |
| Global request completion | Child tasks are terminal and result notifications processed | Process exit, which also depends on the exit option |

UI snapshots, scheduling state, and business receipts track different layers of progress and keep their own fields and semantics rather than aliasing one to another. See [Global Agent](../02_usage/13_global_agent.md) for evidence locations and exit conditions.

## Authorization and Stage Advancement

StageDriver acquires a lease for each delegation—recording its root, descendant sequence, and expected stage position—and calls `StageManager` under exclusive ownership so late requests cannot bypass an expired lease or a changed stage.

- `Check` runs existing validation and `BatchTask` transitions for the authorized step; moving to the next batch stays with the same Sub instead of returning to Super for replanning.
- `CompleteSubStage` advances only the active authorized descendant and requires the latest `step_token`; continue with the returned tips and token, as a stale token returns `STALE_STEP_TOKEN` and must not be replayed.
- `step_token` authorizes descendant progression and is distinct from the `control_revision` used by HTTP/human review—they guard different stale-write scopes and are not interchangeable.
- A single-stage `ready` submission requires passing current checks, all batches completed, applicable Skill evidence, and a stage journal; tool calls that can mutate business artifacts invalidate the prior check credential and require a fresh `Check`.
- Subtree submission requires all authorized descendants to finish. File tasks receive no stage tools and are validated against explicit input/output and artifact rules. `needs_attention` can report unfinished work but never bypasses acceptance gates.

Tool availability and callers are governed by the [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix); root-stage `Complete` stays hidden from Sub and supervisor roles.

## Submission, Teardown, and Final Acceptance

After a Sub returns its result, its execution thread still owns tool/backend cleanup, protected-input checks, and validation or publication of declared artifacts. Construction, running, submitted-but-not-exited, and cancelling-but-not-exited tasks all retain capacity; receiving submission text never frees slots early or starts conflicting writers.

Once all writers stop, `_accept_scope` recomputes artifact digests and calls `StageDriver.finish`. Ordinary roots run their existing final gates, whereas pure grouping roots close the scope once their authorized descendants finish without inventing a synthetic parent Checker—these are two stage structures under the same correctness standard.

After Super actually exits, Master verifies task/workspace/client identity, workflow, stages, and artifacts in the framework receipt and persists an immutable accepted snapshot for Global to reference. A zero exit code, a model's completion claim, or an unverified receipt file alone is insufficient, and runtime records are not a manual recovery interface.

## Cancellation, Recovery, and Security

Cancel requests, backend termination, tool draining, and scope release are separate events. Recovery planning must read the latest batch state, and renaming plans or tasks must never reset cumulative budgets or completed batches. Live paused tasks recover via CMD; exited tasks continue in place through `/api/relaunch`, keeping the task and workspace identity with a new client.

- **Stage file sets and pause snapshots**: `VerifyStage` resolves declared file membership consistently for both read gates and recovery snapshots. The pause snapshot covers completed stages and the active stage as a pause-time baseline rather than a completion receipt; startup restores `StageManager` progress and Super interruption state first, deferring current-checker initialization on pending interruptions until recovery finishes comparing files. Revalidation reuses `invalidate_from` while preserving files, history, and `BatchTask` checkpoints.
- **Progress file ownership**: Task recovery state lives in the workflow progress file (`.ucagent/ucagent_info.json` by default, or `vmanager.progress_file`). Its `multi_agent` section tracks Super budgets, pending decisions, guidance, and pause evidence; stages are keyed by their stable `name` rather than changing display titles, recovered issue IDs come from recovery history, and batch lists sit in `stages_info[index].meta_data.batches`. `StageManager` is the single atomic writer—deferring nested or overlapping stage, batch, and recovery updates until all participating updates finish without taking the Super lock (this commits state together, rather than making external tools transactional).
- **Layout boundaries**: Runtime configuration, artifact history, and Master records keep their own owners. Workspaces containing legacy standalone Super or batch recovery files are rejected before progress is written; resume with the matching UCAgent version or use a fresh workspace rather than expecting automatic migration.

Stage and subtree tasks inherit the workflow write policy, while split file tasks work on private copies of declared inputs/outputs and publish validated artifacts. Directory isolation, read-only rules, and MCP authorization do not constitute an OS sandbox—native CLI capabilities need separate controls, and endpoint credentials or generated configs must stay out of public diagnostics.

## Validation After Changes

- Expired leases, wrong stages, stale tokens, duplicate/late submissions cannot advance stages.
- Multi-batch work retains one Sub; recovery uses current batch state, and premature submission does not end a repairable session.
- Cover acceptance and rejection for subtree/single-stage, pure-group/gated-root, and file-task scopes separately.
- Reject post-submission artifact changes, protected-input changes, missing journal/Skill evidence, and forged receipts.
- Cancellation retains capacity through teardown and finalizes only after all writers stop; missing CLI session IDs cannot resume unrelated conversations.
- Test shared Master preparation failures, in-place relaunch, receipt identity/digest errors, result notifications and automatic exit. Cover hidden inputs and changes during queueing/copying, task deletion, batch queries, archive deduplication, truncated-event recovery and interrupted multi-file commits, as well as writer leases, persistent allocation, late heartbeats, submission idempotency and durable budgets.

Deterministic offline backends validate scheduling and protocols, not real models, MCP client capability restrictions, or EDA integration. Keep public identifiers and startup examples synchronized through contract tests as well.

Documentation regression has two layers: `tests/test_docs_contracts.py` runs with ordinary unit tests to check launch examples, expanded Make commands, example imports, and bilingual identifiers; `tests/test_docs_i18n.py` requires documentation dependencies and checks the actual site's bilingual pages, navigation, and anchors. Neither replaces the other; run `mkdocs build -f mkdocs.yml --strict` after page or navigation changes. `tests/test_dependency_boundaries.py` checks layer constraints through root-package imports.


## History Storage and Resource Bounds

Master records and Global references are indexed on disk, with incremental transactions instead of whole-history loading/saving. Global rotates batches of active references and consumes change cursors; inbox pressure does not acknowledge undelivered changes. Drained Super plans leave hot state once no current recovery decision references them. Their budgets and results remain queryable.

Each record collection caches at most 64 clean records and 2 MiB of serialized data while pinning dirty or externally held active records; SQLite uses a 2 MiB page cache, and file-display queries share a one-second cache (up to 16 queries and 2 MiB of path data) with Sub change/deletion baselines stored in temporary disk indexes. These are cache bounds rather than hard RSS limits—with steady active work, history grows on disk, though active tasks, pending inputs, large artifacts, and explicit discovery/history searches still carry memory costs, and disk history is not pruned automatically.

- **Pagination and queue dispatch**: `/api/tasks` pages via `after/limit` (up to 100 entries) and `/api/task-changes` uses a numeric cursor; task details, execution pages, and Sub pages live at `/api/task/{task_id}`, `/history`, and `/subs` (with individual Sub details at `/sub/{client_id}/{sub_id}`). `/api/runtime/status` includes active operation metadata only, while `/api/operations?after=...&limit=...` pages completions and operation-ID queries fetch full results. Queue dispatch reads 100 indexed candidates per window and advances when none are runnable; Web reordering updates one contiguous window, and only active TUI pages poll (two hidden pages retain drafts while older pages are evicted).
- **Status filters and shutdown**: Task lists accept repeated `status` parameters (such as `status=running&status=stopping`) to filter by their union within the same indexed page alongside other scope filters. During shutdown, Global queries active states together, tracks accepted stop requests by `task_id/client_id`, and polls draining every 0.5 seconds (retrying uncertain transport outcomes without duplicating stops for executions already stopping) until admitted control calls and cleanup finish.

A CMD `operation_id` must belong to the current executor—business results containing `id/state` fields are not sufficient on their own. Synchronous guidance returns a queryable completed command operation whose result carries the guidance queue state, and command acceptance does not imply the guidance has already been consumed.

Super history lives in `.ucagent/multi_agent/history/<history_id>.sqlite3` inside the business workspace, with the progress checkpoint tracking `history_id`, cumulative metrics, and stable budget references (new workflows allocate a fresh identity; resumed work reuses its original one). Automatic planning time still consumes archived budgets while human wait and stopped-process time do not, and `StageManager` remains authoritative for stages and batches.

A CMD `operation_id` must belong to the current executor; business results with `id/state` fields are not sufficient. Synchronous guidance returns a queryable completed command operation whose result contains the separate guidance queue state. Command acceptance does not mean the guidance has been consumed.

Super history lives in `.ucagent/multi_agent/history/<history_id>.sqlite3` inside the business workspace. The progress checkpoint retains this identity, cumulative metrics and stable budget references. A fresh workflow gets a new identity; resumed work reuses its original identity. Automatic planning time still consumes archived budgets; human wait and stopped-process time do not. StageManager remains authoritative for stages and batches.

The current Multi contract uses `agent_role`, `sub_id`, `sub_attempt`, `task_ref`, and `profile`, with Super checkpoint version `3` and the `subs` history collection. Management records or checkpoints using superseded names are not converted automatically. Preserve their directories and evidence, and use a new management directory and independent task for revalidation. Global sessions use the current directory and manifest. The offline imports below apply to Master and Super.

Stop Global, Master and all Supers, back up management/progress state, then explicitly import old data:

```bash
python -m ucagent.runtime.task_store import-json /absolute/project/.ucagent/master_db
python -m ucagent.runtime.task_store import-super /absolute/workspace/.ucagent/ucagent_info.json
```

For custom progress locations, pass the actual JSON file to `import-super`. Master import uses its writer lease, a temporary database, integrity checks and atomic publication, retaining the original JSON. Super import converts budget references without resetting stage evidence or balances and creates `.pre-import.json`; older Supers do not participate in this import lock, so the operator must stop them first. An old pending Master commit must first recover under its original version. Runtime does not silently convert or overwrite old state.

`tests/test_runtime_scaling.py` tests history growth across 100, 1,000, and 10,000 records—verifying cache/allocation bounds, indexed polling, incremental writes, import locking, and failed-publication recovery—plus 2,000 completed operations. These deterministic checks complement rather than replace long-running real-backend soak tests.


### Presentation snapshots and UI resources

Task summaries, presentation, and acceptance evidence have separate owners:

Live, disconnected and completed pages share stage rendering. Disconnects retain the last observed values; completion freezes timers. Missing historical measurements remain unavailable rather than becoming zero. Sub statistics are captured before backend shutdown, with stage results updated after parent validation. The parent CMD endpoint `/api/runtime/sub/{sub_id}` reads one Sub without collecting sibling file changes or statistics.

Live trees, individual Sub reads and persisted presentation share scheduler facts and display data from the same attempt. Capture retries when a Sub is retried, archived or replaced, with at most three attempts. Repeated conflicts return HTTP 503 on live routes, allowing views to retain their last valid content rather than mixing old statistics with a new attempt. File scans do not hold the scheduler lock.

Global expands branches through `/api/task/{task_id}/children`, retaining only the displayed pages. Task and Sub history support forward and backward cursors. Active counts cover the selected source/workflow scope rather than one page. Global task pagination appears below the right Agent tree only when multiple pages exist. Super pages show stages and the Sub tree directly, with history navigation inside the tree; Sub pages omit descendant UI. Super/Sub pages expose a clickable `ESC Back` footer shortcut using the same action as the Escape key; open help, scroll mode or completion suggestions are dismissed before returning to the previous screen. Sub names use `stage-number-stage-name-sub-number`: both numbers start at 1, and the Sub number comes from the persisted per-stage creation sequence, with current and archived Subs merged in stage order. Read errors appear in the affected section. Web history opens readable `/task/history/` details.

Evicted pages retain drafts, bounded message tails, Console content, positions and column sizes in a session-private anonymous SQLite database. This is UI-session storage, not a cross-process log archive; the runtime transcript is stored separately. Hidden pages stop status and event polling; restored pages retain automatic following or manual scrolling. Completed browsing freezes only after final display capture and the drained exit heartbeat, with bounded retries while either is pending. Full background display capture runs at most every 30 seconds for unchanged stage/Sub state; stage/Sub transitions and shutdown capture immediately. File age is derived from timestamps rather than persisted on each heartbeat. Live detail polling remains unchanged.

To recover stage presentation for existing completed executions, stop Master and run:

```bash
python -m ucagent.runtime.task_store repair-displays /absolute/project/.ucagent/master_db
```

The repair takes the writer lease, creates `management.before-display-repair.sqlite3`, and first reads the matching local display copy from the registered workspace. Without that copy, it restores only observed stage fields from the matching execution's final heartbeat. It is repeatable and does not alter acceptance or artifacts, or infer missing model/tool/file statistics. If both the local copy and final heartbeat have been deleted, this operation cannot recover the display.
