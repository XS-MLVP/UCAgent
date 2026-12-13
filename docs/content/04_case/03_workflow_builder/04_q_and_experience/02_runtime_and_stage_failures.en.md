
# Running and Phase Failures

## No Auto-Execution After Startup

**Symptom**: TUI opens but hangs waiting for input.

**Verification**: Check which Makefile was used and whether `RUN_LOOP_ARGS` is empty. The parent `make run` passes `--loop --loop-msg` by default; `make run RUN_LOOP_ARGS=` opens a TUI for MCP intervention. The generated workflow's `make run_tui` also opens without starting the loop.

**Resolution**: For supervision mode, stop the old instance, then start the parent `make run` for the same `WS` using its default loop arguments. Verify that only one Agent is writing to the workspace.

## Restored Old Phases

The parent `make run` loads progress from `.ucagent/` by default. The parent `run_cli` and the generated workflow's `run_tui` and `run_inc_tui` pass `--no-history`. Parent evaluation targets recreate `.ucagent/`, so do not run them alongside an active build in the same workspace. To resume a build, use the same `WS`, `OUT`, and `run` target and check the saved stage first. To preserve build progress, evaluate the inputs and candidate in a separate workspace.

## First Phase Fails Multiple Times

**Common causes**: Missing plan sections, invalid stage markers, insufficient detail, or tool and Checker plans without verifiable implementation and test details.

**Verification**: Read the Checker result from `Check`; use `stage_args.full_output: true` if the summary is insufficient. Compare the plan, requirements, and input example manifest in `wfgen/` against `guide_doc/stages/00_extract_requirements_and_plan.md`. Check headings, stage markers, and substantive content. Fill gaps in data flow, exceptions, tests, or extension points before adding more prose.

**Prevention**: The Phase FAQ explicitly states strict rules, and after the minimum example, it clarifies that the formal body must be more detailed.

## Cited Files Misjudged as Unread

Confirm the active stage, resolved relative path, and successful read. Parent Builder tools use `workflow/...` with the default output location; tools inside the child use paths relative to the generated root. Earlier failures compared `.//workflow/...` and `workflow/...` as raw strings; compare normalized paths. List concrete files in `reference_files` and `output_files`; references must be available inputs or outputs of strictly earlier stages.

## Phase Stuck for Long Duration

Check tool calls, file modification times, Checker results, and context compression. If a full check runs for each new document, finish the batch first, then check it together. The generated workflow's `make check_docs` checks basic GuideDoc and required user-documentation contracts. Source evidence in the developer docs also has to pass the parent stage's `generated_user_docs_check`.

If the same failure check repeats and the state does not change, it is a spin, not "still working". Stop and locate the state machine or task description.

## TUI Suddenly Disappears

Check the tmux session, process status, exit code, and last output. In the TUI, `q` returns to the Console while tasks can continue; `Ctrl+C` requests cancellation of the foreground operation. To stop the instance, enter `shutdown` in a writable Console or TUI and wait for it to exit. See [TUI](../../../02_usage/04_tui.md).

## Checker Reports Missing Description

Check the class named in `clss` and its `do_check()` docstring. UCAgent's `No description provided` refers to that method rather than the class-level `description`. Fix the central spec or template and verify from the parent root with `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions`.

## Fails Many Times but Eventually Passes

If errors gradually decrease, the Agent may be making valid repairs. If the same format is repeatedly guessed, the GuideDoc lacks a minimum example or error messages are insufficient. If the product is correct but misjudged by path string, it is a Checker issue. The number of failures itself cannot be directly attributed to body length.

## Long Phase Confirmation Commands

```bash
workspace=/path/to/workspace
session=ucagent_workflow_builder
find "$workspace/wfgen" "$workspace/workflow" -type f -mmin -5 -exec ls -l {} +
tmux capture-pane -pt "$session" -S -200
```

The example assumes `OUT=.` and the default tmux session name. Use the actual output path and session if overridden. Keep observing while files or calls change; batch repeated reads and checks. If the model step stalls with streaming errors, check context and the service connection.

## Post-Fix Re-Run

Run the relevant deterministic regressions, verify the old instance exited, and restart the parent `make run` with the same `WS` and `OUT`. If the stage structure changed, validate in a new workspace rather than resuming at an old index. `WS` does not turn off the TUI; check for a CLI target, a pipe, or a non-TTY session.
