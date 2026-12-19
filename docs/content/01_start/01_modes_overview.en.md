
# UCAgent Execution Modes Overview

Choose how to divide the work. Use **single** when you have selected a workflow and want one agent to run it. Use **multi** to assign tasks in conversation and let agents share the work. Both modes support terminal interaction and launch from **Projects** in Web Master.

To resume an existing task, reuse the original project's mode and [workspace](../02_usage/15_workspaces.md). See the [task lifecycle](../02_usage/00_lifecycle.md) to check status, pause or resume work.

## Multi-agent mode (multi)

Start [Global Agent](../02_usage/13_global_agent.md). This command creates or opens `workspace/` in the current directory and waits for your request:

```bash
ucagent --agent-mode multi --backend opencode --tui
```

Tell Global what you need and where to find the inputs. Global selects a workflow from the available applications and starts a supervisor (Super) to delegate the work. After the task finishes, you can review results or submit another task in the same conversation. See [Multi-Agent](../02_usage/11_multi_agent.md) for roles and permissions.

## Single-agent mode (single) {#normal-mode}

In the default `single` mode, one agent runs one workflow. Prepare the workspace and inputs as described in the [application guide](../04_case/applications.md), then specify the target and workflow. Replace the angle-bracketed placeholders in this syntax with your own values:

```text
ucagent <workspace> <target> --application <app-id>:<workflow> --backend opencode --tui
```

For example, when [verifying a circuit with ToffeeUT](02_normal_mode.md), `toffee-ut:ut` is the workflow, `workspace/task-1@Adder@toffee-ut@ut` is the workspace and `Adder` is the target:

```bash
ucagent workspace/task-1@Adder@toffee-ut@ut Adder --application toffee-ut:ut --backend opencode --tui
```

Enter `loop` in the terminal UI to start. Add `--loop` (`-l`) to the command to start execution immediately in single mode. See [Runtime Control](../02_usage/10_runtime_control.md) for service launches without a local interface.

## How do I connect a model?

Use `--backend=<name>` to choose how the agent connects to a model. The built-in backends are configured under `common.agent.backend` in `ucagent/setting.yaml`:

- `langchain` connects directly to the model and binds in-process tools.
- `opencode` (default), `codex`, `claude`, `copilot`, `qwen`, and `kilo` each use their own command-line client configuration.
- To add another backend, follow the built-in entries in the `common.agent.backend` section of your user configuration.

Managed CLI backends prepare their private MCP endpoint on the first model call. When you have only opened the interface, there is no need to wait for that port. To connect a standalone client manually, add `--mcp-server`. See [MCP Integration](03_mcp_mode.md).

For OpenCode, [install the client and connect a model](00_installation.md#3-configure-the-model-backend). For direct model API access, see [LangChain](../02_usage/01_direct.md).

## Where can I monitor and control a task?

In a terminal, pass `--tui` at launch or enter `tui` in Console to open the [terminal UI](../02_usage/04_tui.md).

To monitor a single-mode task in a browser, choose one of these interfaces:

- **Agent Dashboard**: Add `--export-cmd-api` at startup or run `cmd_api_start` in Console/TUI to monitor progress, manage files and review stages. The default address is `http://127.0.0.1:8765`. A busy port may cause the service to select another. Use the startup output or look up `endpoint.url` with `cmd_api_status`.
- **`--web-console`**: Use a hosted terminal session in the browser, starting at `localhost:8000` by default. For an interactive single session, add `--tui` or `--human`.
- **`--web-terminal`**: Share the interactive session between the browser and local terminal on an available `localhost` port starting at `8000`. In single mode, add `--tui` or `--human`. Otherwise the page may open without an interactive session to receive commands.

See [Parameter Description](../02_usage/03_option.md) for details on each parameter.

## Master Mode

Master manages projects and tasks in a browser, usually at `http://127.0.0.1:8800` locally. Create or resume single and multi projects in **Projects**. To upload and compile a circuit and start verification, use **Launch**. You cannot combine `--as-master` and `--agent-mode multi` in one launch command.

Follow the [illustrated tutorial](04_master_mode.md) to start Master and open a project. To manage running tasks, inspect logs or configure the execution environment, see the [Web Master guide](../02_usage/07_web_master.md).
