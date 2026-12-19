
# Task lifecycle: from launch to acceptance

For a new task, [choose an application and workflow](../04_case/applications.md) and prepare its inputs. For an existing task, locate the original workspace and check whether it ran in single or multi mode—monitoring and recovery work differently in each.

## 1. Choose a workspace and entry point

| Starting point | Action | Where to look |
| --- | --- | --- |
| Submit a request in plain language | [Start Global](13_global_agent.md) and specify the input location, goal and application | Select the Super responsible for the task in the Agents tree |
| A selected workflow and a prepared workspace | Use [single mode](../01_start/01_modes_overview.md#normal-mode) with the application's launch instructions | Local [TUI](04_tui.md) or Console |
| An external coding agent | [Connect over MCP](../01_start/03_mcp_mode.md) and check that the client sees the workflow tools | Client conversation and task Console |
| Browser-based project management | [Create or open a project in Master](../01_start/04_master_mode.md) | Projects, Task and Agent pages |

Record the launch directory, absolute workspace path, target name (`dut` on the CLI), workflow and configuration. To resume, reuse the [original project identity](15_workspaces.md) without copying inputs again.

## 2. Interpret progress

**Single:** Check the current stage in the left panel of the [TUI](04_tui.md). In Console, enter `task_status` to list stages and `current_tips` for the current requirements.

**Multi:** Enter `/agents` in Global and `/open task-000001` with your actual ID. A Super manages the whole workflow. A Sub handles an assignment within it.

| What you see | What to do |
| --- | --- |
| Global idle, empty tree | Submit a request. Opening the UI alone does not create a task. |
| Queued or preparing | Check concurrency limits and preparation logs. Resolve any input path or dependency errors first. |
| Super running, one Sub marked Verified | Return to the Super to check remaining stage work. The Sub result covers only its assignment. |
| `waiting_human` | Open the Super to provide input, review the work or handle a budget request. See [pause and recovery](11_multi_agent.md#issue-categories-pausing-and-recovery). |
| Repeated stage failures | Find the affected file, test or missing evidence in the first Checker diagnostic, then [intervene](02_assit.md). |

## 3. Pause, resume or end execution

For a started task, use the following on the Global home screen:

- Pause: enter `/pause task-000001` and wait for `paused`.
- Continue in place: enter `/continue task-000001`. Request continuation explicitly after reopening a project. Handle formal reviews and budget increases on the Super page.
- End this execution: enter `/cancel task-000001` and wait for shutdown. The task history and files remain available.

In single mode, `Ctrl+C` requests cancellation of the foreground operation. Wait for it to end, address the issue, then enter `loop` to continue. `Ctrl+Q` returns from the TUI to Console. See [runtime control](10_runtime_control.md) to shut down the instance or recover from interruption.

## 4. Verify acceptance and decide what comes next

1. **Check the task.** In single mode, check completed, skipped, and pending stages. In multi mode, wait for both `task_outcome=succeeded` and `evidence_status=accepted` in Master. A successful control response, process exit, or Super completion alone does not confirm acceptance.
2. **Check the artifacts.** In single mode, inspect the original workspace output. In Global, ask the agent to identify the task with `AgentStatus` and read accepted snapshots with `ReadAgentArtifact`. Verify that the files belong to this run and review any items requiring human judgment.
3. **Choose the next action.** For an accepted task, Global's `/continue` reuses the existing result (`reused_result`). In single mode, running `loop` after `Exit` does not repeat the task in the same process, though it can call the model again after a restart. To inspect results, read the report directly; submit a new task for new requirements, or use [workflow handoff](12_workflow_handoff.md) to pass accepted files to another workflow.

For independent tasks, use [concurrent](../04_case/01_multirun.md) or [batch](../04_case/02_batchrun.md) runs. For failed acceptance, [troubleshoot](14_troubleshooting.md) using logs from the same execution.
