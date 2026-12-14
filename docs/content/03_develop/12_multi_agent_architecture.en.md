
# Multi-Agent Development Architecture

This page is for maintainers of scheduling, authorization, backends, and acceptance. [Multi-Agent](../02_usage/11_multi_agent.en.md) and [Global Agent](../02_usage/13_global_agent.en.md) define user startup and tool contracts; [Architecture](02_architecture.en.md) describes general layering.

## Roles, Processes, and Source Ownership

```text
Global host: persistent conversation, catalog, task reuse and result notifications
  └─ Shared Master: preparation, launch queue, lifecycle, history and result acceptance
     └─ Super task process: one workflow, StageManager, planning and delegation
        └─ Sub execution session: authorized scope, role tools, backend and submission
```

The tree shows delegation of responsibilities. Global calls Master through a task client. The Master service can be hosted by Global or by a separately running Web Master for the same project. Master starts each Super in its own task process; Super schedules Sub sessions within that process, and command-line backends launch their own CLI processes. LangChain and CLI backends follow the same workflow authorization and acceptance rules.

| Source | Ownership |
| --- | --- |
| `ucagent/core/multi_agent/mode.py` | Public single/multi modes and internal Super identity validation |
| `ucagent/core/multi_agent/global_agent/` | Workflow catalog, launch contracts, role tools, artifact receipt validation |
| `ucagent/runtime/agent_sessions.py` | Persistent conversation references, compatible-task discovery, task operations and notifications |
| `ucagent/runtime/task_contracts.py` / `ucagent/runtime/agent_view.py` | Transport-independent task client contract and shared Global/standalone TUI state projection |
| `ucagent/runtime/task_queue.py` | Ordering, per-session parallelism and resource capacity over the same task records |
| `ucagent/runtime/task_store.py` / `ucagent/runtime/workflow_evidence.py` | Transactional management commits, history and budgets; exit-evidence verification and accepted snapshot publication |
| `ucagent/runtime/agent_events.py` / `ucagent/runtime/events.py` | Serialized Global delivery, bounded recovery and live event buffers |
| `ucagent/interfaces/server/api_master/` | Shared Web/Multi HTTP routes, executors and preparation/relaunch coordination; `task_client.py` implements the HTTP adapter |
| `ucagent/interfaces/server/api_cmd/` | Shared runtime state, events, operations, pause, guidance and review |
| `ucagent/core/multi_agent/super_agent/service.py` | Plans, Sub scheduling, cancellation, and post-execution acceptance |
| `ucagent/core/multi_agent/super_agent/supervisor.py` | StageDriver, scope leases, exclusive mutation ownership, and step tokens |
| `ucagent/core/multi_agent/super_agent/worker.py` | Sub tool binding, input/output boundaries, and submission prerequisites |
| `ucagent/core/agent/session.py` / `ucagent/core/backends/cmdline.py` | Backend sessions and client endpoint/configuration/process lifecycle |

The `launcher` connects these components and injects the endpoint factory and task client; core does not import runtime or interfaces to construct network services. Global owns cross-workflow selection in public `multi`, and managed Supers run with `runtime_options.workflow_handoff_enabled` disabled. Same-process handoff is a separate internal path implemented by `ucagent/launcher/workflow_handoff.py`, `ucagent/runtime/workflow_handoff.py`, and `ucagent/core/workflow/`. See [public workflow handoff](../02_usage/12_workflow_handoff.en.md).

## Project Paths and Ownership

`util/project.py` resolves the project root and reads/writes `.ucagent/project.json`. `launcher/preparation.py` retains the project controller lease until shutdown, derives execution/log paths, and passes `project_root` separately from the task workspace. Single executes at the project root; Global executes under `output/default/global/`; internal Supers retain their own task workspace without declaring another project. Source discovery excludes project logs and managed output trees. Preparation allows an [explicitly selected task workspace](../02_usage/15_workspaces.en.md#configuration-inputs-and-logs) as the source.

`api_master/projects.py` registers roots in the existing workspace store and reuses launch/relaunch and task execution. It validates the shared identity and controller lease rather than creating another scheduler. A standalone Web Master keeps management records in `.ucagent/master_db/` and its controller state in `.ucagent/master/`. This avoids writing a business project's stage checkpoint. Layouts, configuration and user-facing constraints are specified in [Project Workspaces](../02_usage/15_workspaces.md).

`tests/test_project_workspaces.py` covers default paths, locks, CLI/Web reopening, independent single/single, multi/multi and mixed lifetimes, project-local plugin discovery, and Global→Super→Sub completion. `tests/test_project_page.js` covers page registration and execution controls.

## Master and Runtime Boundaries

`AgentSessions` receives a `TaskClient`; it does not construct HTTP paths, decode response envelopes or catch requests exceptions. The HTTP adapter maps connection failures to `TaskUnavailable` and missing tasks to `TaskNotFound`. Global and standalone TUI share state projection. Runtime snapshots cannot overwrite task identity, process state or accepted evidence, or merge another client's state into the current execution.

Master owns the task collection, launch lock, and executors. `TaskQueue` orders that collection and checks per-session concurrency and named resource capacity. Master can release these allocations after a heartbeat reports `waiting_human` and `workers_drained=true`; the active execution still owns its workspace. `TaskStore` and `WorkflowEvidence` receive explicit data and a history root. Master's monitor probes processes and services; list queries read only the selected page and may lag by one monitor cycle. Each Global notification pass reads at most 100 changes and 100 active references before querying the matching tasks. Detail views and pending continuations can query the selected task's CMD without probing all processes.

`AgentSessions` implements `ContinueSuper` by selecting process recovery and following it through in the existing notification loop. Pending requests bind the current client and original interruption; asynchronous commands are queried by operation ID without resubmission. Recovery does not authorize a later interruption. Cancellation withdraws pending continuation; reopening Global marks unfinished continuations interrupted until a new request. Master retains launch, stop and capacity ownership.

Source manifests and generic copying share exclusions; ordinary hidden files participate in the digest. Master validates and saves the manifest on admission, compares it before and after preparation, and verifies bytes while copying. The selected configuration file is covered by the resolved business-configuration digest, so changing model providers can still reuse business progress. Changed inputs fail explicitly and require resubmission; they cannot silently replace content under the old business identity.

Persistence has these boundaries:

- `TaskStore` commits changed records, indexed counts and change events in one WAL/FULL transaction in `management.sqlite3`. Reads do not implicitly commit pending mutations. Private launch material remains in restricted digest-referenced files. Logs, receipts and accepted artifacts retain their locations; these external files are not part of the database transaction. Old JSON records are read only by explicit offline import.
- Inbox retains all pending input, 20 terminal turns and up to 2000 characters of the last assistant reply per turn. Historical entries retain identity/request/state deduplication only. Recovery is independent of output logging.
- EventBuffer retains bounded live events only. Optional text files reuse producer logging plus runtime output sinks, route by actor context to separate handlers, and use explicit deferral to avoid duplicate terminal/system/raw writes. Both multi channels rotate and release worker handlers after teardown.

## Event Attribution and Display Contract

Producers distinguish messages and system output with `source`, `kind`, and `message_role`. Super/Sub TUI routes events to Messages or Console through `event_display.py` and excludes HTTP. Attribution uses structured fields such as `worker_id` and `worker_attempt`. Each private MCP service belongs to its session, and shared services belong to the host. Events carry `id` and `time`; pages use `generation`, `cursor`, and `gap` to handle restarts and buffer eviction.

Tool-event `text` is the display projection, while `content` holds the original body. The MCP adapter prefers a tool's `format_mcp_message`; otherwise it applies the existing `display_result` to results and renders remaining dictionaries/lists through `format_message_value`. Strings remain verbatim and actual MCP return values are unchanged. Display fields cannot replace protocol data or acceptance evidence. See [Global Agent](../02_usage/13_global_agent.en.md#local-message-and-log-archives) for log paths and retention boundaries.

## Do Not Collapse Every State into done

| Layer | What passing or ending means | What it does not imply |
| --- | --- | --- |
| BatchTask | Current batch artifacts pass and the next batch may begin | Entire stage completion |
| Sub submission | Result submitted and execution preparing to stop | Process/tool teardown or final artifact acceptance |
| Sub validation | Authorized inputs/outputs pass their checks | Final gates for the whole delegated scope pass |
| StageDriver finalization | All writers stopped and applicable scope acceptance passed | Super has exited or Global received the result |
| Super receipt | Runtime recorded workflow completion and artifact digests | Master verified task/client identity, exit outcome, and files |
| Master acceptance | Exit, stage and artifact evidence passed review and Global can use the result | Global has processed the result notification |
| Global request completion | Child tasks are terminal and result notifications processed | Process exit, which also depends on the exit option |

UI snapshots, scheduling state, and business receipts must retain their distinct meanings. See [Global Agent](../02_usage/13_global_agent.en.md) for evidence locations and exit conditions.

## Authorization and Stage Advancement

StageDriver acquires a lease for a delegation, recording its root, descendant sequence, and expected stage position. It calls the existing StageManager under exclusive ownership; late requests cannot bypass an invalid lease or changed current stage.

- `Check` runs existing validation and BatchTask transitions for the authorized step. The next normal batch stays with the same Sub rather than returning to Super for replanning.
- `CompleteSubStage` advances only the current authorized descendant using the latest `step_token`. Continue with the returned tips/token. Under a valid lease, using an old token returns `STALE_STEP_TOKEN`.
- `step_token` authorizes descendant progression; it is not the `control_revision` used by HTTP/human review. They guard different stale-write scopes and are not interchangeable.
- A single-stage `ready` submission requires valid current checks, all batches passed, applicable Skill evidence, and a journal. Tools that may change business results invalidate the previous check credential and require another `Check`.
- Subtree submission requires all authorized descendants to finish. File tasks receive no stage tools and validate explicit input/output and artifact contracts. `needs_attention` can report unfinished work but cannot bypass success gates.

The [role tool matrix](../02_usage/11_multi_agent.en.md#role-tool-matrix) defines availability and callers. Do not re-expose root-stage `Complete` to Subs or supervisors.

## Submission, Teardown, and Final Acceptance

After a Sub returns its result, its execution thread still owns tool/backend cleanup, protected-input checks, and declared-artifact validation/publication. Construction, running, submitted-but-not-exited, and cancelling-but-not-exited tasks retain capacity. Receiving submission text must not free slots or start conflicting writers.

Once all writers stop, `_accept_scope` recomputes artifact digests and calls `StageDriver.finish`. Ordinary roots run their existing final gates; a pure group closes the scope after its descendants finish without adding a fictional parent Checker. These branches represent different stage structures, not different standards of business correctness.

After Super exits with code zero, Master requires the final exit heartbeat and verifies the receipt's task/workspace/client identity, workflow, stages and artifacts. Master checks the bytes and publishes a read-only accepted snapshot. Global uses that result for handoff. Reading or copying the snapshot rechecks its digests.

## Cancellation, Recovery, and Security

Cancel requests, backend termination, tool draining, and scope release are separate events. Recovery planning must use the latest batch state; changing plan/task names must not reset cumulative budgets or completed batches. Live paused tasks recover through CMD. Exited tasks continue in place through the shared `/api/relaunch`, retaining task/workspace identity with a new client.

VerifyStage resolves declared file membership for both read gates and recovery snapshots. The existing pause snapshot covers completed stages and the current stage; it is a pause-time comparison baseline, not a stage-completion receipt. Startup restores StageManager progress and Super interruption state first. A pending interruption defers current-checker initialization until recovery compares the files. Revalidation reuses `invalidate_from`, preserving files, history and BatchTask checkpoints. Stage-entry actions are separate from rebuilding process state. Global's existing notification loop owns CMD operation tracking; the transport does not poll the same operation again.

The existing workflow progress file (`.ucagent/ucagent_info.json` by default, or `vmanager.progress_file`) owns task recovery state. Its `multi_agent` section stores Super budgets, pending decisions, guidance and pause evidence; workflow identity uses the existing fields, and stage identity uses the stable `name` in each stage record rather than its changing display title. Recovered issue IDs are derived from recovery history. Batch lists belong to `stages_info[index].meta_data.batches`, keyed by checker index and batch name; they restore after stage metadata is loaded. StageManager is the single atomic writer. Nested or overlapping stage, batch and recovery updates defer publication until all participating updates finish, preserving the latest published state without taking the Super lock from the writer. This commits saved state together; it does not make external tool execution transactional. Runtime configuration, artifact history and Master records retain their separate owners. Workspaces containing separate Super or batch recovery files are explicitly rejected before progress is written; use the matching UCAgent version or a new workspace. Existing runtime data is not migrated or overwritten.

Stage and subtree tasks inherit the workflow write policy. Split file tasks can write only declared outputs. With an MCP backend, they work on private copies of declared inputs and existing outputs, then publish validated artifacts. LangChain file tasks write in the original workspace through restricted file tools. Directory isolation, read-only restrictions and MCP authorization do not provide an OS sandbox. Endpoint credentials and generated configuration must stay out of public diagnostics.

## Validation After Changes

- Expired leases, wrong stages, stale tokens, duplicate/late submissions cannot advance stages.
- Multi-batch work retains one Sub; recovery uses current batch state, and premature submission does not end a repairable session.
- Cover acceptance and rejection for subtree/single-stage, pure-group/gated-root, and file-task scopes separately.
- Reject post-submission artifact changes, protected-input changes, missing journal/Skill evidence, and forged receipts.
- Cancellation retains capacity through teardown and finalizes only after all writers stop; missing CLI session IDs cannot resume unrelated conversations.
- Test shared Master preparation failures, in-place relaunch, receipt identity/digest errors, result notifications and automatic exit. Cover hidden inputs and changes during queueing/copying, task deletion, batch queries, archive deduplication, truncated-event recovery and interrupted multi-file commits, as well as writer leases, persistent allocation, late heartbeats, submission idempotency and durable budgets.

Deterministic offline backends validate scheduling and protocols, not real models, MCP client capability restrictions, or EDA integration. Keep public identifiers and startup examples synchronized through contract tests as well.

Documentation regression has two layers: `tests/test_docs_contracts.py` runs with the unit tests to check launch examples, expanded Make commands, example imports, and bilingual identifiers. `tests/test_docs_i18n.py` requires documentation dependencies and checks the built site's bilingual pages, navigation, and anchors. Run `mkdocs build -f mkdocs.yml --strict` after page or navigation changes. `tests/test_dependency_boundaries.py` checks the layer constraints.


## History Storage and Resource Bounds

| Area | Current behavior |
| --- | --- |
| Master management state | SQLite serves indexed queries; transactions update only changed records and maintain counts |
| Global references and notifications | References and deduplication markers persist. Global rotates batches of active references and consumes change cursors; a full inbox leaves the cursor unchanged |
| Finished Super plans | Drained older plans are archived when no current recovery issue references them; current plans and recovery records are retained |
| Regular heartbeats | Carry current summaries. Finished Subs transfer in batches of at most 20, acknowledged after Master commits them; shutdown drains unacknowledged batches |
| Completed operations | An anonymous on-disk SQLite database retains results. Runtime objects are released after threads exit; the current instance can still query results by ID |
| File displays and pages | Recent file scans share a one-second cache; Sub baselines use temporary disk indexes. Only active pages poll, and two hidden page objects are retained |

Each record collection caches at most 64 clean records and 2 MiB of serialized data. Dirty or externally held active records remain pinned. SQLite uses a 2 MiB page cache. File-display queries share a one-second cache capped at 16 queries and 2 MiB of path data; worker change/deletion baselines use temporary disk indexes. These are not hard RSS limits. With fixed active work, history grows on disk; active tasks, pending input, large artifacts and explicit source discovery/history searches still have costs. History is not automatically deleted.

Master's `/api/tasks` accepts `after` or `before` and a `limit` of up to 100. `/api/task-changes` uses a numeric cursor. Task details use `/api/task/{task_id}`; append `/history` or `/workers` to page through executions or Subs, and `/execution/{client_id}` or `/worker/{client_id}/{worker_id}` for exact records. CMD's `/api/runtime/status` includes only active operation metadata. `/api/operations?after=...&limit=...` pages completions, and `/api/operations/{operation_id}` returns details. Queue dispatch reads up to 100 indexed candidates per pass and advances its window when none can run. Web reorder updates only one complete contiguous window.

Task lists accept repeated `status` parameters, such as `status=running&status=stopping`, selecting their union within the same indexed page while preserving the other scope filters. During shutdown, Global queries active states together, tracks accepted stop requests by `task_id/client_id`, and checks draining at 0.5-second intervals. Uncertain transport results remain retryable; executions already stopping receive no duplicate stop. Admitted control calls and task cleanup must finish before closure.

A CMD `operation_id` must belong to the current executor; business results with `id/state` fields are not sufficient. Synchronous guidance returns a queryable completed command operation whose result contains the separate guidance queue state. Command acceptance does not mean the guidance has been consumed.

Super history lives in `.ucagent/multi_agent/history/<history_id>.sqlite3` inside the business workspace. The progress checkpoint retains this identity, cumulative metrics and stable budget references. A fresh workflow gets a new identity; resumed work reuses its original identity. Automatic planning time still consumes archived budgets; human wait and stopped-process time do not. StageManager remains authoritative for stages and batches.

Stop Global, Master and all Supers, back up management/progress state, then explicitly import old data:

```bash
python -m ucagent.runtime.task_store import-json /absolute/project/.ucagent/master_db
python -m ucagent.runtime.task_store import-session /absolute/session/default
python -m ucagent.runtime.task_store import-super /absolute/workspace/.ucagent/ucagent_info.json
```

For custom progress locations, pass the actual JSON file to `import-super`. Master/Global imports use their existing writer leases, temporary databases, integrity checks and atomic publication. Master retains the original JSON; Global saves the old manifest as `session.pre-import.json`. If the database was published but the manifest was not updated, repeat the same Global import command to finish publication. Super import converts the checkpoint to include a history ID and budget references without resetting stage evidence or balances. It appends `.pre-import.json` to the filename for the backup. Older Supers do not use this import lock and must be stopped first. Resolve any old Master `pending_commit.json` under its original version before importing. Runtime does not automatically convert old state.

`tests/test_runtime_scaling.py` grows history through 100, 1000 and 10000 records, checking cache/allocation bounds, indexed polling work, incremental writes, import locking and failed-publication recovery. Operation tests also cover 2000 completions. These deterministic checks do not replace a long real-backend soak.


### Presentation snapshots and UI resources

Task summaries, presentation and acceptance evidence have separate owners. Master's `displays` collection stores full stage titles, failures, elapsed time, statistics, tool counts and recent files by `task_id/client_id`; summary responses exclude these details. Supers save current presentation during execution and capture final values before releasing runtime resources. A local copy lives at `.ucagent/display/<client_id>.json`. Master acknowledges durable revisions, rejects stale updates after final capture, and never uses presentation as acceptance evidence.

Live, disconnected and completed pages share stage rendering. Disconnects retain the last observed values; completion freezes timers. Missing historical measurements are shown as unavailable. Sub statistics are captured after execution settles and before the worker object is released; stage results are updated after parent validation. The parent CMD endpoint `/api/runtime/worker/{worker_id}` reads one Sub without collecting sibling file changes or statistics.

Live trees, individual Sub reads and persisted presentation share scheduler facts and display data from the same attempt. Capture retries when a worker is retried, archived or replaced, with at most three attempts. Repeated conflicts return HTTP 503 on live routes, allowing views to retain their last valid content rather than mixing old statistics with a new attempt. File scans do not hold the scheduler lock.

Global expands branches through `/api/task/{task_id}/children`, retaining only the displayed pages. Task and worker history support forward and backward cursors. Active counts cover the selected source/workflow scope rather than one page. Global task pagination appears below the right Agent tree only when multiple pages exist. Super pages show stages and the Sub tree directly, with history navigation inside the tree; Sub pages omit descendant UI. Super/Sub pages expose a clickable `ESC Back` footer shortcut using the same action as the Escape key; open help, scroll mode or completion suggestions are dismissed before returning to the previous screen. Sub names use `stage-number-stage-name-sub-number`: both numbers start at 1, and the Sub number comes from the persisted per-stage creation sequence, with current and archived workers merged in stage order. Read errors appear in the affected section. Web history opens readable `/task/history/` details.

Evicted pages retain drafts, bounded message tails, Console content, positions and column sizes in a session-private anonymous SQLite database. This is UI-session storage, not a cross-process log archive; existing logging settings still determine availability after restart. Hidden pages stop status and event polling; restored pages retain automatic following or manual scrolling. Completed browsing freezes only after final display capture and the drained exit heartbeat, with bounded retries while either is pending. Full background display capture runs at most every 30 seconds for unchanged stage/worker state; stage/worker transitions and shutdown capture immediately. File age is derived from timestamps rather than persisted on each heartbeat. Live detail polling remains unchanged.

To recover missing stage presentation for completed executions in Master's current task records, stop Master and run:

```bash
python -m ucagent.runtime.task_store repair-displays /absolute/project/.ucagent/master_db
```

The repair takes the writer lease, creates `management.before-display-repair.sqlite3`, and first reads the matching local display copy from the registered workspace. Without that copy, it restores only observed stage fields from the matching execution's final heartbeat. It is repeatable and does not alter acceptance or artifacts, or infer missing model/tool/file statistics. If both the local copy and final heartbeat have been deleted, this operation cannot recover the display.
