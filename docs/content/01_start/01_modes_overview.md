
# UCAgent 运行模式总览

先看你想怎样分配工作。已经选好工作流，想让一个 Agent 直接执行，用 **single**。想通过对话安排任务、让多个 Agent 分工，用 **multi**。两种模式都能在终端操作，也能从 Web Master 的 **Projects** 页面启动。

继续已有任务时，沿用原项目的模式和[工作区](../02_usage/15_workspaces.md)。查看状态、暂停和恢复的步骤见[任务生命周期](../02_usage/00_lifecycle.md)。

## 多 Agent 模式（multi）

先打开 [Global Agent](../02_usage/13_global_agent.md)。以下命令在当前目录创建或打开 `workspace/`，等待你输入请求：

```bash
ucagent --agent-mode multi --backend opencode --tui
```

告诉 Global 要完成什么、输入放在哪里。Global 从可用应用中选择工作流，启动负责该任务的 Super，再由 Super 分配具体工作。完成后，你可以继续追问结果或提交下一项任务。角色分工和权限见[多 Agent](../02_usage/11_multi_agent.md)。

## 单任务模式（single） {#普通模式}

默认的 `single` 模式由一个 Agent 执行一个工作流。按[应用指南](../04_case/applications.md)准备工作区和输入，再指定目标名和工作流。下列是命令格式，尖括号内的内容要换成实际值：

```text
ucagent <工作区> <目标名> --application <应用ID>:<工作流名> --backend opencode --tui
```

例如，[用 ToffeeUT 验证自己的电路](02_normal_mode.md)时，`toffee-ut:ut` 是工作流，`workspace/task-1@Adder@toffee-ut@ut` 是工作区，`Adder` 是目标名：

```bash
ucagent workspace/task-1@Adder@toffee-ut@ut Adder --application toffee-ut:ut --backend opencode --tui
```

在终端界面输入 `loop` 开始执行。要在 single 启动后立即执行，给启动命令加 `--loop`（`-l`）。无本地界面的启动规则见[运行控制](../02_usage/10_runtime_control.md)。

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

Master 在浏览器中集中管理项目和任务（本机通常访问 `http://127.0.0.1:8800`）。**Projects** 可以创建或恢复 single 和 multi 项目；**Launch** 可以上传、编译电路并启动验证任务。启动 Master 时，`--as-master` 与 `--agent-mode multi` 不能写在同一条命令中。

第一次使用，按[图文教程](04_master_mode.md)启动 Master 并打开项目。管理运行中的任务、查看日志或配置执行环境，见 [Web Master 使用指南](../02_usage/07_web_master.md)。
