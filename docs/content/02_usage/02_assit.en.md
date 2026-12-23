
# Human Intervention and Stage Review

When a task stalls, pause it, supply missing information or repair the environment, then let the agent continue. To require human approval before a stage can finish, [enable human review](#4-forced-human-review) in advance.

The commands below are for **Console or TUI in single mode**. For tasks submitted through Global, [handle pauses and reviews](11_multi_agent.md#issue-categories-pausing-and-recovery) in the corresponding Super.

## 1. When to Intervene

Situations suitable for human intervention include:

- Requirements are ambiguous or the owner needs to confirm scope;
- An input file, dependency or tool configuration is missing;
- Checker failure information is clear, but the model has not fixed the issue;
- The check process times out, requiring log inspection and termination before retrying.

## 2. Pausing and Checking Status

In a local Console or TUI, press `Ctrl+C` to cancel the active foreground operation in the current session without closing the interface or instance. Code Agents launched by UCAgent's CLI backend are cancelled the same way; manually launched clients use their own pause controls.

Wait for the active operation to finish before changing stage state or invoking another tool (see [Runtime Control](10_runtime_control.md)). Read-only queries remain available throughout execution:

```text
task_status
status
current_tips
task_detail 2
changed_files
```

`task_status` shows the current stage index and stage list, `status` shows Agent statistics, and `current_tips` shows the current task and Checker requirements. `task_detail 2` shows details for the selected stage; `changed_files` lists recent changes in the output directory.

## 3. Checking, Fixing, and Continuing

1. Confirm that the previous operation has ended. If `Check` returns `failure_summary`, read `error_code`, `error`, and `next_action`, then use `artifact`, `location`, and `expected` when present. Without a summary, inspect the raw result. Use `tool_invoke Check {"stage_args":{"full_output":true}}` to rerun the check and request its full result.
2. Supply missing files or repair the environment. Regenerate affected outputs or rerun the relevant steps before checking again.
3. Re-check:

```text
tool_invoke Check
```

4. If `progress_summary.status` is `batch_advanced`, the batch passed. Follow the next batch's `diagnostic` under `progress_summary.progress`. Once `check_pass: true`, record what you actually did and submit the stage for acceptance. Replace the journal text with your own changes and results:

```text
tool_invoke SetCurrentStageJournal {"journal":"<Changes, check results and open issues>","mode":"append"}
tool_invoke Complete
```

`Complete` requires a stage journal and reruns stage validation. If it reports missing prerequisites, resolve them before calling `Complete` again:

- **Unread reference files**: Call `tool_invoke ReadTextFile {"path":"<reported-path>"}` once for each workspace-relative path in `observed.unread_files`.
- **Missing skill evidence**: Resume the Agent and have it follow the [skill usage flow](08_skill.md#usage-flow-and-evidence).
- **Required human review**: Approve the stage as shown in the next section.

5. Wait for the preceding tool calls to finish, then choose one way to resume the Agent loop:

```text
loop
loop Continue with the updated requirements
```

If `Check` has no output for a long time, inspect logs and operation state. Press `Ctrl+C` for the local foreground check, or use the [HTTP operation API](10_runtime_control.md#4-http-queries-and-control) to query or cancel an operation by ID. Diagnostic tool syntax is:

```text
tool_invoke StdCheck {"lines":-1}
tool_invoke KillCheck
```

`StdCheck` reads available output from the Checker, and `KillCheck` stops a running check process. Because they share the foreground execution queue with `loop` and `tool_invoke Check`, they cannot interrupt an operation already holding it. If you get `busy`, cancel the running operation as shown above and wait for it to finish before calling `Check` again.

## 4. Forced Human Review {#4-forced-human-review}

You can make a stage wait for human confirmation after the Checker passes. Choose the appropriate command: the first three enable review for one stage, enable it for all eligible stages, or disable it for one stage, respectively. The last two show status and list stages requiring review.

```text
hmcheck_set 2 true
hmcheck_set all true
hmcheck_set 2 false
hmcheck_cstat
hmcheck_list
```

Use the stage indices shown by `task_status`; `hmcheck_list` lists only stages configured for human review, and `hmcheck_set all true` applies to the current and later stages that are neither complete nor skipped. Updating flags while the model is running can return `busy`, so pause and wait first. If the web UI or API reports a stale revision, refresh to confirm the current state before resubmitting.

**Wait until `Complete` requests human review before approving.** Approval is tied to the stage rather than a specific file revision, so an early approval can carry over to a later `Complete` even after further edits. If you approved by mistake while the stage is still incomplete, pause, wait for the operation to finish, run `hmcheck_fail Artifacts changed; review again` to revoke it, and verify with `hmcheck_cstat`.

Inspect the files and check results, then approve or reject the stage. This example reviews a test plan:

```text
hmcheck_pass Checked specifications and test coverage
hmcheck_fail Need to add boundary cases
```

Choose one of the two commands above. After rejection, enter `loop Add boundary cases and recheck` to have the Agent revise and retest. `loop` resumes execution but does not approve the stage. Confirm the rejection with `hmcheck_cstat`, approve with `hmcheck_pass`, then run `Complete`, or approve and continue in one step:

```text
hmcheck_pass_and_continue Confirmed
```

HM controls human review. LFail/LPass on the web page control [LLM failure suggestions and pass review](06_llm_check.md), and do not replace human sign-off.

## 5. Permissions and Stage Control

View or adjust which paths the Agent's tools may write. These examples assume `scratch/` and `inputs/` already exist and the entries to add are absent:

```text
list_rw_paths
add_write_path scratch
add_un_write_path inputs
del_write_path scratch
del_un_write_path inputs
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
| `loop [instruction]` | Start or continue the model loop | `loop Check boundary cases` |
| `pause` | Request a pause at a safe boundary | `pause` |
| `help` | View current version commands | `help` |
| `q` | Leave the current task view | `q` |
| `shutdown` | Explicitly close the entire instance | `shutdown` |

In Console and TUI, `q`, `exit` and `quit` leave the current view. In the TUI you can also press `Ctrl+Q`. Use `shutdown` to end the instance. See [runtime control](10_runtime_control.md).

The parameter format for `tool_invoke` is:

```text
tool_invoke <tool_name> {"key": "value"}
```

Arguments use a JSON object with `true/false` booleans.

### ToffeeUT example: batch diagnostics and rerunning a test

In `toffee-ut:ut`, `UT_BATCH_PENDING` lists up to 12 missing items under `observed.items`, while `observed.remaining` gives the total number missing from this batch. For `UT_SOURCE_REVIEW_PENDING`, inspect `observed.changed_sources` and `observed.invalid_entries`, follow `next_action` and call `Check` again.

`RunToffee.targets` accepts project-relative paths within the registered test selection or exact pytest node IDs, including `[parameter-id]` for parameterized cases. Replace the example below with a node from your project:

```text
tool_invoke RunToffee {"targets":["testbenches/adder/tests/test_adder.py::test_add"],"timeout":120}
```

## 7. Master Page

The Dashboard, Task, and Agent pages of Master allow viewing logs, stage files, and Diffs, and batch setting HM, Skip, LFail, and LPass. Page operations are similar to local commands in function, but the entry point and permissions are determined by Master configuration; see [Web Master User Guide](./07_web_master.md) for details.

Use `--web-terminal` when you need browser and local terminals at the same time. See the [interface and display options](./03_option.md#interface-and-display) for how it differs from `--web-console`.

## 8. Recovery Principles {#8-recovery-principles}

Keep `.ucagent/`, your inputs, and workflow outputs. Make sure the old instance and any external client have stopped, then reuse the original workspace, target name, workflow, configuration, `--backend`, and `--output`.

To inspect progress before resuming, launch with `--tui` or `--human`, omit `--loop` and `--no-history`, and verify that your configuration does not run startup commands automatically. (A headless single-mode run without interactive services starts model execution on its own.)

In the TUI or Console, run `task_status` and `current_tips` to verify the restored stage and remaining work, then enter `loop` or let the external client continue.
