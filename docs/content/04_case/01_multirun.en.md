
# Concurrent Execution of Multiple Instances

To run independent tasks concurrently, give each instance its own workspace so progress and output files stay isolated, and assign distinct or auto-selected ports for any network services. If you want multiple agents collaborating on a single task, see [multi-agent mode](../02_usage/11_multi_agent.md).

## 1. Select Execution Mode

| Mode | Model Connection | Suitable Scenario |
| --- | --- | --- |
| Direct model API access | Each instance uses the LangChain backend | Running multiple tasks locally via script or tmux |
| Concurrent CLI backends | Each instance uses an independent MCP port and invokes a code agent | Tasks requiring an external agent |
| Master | A single Master manages multiple sub-Agents | Centralized scheduling, queueing, and web monitoring requirements |

Running multiple instances simply isolates tasks from each other; each task keeps its own stage transitions and checker semantics.

## 2. Concurrent execution with LangChain

This example runs two ToffeeUT tasks. [Prepare separate workspaces](../01_start/02_normal_mode.md) and [configure the model for LangChain](../02_usage/01_direct.md#1-configure-the-model):

```text
workspaces/
├── adder/
│   └── Adder/          # RTL and specification
└── mux/
    └── Mux/
```

Run one command in each of two terminals:

```bash
ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop
ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop
```

Each task writes to its own `ut_project/`. In production scripts, log each process's PID, log path, and exit code for easier debugging.

## 3. MCP/Code Agent Concurrent Execution

Built-in CLI backends allocate a private session directory and MCP endpoint for each task. Make sure OpenCode is installed and configured before running the commands below.

Reusing the two workspaces from section 2, run one command in each terminal:

```bash
ucagent toffee-ut workspaces/adder Adder \
  --backend opencode --tui --loop

ucagent toffee-ut workspaces/mux Mux \
  --backend opencode --tui --loop
```

If external clients drive the tasks, start each instance with `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human` and omit `--loop`. Run `mcp_server_status` in each Console and append `/mcp` to that instance's `endpoint.url` for its client. See [MCP Integration](../01_start/03_mcp_mode.md).

## 4. Managing Sessions with tmux

You can place each instance in its own tmux pane:

```bash
tmux new-session -d -s ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop'
tmux split-window -h -t ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop'

tmux attach-session -t ucagent_multi
```

Do not guess readiness with a fixed `sleep 10`; verify via logs, port probes, or agent status instead. When shutting down, terminate the process inside each pane before closing the tmux session.

### Independent Global Projects

Launch these in separate terminals, then specify the source to verify in each conversation (for example, `examples/Adder`) without copying files into the project roots:

```bash
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_A
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

Each root owns its own `.ucagent/`, `output/`, and `log/`. Stopping A leaves B running, and both projects can independently have a `task-000001`. Note that reusing a workspace resumes that project under the same project controller lock—changing only the output root does not spin up a separate project. See [Project Workspaces](../02_usage/15_workspaces.md) for the full rules.

## 5. Master Multi-Tasking

Use **Projects** to register independent single or multi roots and start, resume, or stop them individually (project execution currently runs as local processes). Switch to **Launch** below when you need to upload and prepare DUT inputs or use container executors.

For larger workloads, start a Master and let the Launch page create an isolated workspace for each task, spawning sub-Agents via `process`, Docker, Docker Swarm, or Kubernetes. `master_api.max_task_count` caps concurrent runs; additional tasks wait in the queue.

Master works well for centralized status and log viewing, though each task still needs its own output path, ports, and client settings. See [Master Mode](../01_start/04_master_mode.md) and [Web Master Usage Guide](../02_usage/07_web_master.md) for details.

## 6. Troubleshooting

- **Port Conflict**: Assign a distinct `--mcp-server-port` to each MCP Server, or pass `-1` to pick an open port automatically and record the actual port in your client config.
- **Artifacts Overwriting**: Verify that each task has its own workspace, `--output`, `.ucagent/`, and client config directory.
- **Task Stuck in Waiting**: Check the Master's concurrency cap and Launch Queue; for directly launched instances, inspect processes, logs, and model API rate limits.
- **Client Cannot Connect**: Confirm UCAgent started with the expected MCP flags, the client targets the `/mcp` endpoint, and the host/port and permissions match.

See [Batch Execution](02_batchrun.md) for batch processing and hook-driven unattended workflows.
