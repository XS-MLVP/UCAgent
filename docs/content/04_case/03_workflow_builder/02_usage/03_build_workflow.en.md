
# Complete Workflow Builder Usage Guide

## Pre-Start

```bash
BUSINESS_ROOT="$HOME/work/ucagent_tasks/docx"
WS="$BUSINESS_ROOT/workspace"
cd ~/work/UCAgent/examples/workflow_builder
make configure-check
make help
test -f "$BUSINESS_ROOT/input/guide.md"
test -d "$BUSINESS_ROOT/input/test_input"
```

Check that no build, evaluation, or incremental process is active in the same workspace. For parallel builds, use separate `WS` values, tmux sessions, and `MCP_SERVER_PORT` values. `run` listens on `127.0.0.1:5000` by default. For temporary parallel runs, use `MCP_SERVER_PORT=-1` to allocate a port automatically and read the actual port from the startup output.

## tmux Supervision Strategy

The supervision strategy allows the internal Agent within UCAgent to automatically loop. Users or external Agents observe the TUI, check for causes upon consecutive failures, modify only the rules in the parent workflow that are genuinely problematic, and then restart or resume the run. Entry point:

```bash
make WS="$WS" run
```

`RUN_LOOP_ARGS` includes `--loop --loop-msg` by default. Run the command above inside tmux to share the terminal. The Builder's `session` target also starts the TUI, but it replaces a same-named session and forwards only the workspace and `OUT` to the inner Make command. Run Make directly inside tmux to retain temporary options such as the MCP port. Track progress using TUI tool calls, artifact timestamps, and stage failure counts.

## tmux Intervention Strategy

Intervention turns off the default auto-loop. An external Agent retrieves `RoleInfo`, `Status`, and `CurrentTips` over MCP and works on the current stage. Start with:

```bash
make WS="$WS" run RUN_LOOP_ARGS=
```

The intervener must still adhere to stage tasks and the Checker; they cannot bypass the process to generate all workflow files directly. This approach is suitable for diagnosing stage failures that are difficult to understand from the TUI but is not appropriate for long-term replacement of workflow execution.

## History and Resume

`run` loads saved progress from `.ucagent/` by default, so it can resume from the current stage. `run_cli` uses `--no-history`, and the evaluation targets recreate `.ucagent/`. Use `run` if you need to resume a build.

If the requirements or central spec change incompatibly, earlier stage progress may no longer apply. Preserve the reports and plan in the existing workspace, and rebuild in a fresh workspace.

## Failure Diagnosis Order

1. Read the current stage name, failure count, and full Checker message.
2. Review the "Issues and Handling" section corresponding to the stage in the implementation plan.
3. Compare whether reference/output files exist, are specific files, and have normalized paths.
4. Check if the Agent has misunderstood the format, repeatedly runs the same command, or reads too many irrelevant documents.
5. Confirm the parent rule issue, then modify the common source rather than just the workspace copy.
6. Run relevant deterministic regression tests, then resume from the current stage.

Separate model streaming errors from business Checker failures. `incomplete chunked read` means the model response stream ended prematurely. If it recurs on large requests, check request size, network proxy behavior, and service limits before assigning a cause.

## Completion Acceptance

After the main process completes, verify design and artifact mapping, tool and Checker registration, documentation, environment, examples, and:

```bash
cd "$WS/workflow"
python setup.py --check
make check
make check_example
```

If commands fail, the build cannot be considered successful. Do not claim the workflow itself has passed tests by manually fixing artifacts after supervision; the parent workflow must be corrected and verified with a new run.

## Environment Startup Methods

To save configuration, run `python setup.py` from the Builder directory. For a one-off run, you can bypass saved settings and specify the source checkout, Python, and `WS` explicitly:

```bash
make LOCAL_CONFIG=/dev/null UCAGENT_HOME="$HOME/work/UCAgent" \
  PYTHON="$HOME/work/UCAgent/.venv/bin/python" WS="$WS" run
```

If you omit `PYTHON`, it defaults to `$UCAGENT_VENV/bin/python`. The Builder does not call custom shell functions. Check that the shell launching Make has the required model credentials and proxy configuration.

## Supervision Frequency and Intervention Thresholds

Check stages, failure counts, recent invocations, and artifact changes every two minutes during normal stages. A single failure typically allows the Agent to self-correct; three consecutive failures with the same root cause warrant targeted checks; five or more failures or prolonged lack of state changes indicate obvious anomalies. Thresholds are not mechanical termination conditions; long transitions are reasonable but must have tool or file evidence.

Before intervening, save the last TUI output and task. Call `RoleInfo` first, work on the current stage, and use the same Checkers for acceptance. Before restarting, check that saved stage progress is compatible with any changes to the build rules.

## Quality and Recovery

Review whether the implementation plan is more specific than user requirements, whether the workflow build spec is closed, whether developer documentation references real business source code, and whether config placeholders and self-referential citations are complete. Speed is not evidence of quality.

To stop the instance, enter `shutdown` in Console/TUI and wait for cleanup and process exit. SIGINT only requests pause or cancellation, and leaving TUI does not stop the task. If model streaming exceptions auto-retry, continue observing; after process exit, retain `.ucagent` for restart. During recovery, first confirm the saved stage index; do not automatically add `--no-history`.
