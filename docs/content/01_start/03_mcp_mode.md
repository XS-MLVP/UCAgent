
# MCP 接入

MCP 接入有两种用法：

1. **命令行后端（推荐）**：用 `--backend=opencode`、`--backend=codex` 等启动 UCAgent。UCAgent 启动 MCP Server、渲染客户端配置并调用外部 Code Agent，通常只需一个终端。
2. **手动双终端**：只启动 UCAgent MCP Server，再在另一个终端手动启动 MCP 客户端，适合调试连接和交互流程。

普通模式的 LangChain 后端不需要 MCP。本页用单元测试演示两种接入方式；用 `--mcp-server` 启动的独立监听默认在 `http://127.0.0.1:5000/mcp`，并开放工作流使用的文件工具。

## 3.1 前置准备

先完成[前置依赖安装](00_installation.md)，再从下面两种接入方式中选择一种；同一工作区只启动一个 UCAgent 进程。

按[普通模式](02_normal_mode.md)准备 Adder 的 RTL、规格和 `workspace/Adder/` 工作区。

## 3.2 使用命令行后端

先[安装 OpenCode V2](00_installation.md#3-配置模型后端)，按 [OpenCode 文档](https://opencode.ai/v2/docs/providers)配置模型和凭据。UCAgent 使用 OpenCode 的模型配置；也可以显式指定模型：

```bash
export UC_ENV_CMD_BACKEND_EX_ARGS="--model <provider/model>"
```

启动单元测试和 OpenCode：

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend opencode --no-embed-tools --mcp-server --mcp-server-port -1 --tui --loop
```

命令行后端在模型工作前启动私有的认证 MCP 端点。示例中的 `--mcp-server` 另外为手动接入的客户端开放监听，`--mcp-server-port -1` 为该监听自动分配可用端口。客户端配置位于 `ucagent/core/backends/assets`。

## 3.3 手动双终端接入（以 Codex 为例） {#33-手动双终端接入以-codex-为例}

在终端 A 启动单元测试任务和 MCP Server，等待终端 B 连接：

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend codex --no-embed-tools --mcp-server --tui
```

按上述命令启动后，保持终端 A 等待，不要在其中输入 `loop`。Codex 使用终端 B 的登录和模型配置，见 [Codex 文档](https://developers.openai.com/codex/extend/mcp)。

要使用纯文本控制台，可将 `--tui` 换成 `--human`。两者都省略时仅启动服务，没有交互控制台。未指定 `--loop` 或其他模型执行命令时，服务等待客户端连接，不创建或探测主模型。显式启用的 embedding、审核等能力仍需各自的配置，见[运行控制](../02_usage/10_runtime_control.md)。

在终端 A 的 TUI 或文本控制台输入 `mcp_server_status`。等 `state` 为 `ready` 后，复制 `endpoint.url`。默认端口 `5000` 被占用或指定了 `--mcp-server-port -1` 时，实际端口可能不同。

在终端 B 编辑 `~/.codex/config.toml`。将 `endpoint.url` 末尾加上 `/mcp` 作为 `url`，例如：

```toml
[mcp_servers.ucagent]
url = "http://127.0.0.1:5000/mcp"
tool_timeout_sec = 600
```

Codex 使用 `url` 配置 streamable HTTP MCP；不需要另写 `transport = "http"`。UCAgent 的测试和编译工具可能运行较久，客户端超时应设置得足够大。

在终端 B 切换到同一工作区，再启动客户端：

```bash
cd workspace/Adder
codex
```

客户端启动后，先让它读取角色和任务信息，再执行当前阶段。例如：

```text
请通过 RoleInfo 获取角色信息，再用 CurrentTips 查看当前阶段。用 UCAgent 的 ReadTextFile 阅读并登记阶段的 reference_files，再按阶段要求完成验证。所有文件操作必须留在当前工作区内。
```

`CurrentTips` 返回的阶段指导与终端 A 的 `current_tips` 一致，就确认连到了目标任务。若找不到工具或阶段不符，核对该任务的实际端口和 `/mcp` 路径，重连并刷新工具列表。执行中暂停时，在终端 A 查看 `task_status`、`current_tips`，修复问题后在客户端输入继续提示。

## 3.4 端口、权限与安全

- single 中，`--mcp-server-no-file-tools` 省略文件操作工具组，仍保留基础 `ReadTextFile`、阶段和已注册的扩展工具。仅在最终工具集合满足工作流要求时可用；客户端原生工具不会计入 MCP 工具集合。
- `--mcp-server` 额外暴露文件操作工具组。`--no-write` 限制 UCAgent 工具的写入；客户端自身的文件工具需单独配置权限。
- 独立监听不要求认证，默认绑定 `127.0.0.1`。远程访问时显式设置 `--mcp-server-host` 并在网络层限制来源。若绑定 `0.0.0.0`，远端客户端需将 `endpoint.url` 中的 `127.0.0.1` 换为可达的服务端地址，保留实际端口和 `/mcp` 路径。
- 客户端 URL 要与服务端的主机、端口和 `/mcp` 路径匹配；连接失败时先检查 UCAgent 日志和端口占用，再检查客户端配置。

MCP 调用共享当前实例的工具和阶段规则，但不等于 Console/HTTP 命令提交，不自动获得运行控制 API 的操作 ID。当前入口与取消边界见[运行控制](../02_usage/10_runtime_control.md)。

普通任务工作流可以通过 `runtime_options.required_mcp_tools` 声明必需工具，MCP 启动前按过滤后的最终集合校验。缺失时先检查启动开关、`tools.ignore_tools` / `tools.selected_tools` 和插件注册；此时尚未调用主模型。multi 的 Global/Super 端点提供角色专属工具，见[多 Agent](../02_usage/11_multi_agent.md)。

## 3.5 停止与重新启动服务

在 Console 或 TUI 控制台使用 `stop_mcp_server` 停止独立 MCP 监听，使用 `mcp_server_status` 查询状态，再通过 `start_mcp_server [host] [port]` 重新启动。停止时会主动结束本服务的空闲 SSE 通知连接，其他 MCP 实例的连接不受影响；正在执行的工具请求仍按 HTTP 优雅关闭时限等待完成。该时限为 60 秒，超过时限的请求仍会被取消并记录超时错误。

停止命令默认等待后台线程 5 秒。线程尚未退出时，命令明确返回 `still shutting down` 并保留服务状态，此时不能启动替代实例；等待当前调用结束后，再查询状态或重试 `stop_mcp_server`。只有线程实际退出才报告停止成功。启动超时后仍在清理的服务也保留相同的查询与停止入口。

`cmd_api_start` 启动独立的 CMD API，不会停止 MCP；MCP、CMD 和 Master API 的启动不会重置进程共享的 Uvicorn 日志级别或处理器。退出 TUI 会返回 Console，服务是否运行应以状态命令为准。
