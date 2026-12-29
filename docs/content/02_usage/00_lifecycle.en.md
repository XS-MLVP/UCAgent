
# Task lifecycle: from launch to acceptance

[Choose an application and workflow](../04_case/applications.md) and prepare the inputs. Both direct and Global submissions support Single and Multi. Resume with the original execution mode.

## 1. Choose a workspace and entry point

| Starting point | Action | Where to look |
| --- | --- | --- |
| Submit a request in plain language | [Start Global](13_global_agent.md) and specify the input location, goal and application | Select the corresponding Single or Super in the Agents tree |
| A selected workflow and DUT inputs | Start [Single or Multi](../01_start/01_modes_overview.md) directly with the application’s launch instructions | Local [TUI](04_tui.md) or Console |
| An external coding agent | [Connect over MCP](../01_start/03_mcp_mode.md) and check that the client sees the workflow tools | Client conversation and task Console |
| Manage tasks in a browser | [Create or open a task in Master](../01_start/04_master_mode.md) | Launch, Task and Agent pages |

Record the launch directory, absolute workspace path, target name (`dut` on the CLI), workflow and configuration. To resume, reuse the [original task identity](15_workspaces.md) without copying inputs again.

## 2. Interpret progress

**Single:** Check the current stage in the left panel of the [TUI](04_tui.md). In Console, enter `task_status` to list stages and `current_tips` for the current requirements.

**Multi** shows the Super stages and its Subs in task details. In Global, use `/agents` to find the ID and `/open task-1` to open it.

| What you see | What to do |
| --- | --- |
| Global idle, empty tree | Submit a request. Opening the UI alone does not create a task. |
| Queued or preparing | Check concurrency limits and preparation logs. Resolve any input path or dependency errors first. |
| Super running, one Sub marked Verified | Return to the Super to check remaining stage work. The Sub result covers only its assignment. |
| `waiting_human` | Open the Super to provide input, review the work or handle a budget request. See [pause and recovery](11_multi_agent.md#issue-categories-pausing-and-recovery). |
| Repeated stage failures | Find the affected file, test or missing evidence in the first Checker diagnostic, then [intervene](02_assit.md). |

## 3. Pause, resume or end execution

Use Dashboard, Tasks or the Agent page to pause or continue a live execution. Review stages on the Agent page. After exit, use **Resume Task** in [Launch](07_web_master.md#existing-task) to request a new execution.

On the Global home screen in a terminal, use these commands for a started task.

- Pause: enter `/pause task-1` and wait for `paused`.
- Continue in place: enter `/continue task-1`. Request continuation explicitly after reopening a project. Handle formal reviews and budget increases on the Super page.
- Enter `/stop task-1` to end this execution and wait for shutdown. The task history and files remain available.

In single mode, `Ctrl+C` requests cancellation of the foreground operation. Wait for it to end, address the issue, then enter `loop` to continue. `Ctrl+Q` returns from the task TUI to Console and leaves the task running. See [runtime control](10_runtime_control.md) to shut down the instance or recover from interruption.

### Restart an exited Super {#super-resume}

Select the management root and the original task ID. For a live Super, use `ucagent continue task-1 --root ./project`. Resume requires the process to exit first and never stops it automatically.

```bash
ucagent resume --root ./project task-1 --preview
ucagent resume --root ./project task-1 --max-subs 3 --model my-model
ucagent resume --root ./project task-1 --from-stage 0 --config ./run.yaml --no-loop
```

Each example is independent. Preview validates and displays settings only. A submission returns the existing task ID, a new execution ID and the process state. Wait for startup if queued or starting. Use `/resume task-1 [options]` on the Global home screen or [Resume Task](07_web_master.md#existing-task) on Web.

- Unfinished work resumes saved progress. Selecting the current stage or an earlier accepted, unskipped stage resets that stage and all later progress. Completed work requires an explicit zero-based stage. History and accumulated charges remain.
- Inherit the last successfully initialized, controllable execution's settings. Cancellation in the queue or startup failure leaves the previous defaults intact. The original goal remains in effect. Use `--message` for additional guidance on this run.
- The common, Super and Sub scopes retain their CLI arguments (`extra_args`, `extra_new_args` and `extra_resume_args`), including explicit empty strings. Changes to `UC_ENV_CMD_BACKEND_EX_ARGS` or its `_N` and `_C` variants after restarting Global or Master do not replace them. Overrides and config reloads cannot change these arguments during resume.
- Use either `--reload-config` to reread the last selected file or `--config FILE` to overlay another file. Adjustable file values override inherited values. Explicit options take precedence. File values must have the declared types even when they equal inherited values. For example, `max_parallel_subs` requires an integer. A default restart preserves conversation summary limits and which roles inherit them. The original workflow, business settings and dependencies must remain available and pass consistency checks.
- Adjust `--backend`, `--model`, `--sub-backend`, `--sub-model`, `--max-subs` (1 to 128), `--[no-]loop`, `--[no-]log`, `--[no-]exit-on-completion` or `--embed-tools {auto,on,off}`. Use `--override multi.super.agent.cmd_timeout=600` and other supported timeout, retry and model settings. See `ucagent resume --help`.
- Changing the DUT, workflow, stage definitions, output path or protected permissions, or supplying unknown or invalid options, rejects the entire request with “重启失败” (restart failed). Validation failures preserve the original execution and budget.

## 4. Verify acceptance and decide what comes next

1. **Check the task.** In either mode, review completed, skipped and pending stages. After shutdown, wait for Master to report both `task_outcome=succeeded` and `evidence_status=accepted`.
2. **Check artifacts.** Open history by task and execution ID to verify the accepted copy. In Global use `AgentStatus` and `ReadAgentArtifact`. Later executions may change the working directory.
3. **Choose the next action.** For an accepted task, Global's `StartWorkflowTask` reuses the existing result (`reused_result`). Single finishes stage verification when the last required stage passes `Complete`. If the task is awaiting finalization, enter `stop` in its terminal to submit the result for verification. Running `loop` after restoring that completed state does not repeat the task. To inspect results, read the report directly; submit a new task for new requirements, or use [workflow handoff](12_workflow_handoff.md) to pass accepted files to another workflow.

For independent tasks, use [concurrent](../04_case/01_multirun.md) or [batch](../04_case/02_batchrun.md) runs. For failed acceptance, [troubleshoot](14_troubleshooting.md) using logs from the same execution.
