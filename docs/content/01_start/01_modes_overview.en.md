
# UCAgent Execution Modes Overview

Distinguish execution organization, task management, interfaces, and backends; these are not mutually exclusive modes. The workflow determines stages and accepted artifacts.

| Dimension | Choices | Meaning |
| --- | --- | --- |
| Execution organization | `--agent-mode single` / `--agent-mode multi` | One Agent executes, or Global→Super→Sub cooperate |
| Task management | Ordinary launch / Master | Master provides task creation, launch, and monitoring; it is not another name for multi |
| Interfaces | Console / TUI / HTTP / MCP | Local interaction, visualization, or network access; MCP is a tool protocol, not an execution role |
| Execution backend | `--backend` | Select LangChain or a command-line backend without changing Checker requirements |

- For a known workspace and DUT, start with normal mode below; the default is `single`.
- For natural-language workflow orchestration and delegation, read [Global Agent](../02_usage/13_global_agent.md) and [Multi-Agent](../02_usage/11_multi_agent.md).
- For browser-based task management, read [Master Mode](04_master_mode.md). Managing several tasks does not imply that those tasks execute in multi mode.

`--agent-mode multi` and `--as-master` cannot appear in the same launch command. A Web Master can launch separate single and multi projects through **Projects**. CLI and Web share the [project workspace rules](../02_usage/15_workspaces.md).

## Normal Mode

In normal mode, one UCAgent process drives a verification task. After preparing RTL, specifications, and the workspace as shown in [Normal Mode](02_normal_mode.md), start unit testing:

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend opencode --no-embed-tools --mcp-server --mcp-server-port -1 --tui
```

### Backend Selection (--backend)

Normal mode uses `--backend=<name>` to select the model backend that drives verification. The built-in model backends are configured under `common.agent.backend` in `ucagent/setting.yaml`:

- `langchain` connects directly to the model and binds in-process tools.
- `opencode` (default), `codex`, `claude`, `copilot`, `qwen`, and `kilo` each use their own command-line client configuration.
- To add another backend, follow the built-in entries in the `common.agent.backend` section of your user configuration.

Command-line backends start a private MCP endpoint for each session. `--mcp-server` also starts a listener for standalone clients. See [MCP Integration](03_mcp_mode.md).

The interactive example above waits for manual `loop` input by default. Add `--loop` (`-l`) to submit the execution loop at startup. See [Runtime Control](../02_usage/10_runtime_control.md) for defaults when launching services without a local interface.

See [MCP Integration](03_mcp_mode.md) for the complete steps (installation, LLM API configuration, startup) using opencode as an example; the method of manually starting the MCP Server and connecting from another terminal is also covered in that chapter. See [Direct Usage](../02_usage/01_direct.md) for model configuration for direct LangChain connection.

### TUI Terminal

Add the `--tui` parameter (or enter the `tui` command in the Console after startup) to enter the terminal interactive interface: the left side contains the task/stage/tool panel, the right side contains the message panel, and the bottom contains the command input box. Task commands are shared with Console; exit and display actions depend on the current interface. See [Normal Mode](02_normal_mode.md) for complete onboarding (including DUT preparation and model configuration), and [TUI](../02_usage/04_tui.md) for interface operations.

### Web Interface

Normal mode can complete interaction without relying on the terminal. There are three Web entry points:

- **Agent Dashboard**: Use the startup parameter `--export-cmd-api`, or execute `cmd_api_start` in the Console/TUI console after startup, then open `http://127.0.0.1:8765` in the browser. You can view stage progress, task and tool status, toggle human review switches for stage HM/Skip, manage workspace files, and directly chat with the configured large model via Chat mode. This entry point does not require entering TUI first.
- **`--web-console`**: Hosts a complete command-line/TUI session in the browser (default `localhost:8000`).
- **`--web-terminal`**: Uses a web terminal alongside the local terminal. By default it selects an available port on `localhost`, starting at `8000`.

See [Parameter Description](../02_usage/03_option.md) for details on each parameter.

## Master Mode

Master manages multiple verification tasks. Its browser panel (local access at `http://127.0.0.1:8800`) handles workspace management, RTL compilation, task dispatch, and monitoring. Master starts task agents with the selected Launch Mode, and they register via `--master`.

Start Master from the source repository:

```bash
make as_master_persist
```

The expanded full command is:

```bash
python3 ucagent.py --as-master-persist --export-cmd-api --as-master
```

When installed via pip, use the native CLI:

```bash
ucagent --as-master-persist --as-master
```

Notes:

- `--as-master` enters Master mode with persistent storage in `./workspace` by default. `--as-master-persist` selects a management directory and must be combined with `--as-master`. Both `make as_master` and `make as_master_persist` retain the Master workspace.
- See [Web Master User Guide](../02_usage/07_web_master.md) for Launch backend, model configuration, and console command descriptions.

See [Master Mode](04_master_mode.md) for hands-on practice, and [Web Master User Guide](../02_usage/07_web_master.md) for detailed feature explanations.
