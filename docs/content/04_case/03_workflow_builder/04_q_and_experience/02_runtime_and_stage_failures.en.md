# Running and Phase Failures

## No Auto-Execution After Startup

**Symptom**: The TUI opens and sits idle waiting for input.

**Verification**: Check which Makefile target ran and whether `RUN_LOOP_ARGS` is empty. Parent `make run` passes `--loop --loop-msg` by default, while `make run RUN_LOOP_ARGS=` opens the TUI for manual MCP intervention. The generated workflow's `make run_tui` also launches without auto-looping.

**Resolution**: For supervised mode, stop the existing instance and restart parent `make run` against the same `WS` with default loop flags, confirming no second Agent is writing to that workspace.

## Restored Old Phases

Parent `make run` resumes progress from `.ucagent/` by default, whereas parent `run_cli` and generated `run_tui`/`run_inc_tui` pass `--no-history`. Because parent evaluation targets recreate `.ucagent/`, never run them in the same workspace alongside an active build. When resuming a build, keep `WS`, `OUT`, and `run` consistent and verify the restored stage first; keep evaluation inputs and candidates in a separate workspace when preserving build progress.

## First Phase Fails Multiple Times

**Common causes**: Missing plan sections, malformed stage markers, thin prose detail, or tool/Checker plans lacking verifiable implementation and test details.

**Verification**: Read the Checker response from `Check` (set `stage_args.full_output: true` if the summary is truncated). Compare the plan, requirements, and input example manifest in `wfgen/` against `guide_doc/stages/00_extract_requirements_and_plan.md`, checking headings, stage markers, and substance. Fill missing data flows, exceptions, tests, or extension notes before adding filler prose.

**Prevention**: Spell out strict rules in the stage FAQ and state right below the minimal example that the formal plan needs fuller detail.

## Cited Files Misjudged as Unread

Verify the active stage, resolved relative path, and whether the read succeeded. Outer Builder tools expect `workflow/...` under the default output path, whereas child workflow tools resolve relative to the generated root; mixing prefixes reads the wrong place. Normalize paths before comparing so `.//workflow/...` and `workflow/...` match cleanly. List only concrete files in `reference_files` and `output_files`, sourcing references from available inputs or strictly earlier outputs.

## Phase Stuck for Long Duration

Inspect recent tool calls, file modification timestamps, Checker responses, and context compaction events. If a full check runs after every single document, batch the writes first and check once at the end. In the generated workflow, `make check_docs` validates GuideDoc and required user docs, while source snippets in developer docs must also pass the parent stage's `generated_user_docs_check`.

Repeating the exact same failing check with unchanged state and files is a spin loop—stop and inspect the state machine or stage prompt.

## TUI Suddenly Disappears

Check the tmux session, process status, exit code, and trailing output. Pressing `q` in the TUI returns to the Console while tasks keep running; `Ctrl+C` cancels the foreground operation. To shut down the whole instance cleanly, type `shutdown` in a writable Console or TUI and wait for exit. See [TUI](../../../02_usage/04_tui.md).

## Checker Reports Missing Description

Inspect the class referenced by `clss` and its `do_check()` docstring: UCAgent's `No description provided` points to a missing method docstring rather than the class-level `description`. Fix the central spec or template and verify from the parent root with `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions`.

## Fails Many Times but Eventually Passes

If errors shrink on each attempt, the Agent is making real progress. Repeated guessing on the same syntax points to a missing minimal example in the GuideDoc or vague error text; a valid artifact rejected over path formatting points to unnormalized path checks in the Checker. High retry counts alone do not prove the prose is too long.

## Long Phase Confirmation Commands

```bash
workspace=/path/to/workspace
session=ucagent_workflow_builder
find "$workspace/wfgen" "$workspace/workflow" -type f -mmin -5 -exec ls -l {} +
tmux capture-pane -pt "$session" -S -200
```

Substitute your actual tmux session name if overridden. Keep observing while files update and distinct tool calls progress; batch repeated reads and checks; if execution stalls inside a model call with streaming errors, inspect context size and network connectivity.

## Post-Fix Re-Run

Run matching deterministic regressions, confirm the previous instance exited, and restart parent `make run` with the same `WS` and `OUT`. If stage definitions changed, test in a fresh workspace rather than resuming from an old history index. Setting `WS` never disables the TUI—if no UI appears, check for a CLI target, piped stdin, or a non-TTY session.