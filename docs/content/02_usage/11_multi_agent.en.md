# Multi-Agent: Global / Super / Sub

`multi` launches three Agent tiers: Global accepts natural-language requests and orchestrates workflows; each Super executes one workflow; Subs execute authorized stages or tasks. `single` is the default mode. TUI and MCP do not change these responsibilities.

## Two Ways to Start

For unit testing, start Global on its own to enter a request interactively, or specify a known DUT at launch.

```bash
# Start only Global, then enter a task in its interface
ucagent --agent-mode multi --backend opencode --tui

# Submit Adder verification directly from the source repository
ucagent --agent-mode multi --backend opencode --max-subagents 2 --tui \
  --loop-msg "Perform ToffeeUT verification on examples/Adder"

# Start interactive Global with Make from the source repository
make multi MULTI_BACKEND=opencode

# Independent second project
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

CLI and Make create `./workspace` automatically. After `make multi MULTI_BACKEND=opencode`, enter “Perform ToffeeUT verification on examples/Adder”. Global uses the original source and prepares the task workspace automatically; no manual DUT copy is needed. Its Global session uses `output/default/`, and tasks use `output/task-000001/workspace/`; no output-root override is needed. Change workspace for another independent project. `--output` selects workflow artifacts, not the project root. See [Project Workspaces](15_workspaces.md).

Without an initial task, Global and its management service start without calling the model or creating a Super/Sub. The default interface is the TUI; `--human` selects Console, and `--exit-on-completion` disables automatic interface selection. `--loop-msg "task"` supplies one initial natural-language request. With a DUT but no selected workflow, `--loop` submits one request to verify that DUT.

With a DUT and an application selection such as `--application toffee-ut:ut`, Global automatically reuses or creates a task for the selected workflow without asking the model to choose it. Here, `--loop-msg` adds requirements to that task. Global normally continues accepting instructions. With `--exit-on-completion`, it exits once tracked tasks are terminal and result notifications have been processed. Request or task failures return a nonzero exit code.

`multi.global.policy.application_selectors` extends Global's workflow catalog without activating business tools, templates, or stages on Global. Startup discovers installed plugins, repository plugins, and plugins in configured search paths. Each Super loads its selected applications and plugins and executes one workflow. `multi.global.policy.allowed_workflows` can restrict the catalog further; explicit tasks cannot bypass this restriction.

Single execution reuses the Agent execution implementation and performs its own workflow. Multi execution starts Global, which launches Supers that delegate work to Subs.

`--backend` selects the backend for the current single or Global Agent. For Super, override the selection with `multi.super.agent.backend.key_name` or a launch profile; for Sub, use `multi.sub.agent.backend.key_name` or a role override. Omitted Agent fields inherit by scope. `--max-subagents` overrides per-Super Sub concurrency (1–128, package default 5); `multi.global.policy.max_parallel_supers` controls Super concurrency.

CLI model execution uses an authenticated, session-specific MCP endpoint. `--mcp-server` additionally exposes a service for separately started clients. Prepare the selected CLI's model connection or login before execution.

See `make multi_help` for the `MULTI_*` variables. `MULTI_DUT` and `MULTI_TASK_WORKFLOW` select the first task; `MULTI_WORKFLOW` only restricts the catalog. `MULTI_UI=--human` selects Console, and `MULTI_OVERRIDES` supplies configuration overrides. Preview the full command with `make -n multi ...`. See [Global Agent](13_global_agent.en.md) for the catalog, profiles, navigation, and artifacts.

## Architecture and Responsibilities

```mermaid
flowchart TB
    U[User · TUI / Console / CLI task] --> A[Global: natural language and workflow orchestration]
    A -->|ListDUTs / ListWorkflows| D[DUT sources and workflow catalog]
    A -->|StartSuper| P[Master: discover, relaunch or prepare a workspace]
    P --> S[Super AgentSession]
    S -->|Process exit and run receipt| P
    P -->|Accepted result| A
    S -->|SubAgentTool: planning and role selection| Q[MultiAgentService: queue · dependencies · concurrency · budgets]
    Q --> W[Sub AgentSession × N]
    W -->|Through session-scoped tools| R[SubmitTaskResult · wait for execution to settle]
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

The six built-in clients (OpenCode, Claude, Copilot, Qwen, Kilo and Codex) share `UCAgentCmdLineBackend`. Each `ucagent/core/backends/assets/config_<client>.yaml` declares how that client starts, resumes and connects to its authenticated MCP endpoint.

Clients that support these settings read the context window and output limit from `common.agent.cli_backend.context_size` and `common.agent.openai.max_tokens`, respectively. They default to the optional environment variables `OPENAI_CONTEXT_SIZE` and `OPENAI_OUTPUT_SIZE`. For Codex, the model service controls the output limit. Codex uses the Responses API and Claude uses the Anthropic Messages API.

## Configuration and Roles

Put this example in the file you pass to `--config`. It selects Codex for Super under the `standard` profile and LangChain for tasks assigned the built-in `worker` role. Workflows can select their own roles, such as `toffee_ut_runner` for unit testing. See [Global's child configuration precedence](13_global_agent.en.md#configuring-the-workflow-catalog) for workflow- or profile-specific configuration files.

```yaml
runtime_options:
  agent_mode: multi
common:
  agent:
    backend:
      key_name: opencode
multi:
  global:
    launch_profiles:
      standard:
        super:
          agent:
            backend:
              key_name: codex
          delegation:
            max_subagents: 2
  super:
    delegation:
      delegation_scope: auto
      limits:
        supervisor_backend_turns: 0
        worker_backend_turns: 0
        supervisor_model_rounds: 0
        worker_model_rounds: 0
        supervisor_tool_calls: 0
        worker_tool_calls: 0
        supervisor_timeout_seconds: 0
        worker_timeout_seconds: 0
        planning_revisions: 0
        tool_error_streak: 8
        backend_error_streak: 5
        task_max_attempts: 5
  sub:
    roles:
      worker:
        agent:
          backend:
            key_name: langchain
vmanager:
  checker_repeat_failures: 8
```

Set `multi.sub.roles.<role>.agent.backend.key_name` to override a role's backend. A custom role must declare exactly one of `system` or `system_file`. The file must be readable and nonempty at Super startup; relative paths resolve against the task workspace. New tasks select a role in this order: task `role` → `stage_roles` (keyed by the workflow stage `name`) → `default_role` (package default `worker`). A follow-up task that submits results for a finished subtree retains the original role unless the plan specifies one.

Cumulative tool calls, model rounds, backend turns, planning revisions, and Super/Sub execution time can be capped. A value of `0` leaves the corresponding metric uncapped. The example shows package defaults: 8 consecutive tool errors, 5 backend errors, or 8 identical Checker diagnostics stop the current execution and report the category and count. In automatic workflows, each stage has one automatic recovery for each of three categories: Sub tool errors, unsupported requests for help, and repeated Checker diagnostics. The framework preserves budgets and accepted steps and gives Super failure evidence for replanning or arranges a missing submission for a completed subtree. If the same category stops execution again, the workflow waits for the operator. `task_max_attempts` limits cumulative execution starts for the same logical work target across plans and restarts; exhausted allowance requires an operator grant. Individual tool-call timeouts still apply as configured.

Business tool permissions are the intersection of the role's `allowed_tools` and the workflow's tool set. The framework separately grants lifecycle tools according to task scope. Super has planning and status tools and limited read-only tools; Sub cannot delegate again or skip stages globally. Each Sub attempt has independent tool objects, a backend, a session, and cancellation state.

An external CLI Super uses the tools from its session's MCP endpoint, with internal embedding tools disabled by default. StageManager configures stage-level LLM-assisted review separately through `vmanager.llm_suggestion`.

See [multi-agent.yaml](../../examples/multi-agent.yaml) for a minimal three-tier configuration that restricts the catalog to `toffee-ut:ut`. The selected workflow supplies the stages and acceptance criteria.

### Configuration scopes and precedence

| Scope | Fields |
| --- | --- |
| `common.agent` | Backend declarations, `model_type`, `connection`, provider settings, `embed`, `cli_backend`, `conversation_summary`, `rate_limiter`, `langfuse`, `cmd_timeout`, `call_time_out`, tool heartbeat limits, `session`, `loop_settings`, `recursion_limit` |
| `single.agent` | Sparse overrides of the common Agent fields |
| `single.direct` | `interaction_mode`, `force_todo`, `use_todo_tools`, `autonomous_stage_work`, `max_stalled_rounds` |
| `single.launch` / `multi.global.launch` / `multi.super.launch` | `no_embed_tools`, `loop`, `loop_msg`, `exit_on_completion` |
| `multi.global` | `agent`; `policy` for discovery, resources and concurrency; `launch_profiles`; `prompts` |
| `multi.super` | `agent`; `delegation` for concurrency, roles, limits and task contracts; `prompts` |
| `multi.sub` | `agent`, `roles`, `prompts`; each role has its own sparse `agent` override, prompt, tool allowlist and optional command |

Workflow settings (`stage`, `mission`, `tools`, `skill`, file permissions, templates and application `runtime_options`) remain workflow-owned. Service addresses, TUI layout and Master launch forms remain host settings. They are not inherited as Agent fields. `vmanager.checker_repeat_failures` belongs to the shared stage acceptance engine.

Files keep the existing load order: package defaults → user settings → locale → selected workflow → workspace settings → explicit config → startup overrides. Each scope preserves its source layers and their order. Agent fields then resolve as follows:

- Single: `common.agent` → `single.agent`.
- Global: `common.agent` → `multi.global.agent`.
- Super: inherited common defaults → explicit common declarations in its own workflow/config → parent Global overrides → `multi.super.agent` → profile Super overrides → explicit targeted startup overrides.
- Sub: the Super's common settings → parent overrides → `multi.sub.agent` → `roles.<name>.agent`.

Across config files, parent common settings supply defaults; explicit common fields in the child workflow, workspace, config or CLI can override them. Package defaults do not reset the inherited values. Parent role overrides are then applied in order. Scopes are copied per instance. Omitting a field inherits it; explicit `false`, `0`, and empty lists retain their meaning. Mappings merge recursively and lists replace. Empty/null `connection` fields inherit; use native provider fields to clear a value explicitly. Connection shorthand is applied per source layer within its scope. Native provider fields win a tie within one source; a later file or startup override can replace an earlier value using either form. Parent Super/Sub declarations, roles, prompts, delegation and launch settings also reach a separate child config; declarations in that child file override inherited declarations in the same scope.

`no_embed_tools: null` preserves startup defaults: the single CLI disables internal embedding tools, multi selects according to backend capabilities, and direct Python construction keeps embedding tools enabled. Explicit `true` or `false` takes precedence. Launch/ToDo flags left unspecified inherit the scope settings; their `--no-*` forms explicitly disable a configured option.

`common.agent.recursion_limit` controls the LangChain graph recursion budget per invocation (default 100000). Sub execution does not consume top-level loop retry settings or construct embedding tools. Explicit `loop_settings` and `embed` declarations under `multi.sub.agent` or role overrides are rejected; Super delegation controls Sub execution budgets. Inherited values are marked inapplicable in configuration explanations.

Without an initial workflow selection, Global `launch.loop_msg` can trigger a natural-language request, but explicit `launch.loop: false` or `--no-loop` disables that request. An explicit DUT/workflow pair still takes the direct submission path. YAML and CLI `exit_on_completion` use the same default interface selection.

| Agent | Model | API address | API key |
| --- | --- | --- | --- |
| Single | `SINGLE_MODEL_NAME` | `SINGLE_API_BASE` | `SINGLE_API_KEY` |
| Global | `GLOBAL_MODEL_NAME` | `GLOBAL_API_BASE` | `GLOBAL_API_KEY` |
| Super | `SUPER_MODEL_NAME` | `SUPER_API_BASE` | `SUPER_API_KEY` |
| Sub | `SUB_MODEL_NAME` | `SUB_API_BASE` | `SUB_API_KEY` |

These variables supply the corresponding scope's `agent.connection`. Shared provider values come from `common.agent.openai`, `anthropic`, or `google_genai`. Environment substitution happens when YAML loads, not after every override. For example, `UC_ENV_CMD_BACKEND_EX_ARGS="-m deepseek-flash"` supplies the package default for `common.agent.cli_backend.extra_args`; a later config file or scope override can replace it. Backend-specific `backend.<name>.args.extra_args` wins over that Agent's shared CLI arguments.

```bash
ucagent ./workspace DUT --agent-mode single --override single.agent.cmd_timeout=1800
ucagent ./project --agent-mode multi --override multi.super.agent.backend.key_name=codex --override multi.sub.agent.call_time_out=900
ucagent ./project --agent-mode multi --explain-config sub
```

`--explain-config [current|single|global|super|sub]` loads configuration without creating Agent runtime resources or starting a model. It reports resolved execution fields, applicability, scopes and source files, plus launch, policy or role settings for the selected scope. Credentials, startup messages and backend/provider arguments that may contain secrets are redacted. Omit the scope or use `current` to inspect the current Agent. The preview does not include unselected child workflow or profile overrides. Python users can call `resolve_agent_config(cfg, scope)` and `explain_agent_config(cfg, scope)` from `ucagent`; runtime consumers read `cfg.agent`.

## Planning, Continuous Execution, and Acceptance

### Role Tool Matrix {#role-tool-matrix}

| Caller | `Check` | `Complete` | `CompleteSubStage` | `SubmitTaskResult` |
| --- | --- | --- | --- | --- |
| single Agent | Check the current stage and advance batches | Final acceptance and stage advancement | Not exposed | Not exposed |
| multi Global / Super | Not exposed as a model business tool | Not exposed as a model business tool | Not exposed | Not exposed |
| multi single-stage Sub | One Sub checks all batches continuously | Not exposed | Not exposed | Explicit submission after checks and closing evidence are ready |
| multi subtree Sub | Check the authorized current descendant | Not exposed | Accept and advance the descendant using the latest `step_token` | Explicit submission after all authorized descendants complete |
| multi file-task Sub | Not exposed | Not exposed | Not exposed | Submit against the input/output contract |

`Check` does not submit automatically. Successful `SubmitTaskResult` means submitted and awaiting execution teardown and acceptance, not stage completion. Once all writers stop, the framework rechecks artifacts and applies any root-stage gates; pure groups do not add a parent Checker. See [Multi-Agent Development Architecture](../03_develop/12_multi_agent_architecture.en.md) for state transitions and ownership.

In automatic stage planning, Super's model submits a plan through `SubAgentTool`. The framework starts Subs after the planning turn settles and wakes Super after acceptance without polling the model in between. If a planning turn returns only text, it continues in the same session and budget; text cannot replace a plan or acceptance. Ordinary chat is a separate read-only operation.

```json
{"plan_id":"stage-one","scope":"auto","tasks":[{"id":"work","instruction":"Complete the currently authorized stage"}]}
```

The framework assigns each actual Sub ID when admitting a plan: `stage-NNN-<stage-name>-sub-NNN`, for example `stage-003-build-dut-sub-002`. The stage number is the flattened workflow index plus one. The workflow-authored name is lowercased, non-alphanumeric separators become `-`, and the label is limited to 40 characters (`task` if no ASCII letters or digits remain). The final number counts Sub admissions for that stage within the Super workspace, starting at `001`. Admission reserves the number even if a budget blocks execution or the task is cancelled. A subtree uses its starting stage and retains its ID while advancing descendants. Internal retries retain the ID; a newly dispatched or recovery-finalization Sub gets the next number. Counters persist in the existing checkpoint across Super restarts. Different Supers are distinguished by their parent `task_id`.

`tasks[].id` remains a plan-local dependency reference that the model may supply, defaulting to `sub-01`, `sub-02` when omitted. It no longer chooses the actual Sub ID; `depends_on` still names these local references. Submission results and `TaskStatus` return actual IDs in `tasks[].task_id`, the original reference in `task_ref` / `plan_id`, and a reference-to-ID mapping in `plans[plan_id].task_refs`. Do not construct `plan_id/id`. Standard Agent snapshots and events use the same actual ID as `worker_id`, while their `task_id` denotes the parent Super. UI labels and messages use the actual ID. Internal execution files live under `.ucagent/multi_agent/<session>/<Sub ID>/<attempt>/`; business files remain in the existing workspace.

The example omits `role`, so Super selects it for the stage. Managed MCP planning submissions must also include `CurrentTips.planning_token`. Only one token is valid per turn; late calls and duplicate dispatches cannot override the current authorization.

- `auto`: uses `multi.super.delegation.delegation_scope` (package default `auto`, which delegates the remaining subtree when there are substages, or the current stage otherwise). Explicit `subtree` requires a subtree. One Sub completes its substages in sequence with `CompleteSubStage` and the latest `step_token`, then submits explicitly. Premature `SubmitTaskResult` returns `SUBSTAGES_REMAIN`, leaving the same session active for repairs.
- `stage`: handles only the current step. For a batched stage, the same Sub completes all batches through `Check`, supplies required Skill evidence and the stage journal, then submits.
- `task`: file tasks may run in parallel. Input and output paths must identify exact files; outputs are required and must not overlap. Declare dependencies on input producers without cycles. `Check`, stage journals, and Skill completion tools are unavailable; existing artifact contracts and the final stage Checker still apply. Narrowing the default subtree to `stage` or `task` requires `scope_reason`.

`auto/stage/subtree` delegations inherit workflow `write_dirs / un_write_dirs`. `inputs` specifies required inputs without additionally freezing files the workflow permits editing. `outputs` may be omitted or list only some artifacts; it does not narrow these delegations' write scope. Stage Checkers still accept artifacts. For example, a later stage may keep editing an input API file without declaring it again as an output. Inputs the workflow forbids modifying remain protected by write checks and final content verification.

Split `scope=task` tasks must declare concrete outputs and may write only those outputs. Files in `inputs` but not `outputs` are read-only; list a path in both for in-place editing. An in-place update within one task does not require a self-dependency, but inputs produced by other tasks still require explicit dependencies. Sub's `CurrentTips.file_access` reports the file tools' actual permissions. Split tasks may create parent directories needed for their outputs but cannot write unassigned files. Isolated tasks preserve existing file permissions when publishing updates.

Tasks exceeding the concurrency limit stay queued. A/B must pass artifact acceptance before their dependent C can start. Within one Super, tasks sharing a `tasks[].resources` name run serially; this is separate from Master's profile resource capacity. Subs that are being constructed, running, submitted but not exited, or cancelled but not exited all occupy slots. Retries, replanning and changing plan/task IDs do not reset a logical task's cumulative budget or deadline.

**The exclusive Sub initiates Check; CompleteSubStage completes substages; the framework performs final Complete for the authorized root stage after all Subs exit.** These operations always use the same StageDriver, StageManager, and Checker. Pure grouping nodes do not add a parent Checker. Skill, human review, BatchTask, and execution-evidence gates remain effective. Neither `SubmitTaskResult` nor a zero process exit code proves acceptance. A task that times out after advancing the last substage but before submission cannot make the workflow succeed.

Sub does not expose `Complete`. `Check` validates and advances batches without submitting automatically. `CompleteSubStage` retains current `step_token` authorization and advances only the subtree's current step. For a single stage, first pass `Check` for every batch, then complete required Skill registration and the journal, and finally call `SubmitTaskResult` explicitly. `CurrentTips.submission` and `Check` report submission readiness and next actions. A `ready` submission is rejected while checks fail, batches remain, or closing evidence is missing; the current Sub stays active. Business edits or tool calls that may change results invalidate the previous submission-check receipt and require another `Check`. File-split tasks still submit under their artifact contracts; blocked work can still report `needs_attention`.

Normal batch advancement does not return to Super for replanning. If a real execution failure occurs after a batch advances, recovery planning uses the latest batch state rather than replaying completed batches. Final acceptance still occurs after Sub exits; successful submission only means acceptance is pending. Automatic summarization/clearing on stage completion remains disabled, while threshold-based and manual summarization retain their behavior.

## External Execution, Cancellation, and Output

Session data lives under `.ucagent/multi_agent/<session>/super/` or `.ucagent/multi_agent/<session>/<sub-id>/<attempt>/`. Each CLI has its own prompt file, MCP endpoint and process group. Stage and subtree tasks use the business workspace. File tasks on MCP backends work in private copies and validate and publish declared artifacts after exit. LangChain file tasks stay in the business workspace and use file tools enforcing the same input/output permissions.

All CLIs share `UCAgentCmdLineBackend` and describe the external program through configuration rather than brand-specific Python files:

| Configuration | Meaning |
| --- | --- |
| `executable / argv / new_args / resume_args` | Executable, shared arguments, new-session arguments, and resume arguments; always executed as argv, never through a shell |
| `files / env` | Private configuration files in the session directory and process environment; support MCP URLs, credential environment variables, and role tool names |
| `startup_bash_cmd` | With `cfg_bash_enable: true`, run once per distinct backend execution configuration during startup. Roles using the same execution configuration share setup |
| `pre_bash_cmd / cfg_bash_cmd / cfg_bash_enable` | On first preparation, run `pre_bash_cmd` before rendering `files`. Run `cfg_bash_cmd` after rendering when `cfg_bash_enable: true` |
| `output.format / output.events` | Optional JSONL mappings for text, session ID, completion, errors, and usage; raw dictionaries do not enter message logs |
| `inspect / validate` | Optional JSON configuration inspection and validation. File templates can use the `inspect` result |
| `version / versions` | Select launch arguments, config templates, and output mappings by CLI major version. OpenCode detects V1 or V2 by default. Use `--override common.agent.backend.opencode.args.version=2` to select a version explicitly |
| `common.agent.session.yield_timeout_seconds` | Maximum wait after an accepted tool response for the CLI to save context; defaults to 5 seconds; active cancellation does not wait |

The client YAML's `output` describes the stdout protocol selected by its launch arguments. Each file defines the event names and field paths for its client. Set `reasoning` to the text field path of a public reasoning event. Shared extra arguments are configured under `common.agent.cli_backend` in `setting.yaml`, with per-client overrides under `common.agent.backend.<name>.args`.

Arguments and files use Jinja templates with `workspace / session_dir / prompt_file / session_id / mcp_url / server_name / tools / managed`. The child process receives its MCP token through `UCAGENT_WORKER_MCP_TOKEN`. `files` renders into the private session directory. A new CLI can declare these fields and inline templates directly in user configuration.

The shared CLI backend uses the short service name `ucagent_<12-character ID>`. Internal session IDs and private directories retain the full identity; new and resumed turns keep the same service name, and UCAgent tool names remain unchanged. All built-in and custom CLIs automatically apply the same naming checks without YAML settings: tool names must be nonempty, unique, and contain only ASCII letters, digits, underscores or hyphens. The complete `mcp__server__tool` name must fit within 64 characters, leaving 37 characters for the tool with the current service prefix. This shared budget also covers the existing shorter call-name formats. Validation runs before client version probes, session setup scripts and model execution; failures identify the tool and constraint and prevent incompatible names from reaching the client.

Built-in clients load configuration templates with references such as `{% include 'templates/kilo.json.j2' %}`. Template paths are relative to `ucagent/core/backends/assets`. Each key in `files` specifies the rendered filename.

Set command lists in `common.agent.backend.<name>.args`. `startup_bash_cmd` runs in the launching Agent's workspace and supports `{CWD}` and `{ASSETS}`. Each separately launched Super initializes its backend and the backends selected by its Sub roles. Session commands run in the current Agent workspace and also have access to `{PORT}` and `$UCAGENT_WORKER_SESSION_DIR`. The framework reports the failed command's position before starting model execution.

Use `--override common.agent.backend.codex.args.cfg_bash_enable=True` at launch to enable home configuration for Codex. The built-in script creates a base `config.toml` in `CODEX_HOME` or `~/.codex` when the file is absent. Each session passes its own model and MCP settings through its CLI arguments. Set `common.agent.backend.codex.args.startup_bash_cmd` to supply custom installation commands.

```yaml
common:
  agent:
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
              {"mcpServers":{ {{ server_name | tojson }}:{"url":{{ mcp_url | tojson }},"headers":{"Authorization":"Bearer {env:UCAGENT_WORKER_MCP_TOKEN}"}}}}
          output:
            format: jsonl
            events:
              - {match: {event: start}, session: conversation}
              - {match: {event: message}, text: body.text}
              - {match: {event: done}, done: true}
```

This is an interface illustration. Adapt arguments, MCP configuration format, credential substitution, and event fields to the target CLI. MCP standardizes tool calls, not CLI startup/resume arguments. Prompts use stdin by default, with `prompt_file` also available. Plain-text CLIs are supported without JSONL; they may resume through independent history in `session_dir` and `resume_args`, but cannot use an unisolated "latest session" in a shared directory. Missing resume configuration or required session IDs produce explicit errors, not replacement sessions masquerading as resumed ones.

Built-in client configurations restrict each session's native tools and MCP permissions. The endpoint exposes only the tools for the workflow or role. When configuring a custom client, check both sets of permissions against the actual CLI version.

After submission, the MCP response settles before the generic CLI backend ends the turn. CLI cancellation targets its process group. While actual model requests, child processes, or in-flight tools have not exited, status remains pending and resources are not released early. See [Runtime Control](10_runtime_control.en.md) for Console shutdown grace periods and forced exit.

With `--log` enabled (as in `make multi`), `<project>/log/global/ucagent-log.log` records scheduling events and `<project>/log/global/ucagent-msg.log` records messages; override them with `--log-file/--msg-file`. Events correlate backend/session/task/attempt. Messages retain existing text-body filtering: raw external-event dictionaries do not enter the model or message body, and unknown CLI events remain in private stdout. Required planning_token/step_token values remain in the actual protocol.

`TaskStatus` reports cumulative backend turns, managed tool calls, and remaining time. Internal CLI model rounds that cannot be observed appear as null, not a fabricated zero. `SubAgentTool.call_count` counts actual tool calls; worker counts are tracked separately by `metrics.worker_starts`.

With Langfuse enabled, LangChain Super and Sub use independent callbacks correlated by Super's `langfuse_session_id`. When settings match and the tracing client is shared, it closes after the last session releases it. Model connections remain session-specific, and invalid tool JSON is repaired in the original session. CLIs record the public text, tool events and usage they can observe; MCP does not include the client's full model context.

## Validation Boundaries

Automated tests cover both three-tier launch paths, independent child processes and MCP transport, real Checkers and artifact receipts, exit after results return to Global, and Super/Sub dependency scheduling, continuous substages, and cancellation. End-to-end process tests use offline CLI decision scripts and do not replace real-model or actual Adder/EDA verification.

Restarting a Super recovers durable stage, batch and budget state, but does not recreate Sub execution sessions or the queue. Subs cannot delegate to more Agents. Multi and Web share the same project's Master service; `--agent-mode multi` and `--as-master` cannot be combined on one launch command. See [Global startup](13_global_agent.en.md#startup-and-input).

For cross-workflow chains, Global creates a subsequent Super after upstream acceptance; see [Workflow Handoff](12_workflow_handoff.en.md).

## Issue Categories, Pausing, and Recovery

During planning, Super can call `ReportStageIssue` to send Global a suspected stage definition, Checker, or acceptance contract problem with evidence and a suggested action. Global reads the report in `AgentStatus.stage_issues`. After reporting, Super can continue delegating or call `PauseWorkflow` if an external decision is required.

An external pause requested through `PauseWorkflow` requires three facts: a dependency is necessary for the current task, runtime has verified its absence, and the authorized system has no recovery path. Budget limits, human review and operator pauses use their own controls.

| Category | Common action | Recovery condition |
| --- | --- | --- |
| `repairable` | Continue in the same Sub; actual failed validation and fresh attempts can justify a revised strategy from Super | New execution passes acceptance |
| `capability` | Use current tools or coordinate with another authorized role; pause only for a necessary capability unavailable system-wide | Missing conditions pass rechecking |
| `environment` | Separate internally repairable work from necessary external dependencies; only the latter admits a pause | Missing conditions pass rechecking |
| `input` | Decide optional preferences within the contract; verified missing authoritative data, credentials or authorization can require an external pause | Supply the input and recheck; a textual reply cannot replace the facts |
| `review` | Use the existing review entry point and version validation | Review passes; an ordinary reply cannot replace approval |
| `budget` | A separate execution control shows cumulative consumption and suggested additions | The operator explicitly grants the corresponding budget |
| `operator` | Settle execution and preserve files and progress | The operator resumes |
| `execution` | Repeated tool/backend failures, stagnant checks or unsupported assistance requests open a circuit; eligible Sub failures first return to Super for a different strategy | Repair the cause and resume |

Sub reports unfinished work with `SubmitTaskResult(status="needs_attention", summary=..., issue=...)`.
`issue` contains `kind`, `summary`, `next_action`, and optional `conditions`, `evidence_ids`, and `input_request`. Insufficient evidence returns `submitted=false`; the same Sub must continue. An authorized alternative role, or actual failed validation with fresh tool evidence, can justify internal coordination. Sub reports cannot pause the workflow directly, except for an actual human review gate. Unknown checks, forged receipts, preferred tools, unfinished outputs and difficulty claims cannot establish hard dependencies. `ready` still requires Checker acceptance.

After all substages pass, ordinary aggregate-writing difficulty stays in the same Sub. Admitted assistance appears as `pending_submission`; one `scope=auto` task may submit the aggregate while preserving original inputs, outputs, resources and cumulative budgets. It cannot rerun accepted substages or enter another stage. Workflow completion still requires aggregate acceptance.

Super compares `user_instruction`, `task_contract`, and `delegation_guidance`, correcting conflicts without treating its own restrictions as user prohibitions. `PauseWorkflow` requires `coordination` and nonempty `conditions`. Supplying `task_id` uses the current stopped Sub's actual validation and authority. Without a Sub, exact stage-declared sources and trusted extension probes can still establish necessary dependencies. Unsupported requests return `paused=false` within the same planning turn; repeated errors remain subject to execution circuits.

The `question`, `missing`, `impact`, and `checked_sources` in `input_request` explain missing input; they do not authorize a pause. Authoritative specifications, private data and authorization must not be invented. Ordinary implementation choices and preferences should not become user dependencies. The following example admits an external pause only when `inputs/requirements.md` is an exact current-stage required source or a prerequisite identified by an actual Checker diagnostic, with no internal producer.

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

Built-in conditions are `file_exists`, `file_writable` (configured workspace write policy), `tool_available`, and `capability_available`. Values are canonical workspace-relative paths, tool names, or capability names. Absence does not prove necessity: arbitrary names, glob matches and model claims are insufficient. Declared workflow outputs remain internal work. A required external source cannot be fabricated merely because its directory is writable. Tool-owned artifacts use their publishing tools and authorized roles.

Trusted extensions register read-only probes with `service.requirement_checks.register(name, check)`. The callback receives `(service, record, value)`, where `record` may be absent, and returns a mapping containing `satisfied: true|false|null`, optional `required_by` (necessity source), `external` (external provision is required), `recovery_tools` (actual tools that can restore the condition), and `next_action`. There is no external blocking authority by default. Only `satisfied=false`, nonempty `required_by`, `external=true`, and no authorized recovery tool admit a pause. Unknown conditions and probe failures are unverified. Probes must verify the dependency's relationship to the current task, not copy model claims. Actual Checker diagnostics may also declare `prerequisites`; see [Checker diagnostics](../03_develop/07_checkers.en.md#diagnosis-results).

Recovery rechecks only admitted hard dependencies, excluding internal outputs still to produce. All conditions must explicitly pass; unknown or failed probes cannot automatically resume execution.

A logical task's `recovery_history` retains actual checks, invocation identities, roles and repair instructions across redispatch, role changes and restart. `CurrentTips` and `TaskStatus` expose recent entries. Unchanged role/instruction redispatch for unresolved work is rejected; verified validation/batch progress, a stage change or new operator recovery/guidance permits reassessment. Different wording cannot guarantee a different effective strategy; actual validation remains necessary. Repeated unsupported assistance uses the existing tool-error threshold for a separate `recovery_stalled` circuit. Unrelated successful reads cannot clear it; passing validation or real batch progress can. Super uses a separate `supervisor_recovery` count for repeated unchanged plans or unsupported pauses; reads cannot clear it, but an admitted plan or pause can. Circuits, budgets and human review remain separate execution controls, not fabricated environment or input dependencies.

Redispatch preserves cumulative task budgets. A Checker may supply `progress: {scope, remaining}`. Only a new historical minimum for the same diagnostic and scope resets stagnation counting. Increasing, oscillating, rewording, or switching scopes does not establish progress or weaken acceptance.

Tools may declare `managed_artifacts`; generic file tools and split-task publication protect these outputs and identify the owning tool. Unit testing uses this for CASE publication directories: publish through `UTProject`, and use `ReviewUTCase` to record follow-up evidence in review or fix steps that expose it. This protects framework file entry points; backend-native writes and Skill scripts have their own authorization and isolation rules.

Super distinguishes these inputs:

- Ordinary text or `MessageSuper`: supplemental guidance delivered at the next planning boundary, without automatically resuming paused tasks.
- `chat "question"`: read-only discussion that neither submits plans, changes the pause reason, nor consumes stage planning revisions. The model call still obeys execution-time and call-count limits.
- TUI status-card actions `Resume`, `Reply`, `Add budget`, and `Review`: submit the corresponding operation. `/resume`, `/reply reply text`, and `/budget` are also available.
- Console `workflow_recovery`: reads the current issue, budget, and available actions. `workflow_recover` accepts structured recovery requests, for example:

```text
workflow_recover {"issue_id":"ID from current status","action":"grant","grant":{"planning_revisions":3,"worker_tool_calls":100},"message":"Continue with the additional requirements"}
```

Budget additions apply to the current stage or specific logical task. Consumption is not reset, and past grants remain in history. Renaming a plan cannot refresh its budget. Human waiting time does not consume Sub execution time, but individual tool timeouts remain effective. Repeating the same recovery request starts execution only once; an old issue ID cannot recover a new issue. Recovery waits for old execution to exit so two executions cannot write to the same task concurrently.

Pausing preserves the workspace and accepted progress. Live continuation and continuation after restart use the same file comparison: unchanged declared inputs and outputs retain the current stage; changes confined to the current stage require checks there; changes affecting completed stages reopen the earliest affected stage and invalidate subsequent review, read, and Skill-completion evidence. Existing files and batch progress remain for the original Checkers to reconcile. Recovery reports the changed files and revalidation stage; unreadable files keep the task paused with a corrective action. Restoring a reached stage does not repeat its entry commands or hooks, and checker initialization follows the file comparison. Global's `ContinueSuper` handles live recovery or relaunch in the original workspace.

Super persists budgets, pending decisions and guidance in its original workspace. Relaunch restores them; review and budget grants still need operator action. See [Global Agent](13_global_agent.en.md#default-session-continuation-and-automatic-exit) for default sessions and continuation.


### Plan and Guidance History

`TaskStatus()` reports currently retained plans; a specific `plan_id` can still retrieve an archived plan. `TaskHistory(kind="plans"|"workers"|"instructions"|"recovery", after="", limit=20)` returns a bounded page with `cursor/has_more`; use `entry_id` for a complete entry. Planning context includes bounded recent guidance excerpts. Read a truncated instruction in full before acting. Archiving does not reset cumulative budgets or release a worker referenced by a current recovery issue. See [architecture](../03_develop/12_multi_agent_architecture.en.md#history-storage-and-resource-bounds) for storage and offline import.
