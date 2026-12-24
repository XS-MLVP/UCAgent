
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

Under the supervision strategy, UCAgent's internal Agent loops automatically. You or an external Agent monitor the TUI; when failures repeat, trace the cause, fix only the broken rules in the parent workflow, and then restart or resume. Entry point:

```bash
make WS="$WS" run
```

`RUN_LOOP_ARGS` includes `--loop --loop-msg` by default. The Builder's `session` target replaces a same-named session and forwards `WS`, `WFB_WORKSPACE`, `INPUT_DIR`, `OUT`, and the MCP listener host and port to the inner Make command. Run the command above directly inside tmux to override loop settings. Track progress using TUI tool calls, artifact timestamps, and stage failure counts.

## tmux Intervention Strategy

Intervention turns off the default auto-loop. An external Agent retrieves `RoleInfo`, `Status`, and `CurrentTips` over MCP and works on the current stage. Start with:

```bash
make WS="$WS" run RUN_LOOP_ARGS=
```

The intervener still has to follow the stage tasks and pass the Checkers—do not bypass the pipeline to generate all workflow files at once. Use this mode to diagnose stage failures that are hard to understand from the TUI, not as a permanent substitute for normal workflow execution.

## History and Resume

Use `run` with the same workspace to resume from `.ucagent/`. `run_cli` passes `--no-history`, skipping saved progress but still writing new progress. Evaluation runs in an isolated copy and preserves the main checkpoint. Each completed evaluation publishes a new report entry and archives evidence under `tmp/eval_evidence/`. Automatic targets require a matching completion receipt and exit code zero.  `make clean` deletes both `.ucagent/` and the generated `workflow/`. Back up those directories first if you need to keep the build state.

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

If any command fails, the build has not passed. Do not patch generated artifacts by hand and declare the workflow tested; fix the parent workflow and verify with a fresh run.

## Environment Startup Methods

To save configuration, run `make configure` from the Builder directory. For a one-off run, you can bypass saved settings and specify the source checkout, Python, and `WS` explicitly:

```bash
make LOCAL_CONFIG=/dev/null UCAGENT_HOME="$HOME/work/UCAgent" \
  PYTHON="$HOME/work/UCAgent/.venv/bin/python" WS="$WS" run
```

If you omit `PYTHON`, it defaults to `$UCAGENT_VENV/bin/python`. The Builder and the generated workflow have separate machine-local settings; see [evaluation prerequisites](../01_quickstart/02_evaluate_workflow.md#evaluation-prerequisites). The Builder does not call custom shell functions. Check that the shell launching Make has the required model credentials and proxy configuration.

## Supervision Frequency and Intervention Thresholds

During normal stages, check the active stage, failure count, latest tool calls, and artifact changes every two minutes. A single failure is usually something the Agent fixes on its own; three consecutive failures from the same root cause call for targeted inspection; five or more failures or a long stretch with no state changes signal a real problem. Treat these thresholds as rough guides rather than hard cutoffs—long conversion stages are fine as long as tool calls or file updates show progress.

Before intervening, save the last TUI output and task details. Call `RoleInfo` first, work only on the current stage, and pass the same Checkers for acceptance. Before restarting, verify that saved stage progress is compatible with any changes made to the build rules.

## Quality and Recovery

Verify that the implementation plan adds concrete detail beyond user requirements, the workflow build spec is self-consistent, developer docs cite real business source files, and config placeholders and self-references have been checked. Speed alone proves nothing.

To stop an instance, enter `shutdown` in the Console or TUI and wait for cleanup and process exit. SIGINT only requests a pause or cancellation, and exiting the TUI does not stop the task. If model streaming errors auto-retry, keep observing; after the process exits, keep `.ucagent` for a restart. During recovery, check the saved stage index first rather than blindly adding `--no-history`.
