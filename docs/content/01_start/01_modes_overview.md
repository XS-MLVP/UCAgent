
# UCAgent 运行模式总览

一个任务执行一个工作流。**Single** 由一个 Agent 完成，**Multi** 由 Super 分配工作给 Sub 并汇总结果。两种模式都可以从终端直接启动，也可以在 Web 的 **Launch** 中选择。Master 统一管理任务编号、队列和执行状态。

以下示例任选一条。先按[单任务指南](02_normal_mode.md)把 RTL 和规格放在项目目录下的 `Adder/` 中。在源码仓库根目录使用自带示例时，将 `--source Adder` 改为 `--source examples/Adder`。

## 单 Agent 模式（single） {#普通模式}

已确定 DUT 和工作流时，可以直接创建 Single 任务。默认工作流由应用选择，下面用 ToffeeUT 验证 Adder。

```bash
ucagent toffee-ut workspace Adder --source Adder --agent-mode single --backend opencode --tui
```

在 TUI 中输入 `loop` 开始执行。启动时加 `--loop` 可以立即执行。续跑时沿用原任务的模式和[工作区](../02_usage/15_workspaces.md)。运行中的任务可直接接入，见[任务生命周期](../02_usage/00_lifecycle.md)。

## 多 Agent 模式（multi）

对同一个工作流选择 [Multi](../02_usage/11_multi_agent.md)，由 Super 协调 Sub。

```bash
ucagent toffee-ut workspace Adder --source Adder --agent-mode multi --backend opencode --tui --loop
```

## 可选的跨工作流编排

要通过对话选择工作流、安排多个任务或跟进结果，可在终端打开 [Global](../02_usage/13_global_agent.md)。

```bash
ucagent global --backend opencode --tui
```

告诉 Global 输入在哪里、要完成什么。每次提交的工作流都可以独立选择 Single 或 Multi。

## 怎样连接模型？

用 `--backend=<name>` 选择 Agent 连接大模型的方式。内置后端定义在 `ucagent/setting.yaml` 的 `common.agent.backend` 中：

- `langchain` 通过 LangChain 库直连大模型并绑定进程内工具。
- `opencode`（默认）、`codex`、`claude`、`copilot`、`qwen`、`kilo` 使用各自的命令行客户端配置。
- 其他后端可参照内置条目，在用户配置的 `common.agent.backend` 中添加。

托管的命令行后端在首次需要调用模型时才准备私有 MCP 端点。只打开交互界面时不必等待这个端口。要手动接入独立客户端，请另加 `--mcp-server`，详见 [MCP 接入](03_mcp_mode.md)。

首次使用 OpenCode，先[安装并连接模型](00_installation.md#3-配置模型后端)。使用模型服务 API 时，见 [LangChain 直连](../02_usage/01_direct.md)。

## 在哪里查看和控制任务？

在终端中，启动时加 `--tui`，或在 Console 中输入 `tui`，即可打开[终端界面](../02_usage/04_tui.md)。

在浏览器中查看 single 任务，可以选择以下入口：

- **Agent 仪表盘**：启动时加 `--export-cmd-api`，或在 Console/TUI 运行 `cmd_api_start`，即可查看进度、管理文件和审核阶段。默认地址是 `http://127.0.0.1:8765`，端口占用时可能顺延。按启动输出访问，或用 `cmd_api_status` 查 `endpoint.url`。
- **`--web-console`**：在浏览器里操作托管的终端会话，默认从 `localhost:8000` 开始。single 要显示交互界面，搭配 `--tui` 或 `--human`。
- **`--web-terminal`**：让浏览器和本地终端共用交互界面，默认在 `localhost` 上从 `8000` 起选择可用端口。single 中要搭配 `--tui` 或 `--human`，否则即使能打开页面也没有交互界面接收命令。

各参数细节见[参数说明](../02_usage/03_option.md)。

## Master 模式

在浏览器打开 [Web Master](../02_usage/07_web_master.md)（本机通常为 `http://127.0.0.1:8800`）。在 **Launch** 新建或续跑任务，在 **Tasks** 查看任务和历史。跨工作流编排请在终端启动 Global。

第一次使用，按[图文教程](04_master_mode.md)启动 Master 并打开任务。管理运行中的任务、查看日志或配置执行环境，见 [Web Master 使用指南](../02_usage/07_web_master.md)。
