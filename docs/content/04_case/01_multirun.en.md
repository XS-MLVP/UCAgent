
# Concurrent Execution of Multiple Instances

Independent tasks can share a [management root](../02_usage/15_workspaces.md). Each task keeps its inputs, progress, and outputs in a separate numbered directory. Assign distinct or auto-selected ports for any network services. For multiple agents collaborating on one task, see [multi-agent mode](../02_usage/11_multi_agent.md).

## 1. Select Execution Mode

| Mode | Model Connection | Suitable Scenario |
| --- | --- | --- |
| Direct model API access | Each instance uses the LangChain backend | Running multiple tasks locally via script or tmux |
| Concurrent CLI backends | Each instance uses an independent MCP port and invokes a code agent | Tasks requiring an external agent |
| Master | A single Master manages multiple sub-Agents | Centralized scheduling, queueing, and web monitoring requirements |

Running multiple instances simply isolates tasks from each other; each task keeps its own stage transitions and checker semantics.

## 2. Concurrent execution with LangChain

This example uses Adder and Mux from the repository. Open two terminals at the repository root and [configure LangChain](../02_usage/01_direct.md#1-configure-the-model) in each. Run one command in each terminal:

```bash
ucagent toffee-ut workspace Adder --source examples/Adder --backend langchain --tui --loop
ucagent toffee-ut workspace Mux --source examples/Mux --backend langchain --tui --loop
```

If `workspace/` starts empty and Adder gets the first ID, the outputs go to:

```text
workspace/task-1@Adder@toffee-ut@ut/ut_project/
workspace/task-2@Mux@toffee-ut@ut/ut_project/
```

Concurrent launches can get IDs in either order. Record the actual directories. The OpenCode and tmux examples below are alternative ways to launch new tasks. Each invocation with a management root and `--source` creates a task. To [resume a task](../01_start/02_normal_mode.md), wait for the original process to exit, replace `workspace` with the full task directory (such as `workspace/task-1@Adder@toffee-ut@ut`), and omit `--source` and its argument.

## 3. MCP/Code Agent Concurrent Execution

Built-in CLI backends allocate a private session directory and MCP endpoint for each task. Make sure OpenCode is installed and configured before running the commands below.

Run one command in each terminal at the repository root:

```bash
ucagent toffee-ut workspace Adder --source examples/Adder \
  --backend opencode --tui --loop

ucagent toffee-ut workspace Mux --source examples/Mux \
  --backend opencode --tui --loop
```

If external clients drive the tasks, start each instance with `--no-loop --override runtime_options.agent_model_enabled=False --no-embed-tools --mcp-server --mcp-server-port -1 --human` and omit `--loop`. Run `mcp_server_status` in each Console and append `/mcp` to that instance's `endpoint.url` for its client. See [MCP Integration](../01_start/03_mcp_mode.md).

## 4. Managing Sessions with tmux

You can place each instance in its own tmux pane:

```bash
tmux new-session -d -s ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspace Adder --source examples/Adder --backend langchain --tui --loop'
tmux split-window -h -t ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspace Mux --source examples/Mux --backend langchain --tui --loop'

tmux attach-session -t ucagent_multi
```

Do not guess readiness with a fixed `sleep 10`; verify via logs, port probes, or agent status instead. When shutting down, terminate the process inside each pane before closing the tmux session.

### Independent Global Workspaces

Launch these in separate terminals, then specify the source to verify in each conversation (for example, `examples/Adder`) without copying files into the project roots:

```bash
make global GLOBAL_BACKEND=opencode WORKSPACE=workspace_A
make global GLOBAL_BACKEND=opencode WORKSPACE=workspace_B
```

Each root owns `.ucagent/`, `global/`, `task-*/` and `log/`. Stopping A leaves B running; each project may have its own `task-1`. Reusing a workspace resumes it and does not start another independent project. See [Task Workspaces](../02_usage/15_workspaces.md).

## 5. Master Multi-Tasking

Each Master lists tasks under its own management root. Start a separate Master for each root. **Launch** can select external sources or upload inputs while keeping tasks under the current root.

Direct CLI workflows and **Launch** submissions share the queue for their management root. Single supports local processes, Docker, Docker Swarm, and Kubernetes. Multi runs locally. Once `management.max_task_count` is reached, new submissions wait in the queue. Independent clients that only register or appear through discovery do not use queue slots. See [Master Mode](../01_start/04_master_mode.md) and the [Web Master User Guide](../02_usage/07_web_master.md).

## 6. Troubleshooting

- **Port Conflict**: Assign a distinct `--mcp-server-port` to each MCP Server, or pass `-1` to pick an open port automatically and record the actual port in your client config.
- **Artifacts Overwriting**: Verify that each task has its own workspace, `--output`, `.ucagent/`, and client config directory.
- **Task Stuck in Waiting**: Check the Master's concurrency cap and Launch Queue; for directly launched instances, inspect processes, logs, and model API rate limits.
- **Client Cannot Connect**: Confirm UCAgent started with the expected MCP flags, the client targets the `/mcp` endpoint, and the host/port and permissions match.

See [Batch Execution](02_batchrun.md) for batch processing and hook-driven unattended workflows.
