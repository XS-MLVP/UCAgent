
# Concurrent Execution of Multiple Instances

When verifying multiple DUTs simultaneously, give each instance a separate workspace, state directory, and listening port. This keeps their `.ucagent/`, `ut_project/`, and MCP endpoints independent.

## 1. Select Execution Mode

| Mode | Model Connection | Suitable Scenario |
| --- | --- | --- |
| Concurrent normal mode | Each UCAgent uses the LangChain backend | Running multiple tasks locally via script or tmux |
| Concurrent CLI backends | Each instance uses an independent MCP port and invokes a code agent | Tasks requiring an external agent |
| Master | A single Master manages multiple sub-Agents | Centralized scheduling, queueing, and web monitoring requirements |

Running multiple instances simply splits tasks; it does not alter the stages or Checker semantics of individual tasks.

## 2. Standard Mode: Independent Workspaces

Prepare a separate unit testing workspace for each DUT as shown in [Normal Mode](../01_start/02_normal_mode.md), and configure the model for LangChain:

```text
workspaces/
├── adder/
│   └── Adder/          # RTL and specification
└── mux/
    └── Mux/
```

Start them separately:

```bash
ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop
ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop
```

Each task writes to its own `ut_project/`. Production scripts should record the PID, log path, and exit code for each task.

## 3. MCP/Code Agent Concurrent Execution

Built-in CLI backends allocate a private session directory and MCP endpoint for each task. The commands below require an installed and configured OpenCode client.

Example:

```bash
ucagent toffee-ut workspaces/adder Adder \
  --backend opencode --tui --loop

ucagent toffee-ut workspaces/mux Mux \
  --backend opencode --tui --loop
```

If external clients drive the tasks, start each instance with `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human` and omit `--loop`. Run `mcp_server_status` in each Console and append `/mcp` to that instance's `endpoint.url` for its client. See [MCP Integration](../01_start/03_mcp_mode.md).

## 4. Managing Sessions with tmux

You can place each instance in a separate tmux pane:

```bash
tmux new-session -d -s ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop'
tmux split-window -h -t ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop'

tmux attach-session -t ucagent_multi
```

Do not rely on a fixed `sleep 10` to determine if a task is ready; use logs, port checks, or Agent status confirmation. When stopping, terminate the corresponding process in the pane first, then close the tmux session.

### Independent Global Projects

Start these commands in separate terminals, then name the source to verify in each conversation (for example, `examples/Adder`). No manual copy into the project roots is needed:

```bash
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_A
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

Each root owns `.ucagent/`, `output/` and `log/`. Stopping A leaves B running; each project may have its own `task-000001`. Reusing a workspace resumes it and does not start another independent project. Changing only the output root cannot bypass the same-project controller lock. See [Project Workspaces](../02_usage/15_workspaces.md).

## 5. Master Multi-Tasking

Use **Projects** to register independent single/multi roots and start/resume or stop each project. Project execution currently uses local processes. Use **Launch** below when preparing uploaded DUT inputs or choosing container executors.

When the number of tasks is large, start a Master and let the Launch page create an independent workspace for each task, then launch sub-Agents via `process`, Docker, Docker Swarm, or Kubernetes. The Master's `master_api.max_task_count` controls the number of concurrent tasks; exceeding this limit puts tasks into a waiting queue.

The Master is suitable for centralized status and log viewing; tasks should still use independent outputs, ports, and client configurations. See [Master Mode](../01_start/04_master_mode.md) and [Web Master Usage Guide](../02_usage/07_web_master.md) for more details.

## 6. Troubleshooting

- **Port Conflict**: Assign a different `--mcp-server-port` to each MCP Server, or use `-1` to auto-select a port, and write the actual port to the client configuration.
- **Artifacts Overwriting**: Check if the workspace, `--output`, `.ucagent/`, and client configuration directory are independent.
- **Task Stuck in Waiting**: Check the Master's concurrency limit and Launch Queue; in standard mode, check processes, logs, and model API rate limits.
- **Client Cannot Connect**: Confirm that UCAgent has started with the corresponding MCP parameters, the client uses the `/mcp` endpoint, and the host/port match the permissions.

See [Batch Execution](02_batchrun.md) for batch processing and hook-driven unattended workflows.
