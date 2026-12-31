
# UCAgent Execution Modes Overview

A task runs one workflow. In **Single**, one Agent performs the work. In **Multi**, a Super delegates work to Subs and collects the results. Start either mode directly from the terminal or select it in Web **Launch**. Master manages task IDs, the queue and execution status.

Choose one example below. Follow the [single-task guide](02_normal_mode.md) to put RTL and specifications in `Adder/` under the project directory. From the repository root, use `examples/Adder` for the bundled example.

## Single-agent mode (single) {#normal-mode}

When you know the DUT and workflow, create a Single task directly. `--app ID` selects the application’s default workflow. This example verifies Adder with ToffeeUT.

```bash
ucagent run Adder --app toffee-ut --single --backend opencode --ui tui
```

Enter `loop` in the TUI to start, or add `--loop` to start immediately. To resume a task, keep its original mode and [workspace](../02_usage/15_workspaces.md). You can attach to a running task. See the [task lifecycle](../02_usage/00_lifecycle.md).

## Multi-agent mode (multi)

Choose [Multi](../02_usage/11_multi_agent.md) for the same workflow to have a Super coordinate Subs.

```bash
ucagent run Adder --app toffee-ut --multi --backend opencode --ui tui --loop
```

## Optional cross-workflow orchestration

Open [Global](../02_usage/13_global_agent.md) in a terminal to choose workflows through conversation, coordinate multiple tasks or follow up on results.

```bash
ucagent global --backend opencode --ui tui
```

Tell Global where the inputs are and what you want to accomplish. Each workflow submission can use Single or Multi independently.

## How do I connect a model?

Use `--backend=<name>` to choose how the agent connects to a model. The built-in backends are configured under `common.agent.backend` in `ucagent/setting.yaml`:

- `langchain` connects directly to the model and binds in-process tools.
- `opencode` (default), `codex`, `claude`, `copilot`, `qwen`, and `kilo` each use their own command-line client configuration.
- To add another backend, follow the built-in entries in the `common.agent.backend` section of your user configuration.

Managed CLI backends prepare their private MCP endpoint on the first model call. When you have only opened the interface, there is no need to wait for that port. To connect a standalone client manually, add `--mcp full`. See [MCP Integration](03_mcp_mode.md).

For OpenCode, [install the client and connect a model](00_installation.md#3-configure-the-model-backend). For direct model API access, see [LangChain](../02_usage/01_direct.md).

## Where can I monitor and control a task?

In a terminal, pass `--ui tui` at launch or enter `tui` in Console to open the [terminal UI](../02_usage/04_tui.md).

With the [Desktop workbench](00_installation.md#desktop) on Linux x64, run `ucagent desktop` in the project to start Global with your current UCAgent. Submit Single or Multi tasks, switch between Super and Sub views, and review artifacts in one window. With a standalone installation, run `uc-desktop` to choose a project and local environment. Use `uc-desktop --connect server-01` to reach an existing Global with a password-protected CMD API over SSH. Projects and tools stay on the server.

To monitor a single-mode task in a browser, choose one of these interfaces:

- **Agent Dashboard**: Add `--cmd-api` at startup or run `cmd_api_start` in Console/TUI to monitor progress, manage files and review stages. The default address is `http://127.0.0.1:8765`. A busy port may cause the service to select another. Use the startup output or look up `endpoint.url` with `cmd_api_status`.
- **`--ui web`** opens a browser Console. Choose one `--ui` value per invocation.
- **`--web-terminal`** adds a browser terminal. Combine it with `--ui tui` or `--ui console` for simultaneous local access.

See [Parameter Description](../02_usage/03_option.md) for details on each parameter.

## Master Mode

Open [Web Master](../02_usage/07_web_master.md) in a browser (usually `http://127.0.0.1:8800` locally). Use **Launch** to create or resume tasks and **Tasks** to inspect executions and history. Use Global from a terminal or Desktop for cross-workflow orchestration.

Follow the [illustrated tutorial](04_master_mode.md) to start Master and open a task. To manage running tasks, inspect logs or configure the execution environment, see the [Web Master guide](../02_usage/07_web_master.md).
