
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

Check that no build, evaluation, or incremental process is active in the same workspace. For parallel builds, give each instance a separate `WS` and tmux session. Assign different `MCP_SERVER_PORT` values or set `MCP_SERVER_PORT=-1` on every instance for automatic allocation. By default `run` explicitly requests `127.0.0.1:5000` and fails if that port is busy. Run `mcp_server_status` in the TUI and, once `state` is `ready`, append `/mcp` to `endpoint.url` for the client.

## tmux Supervision Strategy

The supervision strategy allows the internal Agent within UCAgent to automatically loop. Users or external Agents observe the TUI, check for causes upon consecutive failures, modify only the rules in the parent workflow that are genuinely problematic, and then restart or resume the run. Entry point:

```bash
make WS="$WS" run
```

`RUN_LOOP_ARGS` includes `--loop --loop-msg` by default. The Builder's `session` target replaces a same-named session and forwards `WS`, `WFB_WORKSPACE`, `INPUT_DIR`, `OUT`, and the MCP listener host and port to the inner Make command. Run the command above directly inside tmux to override loop settings. Track progress using TUI tool calls, artifact timestamps, and stage failure counts.

## tmux Intervention Strategy

Intervention turns off the default auto-loop. An external Agent retrieves `RoleInfo`, `Status`, and `CurrentTips` over MCP and works on the current stage. Start with:

```bash
make WS="$WS" run RUN_LOOP_ARGS=
```

The intervener must still adhere to stage tasks and the Checker; they cannot bypass the process to generate all workflow files directly. This approach is suitable for diagnosing stage failures that are difficult to understand from the TUI but is not appropriate for long-term replacement of workflow execution.

## History and Resume

Use `run` with the same workspace to resume from `.ucagent/`. `run_cli` passes `--no-history`, skipping saved progress but still writing new progress. Evaluation targets recreate `.ucagent/`; `make clean` deletes both `.ucagent/` and the generated `workflow/`. Back up those directories first if you need to keep the build state.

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

After the main process completes, verify the mapping between design and artifacts, tool and Checker registration, documentation, and examples. Check the generated workflow with these commands. Skip the first command if it is already configured:

```bash
make -C "$WS/workflow" configure
make -C "$WS/workflow" configure-check
make -C "$WS/workflow" check
make -C "$WS/workflow" check_example
```

If commands fail, the build cannot be considered successful. Do not claim the workflow itself has passed tests by manually fixing artifacts after supervision; the parent workflow must be corrected and verified with a new run.

## Environment Startup Methods

To save configuration, run `make configure` from the Builder directory. For a one-off run, you can bypass saved settings and specify the source checkout, Python, and `WS` explicitly:

```bash
make LOCAL_CONFIG=/dev/null UCAGENT_HOME="$HOME/work/UCAgent" \
  PYTHON="$HOME/work/UCAgent/.venv/bin/python" WS="$WS" run
```

If you omit `PYTHON`, it defaults to `$UCAGENT_VENV/bin/python`. The Builder and the generated workflow have separate machine-local settings; see [evaluation prerequisites](../01_quickstart/02_evaluate_workflow.md#evaluation-prerequisites). The Builder does not call custom shell functions. Check that the shell launching Make has the required model credentials and proxy configuration.

## Supervision Frequency and Intervention Thresholds

Check stages, failure counts, recent invocations, and artifact changes every two minutes during normal stages. A single failure typically allows the Agent to self-correct; three consecutive failures with the same root cause warrant targeted checks; five or more failures or prolonged lack of state changes indicate obvious anomalies. Thresholds are not mechanical termination conditions; long transitions are reasonable but must have tool or file evidence.

Before intervening, save the last TUI output and task. Call `RoleInfo` first, work on the current stage, and use the same Checkers for acceptance. Before restarting, check that saved stage progress is compatible with any changes to the build rules.

## Quality and Recovery

Review whether the implementation plan is more specific than user requirements, whether the workflow build spec is closed, whether developer documentation references real business source code, and whether config placeholders and self-referential citations are complete. Speed is not evidence of quality.

To stop the instance, enter `shutdown` in Console/TUI and wait for cleanup and process exit. SIGINT only requests pause or cancellation, and leaving TUI does not stop the task. If model streaming exceptions auto-retry, continue observing; after process exit, retain `.ucagent` for restart. During recovery, first confirm the saved stage index; do not automatically add `--no-history`.
