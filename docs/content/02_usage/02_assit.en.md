
# Human-in-the-Loop Verification

UCAgent allows pausing during stage execution, testing, or Checker failure, enabling manual repair of files or the environment before allowing the Agent to continue. Normal mode and MCP mode use the same set of Console commands; Master mode places common operations on the Web page.

## 1. When to Intervene

Situations suitable for human intervention include:

- Specifications, feature points, or test plans require human confirmation;
- Test environment, dependencies, or simulator configuration need modification;
- Checker failure information is clear, but the model has not fixed the issue;
- The check process times out, requiring log inspection and termination before retrying.

A test failure itself does not equal a DUT defect. First, confirm that the fixture, reference model, API, reset/timing, and assertions are correct, then decide whether to record a Bug.

## 2. Pausing and Checking Status

In local Console/TUI, press `Ctrl+C` to request cancellation of this interaction session's latest active foreground operation; it does not close the interface or instance. A Code Agent launched by UCAgent's command-line backend is cancelled through that operation; a manually launched client uses its own pause controls. Wait for active work to end before changing stage state or invoking another tool; see [Runtime Control](10_runtime_control.md). Queries remain available during execution:

```text
task_status
status
current_tips
task_detail 2
changed_files
```

`task_status` shows the current stage index and stage list, `status` shows Agent statistics, and `current_tips` shows the current task and Checker requirements. `task_detail 2` shows details for the selected stage; `changed_files` lists recent changes in the output directory.

## 3. Checking, Fixing, and Continuing

1. Confirm that the previous operation has ended. If `Check` returns `failure_summary`, read `error_code`, `error`, and `next_action`, then use `artifact`, `location`, and `expected` when present. For `UT_BATCH_PENDING`, `observed.items` lists up to 12 missing items and `observed.remaining` is the current batch's total missing count. Use them and the cited guide to complete the batch. Without a summary, inspect the raw result. Use `tool_invoke Check {"stage_args":{"full_output":true}}` to rerun the check and request its full result.
2. Edit the files or fix the environment. Use the `RunToffee` example below to rerun a single case if needed.
3. Re-check:

```text
tool_invoke Check
```

4. If `progress_summary.status` is `batch_advanced`, the batch passed. Read `success` and the next batch's `diagnostic` under `progress_summary.progress`. Handle `UT_BATCH_PENDING` as above. For `UT_SOURCE_REVIEW_PENDING`, review `observed.changed_sources` and `observed.invalid_entries`, follow `next_action`, and call `Check` again. Once `check_pass: true`, record the stage journal and try to complete the stage:

```text
tool_invoke SetCurrentStageJournal {"journal":"Fixed the fixture; the affected tests and Check pass","mode":"append"}
tool_invoke Complete
```

`Complete` requires a stage journal and reruns validation for the stage. For unread references, call `tool_invoke ReadTextFile {"path":"<reported-path>"}` once for every workspace-relative path in `observed.unread_files`, then retry `Complete`. If skill evidence is missing, resume the Agent and have it follow the [skill usage flow](08_skill.md#usage-flow-and-evidence). For a required human review, approve it as described below, then retry `Complete`.

5. Wait for the preceding tool calls to finish, then choose one way to resume the Agent loop:

```text
loop
loop Fixed fixture, please re-run failed cases and complete the current stage
```

If `Check` has no output for a long time, inspect logs and operation state. Press `Ctrl+C` for the local foreground check, or use the [HTTP operation API](10_runtime_control.md#4-http-queries-and-control) to query or cancel an operation by ID. Diagnostic tool syntax is:

```text
tool_invoke StdCheck {"lines":-1}
tool_invoke KillCheck
```

`StdCheck` reads the output available from the Checker. `KillCheck` only stops a running check process. They share the model-operation slot with `loop` and `tool_invoke Check`, so they cannot interrupt work already occupying that slot. If you get `busy`, use one of the cancellation controls above and wait for the original operation to finish before running `Check` again.

## 4. Forced Human Review {#4-forced-human-review}

You can make a stage wait for human confirmation after the Checker passes:

```text
hmcheck_set 2 true
hmcheck_set all true
hmcheck_set 2 false
hmcheck_cstat
hmcheck_list
```

Use the flattened indices from `task_status`; `hmcheck_list` only shows stages configured for human review. `hmcheck_set all true` covers the current and later stages that are neither complete nor skipped. Review and flag updates can return `busy` while model work is active; pause and wait first. If the web UI or API reports a stale revision, refresh and confirm the current state before resubmitting.

When `Complete` reports that human review is required, inspect the current artifacts and test results, then approve or reject the stage:

```text
hmcheck_pass Checked specifications and test coverage
hmcheck_fail Need to add boundary cases
```

Choose one of the two commands above. After rejection, enter `loop Add boundary cases and recheck` to have the Agent revise and retest. `loop` resumes execution but does not approve the stage. Confirm the rejection with `hmcheck_cstat`, approve with `hmcheck_pass`, then run `Complete`, or approve and continue in one step:

```text
hmcheck_pass_and_continue Confirmed
```

HM controls human review. LFail/LPass on the web page control [LLM failure suggestions and pass review](06_llm_check.md); these do not provide human approval.

## 5. Permissions and Stage Control

View or adjust which paths the Agent's tools may write. These examples assume `scratch/` and `Adder/` already exist and the entries to add are absent:

```text
list_rw_paths
add_write_path scratch
add_un_write_path Adder
del_write_path scratch
del_un_write_path Adder
```

When removing a rule, use the exact entry from `list_rw_paths`. These commands update tool write rules; use `protect_files_on` / `protect_files_off` to change filesystem protection at runtime.

To control stages, replace these example indices with those of your current task:

```text
skip_stage 3
unskip_stage 3
tool_invoke GoToStage {"index":2}
```

`skip_stage` and `unskip_stage` operate on later stages only. `GoToStage` can select a reached, unskipped stage; it does not revalidate old artifacts. See the [CLI options](./03_option.md) for `--skip`, `--unskip`, and `--force-stage-index` at startup.

## 6. Common Commands Table

| Command | Function | Example |
| --- | --- | --- |
| `task_status` | View stage progress and indices | `task_status` |
| `status` | View Agent statistics | `status` |
| `task_detail` | View stage details | `task_detail 2` |
| `current_tips` | Get current stage guidance | `current_tips` |
| `tool_list` | List available tools | `tool_list` |
| `tool_invoke` | Invoke tool in Console | `tool_invoke Check` |
| `hmcheck_set` | Set human review | `hmcheck_set 2 true` |
| `hmcheck_pass` / `hmcheck_fail` | Pass or reject human review | `hmcheck_pass Confirmed` |
| `skip_stage` / `unskip_stage` | Skip or restore stage | `skip_stage 3` |
| `loop` | Continue model loop | `loop` |
| `help` | View current version commands | `help` |
| `quit` | Close the instance in Console; detach the view in TUI | `quit` |
| `shutdown` | Explicitly close the entire instance | `shutdown` |

In ordinary Console, `q/exit/quit` closes the instance. In TUI, these commands and Ctrl+Q only detach the view; tasks and services continue. `shutdown` explicitly closes the instance from either frontend.

The parameter format for `tool_invoke` is:

```text
tool_invoke <tool_name> {"key": "value"}
```

Arguments use a JSON object with `true/false` booleans. In `toffee-ut:ut`, `RunToffee.targets` accepts project-relative paths within the registered test selection or exact pytest node IDs, including `[parameter-id]` for parameterized cases. Replace the example below with a node from your project:

```text
tool_invoke RunToffee {"targets":["testbenches/adder/tests/test_adder.py::test_add"],"timeout":120}
```

## 7. Master Page

The Dashboard, Task, and Agent pages of Master allow viewing logs, stage files, and Diffs, and batch setting HM, Skip, LFail, and LPass. Page operations are similar to local commands in function, but the entry point and permissions are determined by Master configuration; see [Web Master User Guide](./07_web_master.md) for details.

Use `--web-terminal` when you need browser and local terminals at the same time. See the [interface and display options](./03_option.md#interface-and-display) for how it differs from `--web-console`.

## 8. Recovery Principles {#8-recovery-principles}

UCAgent saves stage history in the workspace. After confirming that the old UCAgent and Code Agent have stopped, restart with the same workspace, DUT, workflow, configuration, and output directory. If you specified `--output`, pass the same value again to locate the original project artifacts. Read `task_status` and `current_tips` to confirm the restored stage and remaining work, then enter `loop` or let the external Agent continue. Keep `.ucagent/`, test reports, and workflow artifacts when recovering a task.
