
# Understanding Tasks, Workspaces, and Workflows

After completing the onboarding process, you can understand UCAgent through four concepts: input materials, workspace, workflow, and acceptance. These determine what the Agent does, where files are located, and when it can proceed to the next stage.

## Input Materials

ToffeeUT uses RTL and independent requirement documents, then simulates through a Picker-exported DUT Python package. Use `BuildToffeeDUT` during the workflow or register an existing package in the configuration. Starting `ucagent` alone does not mean compilation or verification has completed.

`<workspace>/<DUT>/README.md` should describe the interfaces, timing, functionality, and verification goals. If the requirements are incomplete, the materials should be supplemented first to avoid letting the Agent guess the design behavior. Custom documentation workflows can use other types of inputs and do not necessarily require a DUT package.

## Workspace and Output Directory

The startup workspace selects the project root, defaulting to `./workspace`. Single executes directly there; multi executes workflows in `output/task-*/workspace/` below it. Workflow paths refer to that actual execution directory. ToffeeUT defaults to `ut_project` for artifacts; `--output` overrides that directory. The example below is single; multi and Web layouts are in [Project Workspaces](../02_usage/15_workspaces.md).

```text
workspace/                  # single project root
├── Adder/                  # DUT source code and requirements
├── guide_doc/              # Runtime guidance documents
├── ut_project/             # Current verification project
│   ├── docs/               # Specifications, reviews, and delivery reports
│   ├── dut/                # Generated native DUT package
│   ├── tests/              # Verification tests
│   └── results/            # Actual execution reports and receipts
├── log/                    # Text logs when enabled
└── .ucagent/               # Project identity, configuration and task state
```

Specific artifacts depend on the workflow, enabled stages, and test results. The waveform format and storage location are determined by the DUT and test configuration; launching the task itself does not guarantee the generation of waveforms or complete reports. See [Result Analysis and Workflow Summary](06_summary.md) for how to read the results.

## Workflow and Acceptance

A workflow is a sequence of ordered stages. Each stage specifies the task, reference files, expected output, and Checker. The Agent uses tools to complete the task, then calls `Check` to view the acceptance results; only after calling `Complete` and passing the final checks and applicable gates can it proceed to the next stage.

## Choosing a workflow

An application is the unit of installation and discovery, and can provide multiple workflows. A selector has the form `application-ID:workflow-name`, such as `toffee-ut:ut`. Inspect the applications and help available in your environment:

```bash
ucagent --list-apps
ucagent toffee-ut --help
ucagent unittest --help
```

The current source defaults new single tasks to `toffee-ut:ut`, unless user configuration overrides it. For an explicit first run, use `ucagent toffee-ut ...`; consult the installed release's help and available workflows when using pip. An application prefix selects its default workflow. The two commands below are equivalent, assuming `workspace/Adder` was prepared using [Normal mode](02_normal_mode.md):

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

```bash
ucagent workspace/Adder Adder --application toffee-ut:ut --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

An explicit workflow replaces the default; it does not run the default UT before the selected workflow. Use `--config <file>` for project overrides, including workflow parameters. You usually do not need to copy and edit the entire framework configuration.

### First verification and existing projects

The framework wheel bundles ToffeeUT and UnitTest. They have different input and artifact contracts, so changing workflows is not a seamless continuation of the same task.

| Selector | Task and required inputs |
| --- | --- |
| `toffee-ut:ut` | Start here for new verification: provide RTL, design requirements, and verification goals; covers planning, specifications and checkpoints, environment and tests, native builds and simulation, coverage review, and delivery |
| `unittest:unittest` | The full UnitTest pipeline; prepare a DUT package and specifications following this application's requirements to generate its test, coverage, and bug analysis artifacts |
| `unittest:incremental` | Incremental verification in an existing UnitTest test workspace; requires tests and related artifacts, rather than bare RTL for a first run |
| `unittest:vibe` | Lightweight coding or investigation; does not constitute acceptance of a complete UT verification project |

ToffeeUT also provides these entry points beyond its main workflow; they are not prerequisites for a first run:

| Selector | Prerequisites and boundaries |
| --- | --- |
| `toffee-ut:adopt` | Inventory task-relevant assets in an existing project, propose scope and revalidation, and await human confirmation; does not build or run tests |
| `toffee-ut:review` | Requires an existing signed run and registered failing CASE; reruns the original tests and records review without changing RTL |
| `toffee-ut:fix` | Requires an accepted reproduction record and explicit operator authorization; tries a fix and revalidation in an isolated copy, without replacing full regression |
| `toffee-ut:bug_review` | Prepare an independent debugging workspace from reports; requires `toffee-ut prepare-review` from the standalone plugin environment, which the framework's beginner installation path does not provide |

Follow the [ToffeeUT user guide](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md) for input preparation and stage-history handling for these entry points. For UnitTest inputs, see the [UnitTest guide](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/README.md). Prefer separate workspaces for new tasks using different workflows; retain the original workflow, DUT, and output directory when continuing a task.

### Extension applications and Global selection

Formal (formal verification), RTL2Spec (RTL design documentation), DesignWithPPA (design and PPA iteration), and ACT4 (RISC-V test suites) are provided in the source repository and are not distributed in the framework wheel. After installing them or configuring discovery paths, satisfy their tool requirements as well. Discovery through `--list-apps` does not mean EDA tools or models are ready; see [Applications and plugins](../03_develop/09_plugins.md) for extension installation.

Global is the natural-language task entry point. Opening it does not immediately execute the default UT. Name the desired workflow in a request, such as “Use ToffeeUT to verify…”. New unit verification prefers available `toffee-ut:ut`; continuing a task retains its original workflow. See [Global Agent](../02_usage/13_global_agent.md) for catalog and task-selection rules.

## Configuration and Launch Entry Points

- `ucagent/setting.yaml` provides global default settings for the backend, tools, and launch.
- Language configurations provide workflows and task prompts for the corresponding language.
- User configuration, workspace configuration, project `--config`, and CLI overrides collectively determine the configuration for the current run; see [Workflow Configuration](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) for the loading order.
- The `Makefile` in the source repository encapsulates workspace preparation and CLI commands; after installation via pip, the `ucagent` command can be used directly.

The TUI and Web pages are the operational entry points, the backend handles model interaction, and the workflow definition verifies the tasks. Selecting an interface does not automatically change the acceptance criteria. If you need to extend the framework, read [Architecture and Working Principles](../03_develop/02_architecture.md).
