
# Multi-Agent: Global / Super / Sub

Use `multi` to divide work among agents. You talk to Global. When you submit a task, Global starts or reuses a Super for its workflow. The Super delegates work to Subs for the current stage. Use the default `single` mode when one agent can run the workflow directly.

## Two Ways to Start

Use ToffeeUT for new verification. Start Global and enter a request interactively, or pass one at launch with `--loop-msg`; the second command uses a ToffeeUT example from the repository.

```bash
# Start only Global, then enter a task in its interface
ucagent --agent-mode multi --backend opencode --tui

# Submit Adder verification directly from the source repository
ucagent --agent-mode multi --backend opencode --max-subs 2 --tui \
  --loop-msg "Perform ToffeeUT verification on examples/Adder"

# Start interactive Global with Make from the source repository
make multi MULTI_BACKEND=opencode

# Independent second project
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

Both the CLI and Make create `./workspace` automatically. After launching `make multi MULTI_BACKEND=opencode`, simply enter “Perform ToffeeUT verification on examples/Adder”: Global works directly from the original source and prepares each task workspace automatically, with no manual DUT copy required. Inside the project, `output/default/` holds the Global conversation and `output/task-000001/workspace/` holds task workspaces, so no output-root override is needed. To start another independent project, use a different workspace (`--output` selects the workflow artifact directory, not the project root); see [Project Workspaces](15_workspaces.md).

Startup behavior depends on whether an initial task is provided:

- **No initial task**: Only Global starts, opening the TUI by default (`--human` selects the Console) without calling a model or spawning a Super or Sub. Pass `--loop-msg "task"` for an initial natural-language request, or pass `--loop` without naming a workflow to verify the current DUT.
- **Both DUT and `--application` provided**: Global immediately reuses or creates a task for that workflow, skipping the input prompt and model workflow selection (any `--loop-msg` becomes extra instructions for that task). After completion, Global stays open for follow-up instructions unless `--exit-on-completion` is set, in which case it exits once child tasks finish, results pass acceptance, and Global replies (returning a nonzero exit code on failure).

Workflow discovery and multi-agent settings follow these rules:

- `multi.global.policy.application_selectors` expands Global's workflow catalog without activating business tools, templates, or stages on Global itself. At startup, UCAgent discovers installed plugins, repository plugins, and plugins in configured search paths; each Super loads the applications and plugins for its selected workflow. You can narrow the catalog further with `multi.global.policy.allowed_workflows`.
- Single mode runs the workflow directly within one Agent, whereas multi mode launches Global, which spawns Supers that delegate work to Subs.
- `--backend` sets the backend for single mode or Global. Supers use `multi.super.agent.backend.key_name` or a launch profile, and Subs use `multi.sub.agent.backend.key_name` (omitted fields inherit from their parent scope). `--max-subs` accepts 1–128, and `multi.global.policy.max_parallel_supers` caps concurrent Supers.
- External CLI execution uses an authenticated, session-specific MCP endpoint (make sure each selected CLI's model connection or login is configured beforehand). Passing `--mcp-server` also exposes a server for standalone clients.

Run `make multi_help` to inspect the `MULTI_*` variables for `make multi`: `MULTI_DUT` and `MULTI_TASK_WORKFLOW` specify the initial task, `MULTI_WORKFLOW` limits the available catalog, `MULTI_UI=--human` selects Console, and `MULTI_OVERRIDES` passes config overrides (`make -n multi ...` previews the full command). See [Global Agent](13_global_agent.md) for catalog rules, profiles, navigation, and artifacts.

## Architecture and Responsibilities

```mermaid
flowchart TB
    U[User · TUI / Console / CLI task] --> A[Global: natural language and workflow orchestration]
    A -->|ListDUTs / ListWorkflows| D[DUT sources and workflow catalog]
    A -->|StartSuper| P[Master: discover, relaunch or prepare a workspace]
    P --> S[Super AgentSession]
    S -->|Validated workflow results| A
    S -->|SubAgentTool: planning and profile selection| Q[MultiAgentService: queue · dependencies · concurrency · budgets]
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

- `core/agent/session.py` pairs an owner with a backend to run turns consistently, reusing the single `StageManager` without re-preparing the workspace.
- `core/multi_agent/global_agent` manages the workflow catalog, launch contracts, and result acceptance, while the application and runtime manage Super process lifecycles.
- `core/multi_agent/super_agent` handles stage authorization, profiles, Sub tasks, queues, dependencies, and budgets without launching CLIs or touching LangChain graphs directly.
- `core/multi_agent/mode.py` resolves public modes and internal roles in one place.
- `AgentBackendBase` defines `run_turn / cancel / wait_idle / close` and capability metadata; it runs one turn at a time, and waiting continues in the background after cancellation until the process exits.
- The LangChain backend manages model graphs, middleware, context, and model cancellation, while `UCAgentCmdLineBackend` manages argv, process groups, private files, and endpoint lifecycles. YAML and templates define CLI startup, resume, MCP config, and event fields, so adding a new CLI requires no new Python backend class.
- `launcher` injects the endpoint factory, `interfaces/server/sub_mcp.py` handles transport, and `runtime` coordinates shutdown; core packages never import outer-layer packages.

The six built-in CLI clients share `UCAgentCmdLineBackend`, each configured via its `config_<client>.yaml` under `ucagent/core/backends/assets` to define startup, resume, and authenticated MCP wiring.

Clients that support these settings read context window and output limits from `common.agent.cli_backend.context_size` and `common.agent.openai.max_tokens` (falling back to optional `OPENAI_CONTEXT_SIZE` and `OPENAI_OUTPUT_SIZE` environment variables; Codex output limits are controlled by the model service). Custom endpoints must match the client's protocol: Codex uses the Responses API, and Claude uses the Anthropic Messages API.

## Configuration and Sub Profiles

Put the configuration below into the file passed to `--config`; Global passes that file to Super. You can override it per launch profile via `multi.global.launch_profiles.<name>.config`, or per workflow with higher precedence via `multi.global.policy.target_configs.<workflow>`.

```yaml
runtime_options:
  agent_mode: multi
common:
  agent:
    backend:
      key_name: opencode
multi:
  global:
    policy: {}
    launch_profiles:
      standard:
        super:
          agent:
            backend:
              key_name: codex
          delegation:
            max_parallel_subs: 2
  super:
    delegation:
      default_profile: analyst
      delegation_scope: auto
      stage_profiles:
        review: reviewer
      limits:
        super_backend_turns: 0
        sub_backend_turns: 0
        super_model_rounds: 0
        sub_model_rounds: 0
        super_tool_calls: 0
        sub_tool_calls: 0
        super_timeout_seconds: 0
        sub_timeout_seconds: 0
        planning_revisions: 0
        tool_error_streak: 8
        backend_error_streak: 3
        task_max_attempts: 2
  sub:
    profiles:
      analyst:
        system: Produce artifacts for the authorized task and submit the result.
        allowed_tools:
        - ReadTextFile
        - EditTextFile
        agent:
          backend:
            key_name: langchain
      reviewer:
        system_file: prompts/reviewer.md
        allowed_tools:
        - ReadTextFile
        - EditTextFile
vmanager:
  checker_repeat_failures: 8
```

Agent tiers are identified by `agent_role` (`global`, `super`, `sub`). Each Sub runs with a capability `profile` (viewable via `ListSubProfiles`), identified at runtime by `sub_id`, per-execution `sub_attempt`, and plan-local dependency name `task_ref`.

Set `multi.sub.profiles.<profile>.agent.backend.key_name` to pick a Sub profile's backend, and provide its prompt via either inline `system` or workspace-relative `system_file`. Profiles resolve in order: task `profile` → `stage_profiles` → `default_profile`.

Execution limits and circuit breakers work as follows:

- **Optional safeguards**: Cumulative tool calls, model rounds, backend turns, planning revisions, and total Super/Sub duration can all be capped (`0` disables a limit; individual tool-call timeouts still apply as configured).
- **Error streaks and automatic recovery**: Consecutive tool errors, backend errors, or repeated identical Checker diagnostics stop the current attempt once they hit their threshold and report the category and count. In automatic workflows, each stage gets one automatic recovery per category (Sub tool errors and repeated Checker diagnostics): the framework preserves existing budgets and accepted steps, passes the failure evidence to Super for replanning, or recovers a missing submission from a completed subtree; if the same category trips again after recovery, the workflow pauses for an operator.
- **Logical task attempt limit**: `task_max_attempts` caps cumulative execution starts for the same logical goal across plan renames and restarts; once exhausted, an operator must grant more attempts.

Sub tool permissions are the intersection of the profile allowlist and workflow tools, with lifecycle tools bound to the session identity by the framework. Super receives planning, status, and limited read-only tools, while Subs cannot delegate further or jump across stages globally. Each Sub keeps independent tool objects, backend, session, and cancellation state.

Global disables internal embedding tools when launching an external CLI Super. Stage-level LLM-assisted review is configured separately on `StageManager` via `vmanager.llm_suggestion`.

See [multi-agent.yaml](../../examples/multi-agent.yaml) for a minimal three-tier setup; the selected plugin workflow provides the stages and acceptance criteria.

### Configuration scopes and precedence

| Scope | Fields |
| --- | --- |
| `common.agent` | Backend declarations, `model_type`, `connection`, provider settings, `embed`, `cli_backend`, `conversation_summary`, `rate_limiter`, `langfuse`, `cmd_timeout`, `call_time_out`, tool heartbeat limits, `session`, `loop_settings`, `recursion_limit` |
| `single.agent` | Sparse overrides of the common Agent fields |
| `single.direct` | `interaction_mode`, `force_todo`, `use_todo_tools`, `autonomous_stage_work`, `max_stalled_rounds` |
| `single.launch` / `multi.global.launch` / `multi.super.launch` | `no_embed_tools`, `loop`, `loop_msg`, `exit_on_completion` |
| `multi.global` | `agent`; `policy` for discovery, resources and concurrency; `launch_profiles`; `prompts` |
| `multi.super` | `agent`; `delegation` for concurrency, profile selection, limits and task contracts; `prompt` and `prompts` |
| `multi.sub` | `agent`, `profiles`, `prompt`; each profile has its own sparse `agent` override, prompt, tool allowlist and optional command |

Workflow definitions (`stage`, `mission`, `tools`, `skill`, file permissions, templates, and application `runtime_options`) stay workflow-owned, while service addresses, TUI layout, and Master launch forms stay entry-point settings and are not inherited as common Agent fields. `vmanager.checker_repeat_failures` belongs to the shared stage acceptance engine.

Configuration files load in order: package defaults → user settings → locale → selected workflow → workspace settings → explicit config → startup overrides. Each scope retains its source layers before resolving fields as follows:

- Single: `common.agent` → `single.agent`.
- Global: `common.agent` → `multi.global.agent`.
- Super: inherited common defaults → explicit common fields in its own workflow/config → parent Global overrides → `multi.super.agent` → profile Super overrides → targeted startup overrides.
- Sub: the Super's common settings → parent overrides → `multi.sub.agent` → `profiles.<name>.agent`.

Inheritance and merging follow these rules:

- **Parent-to-child inheritance**: Across config files, parent common settings supply defaults that package defaults never reset; explicit common declarations in the child workflow, workspace, config, or CLI can override them, followed by parent and child role-specific overrides in order.
- **Defaults and merging**: Each instance receives its own copy. Omitting a field inherits it, while explicit `false`, `0`, and `[]` take effect. Mappings merge recursively and lists replace wholesale.
- **Connection fields**: Empty or `null` values in `connection` inherit; set native provider fields to clear a value explicitly. Connection shorthand applies per source layer within its scope—within a single source, native provider fields take precedence, while later files or startup overrides replace earlier values regardless of which form is used.
- **Sub-configuration propagation**: Parent Super/Sub settings, profiles, prompts, `delegation`, and `launch` settings also flow down into separate child configs, where same-scope declarations override them in load order.

`no_embed_tools: null` keeps each entry point's default (the single CLI disables internal embedding tools, multi selects based on backend capabilities, and direct Python construction keeps them enabled), while explicit `true` or `false` takes precedence. Unspecified launch/ToDo flags inherit scope settings, and `--no-*` flags explicitly turn off enabled options. Global `launch.loop_msg` can trigger initial work unless `launch.loop: false` or `--no-loop` disables it; YAML and CLI `exit_on_completion` share the same default interface selection logic.

`common.agent.recursion_limit` sets the LangChain graph recursion budget per invocation (default `100000`). Because Super delegation manages Sub execution budgets, Subs do not use top-level `loop_settings` or build embedding tools—declaring `loop_settings` or `embed` under `multi.sub.agent` or profile overrides is rejected, and inherited parent values are marked inapplicable in config explanations.

| Agent | Model | API address | API key |
| --- | --- | --- | --- |
| Single | `SINGLE_MODEL_NAME` | `SINGLE_API_BASE` | `SINGLE_API_KEY` |
| Global | `GLOBAL_MODEL_NAME` | `GLOBAL_API_BASE` | `GLOBAL_API_KEY` |
| Super | `SUPER_MODEL_NAME` | `SUPER_API_BASE` | `SUPER_API_KEY` |
| Sub | `SUB_MODEL_NAME` | `SUB_API_BASE` | `SUB_API_KEY` |

These environment variables populate the matching scope's `agent.connection`, while shared provider settings live under `common.agent.openai`, `anthropic`, and `google_genai`. Environment substitution runs when YAML loads: for instance, `UC_ENV_CMD_BACKEND_EX_ARGS="-m deepseek-flash"` fills the package default for `common.agent.cli_backend.extra_args`, which later config files or scope overrides can replace. Per-backend `backend.<name>.args.extra_args` overrides that Agent's shared CLI arguments.

```bash
ucagent ./workspace DUT --agent-mode single --override single.agent.cmd_timeout=1800
ucagent ./project --agent-mode multi --override multi.super.agent.backend.key_name=codex --override multi.sub.agent.call_time_out=900
ucagent ./project --agent-mode multi --explain-config sub
```

`--explain-config [single|global|super|sub]` loads and resolves configuration without creating Agent runtime resources or starting a model: it prints the resolved fields, applicability, scopes, source files, and active launch, direct/policy/delegation, and Sub profile overrides (redacting credentials, message bodies, and arbitrary backend/provider arguments). Omit the scope to inspect the current Agent; unselected future child workflows/profiles are not included. Python callers can also import `resolve_agent_config(cfg, scope)` and `explain_agent_config(cfg, scope)` from `ucagent` (runtime code reads `cfg.agent`).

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

`Check` validates the stage without submitting automatically, and a successful `SubmitTaskResult` simply queues the work for teardown and final acceptance. After all active Subs exit, the framework rechecks artifacts and runs any applicable root-stage gates (pure grouping nodes do not add a parent Checker). See [Multi-Agent Development Architecture](../03_develop/12_multi_agent_architecture.md) for state transitions and ownership.

Super must invoke the model and submit a plan through `SubAgentTool`. Once submitted, the planning turn finishes and the runtime waits in the background for task acceptance events without polling the model. A plain-text reply continues within the same session and budget rather than ending planning; only `SubAgentTool` or `PauseWorkflow` completes the planning action.

```json
{"plan_id":"stage-one","scope":"auto","tasks":[{"task_ref":"work","instruction":"Complete the currently authorized stage","profile":"analyst"}]}
```

When admitting a plan, the framework assigns each Sub an ID formatted as `stage-NNN-<stage-name>-sub-NNN` (for example, `stage-003-build-dut-sub-002`):

- **Stage number and label**: The number is the flattened workflow index plus one; the workflow-authored stage name is lowercased with non-alphanumeric separators normalized to `-`, truncated to 40 characters (falling back to `task` if no ASCII letters or digits remain). Subtree delegations keep their starting stage number and label while advancing descendants.
- **Admission counter**: The trailing digits count Sub admissions for that stage within the Super workspace, starting at `001`. Numbers are reserved at admission even if budgets block execution or the task is cancelled; internal retries keep the same ID, while new plans or recovery-finalization Subs take the next number. Counters persist across Super restarts in the checkpoint, and separate Supers are scoped by their parent `task_id`.
- **`task_ref` and ID mapping**: `tasks[].task_ref` is a plan-local name (defaulting to `sub-01`, `sub-02`) referenced by `depends_on`. Submission results and `TaskStatus` return the real IDs in `tasks[].sub_id` and map references in `plans[plan_id].task_refs` (always use `sub_id` rather than constructing `plan_id/task_ref`). Standard snapshots and events use `sub_id` for the Sub and `task_id` for the parent Super; internal execution data lives under `.ucagent/multi_agent/<session>/<Sub ID>/<sub_attempt>/`, while business files remain in the workspace.

Managed MCP submissions must pass `CurrentTips.planning_token` (only one token is valid per planning turn, preventing late or duplicate dispatches).

Delegation `scope` values behave as follows:

- `auto/subtree`: One Sub completes 3.1→3.2→… sequentially, calling `CompleteSubStage` with the current `step_token` (completing a substage or replying with plain text stays in the same attempt). Calling `SubmitTaskResult` too early returns `SUBSTAGES_REMAIN` so the Sub can finish the remaining steps.
- `stage`: Handles only the current step. For batched stages, one Sub advances all batches with `Check`, supplies required Skill evidence and the stage journal, then submits. Narrowing a subtree's scope requires `scope_reason`.
- `task`: Independent file tasks that can run in parallel. Each task must declare concrete `inputs` and `outputs` with nonoverlapping outputs, acyclic dependencies, and explicit dependencies on input producers. `Check`, stage journals, and Skill completion tools are disabled, though existing artifact rules and the final stage Checker still run.

File access rules differ by scope:

- **`auto/stage/subtree`**: Inherits workflow `write_dirs / un_write_dirs`. Declaring `inputs` does not freeze files the workflow allows editing, and `outputs` may be omitted or partial without narrowing the write scope (for example, a later stage can still edit an input API file without listing it under `outputs`). Protected inputs remain enforced by write checks and final verification.
- **`scope=task`**: Must declare concrete `outputs` and may write only to those paths (including creating their parent directories). Any path in `inputs` omitted from `outputs` is read-only; list a path in both for in-place edits (within one task, in-place edits need no self-dependency, though inputs produced by other tasks must declare dependencies). Check `CurrentTips.file_access` for effective file-tool permissions; isolated tasks preserve existing file permissions when publishing updates.

Tasks exceeding the concurrency limit stay queued rather than being dropped, and dependent task C waits until A and B pass artifact acceptance. Subs in construction, execution, post-submission teardown, or post-cancel teardown all count against Sub capacity (Super itself does not). Retries, replanning, and renamed plan/task IDs never reset a logical task's cumulative budget or absolute deadline.

**The exclusive Sub runs `Check`, `CompleteSubStage` advances substages, and the framework executes the final `Complete` for the authorized root stage after all Subs exit.** Everything flows through the same `StageDriver`, `StageManager`, and `Checker` (pure grouping nodes add no parent Checker), keeping Skill, human review, `BatchTask`, and signed-evidence gates intact. Note that neither `SubmitTaskResult`, a zero process exit code, nor timing out after advancing the last substage counts as passing acceptance.

Subs do not expose `Complete`: `Check` validates and advances batches without auto-submitting, and `CompleteSubStage` advances only the current subtree step using the latest `step_token`. For a single stage, pass `Check` for every batch, complete any required Skill entries and the stage journal, and then call `SubmitTaskResult` (`CurrentTips.submission` and `Check` report readiness and next steps). Any `ready` submission while checks fail, batches remain, or closing evidence is missing is rejected while keeping the Sub active; subsequent edits or state-changing tool calls invalidate the previous check receipt and require a fresh `Check`. File-split tasks submit under their artifact contracts and can still report `needs_attention` if blocked.

Normal batch advancement stays within the Sub rather than bouncing back to Super. If a real execution failure happens mid-way, recovery planning picks up from the latest batch state instead of replaying finished batches. Final acceptance still runs after the Sub exits. Automatic stage-completion summarization and clearing stay disabled, while threshold-based and manual summarization continue working as configured.

## External Execution, Cancellation, and Output

Session artifacts live under `.ucagent/multi_agent/<session>/super/` or `.ucagent/multi_agent/<session>/<sub_id>/<sub_attempt>/`. Each CLI gets its own prompt, stdout/stderr, MCP URL/credentials, and process group. The business working directory is separate from the session directory: exclusive tasks work directly in the real workspace, whereas parallel file tasks run on private copies of declared inputs and existing outputs before validating and publishing declared artifacts on exit.

All CLIs share `UCAgentCmdLineBackend` and are configured declaratively rather than through per-client Python modules:

| Configuration | Meaning |
| --- | --- |
| `executable / argv / new_args / resume_args` | Executable, shared arguments, new-session arguments, and resume arguments; always executed as argv, never through a shell |
| `files / env` | Private configuration files in the session directory and process environment; support MCP URLs, credential environment variables, and authorized tool names |
| `startup_bash_cmd` | With `cfg_bash_enable: true`, run once per selected backend during Global or Super startup. Sub profiles that select the same backend share this setup |
| `pre_bash_cmd / cfg_bash_cmd / cfg_bash_enable` | On first preparation, run `pre_bash_cmd` before rendering `files`. Run `cfg_bash_cmd` after rendering when `cfg_bash_enable: true` |
| `output.format / output.events` | Optional JSONL mappings for text, session ID, completion, errors, and usage; raw dictionaries do not enter message logs |
| `inspect / validate` | Optional JSON configuration inspection and validation. File templates can use the `inspect` result |
| `version / versions` | Select launch arguments, config templates, and output mappings by CLI major version. OpenCode detects V1 or V2 by default. Use `--override common.agent.backend.opencode.args.version=2` to select a version explicitly |
| `common.agent.session.yield_timeout_seconds` | Maximum wait after an accepted tool response for the CLI to save context; defaults to 5 seconds; active cancellation does not wait |

A client YAML's `output` section matches the stdout protocol selected by its launch arguments, defining event names, field paths, and `reasoning` for public reasoning text. Shared extra flags live under `common.agent.cli_backend` in `setting.yaml`, with per-client overrides under `common.agent.backend.<name>.args`.

Arguments and files support Jinja templates with `workspace / session_dir / prompt_file / session_id / mcp_url / server_name / tools / managed`. Child processes receive their MCP token via `UCAGENT_SUB_MCP_TOKEN`, and `files` render into the private session directory—you can add a new CLI directly in user configuration using these fields and inline templates.

Shared CLI backends enforce consistent naming and validation rules:

- **Service name and length budget**: Backends use the short server name `ucagent_<12-character ID>` across new and resumed turns while internal session IDs and private directories keep the full ID and UCAgent tool names stay unchanged.
- **Pre-launch validation**: Built-in and custom CLIs automatically validate tool names—each name must be nonempty, unique, and use only ASCII letters, digits, underscores, or hyphens, with the full `mcp__server__tool` name fitting within 64 characters (leaving 37 characters for the tool under the current server prefix, including shorter call-name formats). Validation runs before version probes, setup scripts, and model launch, blocking invalid names immediately.

Built-in clients reference templates such as `{% include 'templates/kilo.json.j2' %}` relative to `ucagent/core/backends/assets`, using keys in `files` as rendered filenames.

Setup scripts are configured under `common.agent.backend.<name>.args`. `startup_bash_cmd` runs in the launching Agent's workspace with `{CWD}` and `{ASSETS}` (each independent Super initializes its own backend and those used by its Sub profiles). Session scripts run in the current Agent's workspace and also expose `{PORT}` and `$UCAGENT_SUB_SESSION_DIR`. If any script fails, the framework reports the failing command position before starting the model.

Passing `--override common.agent.backend.codex.args.cfg_bash_enable=True` enables Codex home configuration deployment: the built-in script writes a baseline `config.toml` under `CODEX_HOME` or `~/.codex` if missing, while per-session model and MCP flags pass via CLI arguments (override `common.agent.backend.codex.args.startup_bash_cmd` to customize deployment).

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
              {"mcpServers":{"ucagent":{"url":{{ mcp_url | tojson }},"headers":{"Authorization":"Bearer {env:UCAGENT_SUB_MCP_TOKEN}"}}}}
          output:
            format: jsonl
            events:
              - {match: {event: start}, session: conversation}
              - {match: {event: message}, text: body.text}
              - {match: {event: done}, done: true}
```

Adjust the arguments, MCP config format, credential syntax, and event fields above to fit your target CLI (MCP standardizes tool calls, not CLI startup or resume flags). Prompts go through stdin by default, with `prompt_file` also populated. Plain-text CLIs without JSONL are supported as well: they can resume using isolated history inside `session_dir` and `resume_args`, though they cannot rely on an unisolated "latest session" in a shared directory, and missing resume settings or session IDs fail explicitly.

Built-in client profiles restrict native tools and MCP permissions for each session (endpoints publish tools per workflow or role), including for a direct Super with delegation disabled: Codex uses explicit session IDs with a read-only native sandbox while UCAgent enforces MCP file checks, and OpenCode uses a dedicated Agent with session-scoped tool permissions (both disable inherited MCP endpoints). When customizing a CLI profile, verify both native and MCP permissions against your actual CLI version.

After submission, the MCP response settles before the CLI backend completes the turn, and CLI cancellation targets its process group. Status stays `pending` and resources remain held until model requests, child processes, and in-flight tools exit (see [Runtime Control](10_runtime_control.md) for Console shutdown timeouts and forced exit).

When `--log` is enabled (the default in `make multi`), `<project>/log/global/ucagent-log.log` records scheduling events and `<project>/log/global/ucagent-msg.log` records messages (overridable via `--log-file/--msg-file`), tagged with backend, session, `sub_id`, and `sub_attempt`. Message logs keep text-body filtering, keeping raw external dictionaries and unknown CLI events in debug/private stdout while retaining required `planning_token` and `step_token` values in the protocol.

`TaskStatus` reports cumulative backend turns, managed tool calls, and remaining time (unobservable internal CLI model rounds appear as `null`). `SubAgentTool.call_count` tracks actual tool calls, while `metrics.sub_attempt_starts` tracks Sub execution starts.

In Sub details, `Stage total` accumulates time spent across dispatches for that stage (which may match the Super's stage duration), whereas `Run Time` in `Status` measures only the current Sub attempt. Explicit pause wait time and process downtime are excluded from `Stage total`, and resuming or revalidating continues from the saved total. Subs in the same stage sort consistently by execution time and persistent sequence number both live and in history.

LangChain Supers and Subs use separate Langfuse callbacks linked to the same run/session (closing the shared client after execution settles), while keeping HTTP client isolation and in-session repair of invalid tool JSON. External CLIs log only public text, tool events, and usage—MCP alone does not expose their private internal model context.

## Validation Boundaries

**Verified** on a Sub means its assigned subtask passed. To confirm the overall task succeeded, have Global verify that Master reports both `task_outcome=succeeded` and `evidence_status=accepted`, then [inspect the delivered files](00_lifecycle.md).

After a restart, the interrupted Sub queue is not replayed verbatim; instead, Super redispatches from saved workflow progress (if all substages passed without a final submission, recovery spawns a finalization Sub to submit and accept the existing result). Nested Subs and combining multi mode with Master are not supported yet.

For cross-workflow handoffs, Global launches a downstream Super after upstream acceptance; see [Workflow Handoff](12_workflow_handoff.md).

## Issue Categories, Pausing, and Recovery

During planning, Super can call `ReportStageIssue` to flag suspected stage definition, Checker, or acceptance contract problems to Global (visible in `AgentStatus.stage_issues`). After reporting, Super may continue delegating or call `PauseWorkflow` if an external decision is needed.

Pausing requires three verified conditions: the dependency is necessary for the current task, the runtime has confirmed it is missing, and no authorized recovery path exists anywhere in the system. Issue categories classify the problem rather than granting pause authority on their own.

| Category | Common action | Recovery condition |
| --- | --- | --- |
| `repairable` | Continue in the same Sub; real failed checks and fresh attempts can justify Super changing strategy | New execution passes acceptance |
| `capability` | Use current tools or coordinate with another authorized Sub profile; pause only for a necessary capability unavailable system-wide | Missing conditions pass rechecking |
| `environment` | Separate internally repairable work from required external dependencies; only the latter admits a pause | Missing conditions pass rechecking |
| `input` | Decide optional preferences within the contract; pause only when verified authoritative data, credentials, or authorization are missing | Supply the input and recheck |
| `review` | Use the existing review entry point and version check | Review passes formally |
| `budget` | Separate execution control showing cumulative usage and suggested additions | Operator explicitly grants additional budget |
| `operator` | Settle execution and preserve files and progress | Operator resumes |
| `execution` | Repeated tool/backend failures, stagnant checks, or unsupported assistance requests trip a circuit; eligible Sub failures first return to Super for a new strategy | Fix the underlying cause and resume |

A Sub reports unfinished work with `SubmitTaskResult(status="needs_attention", summary=..., issue=...)`, where `issue` includes `kind`, `summary`, `next_action`, and optional `conditions`, `evidence_ids`, and `input_request`:

- Only runtime-verified hard blockers (such as an active human review gate or an explicitly declared required external dependency) can pause the workflow; insufficient evidence returns `submitted=false` and keeps the Sub running. When another authorized profile can handle the problem—or failed checks and fresh tool evidence warrant a new strategy—Super coordinates internally instead of pausing (`ready` submissions still require Checker acceptance).
- After all substages pass, ordinary difficulty writing the aggregate result stays in the same Sub. Approved handoffs back to Super appear as `pending_submission`, allowing a single `scope=auto` task to submit the aggregate while keeping original inputs, outputs, resources, and cumulative budgets (without rerunning accepted substages or entering another stage); workflow completion still requires aggregate acceptance.

Super reconciles `user_instruction`, `task_contract`, and `delegation_guidance` so its own constraints are never treated as user prohibitions. `PauseWorkflow` requires `coordination` and nonempty `conditions`: passing `sub_id` reuses that stopped Sub's validation and authority, while without a Sub, stage-declared required sources or trusted extension probes can verify external dependencies. Unsupported pause requests return `paused=false` within the same planning turn, and repeated errors count toward execution circuits.

Fields in `input_request` (`question`, `missing`, `impact`, `checked_sources`) describe the gap to the operator without authorizing a pause. Authoritative specs, private data, and authorizations must not be guessed, nor should ordinary implementation choices become user dependencies. The example below permits an external pause only when `inputs/requirements.md` is explicitly declared as a required source for the current stage or identified as a prerequisite by an actual Checker diagnostic with no internal producer:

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

Condition checks and extensions work as follows:

- **Built-in conditions**: `file_exists`, `file_writable` (against configured write policy), `tool_available`, and `capability_available`, taking canonical workspace-relative paths, tool names, or capability names. Missing files alone do not prove external necessity—declared workflow outputs are internal work, required external sources cannot be forged even in writable directories, and tool-owned artifacts should go through their publishing tools and authorized profiles.
- **Trusted extension probes**: Register read-only probes with `service.requirement_checks.register(name, check)`. The callback receives `(service, record, value)` (`record` may be `None`) and returns a mapping with `satisfied: true|false|null`, optional `required_by`, `external`, `recovery_tools`, and `next_action`. A pause is permitted only when `satisfied=false`, `required_by` is nonempty, `external=true`, and no authorized recovery tool exists (unknown conditions and failed probes remain unverified, and probes must verify the dependency's relevance themselves). Actual Checker diagnostics may also declare `prerequisites`; see [Checker diagnostics](../03_develop/07_checkers.md).
- **Recovery rechecks**: Recovery rechecks only admitted hard dependencies (excluding internal outputs yet to be generated), and resumes only when every condition explicitly passes.

Recovery history and stagnation protection follow these rules:

- **Recovery history and stagnation circuits**: A logical task's `recovery_history` tracks actual checks, invocation IDs, profiles, and repair instructions across redispatches, profile switches, and restarts (`CurrentTips` and `TaskStatus` show recent entries). Redispatching unresolved work with the exact same profile and instructions is rejected until verified validation/batch progress, a stage change, or new operator guidance occurs. Repeated unsupported assistance requests trip a separate `recovery_stalled` circuit using the tool-error threshold, while Super repeating unchanged plans or unsupported pauses increments `supervisor_recovery` (only passing validation, real batch progress, or an admitted plan/pause clears these counters, not unrelated reads). Circuits, budgets, and human review remain distinct execution controls.
- **Budgets and progress**: Redispatching keeps cumulative budgets intact. When a Checker reports `progress: {scope, remaining}`, only a strictly lower historical minimum for the same diagnostic and scope resets stagnation counting.
- **Managed artifacts**: Tools can declare `managed_artifacts` so generic file tools and split-task publication protect formal outputs and point to the owning tool (ToffeeUT uses this for CASE directories published via `UTProject` and reviewed via `ReviewUTCase`, leaving any damaged artifacts untouched). This protects framework file entry points rather than acting as an OS sandbox, so shell commands, Skill scripts, and native backend writes remain governed by their own permissions and isolation.

Super handles four kinds of operator input:

- Plain text or `MessageSuper`: Supplemental guidance delivered at the next planning boundary without auto-resuming a paused task.
- `chat "question"`: Read-only discussion that submits no plans, leaves pause reasons untouched, and consumes no stage planning revisions (still subject to per-call time and call-count limits).
- Global and Super UIs: Run `/open TASK_ID` on Global home to open a Super. When a recovery issue is active, use `Resume`, `Reply`, `Add budget`, or `Review` on its status card (the first three also work via `/resume`, `/reply reply text`, and `/budget` on the Super page, though not on Global home).
- Console `workflow_recovery`: Inspects the current issue, budget, and available actions; `workflow_recover` submits a structured recovery request, for example:

```text
workflow_recover {"issue_id":"ID from current status","action":"grant","grant":{"planning_revisions":3,"sub_tool_calls":100},"message":"Continue with the additional requirements"}
```

Budget grants apply to the current stage or specific logical task without resetting past consumption or past grants (renaming a plan does not refresh its budget). Time spent waiting on a human does not count against Sub execution deadlines, though individual tool timeouts still apply. Submitting the same recovery request twice starts execution only once (old issue IDs cannot recover new issues), and recovery waits for the prior execution to exit so two runs never write to the same task concurrently.

Pausing or exiting preserves the workspace and accepted progress: a clean shutdown saves interruption state and file snapshots after execution exits, whereas an unexpected exit falls back to the last saved stage boundary. Both live continuation and post-restart continuation use the same file comparison to pick the resume point:

- **Declared inputs and outputs unchanged**: Continue in the current stage.
- **Changes confined to the current stage**: Recheck within the current stage.
- **Changes affecting completed stages**: Reopen the earliest affected stage and invalidate later review, read, and Skill-completion evidence (existing files and batch progress stay intact for the original Checkers to reconcile; recovery reports changed files and the revalidation stage, or stays paused if files are unreadable). Restoring an already-reached stage skips repeating its entry commands and hooks. Global's `ContinueSuper` handles both live recovery and relaunching in the original workspace.

Super persists its original task, recent feedback, unaccepted delegations, budgets, pending human actions, and guidance in its original workspace. After a relaunch, the first planning turn receives the saved feedback and continuation instructions (new instructions supplement rather than overwrite the original goal), while never auto-approving reviews, resetting consumption, or skipping final submission and acceptance. Global and Web share Master launch, queues, relaunch, logs, and result history, keeping TUI pages, layouts, and interactions intact; see [Global Agent](13_global_agent.md) for default sessions and continuation.

### Plan and Guidance History

`TaskStatus()` returns currently retained plans, and passing a specific `plan_id` still fetches archived plans. `TaskHistory(kind="plans"|"subs"|"instructions"|"recovery", after="", limit=20)` pages through history with `cursor/has_more`, using `entry_id` to fetch full entries. Because planning context includes only bounded excerpts of recent guidance, read any entry marked `truncated=true` in full before acting. Archiving never resets cumulative budgets or releases a Sub referenced by an active recovery issue; see [architecture](../03_develop/12_multi_agent_architecture.md#history-storage-and-resource-bounds) for storage and offline import details.
