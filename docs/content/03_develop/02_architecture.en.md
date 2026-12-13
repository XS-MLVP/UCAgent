
# Architecture and Operation

Workflows define the Agent's tasks, stages, and acceptance criteria. The Agent calls tools to produce results, and the stage manager validates those artifacts with Checkers. The following directories are under `ucagent/`: `core/` implements the Agent, `launcher/` starts the task, `runtime/` manages the instance, and `interfaces/` provides user interfaces and network services.

## Directory Responsibilities

| Directory | Responsibility |
| --- | --- |
| `core/agent/` | Task configuration, Agent-owned construction, execution, messages and statistics |
| `core/backends/` | LangChain, command-line and blank backends; client configuration templates in `assets/` |
| `core/interaction/` | Enhanced execution, reflection and adaptive tool orchestration |
| `core/stage/` | Stage progression, Check/Complete, history, human/model review |
| `core/checkers/` | Checker lifecycle, diagnostics and BatchTask |
| `core/multi_agent/` | Global/Super/Sub contracts, delegation, authorization and acceptance coordination |
| `core/workflow/` | Internal workflow handoff contracts and chain state |
| `core/tools/` | Generic file, shell, planning, memory, context, and Skill tools |
| `core/workspace/` | Task documents/templates/skills, instruction generation and permission restoration |
| `core/plugins.py` | Plugin declarations, discovery, validation and capability registries |
| `core/locales/` | Framework language configuration; Chinese defaults are `zh.yaml` |
| `launcher/` | Entry orchestration, launch requests/plans, workspace sources, logging and runtime wiring |
| `launcher/presets/` | Application-mode presets, including `zh/master.yaml` |
| `runtime/` | Host lifetime, operation scheduling/cancellation, service ownership, sessions and output buffers |
| `runtime/control/` | Controller, command schemas, dispatch and plugin command registration |
| `interfaces/cli/` | CLI syntax, management actions and conversion to launch data |
| `interfaces/terminal/` | Console and result formatting; TUI lives in `tui/` |
| `interfaces/server/` | HTTP, MCP, Master, Web Terminal, pages, static assets, and waveform viewer integration |
| `applications/` | Independent applications containing workflows, guides, templates, skills, and domain code |
| `util/` | Shared configuration, file policy, logging and other foundation functions |

`core/` includes concrete backends and tools. `ucagent/setting.yaml` supplies framework defaults; applications declare their own workflow stages, output directories, and resources. The core prepares the task resources for the selected workflow.

## Directory Dependency Direction

Solid arrows show the main source dependencies. The dashed arrow shows where the core discovers and loads applications through the plugin system. The launcher selects the service and presentation implementations and supplies them to the runtime.

```mermaid
flowchart TB
    LAUNCHER["launcher/<br/>Startup and wiring"] --> IFACE["interfaces/<br/>CLI, terminal and network access"]
    LAUNCHER --> RUNTIME["runtime/<br/>Control, scheduling and lifetime"]
    LAUNCHER --> CORE["core/<br/>Complete Agent capabilities"]
    CORE -. Dynamic loading .-> APPS["applications/<br/>Workflow applications"]
    IFACE --> RUNTIME
    IFACE --> CORE
    RUNTIME --> CORE
    APPS --> CORE
    CORE --> UTIL["util/<br/>Shared foundations"]
    LAUNCHER --> UTIL
    RUNTIME --> UTIL
    IFACE --> UTIL
```

`tests/test_dependency_boundaries.py` checks the package boundaries in the diagram across absolute, relative and function-local imports. The checks apply to package boundaries and allow dynamic plugin loading.

The launcher and interfaces supply service constructors or result-formatting callbacks, so shared sessions do not need to import the user interface. The core loads plugins; runtime control registers plugin commands.

## Startup, Execution and Shutdown

1. The installed `ucagent` command, `python -m ucagent`, and source entry point `python3 ucagent.py` all call `ucagent.launcher.entry:main`. The entry point parses CLI arguments and handles management requests before constructing an Agent.
2. CLI conversion supplies launch data. The launcher creates a `LaunchRequest`, prepares the workspace and logging, and invokes core task configuration. Framework prompts and named launch presets come from `core/locales/<language>.yaml` and `launcher/presets/<language>/`, respectively. [Configuration precedence](03_workflow.md#3-configuration-loading-and-template-variables)
3. `core/agent/construction.py` prepares the selected workflow's resources and constructs stages, tools, backends, and execution state. Python callers use the same Agent construction code through `from ucagent import VerifyAgent`.
4. The launcher creates the RuntimeHost and sessions and supplies service constructors and presentation callbacks. The runtime takes over cleanup. MCP and any other requested services must be ready before startup commands run.
5. The runtime executes startup commands in order and waits for the TUI to be ready when one is requested. A normal task with no interface or services runs by default. Interactive and service launches wait for an explicit request to run the model, such as `--loop` or the Console `loop` command.
6. Runtime schedules Agent work. Backends invoke tools; stage tools enter the same StageManager and Checkers. HTTP controls the runtime, while MCP exposes the same task tools. MCP calls do not automatically create HTTP operation IDs.
7. Detaching the TUI leaves the task running. Instance shutdown drains work and services, saves state, and restores acquired resources. The targets of shared-library symlinks within the workspace regain their original permissions.

LangChain prepares the model before it first runs. Command-line backends use the runtime's MCP endpoint to configure the client. Queries and deterministic tools do not initialize the main model; any embedding or review model you enable still needs its own configuration. See [Runtime Control](../02_usage/10_runtime_control.md).

## Stage Execution Loop

This diagram describes public tool calls in single mode. Multi reuses stage acceptance, but Sub checks/submits and the framework finalizes; see the [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix) and [Multi-Agent Development Architecture](12_multi_agent_architecture.md) for permissions and ownership.

```mermaid
flowchart TD
    A[Enter Current Stage] --> B[Read Tasks and Reference Files]
    B --> C[Call Tools and Generate Outputs]
    C --> D{Check or Complete}
    D --> E[Run Applicable Stage and Artifact Checks]
    E --> F{Check Passed?}
    F -- No --> G[Fix Based on Diagnosis]
    G --> C
    F -- Check --> H[Return Check Result or Next Batch]
    H --> C
    F -- Complete --> I{Applicable Reviews Passed?}
    I -- No --> G
    I -- Yes --> J{More Stages?}
    J -- Yes --> A
    J -- No --> K[Workflow Complete]
```

`Check` validates the current stage, and a batch Checker can present the next batch after a pass. `Complete` performs its own final check without a separate `Check` call. Recording a skill as unused because no work applied does require a passing `Check`; see [Skills](../02_usage/08_skill.md).

## Stage Validation

- `reference_files` declares required reading. `ReadTextFile` registers the read; the external client's own file tools do not.
- Entries in `checker` run in configuration order and stop at the first failure.
- Every path pattern in `output_files` must match an artifact in the workspace. This check runs after the Checkers pass.
- Record the stage journal with `SetCurrentStageJournal` before calling `Complete`. `Complete` also enforces applicable Skill evidence, model review, and human review requirements.

Checkers do not automatically pass just because the Agent claims "completed." Custom Checkers should verify observable facts and return specific locations, expected conditions, and next steps on failure. Lifecycle and batch rules are detailed in [Custom Checkers](07_checkers.md).

## Operation, Stage Control, and Persistence Boundaries

- `OperationExecutor` records IDs, states, results, errors, cancellation flags, sessions, and parent/child relationships for long operations. One top-level model operation is admitted per instance; queries need not wait for it to finish.
- Cancellation is cooperative. The model slot is released only after work actually ends. `RuntimeHost` initiates shutdown, drains operations, persists state, synchronizes the workspace, closes services, and restores resources. Detaching a view does not own these steps.
- `StageCoordinator` coordinates stage writes and maintains `control_revision`. Human review and flag updates use the observed revision to reject conflicts and stale writes. Approve-and-continue saves approval before submitting continuation.
- Check/Complete business rules remain in `StageManager` / `VerifyStage`. Coordination does not bypass Checkers, reading records, stage journals, skills, or human review gates.
- Stage state, history, and tool evidence are persisted separately. Runtime operation records and output buffers are primarily in memory. An in-flight operation cannot resume after a process restart; terminal transcripts and multi-agent session attachment have their own mechanisms.

Plugins can register tools, Checkers, resources, stage hooks, and commands; see [Runtime Commands](09_plugins.md#runtime-commands). Backend classes are chosen by configuration, and the launcher assembles interface services.

## Public API and Role Assembly

`PUBLIC_API_NAMES` in `ucagent/api.py` lists the root package's lazy public extension interfaces using all keys in `_EXPORTS`. Dependency checks resolve these names to their defining modules. [Public interfaces](09_plugins.md#python-imports-and-public-interfaces)

Agent construction selects tools and services by role. Single mode retains task tools. Global uses workflow discovery, launch, and result tools. Super uses delegation tools; authorized Subs use the task tools. The launcher supplies process launchers, MCP endpoints, and presentation callbacks. Global handles public multi-agent workflow orchestration; see [Workflow Handoff](../02_usage/12_workflow_handoff.md) for the optional internal handoff.

## Boundaries of Configuration and Resources

Variables such as `{DUT}` and `{OUT}` are expanded after workflow configuration is loaded. The workspace receives guide documents as written and initial templates after rendering. `reference_files` only declares which files the Agent must read. See [Templates and Generated Artifacts](04_template.md) for both resource types.

Skills can accelerate tasks, but when skills are disabled or the skill directory is missing, the stage must still have a complete task description, standard tool paths, and identical acceptance criteria.

The Master page and task management mechanism are described in [Web Master User Guide](../02_usage/07_web_master.md). When beginning to write extensions, continue reading [Custom Development Introduction](01_quick_start.md) and [Workflow Configuration](03_workflow.md).
