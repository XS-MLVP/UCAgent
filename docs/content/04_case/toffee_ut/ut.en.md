
# Verification and regression · ut

`toffee-ut:ut` is the default workflow. Full verification walks from requirements analysis through delivering tests and a report, while existing projects can also run targeted tasks such as fixing the test environment. If the handoff scope is still unclear, start with [adopt](adopt.md).

## 1. Identify the task and workspace {#resume}

- **New inputs**: Prepare the RTL, independent requirements, and [simulation environment](../../02_usage/15_simulators.md), then [submit through Global](../../01_start/first_verification.md) or [verify your circuit directly](../../01_start/02_normal_mode.md). For the bundled example, run `make test_Adder` at the repository root.
- **Unfinished Global task**: [Resume the original task](../../02_usage/00_lifecycle.md) in the original project using its task ID.
- **Existing single project**: Stop the previous instance and reuse the same workspace, DUT, workflow, configuration, and output directory. Resume with `ucagent resume --path <task-workspace>` (replace `<task-workspace>` with your [task workspace](project.md#paths) and `MyDUT` with the DUT name; use `--output .` if the project sits at the workspace root).

## 2. Choose full verification or specific stages {#scope}

**Full verification:** All enabled stages run by default. Establish legal inputs, sampling points, and expected behavior from independent requirements first; if only RTL is available, inferred behavior still needs confirmation. Enable [reference models, mock components, or human review](options.md) as needed.

**Specific stages:** Acceptance covers only the selected work. For instance, to fix missed samples in the test environment, save this snippet as `task.yaml` and pass `--config /abs/task.yaml` to the launch command while keeping your existing build and project settings:

```yaml
runtime_options:
  ut_task: Fix monitor sampling across simultaneous channels and verify affected paths
  ut_task_stages: [env_fixture_implementation, evaluate_env_fixture]
```

Find [top-level stage names](options.md#ut-stages) or check substages in the [workflow definition](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/src/toffee_ut/workflows/ut.yaml). Selecting a parent stage runs all of its enabled children, whereas selecting only a child skips parent aggregation and sibling stages. If text sources require line mapping, pick `functional_source_review` or select both `functional_line_mapping_gap_analysis` and `functional_specification_review`.

Scoped tasks track progress separately from the full workflow while sharing project files and run artifacts; changing the task description or stage list starts a separate progress track. To return to the full workflow, stop the instance and restore the original launch configuration.

## 3. Launch and check evidence for this run

The first command below starts a fresh default workflow (for an existing numbered task directory, use `ucagent resume --path ...` instead)—add `--config` as needed for your scope and original project settings. To enable automatic failure reproduction after delivery, [configure follow-up](options.md#case-followup) before launching.

```bash
# Start a new task
ucagent run MyDUT --root /abs/workspace --app toffee-ut --output ut_project \
  --single --backend opencode --embed-tools off --ui tui --loop

# Resume an existing Single task directory in place
ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT \
  --app toffee-ut --output ut_project --backend opencode --embed-tools off --ui tui --loop
```

For the repository example, resume with `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--ui tui --loop'` along with the [original Make overrides](../../02_usage/15_workspaces.md). Check the phases that executed:

| Phase | What to check |
| --- | --- |
| Inventory and planning | `results/input_inventory.json` identifies the intended RTL, documents, and tests; `docs/spec/` records requirements and checks. |
| Build and implementation | `BuildToffeeDUT` records match the target revision, and the native package and test environment drive the selected DUT. |
| Execution and diagnosis | Check the `RunToffee` run ID, selection, and per-case comparisons; for failures, [trace the first mismatch and check the CASE](failures.md). |
| Review and delivery | `record_and_report_bugs` requires a current full run covering every active scenario; reconcile failures and check the [delivery summary](../../01_start/06_summary.md). |

To recheck an existing CASE on its own, [reproduce the failure separately](review.md).

## 4. Run a regression after changes {#regression}

After changing RTL or build inputs, [rebuild from the recipe](../../02_usage/15_simulators.md) in a fresh workspace or archive `ut_project/dut/<DUT>/` outside the project first, since the build tool will not overwrite an existing package. Rerun affected tests first, then complete a full regression before updating overall conclusions. For documentation-only edits where prior evidence still holds, verify references and keep any unverified items marked as open.

If only a single historical run is unreadable, keep the project index and use another verifiable run or rerun that test. If the run index or CASE format itself is broken, preserve the workspace for reference and inventory, build, and run the original inputs and tests in a new workspace—registering any remaining failures under the new run ID.
