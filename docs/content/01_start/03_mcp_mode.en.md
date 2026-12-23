
# MCP Integration

The Model Context Protocol (MCP) lets an external AI agent call UCAgent workflow tools to inspect stages, read and write files, or request checks. Decide who will start the client:

1. **Command-line backend (recommended)**: Launch UCAgent using `--backend=opencode`, `--backend=codex`, etc. UCAgent starts the MCP Server, renders the client configuration, and invokes the external Code Agent, typically requiring only one terminal.
2. **Manual dual-terminal**: Start only the UCAgent MCP Server, then manually start the MCP client in another terminal. This is suitable for debugging connection and interaction flows.

[LangChain](../02_usage/01_direct.md) calls tools in process and needs no separate MCP setup.

## Prerequisites {#31-prerequisites}

[Install UCAgent](00_installation.md) and configure your client’s model. Choose one of the two approaches below.

These commands start a new task from the `Adder/` inputs in the [single-task guide](02_normal_mode.md). Preview leaves the task uncreated. Use `--source examples/Adder` for the bundled example. For another workflow, use its own launch command, as in the [documentation example](../03_develop/08_mini_example.md).

## Using the Command-line Backend {#32-using-the-command-line-backend}

First [install OpenCode V2 and connect a model](00_installation.md#3-configure-the-model-backend). Without overrides, UCAgent uses OpenCode's model configuration. To choose a specific model, run the following in the terminal where you start UCAgent. Replace `<provider/model>` including the brackets with a full ID from `opencode models`:

```bash
export UC_ENV_CMD_BACKEND_EX_ARGS="--model <provider/model>"
```

Start unit testing with OpenCode:

```bash
ucagent toffee-ut workspace Adder --source Adder --agent-mode single \
  --backend opencode --tui --loop
```

On the first model call, the managed CLI backend starts a private authenticated MCP endpoint and configures its client. Just opening the TUI without running `loop` or `chat` won't expose a port you can connect to manually; if you want to attach a separate client, add `--mcp-server` as shown below. Client templates live under `ucagent/core/backends/assets`.

With the Codex backend, UCAgent budgets 32 KiB of UTF-8 text for `AGENTS.md`. If necessary, it links to the DUT README first, then moves oversized instructions to `.ucagent/verification-instructions.md` and directs the agent to read them. The startup warning reports both sizes.

## Manual Dual-Terminal Integration (Using Codex as an Example) {#33-manual-dual-terminal-integration-using-codex-as-an-example}

For a running task, attach to its console and check the standalone listener with `mcp_server_status`. If stopped, run `start_mcp_server` and check again. Once no automation is editing the same files, proceed to Terminal B.

For a new task, run the following in Terminal A and wait for Terminal B to connect.

```bash
ucagent toffee-ut workspace Adder --source Adder --agent-mode single \
  --backend codex --no-embed-tools --mcp-server --tui
```

Leave Terminal A waiting after the command above, without entering `loop`. Codex uses the login and model configuration in Terminal B; see the [Codex documentation](https://developers.openai.com/codex/extend/mcp).

For a plain text console, replace `--tui` with `--human`; omitting both starts a headless listener. Without `--loop` or another run command, the server waits for a client instead of calling or probing the main model—though if you explicitly enabled embeddings or stage review, those features still expect their own settings (see [Runtime Control](../02_usage/10_runtime_control.md)).

Run `mcp_server_status` in Terminal A's TUI or text console. Once `state` is `ready`, copy `endpoint.url`. The actual port may differ if the default port `5000` is busy or you specified `--mcp-server-port -1`.

In Terminal B, edit `~/.codex/config.toml`. Set `url` to the actual `endpoint.url` with `/mcp` appended, for example:

```toml
[mcp_servers.ucagent]
url = "http://127.0.0.1:5000/mcp"
tool_timeout_sec = 600
```

Codex uses `url` to configure streamable HTTP MCP; there is no need to write `transport = "http"` separately. UCAgent's testing and compilation tools may take a long time to run, so the client timeout should be set sufficiently large.

In Terminal B, change to the directory allocated to this task and start the client. This example assumes the first task in a fresh management root.

```bash
cd workspace/task-1@Adder@toffee-ut@ut
codex
```

After the client starts, ask it to read the role and task information before executing the current stage. For example:

```text
Use RoleInfo to get role information, then CurrentTips to identify the current stage. Use UCAgent's ReadTextFile to read the stage's reference_files so the reads are recorded, then complete the stage's verification work. Keep all file operations within the current workspace.
```

Check that `CurrentTips` returns the same stage guidance as `current_tips` in Terminal A. If tools are missing or the stage differs, check the task's actual port and `/mcp` path, reconnect, and refresh the tool list. If execution pauses, check `task_status` and `current_tips` in Terminal A, fix the problem, then ask the client to continue.

## Ports, Permissions, and Security {#34-ports-permissions-and-security}

- In single mode, `--mcp-server-no-file-tools` omits the file operation group but retains basic `ReadTextFile`, stage, and registered extension tools. It is usable only when the final tool set meets workflow requirements; native client tools do not count as MCP tools.
- `--mcp-server` additionally exposes the file operation tool group. `--no-write` restricts writes by UCAgent tools; permissions for the client's own file tools must be configured separately.
- The standalone listener does not require authentication and binds to `127.0.0.1` by default. For remote access, explicitly set `--mcp-server-host` and restrict access at the network layer. When binding to `0.0.0.0`, remote clients must replace `127.0.0.1` in `endpoint.url` with a reachable server address, keeping the actual port and `/mcp` path.
- The client URL must match the listener's host, port, and `/mcp` path. If the connection fails, first check UCAgent logs and port usage, then check the client configuration.

MCP calls share the instance's tools and stage rules, though they are separate from Console/HTTP command submissions and do not create runtime API operation IDs. See [Runtime Control](../02_usage/10_runtime_control.md) for how interfaces and cancellation interact.

Workflows can list required tools in `runtime_options.required_mcp_tools`, which MCP checks against the filtered tool set before starting. If a tool is missing, check your startup flags, `tools.ignore_tools` / `tools.selected_tools`, and plugin registration—the model hasn't even been called yet. In multi mode, Global and Super endpoints each expose their own role-specific tools; see [Multi-Agent](../02_usage/11_multi_agent.md).

## Stopping and restarting the service {#35-stopping-and-restarting-the-service}

Run `stop_mcp_server` in the Console or TUI to stop the standalone MCP listener, check it with `mcp_server_status`, and bring it back up with `start_mcp_server [host] [port]`. Stopping closes idle SSE notification connections on this server (without touching other MCP instances) and gives in-flight tool requests up to 60 seconds to finish; anything still running after that is cancelled and logged as a timeout.

`stop_mcp_server` waits up to five seconds for its background thread to exit. If a tool call is still active, it returns `still shutting down` and holds off releasing the service so you don't accidentally start a duplicate listener. Once active calls wrap up, check status again or rerun `stop_mcp_server`.

Starting the CMD API with `cmd_api_start` leaves MCP running. Press `Ctrl+Q` to detach the task view. Enter `shutdown` to close the execution and its services.
