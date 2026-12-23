
# Verify your circuit with ToffeeUT in single mode

Start with RTL and requirements, use the default `ut` workflow to create a local verification project, then open the delivery report. First [install UCAgent and the simulation tools](00_installation.md). To submit a conversational request and let Global prepare the workspace, follow the [Adder tutorial](first_verification.md).

**Already have a verification project?** [Resume the original task](../04_case/toffee_ut/ut.md#resume). If you need to agree on what to rerun, [take inventory first](../04_case/toffee_ut/adopt.md).

## 1. Prepare the DUT {#21-prepare-the-dut}

Keep the top RTL, auxiliary sources, headers and independent requirements under one source directory. Describe port widths, clocks and resets, sampling time, legal inputs, boundary behavior and acceptance scope in `README.md`. [Copy the two example files](first_verification.md#adder-input) for `Adder/` or substitute your own module name for `Adder` throughout.

## 2. Preview the task {#22-prepare-the-unit-testing-workspace}

Use `--source` for the input directory, `workspace` for the management root and `Adder` for the DUT name. You can preview the launch from the project directory without allocating a task ID.

```bash
ucagent workspace Adder --source Adder --application toffee-ut:ut --preview
```

For the bundled example, run from the repository root and use `--source examples/Adder` here and in step 4. After you launch in step 4, the first task has the following layout.

```text
workspace/task-1@Adder@toffee-ut@ut/
├── .ucagent/
└── Adder/
    ├── Adder.v
    └── README.md
```

Preparation preserves the RTL, specifications, and relative include paths, and defaults the RTL top module to the DUT name for a new project. Once launched, the workflow inspects the inputs, sets up the project, and invokes Picker and Verilator through `BuildToffeeDUT` in the build stage.

## 3. Configure the Model {#23-configure-the-model}

Step 4 reuses the [OpenCode model you configured during installation](00_installation.md#3-configure-the-model-backend). To call a model API directly, [configure LangChain](../02_usage/01_direct.md#1-configure-the-model) and replace `--backend opencode` with `--backend langchain` in the launch command.

## 4. Start Verification {#24-start-verification}

Submit the task once. Master assigns a task ID, prepares the inputs and starts the workflow when preparation succeeds.

```bash
ucagent toffee-ut workspace Adder --source Adder --agent-mode single \
  --backend opencode --tui --loop
```

If the top name differs or you need multiple source files, register a build recipe as shown in the [simulator guide](../02_usage/15_simulators.md). Add `--config <file>` to the `ucagent toffee-ut` launch command above.

`--loop` starts execution when the TUI is ready. If you omit it, enter `loop` or `loop "additional requirements"` in the console. To resume, replace `workspace` with the actual task directory (for example `workspace/task-1@Adder@toffee-ut@ut`), omit `--source Adder` and keep the original DUT, workflow, configuration and output directory. For the source example, use `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--tui --loop'` with your [original Make overrides](../02_usage/15_workspaces.md).

For a running task, reconnect with `ucagent attach workspace --agent task-1`, substituting the actual ID. Pressing `Ctrl+Q` detaches the task view. To restart, enter `shutdown` in the task console and wait for that execution to stop before resuming.

## 5. Intervention During Execution {#25-intervention-during-execution}

Enter `task_status` at the bottom of the [TUI](../02_usage/04_tui.md) to see stage status and `current_tips` for the current requirements. To intervene, press `Ctrl+C` to request foreground cancellation and wait for it to finish. Repair files or the environment, run `tool_invoke Check`, then wait for its result before entering `loop`. See [Human intervention and stage review](../02_usage/02_assit.md).

## 6. Result Locations {#26-result-locations}

After delivery, open `workspace/task-1@Adder@toffee-ut@ut/ut_project/docs/Report.md` from the launch directory in step 4. [Check the delivery report](06_summary.md) for the run ID, the inputs tested, tests that did not pass and any unverified requirements. For specifications, test code and raw simulation files, see the [project layout](../04_case/toffee_ut/project.md).
