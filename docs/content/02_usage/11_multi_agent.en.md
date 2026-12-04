# Multi-Agent: Global / Super / Sub

`multi` launches three Agent tiers: Global accepts natural-language requests and orchestrates workflows; each Super executes one workflow; Subs execute authorized stages or tasks. `single` is the default mode. TUI and MCP do not change these responsibilities.

## Two Ways to Start

Use ToffeeUT for new verification. Start Global on its own to enter a request interactively, or specify a known DUT at launch.

```bash
# Start only Global, then enter a task in its interface
ucagent --agent-mode multi --backend opencode --tui

# Submit Adder verification directly from the source repository
ucagent ./examples/Adder Adder --agent-mode multi --backend opencode \
  --workflow toffee-ut:ut --max-subagents 2 --tui

# Start interactive Global with Make from the source repository
make multi MULTI_BACKEND=opencode \
  MULTI_OVERRIDES="--override global_agent.root=output"
```

Setting `global_agent.root=output` stores the Global session in the project's `output/default/` and new task workspaces in paths such as `output/task-000001/workspace/`. `global_agent.root` is relative to the project directory and differs from the child workflow artifact directory selected by `--output`; see [Global Agent](13_global_agent.md).

Without an initial task, only Global starts. It opens the TUI by default, does not call the model, and creates no Super/Sub. `--human` selects the Console. `--loop-msg "task"` supplies one initial natural-language request; `--loop` without an explicit workflow submits one request to verify the current DUT.

When both a DUT and `--workflow` are supplied, Global automatically reuses or creates a task for that workflow. It neither waits for input nor asks the model to select the workflow again. In this case, `--loop-msg` adds requirements to that task. After the task ends, Global normally continues accepting instructions. With `--exit-on-completion`, it exits after child tasks finish, results are accepted, and Global sends its final reply; failures return a nonzero exit code.

`--plugin` extends Global's workflow catalog without activating business tools, templates, or stages on Global. Startup discovers installed plugins, repository plugins, and plugins in configured search paths. Each Super loads only the plugin owning its selected workflow. `global_agent.allowed_workflows` can restrict the catalog further; explicit tasks cannot bypass this restriction.

Both entry points share the Agent runtime. `--agent-mode multi` starts Global. A direct task starts Super in its workspace. With `multi_agent.max_workers: 0`, the Super executes the workflow's business tools and Checker gates directly. `--agent-mode single` selects that direct layout and sets the worker limit to zero.

Global uses `--backend`. A launch profile can select the Super backend, and each Sub role can select its own backend. A role inherits Super's backend when its configuration omits `backend`. `--max-subagents` accepts 0–128. `global_agent.max_parallel_supers` controls concurrent Supers.

CLI model execution uses an authenticated, session-specific MCP endpoint. `--mcp-server` additionally exposes a service for separately started clients. Prepare the selected CLI's model connection or login before execution.

See `make multi_help` for the `MULTI_*` variables. `MULTI_DUT` and `MULTI_TASK_WORKFLOW` select the first task; `MULTI_WORKFLOW` only restricts the catalog. `MULTI_UI=--human` selects Console, and `MULTI_OVERRIDES` supplies configuration overrides. Preview the full command with `make -n multi ...`. See [Global Agent](13_global_agent.md) for the catalog, profiles, navigation, and artifacts.

## Architecture and Responsibilities

```mermaid
flowchart TB
    U[User · TUI / Console / CLI task] --> A[Global: natural language and workflow orchestration]
    A -->|ListDUTs / ListWorkflows| D[DUT sources and workflow catalog]
    A -->|StartSuper| P[Master: discover, relaunch or prepare a workspace]
    P --> S[Super AgentSession]
    S -->|Validated workflow results| A
    S -->|SubAgentTool: planning and role selection| Q[MultiAgentService: queue · dependencies · concurrency · budgets]
    Q --> W[Sub AgentSession × N]
    S --> F[Shared get_backend factory and execution contract]
    W --> F
    F --> L[LangChain backend: independent model graph and messages]
    F --> C[External backend: independent CLI process and session]
    L --> T[Restricted tools bound to session identity]
    C <-->|MCP| E[Session-specific endpoints injected by the application]
    E --> T
    T --> R[SubmitTaskResult · wait for execution to settle]
    R --> G[StageDriver + original StageManager / Checker]
    G -->|Acceptance results wake the Super| S
```

- `core/agent/session.py` combines the owner and backend to execute turns consistently. It reuses the single StageManager without preparing the workspace again.
- `core/multi_agent/global_agent` manages the workflow catalog, launch contracts, and result acceptance. The application and runtime own Super process lifecycles.
- `core/multi_agent/super_agent` manages stage authorization, roles, Sub tasks, queues, dependencies, and budgets. It neither launches CLIs nor accesses LangChain graphs directly.
- `core/multi_agent/mode.py` resolves public modes and internal roles consistently.
- `AgentBackendBase` provides `run_turn / cancel / wait_idle / close` and capability declarations. Only one turn runs at a time; a cancellation notification does not mean execution has actually exited.
- The LangChain backend manages model graphs, middleware, context, and model cancellation. `UCAgentCmdLineBackend` manages argv, process groups, private files, and endpoint lifecycles. YAML/templates declare CLI startup, resumption, MCP configuration, and public event fields; a new CLI does not require a new Python backend class.
- `launcher` injects the endpoint factory, `interfaces/server/worker_mcp.py` implements transport, and runtime manages shutdown. Core does not import outer-layer packages.

The six CLI clients share `UCAgentCmdLineBackend`. Each `config_<client>.yaml` in `ucagent/core/backends/assets` declares how that client starts, resumes and connects to its authenticated MCP endpoint.

Clients that support these settings read the context window and output limit from `cli_backend.context_size` and `openai.max_tokens`, respectively. They default to the optional environment variables `OPENAI_CONTEXT_SIZE` and `OPENAI_OUTPUT_SIZE`. For Codex, the model service controls the output limit. Codex uses the Responses API and Claude uses the Anthropic Messages API.

## Configuration and Roles

Put this configuration in the file you pass to `--config`. Global passes that file to Super. Use `global_agent.launch_profiles.<name>.config` for a profile-specific file. A file selected by `global_agent.target_configs.<workflow>` takes precedence for that workflow.

```yaml
backend: {key_name: opencode}       # Global, can be overridden by --backend
runtime_options: {agent_mode: multi}
global_agent:
  launch_profiles:
    standard:
      backend: codex                # Super
      max_subagents: 2
multi_agent:
  default_role: analyst
  delegation_scope: auto
  stage_roles: {review: reviewer}   # Actual stage name
  limits:
    # Cumulative workload limits are disabled unless set to a positive value.
    supervisor_backend_turns: 0
    worker_backend_turns: 0
    supervisor_model_rounds: 0
    worker_model_rounds: 0
    supervisor_tool_calls: 0
    worker_tool_calls: 0
    supervisor_timeout_seconds: 0
    worker_timeout_seconds: 0
    planning_revisions: 0
    # Only consecutive failures trip these limits; success resets the relevant streak.
    tool_error_streak: 8
    backend_error_streak: 3
    checker_repeat_failures: 8
    task_max_attempts: 2        # Cumulative execution starts for the same logical work target
  roles:
    analyst:
      backend: langchain           # Sub
      system: "Produce artifacts for the authorized task and submit the result."
      allowed_tools: [ReadTextFile, EditTextFile]
    reviewer:
      system_file: prompts/reviewer.md
      allowed_tools: [ReadTextFile, EditTextFile]
```

Set `multi_agent.roles.<role>.backend` to select a backend for a Sub role. Choose one prompt source, either `system` or a `system_file` path relative to the task workspace. Role selection follows task `role` → `stage_roles` → `default_role`.

Cumulative tool calls, model rounds, backend turns, planning revisions, and total Super/Sub duration are optional safeguards. Use `0` to disable them. Consecutive tool errors, backend errors, and repeated identical Checker diagnostics stop the current attempt at their thresholds and show the category and count. An automatic workflow gives each stage one recovery for Sub tool errors and one for repeated Checker diagnostics. The framework preserves the existing budget and accepted steps. It gives Super the failure evidence for replanning or recovers the missing submission of a completed subtree. If the same category trips again after recovery, the workflow waits for the operator. `task_max_attempts` limits cumulative execution starts for the same logical work target across plans and restarts; exhausted allowance requires an operator grant. Individual tool-call timeouts still apply as configured.

Tool permissions are the intersection of the role allowlist and workflow tools. The framework binds lifecycle tools to the session identity. Super has planning/status tools and limited read-only tools; Sub cannot delegate again or skip stages globally. Every Sub has independent tool objects, backend, session, and cancellation state.

Global launches an external CLI Super with internal embedding tools disabled. StageManager configures stage-level LLM-assisted review separately through `vmanager.llm_suggestion`.

See [multi-agent.yaml](../../examples/multi-agent.yaml) for a minimal three-tier configuration. The selected plugin workflow supplies the stages and acceptance criteria.

### Model and API settings by Agent layer

| Agent | Model name | API base URL | API key |
| --- | --- | --- | --- |
| Global | `GLOBAL_MODEL_NAME` | `GLOBAL_API_BASE` | `GLOBAL_API_KEY` |
| Super (including single-Agent runs) | `SUPER_MODEL_NAME` | `SUPER_API_BASE` | `SUPER_API_KEY` |
| Sub | `SUB_MODEL_NAME` | `SUB_API_BASE` | `SUB_API_KEY` |

```bash
export SUPER_MODEL_NAME=planning-model
export SUB_MODEL_NAME=worker-model
export SUB_API_BASE=https://worker.example.com/v1
```

Each unset field inherits its common model setting. CLI clients and LangChain's OpenAI provider use the `openai` section, which defaults to `OPENAI_MODEL`, `OPENAI_API_BASE`, and `OPENAI_API_KEY`. Other LangChain providers fall back to their respective sections. CLI clients use their native configuration for fields that also have no common value. A Sub that inherits its Super's backend still resolves the connection using the Sub settings.

In YAML, set `model_name`, `api_base`, and `api_key` under `agent_models.global`, `agent_models.super`, or `agent_models.sub` using the normal config precedence. A Sub role can override those fields through `multi_agent.roles.<role>.model_connection`. LangChain's role-specific `model_overrides` apply last and can set the provider, connection, and context settings. Use `api_key: "$(REVIEW_API_KEY: )"` to load a role-specific key from the environment.

## Planning, Continuous Execution, and Acceptance

<a id="role-tool-matrix"></a>

### Role Tool Matrix

| Caller | `Check` | `Complete` | `CompleteSubStage` | `SubmitTaskResult` |
| --- | --- | --- | --- | --- |
| single Agent | Check the current stage and advance batches | Final acceptance and stage advancement | Not exposed | Not exposed |
| multi Global / Super | Not exposed as a model business tool | Not exposed as a model business tool | Not exposed | Not exposed |
| multi single-stage Sub | One Sub checks all batches continuously | Not exposed | Not exposed | Explicit submission after checks and closing evidence are ready |
| multi subtree Sub | Check the authorized current descendant | Not exposed | Accept and advance the descendant using the latest `step_token` | Explicit submission after all authorized descendants complete |
| multi file-task Sub | Not exposed | Not exposed | Not exposed | Submit against the input/output contract |

`Check` does not submit automatically. Successful `SubmitTaskResult` means submitted and awaiting execution teardown and acceptance, not stage completion. Once all writers stop, the framework rechecks artifacts and applies any root-stage gates; pure groups do not add a parent Checker. See [Multi-Agent Development Architecture](../03_develop/12_multi_agent_architecture.md) for state transitions and ownership.

A Sub may include an optional `handoff` in `SubmitTaskResult`, containing `key_points`, `evidence_refs`, `open_items`, and `next_step`. After both the task and its scope are accepted, Super can copy up to eight exact `source_task_id` values from `accepted_task_handoffs` into the next task's `handoff_from`. Selected notes enter that Sub's initial task message and `CurrentTips.accepted_task_handoffs`. Explain their use in `instruction` and declare required files in `inputs`; handoff references do not change workflow or task file permissions. Notes are Sub reports and must be checked against actual artifacts and Checker results.

```json
{
  "summary": "Completed the current function check.",
  "handoff": {
    "key_points": ["At WIDTH=64, maximum unsigned value plus one produces sum=0 and cout=1."],
    "evidence_refs": ["unit_test/Adder_functions_and_checks.md"],
    "open_items": ["Non-default WIDTH configurations have not been verified."],
    "next_step": "Confirm the target WIDTH is active before reusing the boundary vector."
  }
}
```

Use returned Sub IDs such as `stage-003-build-dut-sub-002` in `handoff_from`; never construct `plan_id/id`. `depends_on` only controls scheduling within a plan and does not make an unaccepted scope eligible. Planning shows the latest eight entries; checkpoints retain the latest 128 plus sources still needed by unfinished tasks. Current artifacts are compared again after recovery. Unknown, unaccepted, or evicted sources are rejected.

`accepted_stage_handoffs` provides recent completed-stage journals and artifact snapshot comparisons. Report and inspect missing or changed artifacts and unavailable snapshots before relying on them. Prior acceptance does not replace current-stage checks.

Super must actually call the model and submit a plan through `SubAgentTool`. The framework does not analyze the task and generate a substitute plan. After submission, the current execution settles and waits for task acceptance events before waking Super; the model is not polled while waiting. A plain text reply continues in the same session and budget rather than counting as task completion. `PauseWorkflow` pauses by issue category; recovery actions and budget rules are described below. Ordinary chat does not re-enter the planning loop.

```json
{"plan_id":"stage-one","scope":"auto","tasks":[{"id":"work","instruction":"Complete the currently authorized stage","role":"analyst"}]}
```

The framework assigns each actual Sub ID when admitting a plan: `stage-NNN-<stage-name>-sub-NNN`, for example `stage-003-build-dut-sub-002`. The stage number is the flattened workflow index plus one. The workflow-authored name is lowercased, non-alphanumeric separators become `-`, and the label is limited to 40 characters (`task` if no ASCII letters or digits remain). The final number counts Sub admissions for that stage within the Super workspace, starting at `001`. Admission reserves the number even if a budget blocks execution or the task is cancelled. A subtree uses its starting stage and retains its ID while advancing descendants. Internal retries retain the ID; a newly dispatched or recovery-finalization Sub gets the next number. Counters persist in the existing checkpoint across Super restarts. Different Supers are distinguished by their parent `task_id`. Older checkpoint IDs, budget references, and artifacts remain intact; new admissions use the new format.

`tasks[].id` remains a plan-local dependency reference that the model may supply, defaulting to `sub-01`, `sub-02` when omitted. It no longer chooses the actual Sub ID; `depends_on` still names these local references. Submission results and `TaskStatus` return actual IDs in `tasks[].task_id`, the original reference in `task_ref` / `plan_id`, and a reference-to-ID mapping in `plans[plan_id].task_refs`. Do not construct `plan_id/id`. Standard Agent snapshots and events use the same actual ID as `worker_id`, while their `task_id` denotes the parent Super. UI labels and messages use the actual ID. Internal execution files live under `.ucagent/multi_agent/<session>/<Sub ID>/<attempt>/`; business files remain in the existing workspace.

Managed MCP submissions must include `CurrentTips.planning_token`. Only one token is valid for each planning step; late calls and duplicate dispatches cannot exceed the current authorization.

- `auto/subtree`: one Sub completes 3.1→3.2→… continuously, calling `CompleteSubStage` with the current `step_token`. Completing a substage or ending with plain text does not create a new task attempt. Premature `SubmitTaskResult` returns `SUBSTAGES_REMAIN`, leaving the same session active for repairs.
- `stage`: handles only the current step. For a batched stage, the same Sub completes all batches through `Check`, supplies required Skill evidence and the stage journal, then submits. Narrowing a subtree's scope requires `scope_reason`.
- `task`: independent file tasks may run in parallel. They must declare concrete inputs/outputs, nonoverlapping outputs, acyclic dependencies, and explicit dependencies on input producers. Check, stage journals, and Skill completion tools are unavailable. Existing artifact contracts and the final stage Checker still apply.

`auto/stage/subtree` delegations inherit workflow `write_dirs / un_write_dirs`. `inputs` specifies required inputs without additionally freezing files the workflow permits editing. `outputs` may be omitted or list only some artifacts; it does not narrow these delegations' write scope. Stage Checkers still accept artifacts. For example, a later stage may keep editing an input API file without declaring it again as an output. Inputs the workflow forbids modifying remain protected by write checks and final content verification.

Split `scope=task` tasks must declare concrete outputs and may write only those outputs. Files in `inputs` but not `outputs` are read-only; list a path in both for in-place editing. An in-place update within one task does not require a self-dependency, but inputs produced by other tasks still require explicit dependencies. Sub's `CurrentTips.file_access` reports the file tools' actual permissions. Split tasks may create parent directories needed for their outputs but cannot write unassigned files. Isolated tasks preserve existing file permissions when publishing updates.

The queue does not truncate tasks exceeding the concurrency limit. A/B must pass artifact acceptance before their dependent C can start. Workers being constructed, running, submitted but not exited, or cancelled but not exited all occupy Sub slots. Super does not occupy a Sub slot. Retries, replanning, and changed plan/task IDs do not reset a logical task's cumulative budget or absolute deadline.

**The exclusive Sub initiates Check; CompleteSubStage completes substages; the framework performs final Complete for the authorized root stage after all Subs exit.** These operations always use the same StageDriver, StageManager, and Checker. Pure grouping nodes do not add a parent Checker. Skill, human review, BatchTask, and signed-evidence gates remain effective. Neither `SubmitTaskResult` nor a zero process exit code proves acceptance. A task that times out after advancing the last substage but before submission cannot make the workflow succeed.

Sub does not expose `Complete`. `Check` validates and advances batches without submitting automatically. `CompleteSubStage` retains current `step_token` authorization and advances only the subtree's current step. For a single stage, first pass `Check` for every batch, then complete required Skill registration and the journal, and finally call `SubmitTaskResult` explicitly. `CurrentTips.submission` and `Check` report submission readiness and next actions. A `ready` submission is rejected while checks fail, batches remain, or closing evidence is missing; the current Sub stays active. Business edits or tool calls that may change results invalidate the previous submission-check receipt and require another `Check`. File-split tasks still submit under their artifact contracts; blocked work can still report `needs_attention`.

Normal batch advancement does not return to Super for replanning. If a real execution failure occurs after a batch advances, recovery planning uses the latest batch state rather than replaying completed batches. Final acceptance still occurs after Sub exits; successful submission only means acceptance is pending. Automatic summarization/clearing on stage completion remains disabled, while threshold-based and manual summarization retain their behavior.

## External Execution, Cancellation, and Output

Session data lives under `.ucagent/multi_agent/<run>/super/` or `<run>/<plan>/<task>/<attempt>/`. Each CLI has its own prompt, stdout/stderr, MCP URL/credentials, and process group. The task cwd is not the session directory: exclusive tasks use the real workspace; parallel file tasks use private copies of declared inputs/existing outputs, then validate and publish declared artifacts after exit.

All CLIs share `UCAgentCmdLineBackend` and describe the external program through configuration rather than brand-specific Python files:

| Configuration | Meaning |
| --- | --- |
| `executable / argv / new_args / resume_args` | Executable, shared arguments, new-session arguments, and resume arguments; always executed as argv, never through a shell |
| `files / env` | Private configuration files in the session directory and process environment; support MCP URLs, credential environment variables, and role tool names |
| `startup_bash_cmd` | With `cfg_bash_enable: true`, run once per selected backend during Global or Super startup. Sub roles that select the same backend share this setup |
| `pre_bash_cmd / cfg_bash_cmd / cfg_bash_enable` | On first preparation, run `pre_bash_cmd` before rendering `files`. Run `cfg_bash_cmd` after rendering when `cfg_bash_enable: true` |
| `output.format / output.events` | Optional JSONL mappings for text, session ID, completion, errors, and usage; raw dictionaries do not enter message logs |
| `inspect / validate` | Optional JSON configuration inspection and validation. File templates can use the `inspect` result |
| `version / versions` | Select launch arguments, config templates, and output mappings by CLI major version. OpenCode detects V1 or V2 by default. Use `--override backend.opencode.args.version=2` to select a version explicitly |
| `multi_agent.cli.yield_timeout_seconds` | Maximum wait after an accepted tool response for the CLI to save context; defaults to 5 seconds; active cancellation does not wait |

The client YAML's `output` describes the stdout protocol selected by its launch arguments. Each file defines the event names and field paths for its client. Set `reasoning` to the text field path of a public reasoning event. Shared extra arguments are configured under `cli_backend` in `setting.yaml`, with per-client overrides under `backend.<name>.args`.

Arguments and files use Jinja templates with `workspace / session_dir / prompt_file / session_id / mcp_url / server_name / tools / managed`. The child process receives its MCP token through `UCAGENT_WORKER_MCP_TOKEN`. `files` renders into the private session directory. A new CLI can declare these fields and inline templates directly in user configuration.

Built-in clients load configuration templates with references such as `{% include 'templates/kilo.json.j2' %}`. Template paths are relative to `ucagent/core/backends/assets`. Each key in `files` specifies the rendered filename.

Set command lists in `backend.<name>.args`. `startup_bash_cmd` runs in the launching Agent's workspace and supports `{CWD}` and `{ASSETS}`. Each separately launched Super initializes its backend and the backends selected by its Sub roles. Session commands run in the current Agent workspace and also have access to `{PORT}` and `$UCAGENT_WORKER_SESSION_DIR`. The framework reports the failed command's position before starting model execution.

Use `--override backend.codex.args.cfg_bash_enable=True` at launch to enable home configuration for Codex. The built-in script creates a base `config.toml` in `CODEX_HOME` or `~/.codex` when the file is absent. Each session passes its own model and MCP settings through its CLI arguments. Set `backend.codex.args.startup_bash_cmd` to supply custom installation commands.

```yaml
backend:
  key_name: client_a
  client_a:
    clss: ucagent.core.backends.UCAgentCmdLineBackend
    args:
      executable: cli-a
      argv: ["{{ executable }}", --config, "{{ session_dir }}/mcp.json"]
      new_args: [run, --json]
      resume_args: [run, --json, --session, "{{ session_id }}"]
      files:
        mcp.json: |
          {"mcpServers":{"ucagent":{"url":{{ mcp_url | tojson }},"headers":{"Authorization":"Bearer {env:UCAGENT_WORKER_MCP_TOKEN}"}}}}
      output:
        format: jsonl
        events:
          - {match: {event: start}, session: conversation}
          - {match: {event: message}, text: body.text}
          - {match: {event: done}, done: true}
```

This is an interface illustration. Adapt arguments, MCP configuration format, credential substitution, and event fields to the target CLI. MCP standardizes tool calls, not CLI startup/resume arguments. Prompts use stdin by default, with `prompt_file` also available. Plain-text CLIs are supported without JSONL; they may resume through independent history in `session_dir` and `resume_args`, but cannot use an unisolated "latest session" in a shared directory. Missing resume configuration or required session IDs produce explicit errors, not replacement sessions masquerading as resumed ones.

The managed Codex profile uses explicit session IDs and a read-only native sandbox. UCAgent authorizes MCP file operations through its own task and tool checks. The OpenCode profile uses an independently named Agent with session-scoped tool permissions. Both profiles disable inherited MCP endpoints. These policies also apply to a direct Super with delegation disabled. For a custom CLI, validate its native tool permissions alongside its MCP permissions.

After submission, the MCP response settles before the generic CLI backend ends the turn. CLI cancellation targets its process group. While actual model requests, child processes, or in-flight tools have not exited, status remains pending and resources are not released early. See [Runtime Control](10_runtime_control.md) for Console shutdown grace periods and forced exit.

By default, `log/ucagent-log.log` records scheduling events and `log/ucagent-msg.log` records messages; override them with `--log-file/--msg-file`. Events correlate backend/session/task/attempt. Messages retain existing text-body filtering: raw external-event dictionaries do not enter the model or message body, and unknown CLI events remain in private stdout. Required planning_token/step_token values remain in the actual protocol.

`TaskStatus` reports cumulative backend turns, managed tool calls, and remaining time. Internal CLI model rounds that cannot be observed appear as null, not a fabricated zero. `SubAgentTool.call_count` counts actual tool calls; worker counts are tracked separately by `metrics.worker_starts`.

LangChain Super/Sub have independent Langfuse callbacks correlated to the same run/session, and the shared client closes only after execution settles. HTTP client isolation and repair of invalid tool JSON within the original session are preserved. CLIs record only available public text, tool events, and usage; MCP alone cannot reveal their complete internal model context.

## Validation Boundaries

Automated tests cover both three-tier launch paths, independent child processes and MCP transport, real Checkers and artifact receipts, exit after results return to Global, and Super/Sub dependency scheduling, continuous substages, and cancellation. End-to-end process tests use offline CLI decision scripts and do not replace real-model or actual Adder/EDA verification.

Sub queue recovery after restart, nested Subs, and combining multi with Master are not supported yet.

For cross-workflow chains, Global creates a subsequent Super after upstream acceptance; see [Workflow Handoff](12_workflow_handoff.md).

## Issue Categories, Pausing, and Recovery

During planning, Super can call `ReportStageIssue` to send Global a suspected stage definition, Checker, or acceptance contract problem with evidence and a suggested action. Global reads the report in `AgentStatus.stage_issues`. After reporting, Super can continue delegating or call `PauseWorkflow` if an external decision is required.

Policies depend on issue categories rather than specific tool names or error strings:

| Category | Common action | Recovery condition |
| --- | --- | --- |
| `repairable` | Return failure and Checker feedback to Super for replanning within the existing budget | New execution passes acceptance |
| `capability` | Check capabilities declared by actually authorized tools; require using available capabilities when conditions are already satisfied | Missing conditions pass rechecking |
| `environment` | Show missing environment/input conditions and concrete actions | Verifiable conditions pass; unverified items remain explicitly marked |
| `input` | Preserve state and ask a concrete question | A reply arrives |
| `review` | Use the existing review entry point and version validation | Review passes; an ordinary reply cannot replace approval |
| `budget` | Pause and show cumulative consumption and suggested additions | The operator explicitly grants the corresponding budget |
| `operator` | Settle execution and preserve files and progress | The operator resumes |

Sub reports unfinished work with `SubmitTaskResult(status="needs_attention", summary=..., issue=...)`.
`issue` contains `kind`, `summary`, `next_action`, and optional `conditions` and `evidence_ids`. Runtime generates actual call evidence. Unverifiable judgments are labeled Agent reports; model text is not proof of permission or environment failure. `ready` still requires stage Checker acceptance.

```json
{
  "status": "needs_attention",
  "summary": "A required input is missing; other completed work is preserved",
  "issue": {
    "kind": "environment",
    "summary": "Missing inputs/requirements.md",
    "next_action": "Provide the input, then recheck and continue",
    "conditions": [{"kind": "file_exists", "value": "inputs/requirements.md"}],
    "evidence_ids": []
  }
}
```

Built-in condition checks include `file_exists`, `file_writable` (workspace write policy), `tool_available`, and `capability_available`. Their `value` is a workspace-relative path, tool name, or capability name as appropriate. Tools can declare `capabilities`; Sub's `CurrentTips` returns actually available tools and capabilities. Trusted extensions can register read-only checks through `service.requirement_checks.register(name, check)`, whose callback accepts `(service, record, value)` and returns a Boolean. Unknown checks appear as unverified and never execute arbitrary checking commands.

Super distinguishes these inputs:

- Ordinary text or `MessageSuper`: supplemental guidance delivered at the next planning boundary, without automatically resuming paused tasks.
- `chat "question"`: read-only discussion that neither submits plans, changes the pause reason, nor consumes stage planning revisions. The model call still obeys execution-time and call-count limits.
- TUI status-card actions `Resume`, `Reply`, `Add budget`, and `Review`: submit the corresponding operation. `/resume`, `/reply reply text`, and `/budget` are also available.
- Console `workflow_recovery`: reads the current issue, budget, and available actions. `workflow_recover` accepts structured recovery requests, for example:

```text
workflow_recover {"issue_id":"ID from current status","action":"grant","grant":{"planning_revisions":3,"worker_tool_calls":100},"message":"Continue with the additional requirements"}
```

Budget additions apply to the current stage or specific logical task. Consumption is not reset, and past grants remain in history. Renaming a plan cannot refresh its budget. Human waiting time does not consume Sub execution time, but individual tool timeouts remain effective. Repeating the same recovery request starts execution only once; an old issue ID cannot recover a new issue. Recovery waits for old execution to exit so two executions cannot write to the same task concurrently.

Pausing preserves the workspace and accepted progress. If declared inputs or artifacts of an accepted stage change during the pause, recovery revalidates from the earliest affected stage and clears stale review, read, and Skill-completion evidence for that stage and later stages. Pause/resume applies to live sessions; after a process has exited, use Global's retry entry point to continue the original workspace with a new `client_id`.

Super persists budgets, pending decisions and guidance in its original workspace. Relaunch restores these without approving reviews or resetting consumption. Global and Web share Master launch, queue, relaunch, logs and result history; TUI pages, layout and interactions remain. See [Global Agent](13_global_agent.md) for default sessions and continuation.
