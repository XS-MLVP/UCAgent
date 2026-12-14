
# Batch Execution

The core of batching is for a task to exit upon completion, then start the next task; in MCP scenarios, you can also use the Code Agent's Stop hook to automatically send continue or exit prompts. Each task must use an independent workspace to avoid confusion with history and artifacts.

## 1. Automatic Exit

Start UCAgent with `--exit-on-completion` (short form `-eoc`). After the workflow passes its checks and the agent successfully calls `Exit`, the process exits automatically.

Prepare separate workspaces and configure the backend as described in [Normal Mode](../01_start/02_normal_mode.md), then run the unit testing tasks in sequence. These commands use OpenCode:

```bash
set -e
ucagent toffee-ut workspaces/adder Adder --backend opencode --tui --loop --exit-on-completion
ucagent toffee-ut workspaces/mux Mux --backend opencode --tui --loop --exit-on-completion
```

`set -e` only checks the process exit code. To advance only after a task passes its checks, use the Make example below or check stage status and actual artifacts in your script.

## 2. Source Repository Example

??? note "Make batch example"

    [examples/BatchRun/README.md](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/README.md) and the [Makefile](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/Makefile) provide `api_batch` and `mcp_batch`, defaulting to `toffee-ut:ut`. Each run creates a separate batch directory and checks the process exit code, stage completion, and `Exit` in `.ucagent/ucagent_info.json`.

## 3. MCP + Hook

MCP batching typically involves two terminals:

1. Start `ucagent toffee-ut <workspace> <DUT>` with `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human --exit-on-completion` so the client can use the workflow and file tools over MCP.
2. In the UCAgent Console, run `mcp_server_status`. Once `state` is `ready`, append `/mcp` to `endpoint.url` for the code agent's connection. At each stop, its hook retrieves the next prompt.

Run this command from the current task's workspace.

```bash
ucagent --hook-message 'continue|quit'
```

The format of `--hook-message` is `[config_file.yaml::]continue_key[|stop_key]`:

- Environment variables with the same names take precedence over the configured `hooks` values. `continue` and `quit` are built-in keys; the default exit prompt is `/quit`.
- Pass `'/absolute/path/to/config.yaml::my_continue|my_stop'` to explicitly load the task's custom prompts.
- The command reads the workspace's task status. It prints the continue prompt while the task is active, prints the stop prompt after the agent calls `Exit`, and exits successfully with no output while waiting for human review. The client hook handles the output.

In shell hooks, quote prompts containing spaces and specify the target pane if forwarding through tmux. Hook schemas and timeout units differ across Code Agents; refer to your client's documentation.

Example command to add MCP for Claude Code (replace `5000` with the actual `endpoint.port`):

```bash
claude mcp add --transport http ucagent http://127.0.0.1:5000/mcp
```

See the documentation for your client for its complete hook configuration.

## 4. Reliable Batch Verification

Each task must record at least:

- workspace, DUT, configuration file, and MCP port;
- startup command, start/end time, and exit code;
- `.ucagent/` status, test report, and major phase results;
- logs and next actions for failed tasks.

Batch scripts should stop or enter a clear failure queue upon encountering failures, rather than continuing to copy half-finished artifacts that may overwrite successful results. Before retrying, determine whether the failure is due to model/API issues, test infrastructure, configuration, or DUT defects.

## 5. Troubleshooting

- **Task does not exit automatically**: Verify that all phases passed, the Agent called `Exit`, and `--exit-on-completion` was passed.
- **Hook not triggered**: First run `ucagent --hook-message 'continue|quit'` alone to check output, then verify the client hook command, tmux pane, and permissions.
- **MCP connection fails**: Check `--mcp-server-port`, client `/mcp` address, host, firewall, and client timeout.
- **Repeated execution overwrites results**: Give each independent task a separate workspace for its progress and ToffeeUT results (under `ut_project/results/` by default).

Run a single task first, then add the same command to the batch; for parallel instead of serial execution, see [Multi-instance Concurrent Execution](01_multirun.md).
