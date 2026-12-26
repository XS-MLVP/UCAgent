
# Child Workflow Supervisor

`ChildWorkflowSupervisor` starts and observes a generated workflow in a separate
tmux session. The build uses it for a short smoke startup; `eval_run.yaml` uses
it for the requested default or incremental run.

## Actions

- `start`: takes `workflow_root`, the input `target` and a `make_target`, and returns `run_id` plus a read-only attach command. Use `run_tui` for default or `run_inc_tui` for incremental evaluation.
- `status`: returns current child stage, elapsed time, failure count, and session state.
- `capture`: returns recent terminal output from the child Agent window (`capture_lines`, default 120).
- `list`: lists recorded child runs.
- `stop`: requests a stop through Master and checks the task state before closing the tmux session. Check the returned status and confirm whether the child session ended.

Pass the same `workflow_root` and returned `run_id` to `status`, `capture`, and `stop`.

Each session has three windows:

- `agent`: the child UCAgent command, with TUI when requested.
- `status`: a two-second status display using the progress file selected by the numbered task’s runtime snapshot. The observation ID, task ID and DUT must match this run.
- `logs`: live terminal log output.

Run records are stored in the outer evaluation workspace, never in the generated
workflow:

```text
<outer-workspace>/tmp/eval_runs/<run_id>/
```

Input validation reads
`<generated-workflow>/.workflow/workflow_spec.yaml` and enforces its
`runtime_contract.required_input` entries, including directories and JSON
syntax. No input filename is hard-coded.

Human observers can run the read-only `observe_command` returned by `start` or `status`. With the returned session name in `SESSION`:

```bash
tmux attach -t "$SESSION" -r
```

In an interactive session, `Ctrl+C` cancels the foreground operation, `q` or `Ctrl+Q` exits the TUI, and `stop` closes the instance.
