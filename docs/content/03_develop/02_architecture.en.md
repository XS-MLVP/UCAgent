
# Architecture and Operation

UCAgent defines tasks as workflows, executes them with an Agent and tools, and accepts artifacts through stages and Checkers. The codebase is organized by responsibility across four top-level packages: `core/` holds the complete Agent runtime, `launcher/` orchestrates startup, `runtime/` manages live instances, and `interfaces/` provides CLI, terminal, and network access.

## Directory Responsibilities

| Directory | Responsibility |
| --- | --- |
| `core/agent/` | Task configuration, Agent-owned construction, execution, messages and statistics |
| `core/configuration/` | Project and task file selection, shared validation and redacted explanations |
| `core/backends/` | LangChain and command-line backends with client configuration templates in `assets/` |
| `core/interaction/` | Enhanced execution, reflection and adaptive tool orchestration |
| `core/stage/` | Stage progression, Check/Complete, history, human/model review |
| `core/checkers/` | Checker lifecycle, diagnostics and BatchTask |
| `core/multi_agent/` | Super and Sub delegation, stage authorization and acceptance coordination |
| `core/tools/` | Complete generic file, shell, planning, memory, context and Skill tools |
| `core/workspace/` | Task documents/templates/skills, instruction generation and permission restoration |
| `core/plugins.py` | Plugin declarations, discovery, validation and capability registries |
| `core/locales/` | Framework language configuration; Chinese defaults are `zh.yaml` |
| `launcher/` | Entry orchestration, launch requests/plans, workspace sources, logging and runtime wiring |
| `core/task/` | Workflow catalog, task contracts, configuration and result checks |
| `core/orchestration/` | Global task selection, reuse and authorization rules |
| `runtime/global_session/` | Global turns, notifications, references and recovery |
| `runtime/` | Host lifetime, operation scheduling/cancellation, service ownership, sessions and output buffers |
| `runtime/management/` | Master management root, writer lease, task admission, queue dispatch, preparation, monitoring and evidence |
| `runtime/control/` | Controller, command schemas, dispatch and plugin command registration |
| `interfaces/cli/` | CLI syntax, management actions and conversion to launch data |
| `interfaces/terminal/` | Console and result formatting; TUI lives in `tui/` |
| `interfaces/server/` | HTTP, MCP, Master, Web Terminal, pages, static assets and viewer conversion |
| `applications/` | Independently owned workflow projects and their documents/templates/skills and domain implementations |
| `util/` | Shared configuration, file policy, logging and other foundation functions |

`core/` ships with concrete backends and tools alongside the core Agent runtime, not just abstract interfaces. Plugin resources stay bundled with their workflows and are selected and materialized during core initialization, while `ucagent/setting.yaml` holds the cross-layer default settings.

## Directory Dependency Direction

The arrows show source-level dependency direction. The launcher assembles concrete service and presentation implementations and injects them into the runtime.

```mermaid
flowchart TB
    LAUNCHER["launcher/<br/>Startup and wiring"] --> APPS["interfaces/<br/>CLI, terminal and network access"]
    LAUNCHER --> RUNTIME["runtime/<br/>Control, scheduling and lifetime"]
    LAUNCHER --> CORE["core/<br/>Complete Agent capabilities"]
    LAUNCHER --> PLUGINS["applications/<br/>Workflow projects"]
    APPS --> RUNTIME
    APPS --> CORE
    RUNTIME --> CORE
    PLUGINS --> CORE
    CORE --> UTIL["util/<br/>Shared foundations"]
    LAUNCHER --> UTIL
    RUNTIME --> UTIL
    APPS --> UTIL
```

`tests/test_dependency_boundaries.py` enforces the package boundaries shown above across absolute, relative, and function-local imports while still allowing dynamic plugin loading.

To keep dependencies one-way, the launcher injects service constructors, terminal and app callers pass result-formatting callbacks into runtime sessions, and `runtime/control/` registers plugin commands—so core session state and the plugin loader never import frontends or control implementations.

## Startup, Execution and Shutdown

1. `ucagent`, `python -m ucagent`, and source `ucagent.py` all enter `launcher/entry.py`, which parses CLI arguments and handles management commands before constructing an Agent.
2. For a direct workflow launch, `launcher/submission.py` submits the request to the Master for the management root. Master queues the task, prepares its workspace and dispatches Single or Super. Global runs independently and submits workflows to Master as needed. The execution process loads its task configuration from the launch request. Framework prompts come from `core/locales/<language>.yaml` (see [Configuration precedence](03_workflow.md#3-configuration-loading-and-template-variables)).
3. `core/agent/construction.py` prepares the selected workflow's resources and builds stages, tools, backends, and execution state. Python callers using `from ucagent import VerifyAgent` go through the same path without importing `launcher/`.
4. The launcher creates `RuntimeHost` and sessions, passes in service constructors and presentation callbacks, and hands off lifecycle cleanup to `RuntimeHost`. User or model startup commands run only after MCP and other requested services are ready.
5. Startup commands run in configured order once TUI initialization releases the display gate, while the runtime handles scheduling. Headless batch tasks without services start immediately; launches with services or interactive UIs wait for an explicit work request.
6. The runtime schedules Agent work: backend tool calls and stage tools feed into the same StageManager and Checkers. HTTP controls the live instance while MCP exposes task tools (MCP calls do not automatically generate HTTP operation IDs).
7. Detaching the TUI does not terminate the task. Only an actual instance shutdown drains active operations and services, persists state, and restores acquired resources (such as restoring original permissions on the targets of workspace shared-library symlinks).

Model initialization is lazy: LangChain backends initialize the main model before the first model request, and command-line backends configure themselves once the MCP endpoint is ready. Queries and deterministic tools do not initialize the main model, though explicitly enabled embedding or model-review features retain their own setup requirements. See [Runtime Control](../02_usage/10_runtime_control.md).

## Stage Execution Loop

This diagram shows public tool calls in single mode. Multi mode reuses the same stage acceptance engine, except Sub agents run checks and submissions while the framework handles finalization; see the [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix) and [Multi-Agent Development Architecture](12_multi_agent_architecture.md) for permissions and ownership.

```mermaid
flowchart TD
    A[Enter Current Stage] --> B[Read Tasks and Reference Files]
    B --> C[Call Tools and Generate Outputs]
    C --> D{Check or Complete}
    D --> E[Check References, Outputs, and Checker]
    E --> F{Check Passed?}
    F -- No --> G[Fix Based on Diagnosis]
    G --> C
    F -- Check --> H[Return Check Result or Next Batch]
    H --> C
    F -- Complete --> I{Final Acceptance and Stage Gate Passed?}
    I -- No --> G
    I -- Yes --> J{More Stages?}
    J -- Yes --> A
    J -- No --> K[Workflow Complete]
```

`Check` does not advance the stage on its own, though batch Checkers can move to the next batch after passing. `Complete` runs its own final validation, so ordinary stages do not require calling `Check` manually first; however, the "No Applicable Work" branch in skills requires `Check` to currently pass (see [Skills](../02_usage/08_skill.md)).

## How Stages Accept

- `reference_files` declares required reference files. Read records are recorded by `ReadTextFile`; file reads performed directly by external clients are not tracked.
- `output_files` declares required output paths or patterns. File existence is only the first gate; content rules are enforced by Checkers.
- `checker` runs in configuration order and stops with diagnostics on the first failure.
- `Complete` also enforces applicable skill requirements and human review gates for the current stage.

Checkers verify actual artifacts and never pass solely because the Agent claims completion. Custom Checkers should check observable facts and return the failing location, expected condition, and next step. See [Custom Checkers](07_checkers.md) for lifecycle and batch rules.

## Runtime Views

`ucagent/runtime/views/` provides structured queries for TUI and Web clients. The interface selects a target, owns page and event cursors, schedules refreshes, and renders the results. Views reuse runtime resources and return detached data without keeping UI state.

The single-agent TUI and CMD share the `LocalViews` instance at `RuntimeHost.views`. Each TUI refresh samples `panel()` once for both the task panel and the status bar. Frequent `activity()` calls read only instance and operation metadata. File scans run separately. Web requests to `/api/runtime/status?details=false` omit stage outcomes but still read changed files and Sub data.

CMD resolves the saved workspace selected by `sub_workspace` once per request. CMD and Master relaunch routes return HTTP 400 for undeclared or repeated `sub_*` query parameters to prevent accidental host selection. Saved views can query individual commands, batches, and batch results only for their own workspace sessions. They cannot access the host's live events, tools, or stage control revision. Sessions drain local output while Web event cursors advance independently. See [Multi-agent architecture](12_multi_agent_architecture.md) for query scope across agents.

## Operation, Stage Control, and Persistence Boundaries

- `OperationExecutor` tracks IDs, states, results, errors, cancellation flags, sessions, and parent/child relationships for long operations. Each instance admits one top-level model operation at a time, while status queries run concurrently without waiting for it to finish.
- Cancellation is cooperative: the model slot is freed only after the operation actually exits. `RuntimeHost` owns shutdown—draining active operations, persisting state, syncing the workspace, closing services, and restoring resources; detaching a frontend does not trigger cleanup.
- `StageCoordinator` serializes stage writes and tracks `control_revision`. Human review and stage flag updates carry the observed revision to reject stale or conflicting writes. When approving and continuing, the approval is persisted before the continuation is submitted.
- Check and Complete business rules still live in `StageManager` / `VerifyStage`. The coordinator only handles concurrency and revisions and never bypasses Checkers, reading records, stage journals, skills, or human review gates.
- Stage state, history, and tool evidence retain their existing persistence mechanisms. Local TUI and Web clients share runtime queries and bounded display transcripts. Process restarts invalidate operation IDs and cannot resume in-flight calls.

Plugins register tools, Checkers, resources, stage hooks, and commands through explicit contribution interfaces (see [Runtime Commands](09_plugins.md#runtime-commands)). Backends are still loaded by class path from configuration and service wiring keeps dedicated entry points, rather than routing every capability through the plugin registry.

## Public API and Role Assembly

`PUBLIC_API_NAMES` in `ucagent/api.py` takes all keys from `_EXPORTS` to list the root package's lazily imported public extension interfaces. Dependency boundary tests resolve these names to their defining modules (see [Public interfaces](09_plugins.md#python-imports-and-public-interfaces)).

During Agent construction, the standard assembly path allocates tools and services by role: single keeps business tools; Global holds discovery, launch, and result tools; Super holds delegation tools and leaves business tools to authorized Subs. The outer layer injects process launchers, MCP endpoints, and presentation capabilities without reverse imports from core. Global handles cross-workflow orchestration across Single and Multi tasks. See [Workflow Handoff](../02_usage/12_workflow_handoff.md).

## Boundaries of Configuration and Resources

`interfaces/cli/arguments.py` defines command syntax and help. `interfaces/cli/options.py` converts explicit flags into launch requests, keeping omitted preferences distinct from `false`. `core/configuration/sources.py` selects one task file. `util/config.py` merges the layers and records their sources, then `core/agent/settings.py` resolves the active role. `launcher/plan.py` uses those results to decide which services and model work to start.

`config explain` resolves the project for a new request. The task command `config_explain` reads the live session’s resolved settings. Both use `core/configuration/explain.py` to limit output to public fields.

Variables such as `{DUT}` and `{OUT}` in workflow configurations are rendered right after the configuration loads. In contrast, guide_doc files are read as-is at runtime—listing a file in `reference_files` does not trigger variable substitution in its body. Only initial templates copied into the workspace go through template rendering. See [Template Files and Generated Outputs](04_template.md) for how to author both.

Skills can speed up execution, but even when skills are disabled or missing, the stage must still provide full task instructions, standard tool paths, and identical acceptance criteria.

See [Web Master User Guide](../02_usage/07_web_master.md) for Master's web UI and task management. When ready to build extensions, continue with [Custom Development Introduction](01_quick_start.md) and [Workflow Configuration](03_workflow.md).
