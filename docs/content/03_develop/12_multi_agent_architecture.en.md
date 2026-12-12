
# Multi-Agent Development Architecture

This page is for maintainers of scheduling, authorization, backends, and acceptance. [Multi-Agent](../02_usage/11_multi_agent.md) and [Global Agent](../02_usage/13_global_agent.md) define user startup and tool contracts; [Architecture](02_architecture.md) describes general layering.

## Roles, Processes, and Source Ownership

```text
Global host: persistent conversation, catalog, task reuse and result notifications
  └─ Shared Master: preparation, launch queue, lifecycle, history and result acceptance
  └─ Super child process: one workflow, StageManager, planning and delegation
       └─ Sub execution session: authorized scope, role tools, backend and submission
```

This is a responsibility tree, not one Python process per role. Super is a separate task process; Super schedules Sub sessions, whose command-line backends launch their own CLI processes. LangChain and CLI backends share authorization/acceptance boundaries; natural-language promises do not provide isolation.

| Source | Ownership |
| --- | --- |
| `ucagent/core/multi_agent/mode.py` | Public single/multi modes and internal Super identity validation |
| `ucagent/core/multi_agent/global_agent/` | Workflow catalog, launch contracts, role tools, artifact receipt validation |
| `ucagent/runtime/agent_sessions.py` | Persistent conversation references, compatible-task discovery, task operations and notifications |
| `ucagent/runtime/task_contracts.py` / `agent_view.py` | Transport-independent task client contract and shared Global/standalone TUI state projection |
| `ucagent/runtime/task_queue.py` | Ordering, per-session parallelism and resource capacity over the same task records |
| `ucagent/runtime/task_store.py` / `workflow_evidence.py` | Recoverable management commits, history and budgets; exit-evidence verification and immutable artifact publication |
| `ucagent/runtime/agent_events.py` / `events.py` | Serialized Global delivery, bounded recovery and live event buffers |
| `ucagent/interfaces/server/api_master/` | Shared Web/Multi HTTP routes, executors and preparation/relaunch coordination; `task_client.py` implements the HTTP adapter |
| `ucagent/interfaces/server/api_cmd/` | Shared runtime state, events, operations, pause, guidance and review |
| `ucagent/core/multi_agent/super_agent/service.py` | Plans, Sub scheduling, cancellation, and post-execution acceptance |
| `ucagent/core/multi_agent/super_agent/supervisor.py` | StageDriver, scope leases, exclusive mutation ownership, and step tokens |
| `ucagent/core/multi_agent/super_agent/sub.py` | Sub tool binding, input/output boundaries, and submission prerequisites |
| `ucagent/core/agent/session.py` / `ucagent/core/backends/cmdline.py` | Backend sessions and client endpoint/configuration/process lifecycle |

The application connects these components and injects endpoint and launcher capabilities; core does not import runtime or interfaces to construct network services. Global owns public multi workflow selection; the internal engine in `core/workflow/` is not part of this public startup chain. See [Workflow Handoff](../02_usage/12_workflow_handoff.md).

## Project Paths and Ownership

`util/project.py` resolves the project root and reads/writes `.ucagent/project.json`. `launcher/preparation.py` retains the project controller lease until shutdown, derives execution/log paths, and passes `project_root` separately from the task workspace. Single executes at the project root; Global executes under `output/default/global/`; internal Supers retain their own task workspace without declaring another project. Source discovery and preparation exclude project logs and managed output trees.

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
- EventBuffer retains bounded live events only. Optional text files reuse producer logging plus runtime output sinks, route by actor context to separate handlers, and use explicit deferral to avoid duplicate terminal/system/raw writes. Both multi channels rotate and release Sub handlers after teardown.

## Event Attribution and Display Contract

Producers identify messages and system output using source/kind/message_role. Super/Sub TUI selects Messages or Console through `event_display.py`, excludes HTTP, and has no Console tab bar. Attribution uses sub_id/sub_attempt and explicit service ownership, never text prefixes.

Tool-event `text` is the display projection, while `content` holds the original body. The MCP adapter prefers a tool's `format_mcp_message`; otherwise it applies the existing `display_result` to results and renders remaining dictionaries/lists through `format_message_value`. Strings remain verbatim and actual MCP return values are unchanged. Display fields cannot replace protocol data or acceptance evidence. See [Global Agent](../02_usage/13_global_agent.en.md#local-message-and-log-archives) for log paths and retention boundaries.

## Do Not Collapse Every State into done

| Layer | What passing or ending means | What it does not imply |
| --- | --- | --- |
| BatchTask | Current batch artifacts pass and the next batch may begin | Entire stage completion |
| Sub submission | Result submitted and execution preparing to stop | Process/tool teardown or final artifact acceptance |
| Sub validation | Authorized inputs/outputs pass their checks | Final gates for the whole delegated scope pass |
| StageDriver finalization | All writers stopped and applicable scope acceptance passed | Super has exited or Global received the result |
| Super receipt | Runtime recorded workflow completion and artifact digests | Master verified task/client identity, exit outcome, and files |
| Global request completion | Child tasks are terminal and result notifications processed | Process exit, which also depends on the exit option |

UI snapshots, scheduling state, and business receipts must retain their distinct meanings; do not rename or copy fields merely to make them appear consistent. See [Global Agent](../02_usage/13_global_agent.md) for evidence locations and exit conditions.

## Authorization and Stage Advancement

StageDriver acquires a lease for a delegation, recording its root, descendant sequence, and expected stage position. It calls the existing StageManager under exclusive ownership; late requests cannot bypass an invalid lease or changed current stage.

- `Check` runs existing validation and BatchTask transitions for the authorized step. The next normal batch stays with the same Sub rather than returning to Super for replanning.
- `CompleteSubStage` advances only the current authorized descendant using the latest `step_token`. Continue with the returned tips/token; an old token returns `STALE_STEP_TOKEN` and must not be blindly replayed.
- `step_token` authorizes descendant progression; it is not the `control_revision` used by HTTP/human review. They guard different stale-write scopes and are not interchangeable.
- A single-stage `ready` submission requires valid current checks, all batches passed, applicable Skill evidence, and a journal. Tools that may change business results invalidate the previous check credential and require another `Check`.
- Subtree submission requires all authorized descendants to finish. File tasks receive no stage tools and validate explicit input/output and artifact contracts. `needs_attention` can report unfinished work but cannot bypass success gates.

The [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix) defines availability and callers. Do not re-expose root-stage `Complete` to Subs or Supers just to make tool names uniform.

## Submission, Teardown, and Final Acceptance

After a Sub returns its result, its execution thread still owns tool/backend cleanup, protected-input checks, and declared-artifact validation/publication. Construction, running, submitted-but-not-exited, and cancelling-but-not-exited tasks retain capacity. Receiving submission text must not free slots or start conflicting writers.

Once all writers stop, `_accept_scope` recomputes artifact digests and calls `StageDriver.finish`. Ordinary roots run their existing final gates; a pure group closes the scope after its descendants finish without adding a fictional parent Checker. These branches represent different stage structures, not different standards of business correctness.

After Super actually exits, Master verifies task/workspace/client identity, workflow, stages and artifacts, and saves an immutable accepted snapshot. Global references that result. A zero exit code, a model's completion claim, or a receipt file alone is insufficient. Runtime records are not a manual recovery interface.

## Cancellation, Recovery, and Security

Cancel requests, backend termination, tool draining, and scope release are separate events. Recovery planning must use the latest batch state; changing plan/task names must not reset cumulative budgets or completed batches. Live paused tasks recover through CMD. Exited tasks continue in place through the shared `/api/relaunch`, retaining task/workspace identity with a new client.

VerifyStage resolves declared file membership for both read gates and recovery snapshots. The existing pause snapshot covers completed stages and the current stage; it is a pause-time comparison baseline, not a stage-completion receipt. Startup restores StageManager progress and Super interruption state first. A pending interruption defers current-checker initialization until recovery compares the files. Revalidation reuses `invalidate_from`, preserving files, history and BatchTask checkpoints. Stage-entry actions are separate from rebuilding process state. Global's existing notification loop owns CMD operation tracking; the transport does not poll the same operation again.

The existing workflow progress file (`.ucagent/ucagent_info.json` by default, or `vmanager.progress_file`) owns task recovery state. Its `multi_agent` section stores Super budgets, pending decisions, guidance and pause evidence; workflow identity uses the existing fields, and stage identity uses the stable `name` in each stage record rather than its changing display title. Recovered issue IDs are derived from recovery history. Batch lists belong to `stages_info[index].meta_data.batches`, keyed by checker index and batch name; they restore after stage metadata is loaded. StageManager is the single atomic writer. Nested or overlapping stage, batch and recovery updates defer publication until all participating updates finish, preserving the latest published state without taking the Super lock from the writer. This commits saved state together; it does not make external tool execution transactional. Runtime configuration, artifact history and Master records retain their separate owners. Workspaces containing separate Super or batch recovery files are explicitly rejected before progress is written; use the matching UCAgent version or a new workspace. Existing runtime data is not migrated or overwritten.

Stage/subtree tasks inherit workflow write policy; split file tasks use private copies of declared inputs/outputs and publish validated artifacts. Directory isolation, read-only restrictions, and MCP authorization are not an OS sandbox; native CLI capabilities require separate controls. Endpoint credentials and generated configuration must stay out of public diagnostics.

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

Each record collection caches at most 64 clean records and 2 MiB of serialized data. Dirty or externally held active records remain pinned. SQLite uses a 2 MiB page cache. File-display queries share a one-second cache capped at 16 queries and 2 MiB of path data; Sub change/deletion baselines use temporary disk indexes. These are not hard RSS limits. With fixed active work, history grows on disk; active tasks, pending input, large artifacts and explicit source discovery/history searches still have costs. History is not automatically deleted.

Heartbeats carry current summaries without rendering complete missions, Subs or file scans. Final Sub views transfer in pages of 20, acknowledged only after Master commits them; shutdown drains unacknowledged pages. Completed operation results use an anonymous disk database for the current runtime lifetime, releasing thread/event objects after actual exit. `/api/runtime/status` includes active operation metadata only; `/api/operations?after=...&limit=...` pages completions and operation-ID queries retrieve results.

`/api/tasks` uses `after/limit` (maximum 100); `/api/task-changes` uses a numeric cursor. Task details, execution pages and Sub pages use `/api/task/{task_id}`, `/history` and `/subs`; exact Sub details use `/sub/{client_id}/{sub_id}`. Queue dispatch reads 100 indexed candidates at a time and advances its window when none can run. Web reorder updates only a complete contiguous window. Only active TUI pages poll; two hidden pages retain drafts and older pages are released.

Task lists accept repeated `status` parameters, such as `status=running&status=stopping`, selecting their union within the same indexed page while preserving the other scope filters. During shutdown, Global queries active states together, tracks accepted stop requests by `task_id/client_id`, and checks draining at 0.5-second intervals. Uncertain transport results remain retryable; executions already stopping receive no duplicate stop. Admitted control calls and task cleanup must finish before closure.

A CMD `operation_id` must belong to the current executor; business results with `id/state` fields are not sufficient. Synchronous guidance returns a queryable completed command operation whose result contains the separate guidance queue state. Command acceptance does not mean the guidance has been consumed.

Super history lives in `.ucagent/multi_agent/history/<history_id>.sqlite3` inside the business workspace. The progress checkpoint retains this identity, cumulative metrics and stable budget references. A fresh workflow gets a new identity; resumed work reuses its original identity. Automatic planning time still consumes archived budgets; human wait and stopped-process time do not. StageManager remains authoritative for stages and batches.

The current Multi contract uses `agent_role`, `sub_id`, `sub_attempt`, `task_ref`, and `profile`, with Super checkpoint version `3` and the `subs` history collection. Management records or checkpoints using superseded names are not converted automatically. Preserve their directories and evidence, and use a new management directory and independent task for revalidation. The offline imports below handle older storage layouts with current fields; they do not migrate superseded naming contracts.

Stop Global, Master and all Supers, back up management/progress state, then explicitly import old data:

```bash
python -m ucagent.runtime.task_store import-json /absolute/project/.ucagent/master_db
python -m ucagent.runtime.task_store import-session /absolute/session/default
python -m ucagent.runtime.task_store import-super /absolute/workspace/.ucagent/ucagent_info.json
```

For custom progress locations, pass the actual JSON file to `import-super`. Master/Global imports use their writer leases, temporary databases, integrity checks and atomic publication, retaining original JSON. Repeating a Global import can finish manifest publication after an interruption. Super import converts budget references without resetting stage evidence or balances and creates `.pre-import.json`; older Supers do not participate in this import lock, so the operator must stop them first. An old pending Master commit must first recover under its original version. Runtime does not silently convert or overwrite old state.

`tests/test_runtime_scaling.py` grows history through 100, 1000 and 10000 records, checking cache/allocation bounds, indexed polling work, incremental writes, import locking and failed-publication recovery. Operation tests also cover 2000 completions. These deterministic checks do not replace a long real-backend soak.


### Presentation snapshots and UI resources

Task summaries, presentation and acceptance evidence have separate owners. Master's `displays` collection stores full stage titles, failures, elapsed time, statistics, tool counts and recent files by `task_id/client_id`; summary responses exclude these details. Supers save current presentation during execution and capture final values before releasing runtime resources. A local copy lives at `.ucagent/display/<client_id>.json`. Master acknowledges durable revisions, rejects stale updates after final capture, and never uses presentation as acceptance evidence.

Live, disconnected and completed pages share stage rendering. Disconnects retain the last observed values; completion freezes timers. Missing historical measurements remain unavailable rather than becoming zero. Sub statistics are captured before backend shutdown, with stage results updated after parent validation. The parent CMD endpoint `/api/runtime/sub/{sub_id}` reads one Sub without collecting sibling file changes or statistics.

Live trees, individual Sub reads and persisted presentation share scheduler facts and display data from the same attempt. Capture retries when a Sub is retried, archived or replaced, with at most three attempts. Repeated conflicts return HTTP 503 on live routes, allowing views to retain their last valid content rather than mixing old statistics with a new attempt. File scans do not hold the scheduler lock.

Global expands branches through `/api/task/{task_id}/children`, retaining only the displayed pages. Task and Sub history support forward and backward cursors. Active counts cover the selected source/workflow scope rather than one page. Global task pagination appears below the right Agent tree only when multiple pages exist. Super pages show stages and the Sub tree directly, with history navigation inside the tree; Sub pages omit descendant UI. Super/Sub pages expose a clickable `ESC Back` footer shortcut using the same action as the Escape key; open help, scroll mode or completion suggestions are dismissed before returning to the previous screen. Sub names use `stage-number-stage-name-sub-number`: both numbers start at 1, and the Sub number comes from the persisted per-stage creation sequence, with current and archived Subs merged in stage order. Read errors appear in the affected section. Web history opens readable `/task/history/` details.

Evicted pages retain drafts, bounded message tails, Console content, positions and column sizes in a session-private anonymous SQLite database. This is UI-session storage, not a cross-process log archive; existing logging settings still determine availability after restart. Hidden pages stop status and event polling; restored pages retain automatic following or manual scrolling. Completed browsing freezes only after final display capture and the drained exit heartbeat, with bounded retries while either is pending. Full background display capture runs at most every 30 seconds for unchanged stage/Sub state; stage/Sub transitions and shutdown capture immediately. File age is derived from timestamps rather than persisted on each heartbeat. Live detail polling remains unchanged.

To recover stage presentation for existing completed executions, stop Master and run:

```bash
python -m ucagent.runtime.task_store repair-displays /absolute/project/.ucagent/master_db
```

The repair takes the writer lease, creates `management.before-display-repair.sqlite3`, and first reads the matching local display copy from the registered workspace. Without that copy, it restores only observed stage fields from the matching execution's final heartbeat. It is repeatable and does not alter acceptance or artifacts, or infer missing model/tool/file statistics. If both the local copy and final heartbeat have been deleted, this operation cannot recover the display.
