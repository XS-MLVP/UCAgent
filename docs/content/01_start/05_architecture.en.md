---
hide: [navigation]
---

# Discover UCAgent

**UCAgent is a platform for running AI agents that follow your team's procedures.** You supply a goal and project materials. An agent can read files, write documentation, edit code and run programs in your project. You can see how far it has progressed, open the files it produces and make decisions at key points.

## What does UCAgent add to a language model?

An agent needs a **large language model** to interpret your request and decide how to carry it out in a particular project. When writing a design document, for instance, the model must analyze the interfaces, behavior and limitations of each new design.

Your team's requirements often stay the same: which sources to read, which template to use, what to check and when to ask for approval. **UCAgent lets you define these requirements once and apply them across projects.**

In the [project documentation workflow](../03_develop/08_mini_example.md), an agent reads the project description, writes an analysis and uses it to draft a user guide. Even if the model says it's done, UCAgent checks the file itself. If the required usage section (“使用方法” in this example) is missing, it flags the omission so the agent can correct it and resubmit. The accuracy of the instructions still needs to be checked against the project.

## How do applications, workflows and tasks fit together?

- An **application** addresses a particular kind of work. It can supply specialized tools, reference materials, templates and multiple workflows.
- A **workflow** defines a repeatable process: its stages, what each stage must produce and the conditions for completing it.
- A **task** is one execution of a workflow. Running the same workflow on two projects creates two tasks, each with its own progress, files and execution records.

UCAgent runs these workflows. One agent can handle a task or several agents can share the work. From a terminal or browser you can monitor progress, add instructions, review results or resume interrupted work.

## What can I use it for?

**Use an existing application.** Most current applications focus on chip development. [RTL2Spec](../04_case/00_rtl2spec.md) produces design documents from source code, [DesignWithPPA](../04_case/design_with_ppa.md) implements designs and compares alternatives, and [ToffeeUT](../04_case/toffee_ut/overview.md) writes and runs unit tests. The [User Guide](../user.md) helps you choose an application by the result you need.

## Choosing a workflow

An application is the unit of installation and discovery, and can provide multiple workflows. A selector has the form `application-ID:workflow-name`, such as `toffee-ut:ut`. Inspect the applications and help available in your environment:

```bash
ucagent --list-apps
ucagent toffee-ut --help
```

New single-task runs in the source tree default to `toffee-ut:ut` unless overridden in user configuration (check `--help` for pip releases). Using an application prefix such as `ucagent toffee-ut ...` picks that application's default workflow, so the two commands below do the same thing (assuming `workspace/task-1@Adder@toffee-ut@ut` is already prepared as in [Normal mode](02_normal_mode.md)):

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

```bash
ucagent workspace/task-1@Adder@toffee-ut@ut Adder --application toffee-ut:ut --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

Selecting a workflow explicitly runs that workflow instead of the default UT flow. To tweak workflow parameters, pass a project override via `--config <file>` rather than copying and editing the whole framework configuration.

### First verification and existing projects

The framework wheel bundles ToffeeUT.

| Selector | Task and required inputs |
| --- | --- |
| `toffee-ut:ut` | Start here for new verification: provide RTL, design requirements, and verification goals; covers planning, specifications and checkpoints, environment and tests, native builds and simulation, coverage review, and delivery |

ToffeeUT also ships several specialized entry points alongside its main flow; you do not need them when getting started:

| Selector | Prerequisites and boundaries |
| --- | --- |
| `toffee-ut:adopt` | Inventory task-relevant assets in an existing project, propose scope and revalidation, and await human confirmation; does not build or run tests |
| `toffee-ut:review` | Requires an existing run record and registered failing CASE; reruns the original tests and records review without changing RTL |
| `toffee-ut:fix` | Requires an accepted reproduction record and explicit operator authorization; tries a fix and revalidation in an isolated copy, without replacing full regression |
| `toffee-ut:bug_review` | Prepare an independent debugging workspace from reports; requires `toffee-ut prepare-review` from the standalone plugin environment, which the framework's beginner installation path does not provide |

To resume a supported task, keep the same workspace, DUT, workflow, configuration, and output directory; picking a different workflow starts a fresh task. To reuse an existing ToffeeUT project, back up its progress first and pass `--no-history` as explained in the [ToffeeUT user guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md).

### Extension applications and Global selection

Formal (formal verification), RTL2Spec (RTL design documentation), DesignWithPPA (design and PPA iteration), and ACT4 (RISC-V test suites) live in the source repository rather than the framework wheel. Beyond installing them or adding them to your plugin search path, make sure their required EDA tools and models are set up—appearing in `--list-apps` only means discovery succeeded. See [Applications and plugins](../03_develop/09_plugins.md) for extension setup.

Global is the natural-language entry point, and launching it will not kick off a default UT run on its own. You can name the workflow you want directly (for example, “Use ToffeeUT to verify…”). If left unspecified, new unit verification requests pick `toffee-ut:ut` when available, while resumed tasks stay on their original workflow. See [Global Agent](../02_usage/13_global_agent.md) for catalog and selection rules.

## Configuration and Launch Entry Points

- `ucagent/setting.yaml` provides global default settings for the backend, tools, and launch.
- The framework's language configuration provides shared prompts and the default application. The selected application supplies the workflow baseline.
- User configuration, workspace configuration, project `--config`, and CLI overrides collectively determine the configuration for the current run; see [Workflow Configuration](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) for the loading order.
- The `Makefile` in the source repository encapsulates workspace preparation and CLI commands; after installation via pip, the `ucagent` command can be used directly.

Put simply, the TUI and Web UI are your control surfaces, the backend talks to the model, and the workflow defines the task and its acceptance criteria—switching interfaces does not alter what counts as passing. When you are ready to extend the framework itself, read [Architecture and Working Principles](../03_develop/02_architecture.md).

**Package your team's own process.** Combine existing procedures, scripts, and review gates into a workflow and share it as an application. The [Developer Guide](../03_develop/00_index.md) walks you through your first one using a simple document-only example.
