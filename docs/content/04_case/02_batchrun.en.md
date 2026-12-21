
# Batch Execution

To run independent tasks sequentially, give each task its own workspace and launch the next run after the previous one exits. This page covers automatic exit and acceptance for single-mode tasks. If a downstream task needs outputs produced by an earlier workflow, see [workflow handoff](../02_usage/12_workflow_handoff.md).

## 1. Automatic Exit

Launch UCAgent with `--exit-on-completion` (short form `-eoc`). Once the workflow passes its checks and the agent successfully calls `Exit`, the process exits automatically.

Run this Bash script at the repository root to verify Adder and then Mux with OpenCode. `--prepare-only` allocates an ID under `workspace/` and prints the [task directory](../01_start/02_normal_mode.md) on the last line. The script passes that path to the launch command, omits `--tui` and `--human`, and uses GNU `timeout` to limit each verification to two hours.

```bash
set -eo pipefail
for dut in Adder Mux; do
  task=$(ucagent toffee-ut workspace "$dut" --source "examples/$dut" --prepare-only | tail -n 1)
  printf 'Task: %s\n' "$task"
  timeout -k 60s 2h ucagent toffee-ut "$task" "$dut" --backend opencode --loop --exit-on-completion
done
```

The script stops if preparation or execution returns a nonzero exit code. To resume an interrupted run, wait for its process to exit and repeat the `timeout` command with the printed directory and matching DUT. Rerunning the entire script creates new tasks starting with Adder. To advance only after acceptance, also check stage status and artifacts as in the Make example below.

## 2. Source Repository Example

The [batch example](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/README.md) provides a [Makefile](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/Makefile) with `api_batch` and `mcp_batch` targets, defaulting to `toffee-ut:ut`. Each run creates an isolated batch directory and checks the process exit code alongside stage completion and `Exit` status in `.ucagent/ucagent_info.json`.

## 3. MCP + Hook

MCP batching typically uses two terminals:

1. Prepare a task as in section 1. Start `ucagent toffee-ut <task-directory> <DUT>` with `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human --exit-on-completion` so the external client accesses workflow and file tools over MCP.
2. In the UCAgent Console, run `mcp_server_status`. Once `state` becomes `ready`, append `/mcp` to `endpoint.url` and configure it in your code agent. At each turn stop, the client's hook fetches the next prompt.

Run this command inside the numbered task directory (for example, `workspace/task-1@Adder@toffee-ut@ut/`):

```bash
ucagent --hook-message 'continue|quit'
```

`--hook-message` uses the format `[config_file.yaml::]continue_key[|stop_key]`:

- Environment variables with matching names override `hooks` values from the config. `continue` and `quit` are built-in keys, with `/quit` as the default exit prompt.
- Pass `'/absolute/path/to/config.yaml::my_continue|my_stop'` to load custom prompts explicitly.
- The command checks the task status and outputs the next action: it prints the continue prompt while active, prints the stop prompt after `Exit`, and exits with code 0 and no output while waiting for human review. Your client hook reads and applies that output.

Note that this command inspects only `.ucagent/ucagent_info.json` in the current directory. With a custom `vmanager.progress_file` or scoped ToffeeUT stages, it may read another task's state and suggest continuing when it should not—check `task_status` inside the actual task instead. Custom prompts also require an explicit config path, as the workspace's `.ucagent/setting.yaml` is not loaded automatically.

Quote prompts containing spaces in shell hooks, and target the exact pane when forwarding via tmux. Hook schemas and timeout units vary across code agents, so check your client's documentation.

Example MCP setup for Claude Code (replace `5000` with the actual `endpoint.port`):

```bash
claude mcp add --transport http ucagent http://127.0.0.1:5000/mcp
```

See your client's documentation for the full hook setup.

## 4. Check batch results

For each task, record at least:

- workspace, target, workflow, configuration file, and any service ports;
- launch command, start/end timestamps, and exit code;
- `.ucagent/` status, key stage outcomes, and deliverables;
- logs and next steps for any failed tasks.

If a task fails, halt the script or move it to a retry queue while keeping earlier successful outputs intact. Before retrying, figure out whether startup failed, execution got interrupted, or a workflow check flagged an issue.

## 5. Troubleshooting

- **Task does not exit automatically**: Confirm all stages passed, the agent called `Exit`, and `--exit-on-completion` was enabled.
- **Hook not triggered**: Run `ucagent --hook-message 'continue|quit'` directly first to check its output, then inspect the client hook command, tmux pane, and permissions.
- **MCP connection fails**: Check `--mcp-server-port`, the client's `/mcp` URL, host, firewall, and client timeout settings.
- **Repeated execution overwrites results**: Give each independent task its own workspace to keep progress and ToffeeUT results (`ut_project/results/` by default) separate.

Verify a single run first before wrapping the command in a batch loop; if you want parallel execution instead of sequential runs, see [Multi-instance Concurrent Execution](01_multirun.md).
