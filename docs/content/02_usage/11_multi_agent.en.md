
# Multi execution with Super and Sub agents

In `multi` a Super owns one workflow and delegates stage work to Subs. In `single` one Agent runs the workflow. You can submit either mode directly or ask Global to coordinate it.

## Launch a Multi workflow

From the source checkout, use either command to submit the same Adder workflow. Each submission creates a separate task.

```bash
ucagent run examples/Adder --app toffee-ut:ut \
  --multi --backend opencode --max-subs 2 --ui tui --loop

make test_multi_Adder BACKEND=opencode
```

Master prepares the [task workspace](15_workspaces.md) and starts the Super. The first task in a new root uses `workspace/task-1@Adder@toffee-ut@ut/`. Use `--output` to select the workflow's output directory. In [Web Launch](07_web_master.md), select Multi and a launch profile, then confirm the task. For interactive workflow selection or handoff, open [Global](13_global_agent.md) in a terminal.

Direct Multi launches and Super attachments open on the Super page. Go back from a Sub to its Super, then close the TUI to return to Super Console. Use `ucagent attach task-1 --root workspace --sub ID` to open a Sub directly. In Super Console, `q` leaves the Super and Subs running and `stop` requests cleanup for the whole execution.

`--backend` selects the Super backend for a direct Multi task. Configure Subs under `multi.sub.agent`. `--max-subs` accepts 1–128. Each external CLI needs a configured model connection or login and uses an authenticated, session-specific MCP endpoint. Add `--mcp full` to expose tools to standalone clients.

## Architecture and Responsibilities

```mermaid
flowchart TB
    U[User · TUI / Console / CLI task] --> A[Global: natural language and workflow orchestration]
    A -->|ListDUTs / ListWorkflows| D[DUT sources and workflow catalog]
    A -->|StartWorkflowTask| P[Master: discover, relaunch or prepare a workspace]
    U -->|CLI / Web| P
    P --> I[Single AgentSession]
    P --> S[Super AgentSession]
    P -->|Task status and accepted results| A
    I -->|Receipt| P
    S -->|Receipt| P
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
- `core/task` defines the catalog, launch parameters and receipts. `core/orchestration` owns optional Global orchestration. Master manages the Single and Super processes and verifies their results.
- `core/multi_agent/super_agent` handles stage authorization, profiles, Sub tasks, queues, dependencies, and budgets without launching CLIs or touching LangChain graphs directly.
- `core/agent/mode.py` resolves public modes and internal roles in one place.
- `AgentBackendBase` defines `run_turn / cancel / wait_idle / close` and capability metadata; it runs one turn at a time, and waiting continues in the background after cancellation until the process exits.
- The LangChain backend manages model graphs, middleware, context, and model cancellation, while `UCAgentCmdLineBackend` manages argv, process groups, private files, and endpoint lifecycles. YAML and templates define CLI startup, resume, MCP config, and event fields, so adding a new CLI requires no new Python backend class.
- `launcher` injects the endpoint factory, `interfaces/server/sub_mcp.py` handles transport, and `runtime` coordinates shutdown; core packages never import outer-layer packages.

The six built-in CLI clients share `UCAgentCmdLineBackend`, each configured via its `config_<client>.yaml` under `ucagent/core/backends/assets` to define startup, resume, and authenticated MCP wiring.

Clients that support these settings read context window and output limits from `common.agent.cli_backend.context_size` and `common.agent.openai.max_tokens` (falling back to optional `OPENAI_CONTEXT_SIZE` and `OPENAI_OUTPUT_SIZE` environment variables; Codex output limits are controlled by the model service). Custom endpoints must match the client's protocol: Codex uses the Responses API, and Claude uses the Anthropic Messages API.

## Configuration and Sub Profiles

Save these settings in the file selected by `--config`. A direct Multi launch reads `multi.super` and `multi.sub`. A profile selected by Web Multi or Global can also override Super settings.

```yaml
runtime_options:
  agent_mode: multi
common:
  agent:
    backend:
      key_name: opencode
management:
  profiles:
    standard:
      super:
        agent:
          backend:
            key_name: codex
        delegation:
          max_parallel_subs: 2
multi:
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

`agent_role` distinguishes `single`, `super`, `sub` and the `global` orchestration session. Each Sub runs with a capability `profile` (viewable via `ListSubProfiles`), identified at runtime by `sub_id`, per-execution `sub_attempt`, and plan-local dependency name `task_ref`.

Set `multi.sub.profiles.<profile>.agent.backend.key_name` to pick a Sub profile's backend, and provide its prompt via either inline `system` or workspace-relative `system_file`. Profiles resolve in order: task `profile` → `stage_profiles` → `default_profile`.

Execution limits and circuit breakers work as follows:

- **Optional safeguards**: Cumulative tool calls, model rounds, backend turns, planning revisions, and total Super/Sub duration can all be capped (`0` disables a limit; individual tool-call timeouts still apply as configured).
- **Error streaks and automatic recovery**: Consecutive tool errors, backend errors, or repeated identical Checker diagnostics stop the current attempt once they hit their threshold and report the category and count. In automatic workflows, each stage gets one automatic recovery per category (Sub tool errors and repeated Checker diagnostics): the framework preserves existing budgets and accepted steps, passes the failure evidence to Super for replanning, or recovers a missing submission from a completed subtree; if the same category trips again after recovery, the workflow pauses for an operator.
- **Logical task attempt limit**: `task_max_attempts` caps cumulative execution starts for the same logical goal across plan renames and restarts; once exhausted, an operator must grant more attempts.

Sub tool permissions are the intersection of the profile allowlist and workflow tools, with lifecycle tools bound to the session identity by the framework. Super receives planning, status, and limited read-only tools, while Subs cannot delegate further or jump across stages globally. Each Sub keeps independent tool objects, backend, session, and cancellation state.

A Super with an external CLI backend disables internal embedding tools by default. Stage-level LLM-assisted review is configured separately on `StageManager` via `vmanager.llm_suggestion`.

See [multi-agent.yaml](../../examples/multi-agent.yaml) for a workflow launch example; the selected plugin workflow provides the stages and acceptance criteria.

### Configuration scopes and precedence

| Scope | Fields |
| --- | --- |
| `common.agent` | Backend declarations, `model_type`, `connection`, provider settings, `embed`, `cli_backend`, `conversation_summary`, `rate_limiter`, `langfuse`, `cmd_timeout`, `call_time_out`, tool heartbeat limits, `session`, `loop_settings`, `recursion_limit` |
| `single.agent` | Sparse overrides of the common Agent fields |
| `single.direct` | `interaction_mode`, `force_todo`, `use_todo_tools`, `autonomous_stage_work`, `max_stalled_rounds` |
| `single.execution` / `global.execution` / `multi.super.execution` | `embed_tools`, `loop`, `loop_msg`, `exit_on_completion` |
| `global` | Session `agent`, `execution`, `prompts` and optional `policy` limits |
| `management.catalog` / `management.profiles` / `management.target_configs` | Shared workflows, launch profiles and per-workflow task files |
| `management` | Root source directories, task slots, named resources and execution limits |
| `multi.super` | `agent`; `delegation` for concurrency, profile selection, limits and task contracts; `prompt` |
| `multi.sub` | `agent`, `profiles`, `prompt`; each profile has its own sparse `agent` override, prompt, tool allowlist and optional command |

Workflow definitions (`stage`, `mission`, `tools`, `skill`, file permissions, templates, and application `runtime_options`) stay workflow-owned, while service addresses, TUI layout, and Master launch forms stay entry-point settings and are not inherited as common Agent fields. `vmanager.checker_repeat_failures` belongs to the shared stage acceptance engine.

Merge each scope in [configuration precedence order](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) before applying role inheritance. A more specific role can override a shared field even if the shared field comes from a later file.

- Single: `common.agent` → `single.agent`.
- Global: `common.agent` → `global.agent`.
- Super inherits `common.agent` and applies `multi.super.agent`, the selected launch profile’s `super.agent` and explicit Super startup overrides in order.
- Sub inherits eligible Super settings and applies `multi.sub.agent` followed by `multi.sub.profiles.<name>.agent`.

Inheritance and merging follow these rules:

- **Inheritance across files** passes common defaults to Single and Multi. Multi also inherits Super/Sub declarations. Explicit role overrides reach only their intended workers. The target workflow, workspace and config file can override values in the same scope. `global.agent`, `GLOBAL_*` and `make global GLOBAL_BACKEND=…` affect the orchestrator alone. Configure a shared connection under `common.agent`.
- **Defaults and merging**: Each instance receives its own copy. Omitting a field inherits it, while explicit `false`, `0`, and `[]` take effect. Mappings merge recursively and lists replace wholesale.
- **Connection fields**: Empty or `null` values in `connection` inherit; set native provider fields to clear a value explicitly. Connection shorthand applies per source layer within its scope—within a single source, native provider fields take precedence, while later files or startup overrides replace earlier values regardless of which form is used.
- **Sub-configuration propagation**: Parent Super/Sub settings, profiles, prompts, `delegation`, and `execution` settings also flow down into separate child configs, where same-scope declarations override them in load order.

`embed_tools: auto` disables embedding tools for Single. Global and Super use the backend’s model-round capability. Use `--embed-tools on` or `--embed-tools off` to choose explicitly. Quote `"on"` and `"off"` in YAML. A Global message (`global.execution.loop_msg` or `--message`) requests an initial turn unless `global.execution.loop: false` or `--no-loop` disables it.

`common.agent.recursion_limit` sets the LangChain graph recursion budget per invocation (default `100000`). Because Super delegation manages Sub execution budgets, Subs do not use top-level `loop_settings` or build embedding tools—declaring `loop_settings` or `embed` under `multi.sub.agent` or profile overrides is rejected, and inherited parent values are marked inapplicable in config explanations.

| Agent | Model | API address | API key |
| --- | --- | --- | --- |
| Single | `SINGLE_MODEL_NAME` | `SINGLE_API_BASE` | `SINGLE_API_KEY` |
| Global | `GLOBAL_MODEL_NAME` | `GLOBAL_API_BASE` | `GLOBAL_API_KEY` |
| Super | `SUPER_MODEL_NAME` | `SUPER_API_BASE` | `SUPER_API_KEY` |
| Sub | `SUB_MODEL_NAME` | `SUB_API_BASE` | `SUB_API_KEY` |

These environment variables populate the matching scope's `agent.connection`, while shared provider settings live under `common.agent.openai`, `anthropic`, and `google_genai`. Environment substitution runs when YAML loads: for instance, `UC_ENV_CMD_BACKEND_EX_ARGS="-m deepseek-flash"` fills the package default for `common.agent.cli_backend.extra_args`, which later config files or scope overrides can replace. Per-backend `backend.<name>.args.extra_args` overrides that Agent's shared CLI arguments.

```bash
ucagent run ./workspace/DUT --root ./workspace --single --override single.agent.cmd_timeout=1800
ucagent run examples/Adder --root ./project --multi --override multi.super.agent.backend.key_name=codex --override multi.sub.agent.call_time_out=900
ucagent config explain --role sub --root ./project
```

`ucagent config explain [PATH] [--role single|global|super|sub]` loads and resolves configuration without creating Agent runtime resources or starting a model: it prints the resolved fields, applicability, scopes, source files, and active `execution`, direct/policy/delegation, and Sub profile overrides (redacting credentials, message bodies, and arbitrary backend/provider arguments). Omit the scope to inspect the current Agent; unselected future child workflows/profiles are not included. Python callers can also import `resolve_agent_config(cfg, scope)` and `explain_agent_config(cfg, scope)` from `ucagent` (runtime code reads `cfg.agent`).

## Planning, Continuous Execution, and Acceptance

<a id="role-tool-matrix"></a>

### Role Tool Matrix

| Caller | `Check` | `Complete` | `CompleteSubStage` | `SubmitTaskResult` |
| --- | --- | --- | --- | --- |
| single Agent | Check the current stage and advance batches | Final acceptance and stage advancement | Not exposed | Not exposed |
| Global / Super | Not exposed as a model business tool | Not exposed as a model business tool | Not exposed | Not exposed |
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
- **`task_ref` and ID mapping**: `tasks[].task_ref` is a plan-local name (defaulting to `sub-01`, `sub-02`) referenced by `depends_on`. Submission results and `TaskStatus` return the real IDs in `tasks[].sub_id` and map references in `plans[plan_id].task_refs` (always use `sub_id` rather than constructing `plan_id/task_ref`). Standard snapshots and events use `sub_id` for the Sub and `task_id` for the parent Super; internal execution data lives under `.ucagent/sessions/<session>/<Sub ID>/<sub_attempt>/`, while business files remain in the workspace.

Managed MCP submissions must pass `CurrentTips.planning_token` (only one token is valid per planning turn, preventing late or duplicate dispatches).

Delegation `scope` values behave as follows:

- `auto/subtree`: One Sub completes 3.1→3.2→… sequentially, calling `CompleteSubStage` with the current `step_token` (completing a substage or replying with plain text stays in the same attempt). Calling `SubmitTaskResult` too early returns `SUBSTAGES_REMAIN` so the Sub can finish the remaining steps.
- `stage`: Handles only the current step. For batched stages, one Sub advances all batches with `Check`, supplies required Skill evidence and the stage journal, then submits. Narrowing a subtree's scope requires `scope_reason`.
- `task`: Independent file tasks that can run in parallel. Each task must declare concrete `inputs` and `outputs` with nonoverlapping outputs, acyclic dependencies, and explicit dependencies on input producers. `Check`, stage journals, and Skill completion tools are disabled, though existing artifact rules and the final stage Checker still run.

File access rules differ by scope:

- **`auto/stage/subtree`**: Inherits workflow `write_dirs / un_write_dirs`. Declaring `inputs` does not freeze files the workflow allows editing, and `outputs` may be omitted or partial without narrowing the write scope (for example, a later stage can still edit an input API file without listing it under `outputs`). Protected inputs remain enforced by write checks and final verification.
- **`scope=task`**: Must declare concrete `outputs` and may write only to those paths (including creating their parent directories). Any path in `inputs` omitted from `outputs` is read-only; list a path in both for in-place edits (within one task, in-place edits need no self-dependency, though inputs produced by other tasks must declare dependencies). Check `CurrentTips.file_access` for effective file-tool permissions; isolated tasks preserve existing file permissions when publishing updates.

A workflow can bind independent file reviews to a named stage through `multi.super.delegation.isolated_stages`. The example refers to existing `task_contracts` with disjoint outputs and designated profiles.

```yaml
multi:
  super:
    delegation:
      isolated_stages:
        review:
          inputs: [case.json, evidence/rule.md]
          contracts: [first, second]
```

This stage requires one `scope=task` plan with each named contract exactly once and no dependencies. Omit `inputs` to use the declared list or supply the exact same selection. Each attempt receives private copies of the inputs and its own output files. Retries keep the existing task budget. Other stages retain their usual behavior.

For a tool stage that needs an entire prepared project, `multi.super.delegation.scoped_stages` binds one exclusive native Sub to a task-relative directory and a named profile. The workflow prepares that directory before admission.

```yaml
multi:
  super:
    delegation:
      scoped_stages:
        measure:
          directory: experiments/baseline
          profile: observer
write_dirs: [experiments/baseline/results]
un_write_dirs: [experiments/baseline/inputs]
```

Use one `scope=stage` task without artifact declarations. Keep the directories disjoint, with no links in their paths. Use literal paths in `write_dirs` and `un_write_dirs`, including the stage prefix. The framework projects those permissions onto the stage directory. An undeclared write grant stays unavailable. The Sub's file tools see only that directory. Checkers and lifecycle control remain with the parent. This is a workspace boundary for native tools. Configure OS sandboxing separately.

Tasks exceeding the concurrency limit stay queued rather than being dropped, and dependent task C waits until A and B pass artifact acceptance. Subs in construction, execution, post-submission teardown, or post-cancel teardown all count against Sub capacity (Super itself does not). Retries, replanning, and renamed plan/task IDs never reset a logical task's cumulative budget or absolute deadline.

**The exclusive Sub runs `Check`, `CompleteSubStage` advances substages, and the framework executes the final `Complete` for the authorized root stage after all Subs exit.** Everything flows through the same `StageDriver`, `StageManager`, and `Checker` (pure grouping nodes add no parent Checker), keeping Skill, human review, `BatchTask`, and signed-evidence gates intact. Note that neither `SubmitTaskResult`, a zero process exit code, nor timing out after advancing the last substage counts as passing acceptance.

Subs do not expose `Complete`: `Check` validates and advances batches without auto-submitting, and `CompleteSubStage` advances only the current subtree step using the latest `step_token`. For a single stage, pass `Check` for every batch, complete any required Skill entries and the stage journal, and then call `SubmitTaskResult` (`CurrentTips.submission` and `Check` report readiness and next steps). Any `ready` submission while checks fail, batches remain, or closing evidence is missing is rejected while keeping the Sub active; subsequent edits or state-changing tool calls invalidate the previous check receipt and require a fresh `Check`. File-split tasks submit under their artifact contracts and can still report `needs_attention` if blocked.

Normal batch advancement stays within the Sub rather than bouncing back to Super. If a real execution failure happens mid-way, recovery planning picks up from the latest batch state instead of replaying finished batches. Final acceptance still runs after the Sub exits. Automatic stage-completion summarization and clearing stay disabled, while threshold-based and manual summarization continue working as configured.

## External Execution, Cancellation, and Output

Session artifacts live under `.ucagent/sessions/<session>/super/` or `.ucagent/sessions/<session>/<sub_id>/<sub_attempt>/`. Each CLI gets its own prompt, stdout/stderr, MCP URL/credentials, and process group. The business working directory is separate from the session directory: exclusive tasks work directly in the real workspace, whereas parallel file tasks run on private copies of declared inputs and existing outputs before validating and publishing declared artifacts on exit.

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

After submission, the MCP response settles before the CLI backend completes the turn, and CLI cancellation targets its process group. Status stays `pending` and resources remain held until model requests, child processes, and in-flight tools exit (see [Runtime Control](10_runtime_control.md) for Console stop timeouts).

When `--log` is enabled (the default in `make global`), `<project>/log/global/ucagent-log.log` records scheduling events and `<project>/log/global/ucagent-msg.log` records messages (overridable via `--log-file/--msg-file`), tagged with backend, session, `sub_id`, and `sub_attempt`. Message logs keep text-body filtering, keeping raw external dictionaries and unknown CLI events in debug/private stdout while retaining required `planning_token` and `step_token` values in the protocol.

`TaskStatus` reports cumulative backend turns, managed tool calls, and remaining time (unobservable internal CLI model rounds appear as `null`). `SubAgentTool.call_count` tracks actual tool calls, while `metrics.sub_attempt_starts` tracks Sub execution starts.

In Sub details, `Stage total` accumulates time spent across dispatches for that stage (which may match the Super's stage duration), whereas `Run Time` in `Status` measures only the current Sub attempt. Explicit pause wait time and process downtime are excluded from `Stage total`, and resuming or revalidating continues from the saved total. Subs in the same stage sort consistently by execution time and persistent sequence number both live and in history.

LangChain Supers and Subs use separate Langfuse callbacks linked to the same run/session (closing the shared client after execution settles), while keeping HTTP client isolation and in-session repair of invalid tool JSON. External CLIs log only public text, tool events, and usage—MCP alone does not expose their private internal model context.

## Validation Boundaries

**Verified** on a Sub means its assigned subtask passed. To confirm the overall task succeeded, check that Master reports both `task_outcome=succeeded` and `evidence_status=accepted`, then [inspect the delivered files](00_lifecycle.md).

After a restart, the interrupted Sub queue is not replayed verbatim; instead, Super redispatches from saved workflow progress (if all substages passed without a final submission, recovery spawns a finalization Sub to submit and accept the existing result). Subs cannot delegate further. Master manages worker processes. The same invocation cannot select both `master` and `--multi`.

For cross-workflow handoffs, Global launches a downstream Single or Multi workflow after upstream acceptance; see [Workflow Handoff](12_workflow_handoff.md).

## Issue Categories, Pausing, and Recovery

During planning, Super can call `ReportStageIssue` to flag suspected stage definition, Checker, or acceptance contract problems. An associated Global session can inspect `AgentStatus.stage_issues`. After reporting, Super may continue delegating or call `PauseWorkflow` if an external decision is needed.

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

- Plain text or `MessageWorkflowTask`: Supplemental guidance delivered at the next planning boundary without auto-resuming a paused task.
- `chat "question"`: Read-only discussion that submits no plans, leaves pause reasons untouched, and consumes no stage planning revisions (still subject to per-call time and call-count limits).
- Global and Super UIs: Run `/open TASK_ID` on Global home to open a Super. When a recovery issue is active, use `Resume`, `Reply`, `Add budget`, or `Review` on its status card. The first three actions also work via `/resume`, `/reply reply text`, and `/budget` on the Super page. On that page, `/resume` handles the current interruption. On Global home, `/resume TASK_ID` [restarts an exited Super](00_lifecycle.md#super-resume).
- Console `workflow_recovery`: Inspects the current issue, budget, and available actions; `workflow_recover` submits a structured recovery request, for example:

```text
workflow_recover {"issue_id":"ID from current status","action":"grant","grant":{"planning_revisions":3,"sub_tool_calls":100},"message":"Continue with the additional requirements"}
```

Budget grants apply to the current stage or specific logical task without resetting past consumption or past grants (renaming a plan does not refresh its budget). Time spent waiting on a human does not count against Sub execution deadlines, though individual tool timeouts still apply. Submitting the same recovery request twice starts execution only once (old issue IDs cannot recover new issues), and recovery waits for the prior execution to exit so two runs never write to the same task concurrently.

Pausing or exiting preserves the workspace and accepted progress: a clean shutdown saves interruption state and file snapshots after execution exits, whereas an unexpected exit falls back to the last saved stage boundary. Both live continuation and post-restart continuation use the same file comparison to pick the resume point:

- **Declared inputs and outputs unchanged**: Continue in the current stage.
- **Changes confined to the current stage**: Recheck within the current stage.
- **Changes affecting completed stages**: Reopen the earliest affected stage and invalidate later review, read, and Skill-completion evidence (existing files and batch progress stay intact for the original Checkers to reconcile; recovery reports changed files and the revalidation stage, or stays paused if files are unreadable). Restoring an already-reached stage skips repeating its entry commands and hooks. Global uses `ContinueWorkflowTask` for a live Super and `ResumeWorkflowTask` after exit.

Super persists its original task, recent feedback, unaccepted delegations, budgets, pending human actions, and guidance in its original workspace. After a relaunch, the first planning turn receives the saved feedback and continuation instructions (new instructions supplement rather than overwrite the original goal), while never auto-approving reviews, resetting consumption, or skipping final submission and acceptance. Global and Web share Master launch, queues, relaunch, logs, and result history, keeping TUI pages, layouts, and interactions intact; see [Global Agent](13_global_agent.md) for default sessions and continuation. If a startup report lacks recovery acceptance evidence, preserve the original checkpoint and history and create an independent task to revalidate rather than patching fields to bypass checks.

When resuming a Super by task ID or `--path`, omit the logging switch to inherit the last execution’s choice. Use `--log` to enable logging or `--no-log` to disable it. Later executions inherit that choice. A preview leaves the saved choice unchanged.

### Plan and Guidance History

`TaskStatus()` returns currently retained plans, and passing a specific `plan_id` still fetches archived plans. `TaskHistory(kind="plans"|"subs"|"instructions"|"recovery", after="", limit=20)` pages through history with `cursor/has_more`, using `entry_id` to fetch full entries. Because planning context includes only bounded excerpts of recent guidance, read any entry marked `truncated=true` in full before acting. Archiving never resets cumulative budgets or releases a Sub referenced by an active recovery issue; see [architecture](../03_develop/12_multi_agent_architecture.md#history-storage-and-resource-bounds) for storage and resource limits.
